"""Local scene similarity, photo quality ranking, and reversible moves."""

from __future__ import annotations

import hashlib
import json
import math
import os
import sys
import threading
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageOps
from PIL.ExifTags import IFD

from photo_organizer.engine import DATA_DIR, IMAGE_EXTS, file_sha256, folder_state, validate_folder

MODEL_SHA256 = "0ab0c1b3ace708e539633af1744d5a95247fe4e14d3e08ff197ef82a6cb9bd93"
AESTHETIC_SHA256 = "dba6421aa35c4489c02b02d8d2a3ad9a495d50f85d35eef521fd551619bbb2ac"
MODEL_ROOT = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent)) / "models"
MAX_WINDOW = timedelta(minutes=20)
DEFAULT_SIMILARITY = 0.84
_model = None
_model_lock = threading.Lock()


def _is_link(path: Path) -> bool:
    return path.is_symlink() or (hasattr(path, "is_junction") and path.is_junction())


def photo_files(root: Path) -> list[Path]:
    """Walk without following links and never revisit the root's Deleted folder."""
    found: list[Path] = []

    def on_error(error: OSError) -> None:
        raise error

    for current, directories, files in os.walk(root, followlinks=False, onerror=on_error):
        parent = Path(current)
        kept = []
        for name in directories:
            path = parent / name
            if parent == root and name.casefold() == "deleted":
                continue
            if name in {".photo_flatten_state", "__pycache__", ".organizing"}:
                continue
            if _is_link(path):
                raise ValueError(f"The folder contains a symbolic link or junction: {path}")
            kept.append(name)
        directories[:] = kept
        for name in files:
            path = parent / name
            if path.suffix.lower() not in IMAGE_EXTS:
                continue
            if _is_link(path):
                raise ValueError(f"The folder contains a symbolic link: {path}")
            found.append(path)
    return sorted(found, key=lambda p: str(p).casefold())


def capture_time(image: Image.Image) -> tuple[datetime, str, str] | None:
    """Use DateTimeOriginal only, never file mtime or modification dates."""
    exif = image.getexif()
    try:
        fields = exif.get_ifd(IFD.Exif)
    except (KeyError, TypeError, ValueError, AttributeError):
        fields = {}
    raw = fields.get(36867) or exif.get(36867)
    if not raw:
        return None
    try:
        value = datetime.strptime(str(raw).strip()[:19], "%Y:%m:%d %H:%M:%S")
    except (TypeError, ValueError):
        return None
    offset = fields.get(36881) or exif.get(36881)
    if offset:
        text = str(offset).strip()
        try:
            if len(text) != 6 or text[0] not in "+-" or text[3] != ":":
                return None
            hours, minutes = int(text[1:3]), int(text[4:6])
            if hours > 14 or minutes > 59 or (hours == 14 and minutes):
                return None
            delta = timedelta(hours=hours, minutes=minutes)
            if text[0] == "-":
                delta = -delta
            aware = value.replace(tzinfo=timezone(delta))
            return aware.astimezone(timezone.utc).replace(tzinfo=None), "offset", aware.isoformat(sep=" ", timespec="seconds")
        except ValueError:
            return None
    return value, "local", value.isoformat(sep=" ", timespec="seconds")


class LocalModels:
    def __init__(self) -> None:
        import onnxruntime as ort

        vision = MODEL_ROOT / "clip-vit-b32-int8.onnx"
        aesthetic = MODEL_ROOT / "aesthetic-v1-vit-b32.f32"
        for path, expected in ((vision, MODEL_SHA256), (aesthetic, AESTHETIC_SHA256)):
            if not path.is_file():
                raise FileNotFoundError(f"Local AI model not found: {path}. See the README for model setup.")
            if file_sha256(path) != expected:
                raise ValueError(f"Local AI model failed its integrity check: {path}")
        options = ort.SessionOptions()
        options.intra_op_num_threads = min(4, os.cpu_count() or 1)
        self.session = ort.InferenceSession(str(vision), sess_options=options, providers=["CPUExecutionProvider"])
        self.weights = np.fromfile(aesthetic, dtype="<f4")
        if self.weights.shape != (513,) or not np.isfinite(self.weights).all():
            raise ValueError("The aesthetic model weights are invalid.")

    def embedding(self, image: Image.Image) -> np.ndarray:
        # Preserve the whole frame, rather than cropping out the sides.
        frame = ImageOps.contain(image, (224, 224), Image.Resampling.BICUBIC)
        canvas = Image.new("RGB", (224, 224), (123, 117, 104))
        canvas.paste(frame, ((224 - frame.width) // 2, (224 - frame.height) // 2))
        pixels = np.asarray(canvas, dtype=np.float32) / 255.0
        pixels = (pixels - np.array([0.48145466, 0.4578275, 0.40821073], dtype=np.float32)) / np.array([0.26862954, 0.26130258, 0.27577711], dtype=np.float32)
        tensor = np.ascontiguousarray(pixels.transpose(2, 0, 1)[None, ...])
        embedding = self.session.run(["image_embeds"], {"pixel_values": tensor})[0][0]
        norm = float(np.linalg.norm(embedding))
        if not math.isfinite(norm) or norm <= 0:
            raise ValueError("The AI model returned an invalid image embedding.")
        return (embedding / norm).astype(np.float32)

    def aesthetic(self, embedding: np.ndarray) -> float:
        return float(np.dot(self.weights[:512], embedding) + self.weights[512])


def get_models() -> LocalModels:
    global _model
    with _model_lock:
        if _model is None:
            _model = LocalModels()
        return _model


def fast_quality(image: Image.Image) -> float:
    """A lightweight heuristic, not a measure of artistic merit."""
    sample = ImageOps.contain(image.convert("L"), (512, 512), Image.Resampling.LANCZOS)
    gray = np.asarray(sample, dtype=np.float32) / 255.0
    if min(gray.shape) < 3:
        sharpness = 0.0
    else:
        lap = -4 * gray[1:-1, 1:-1] + gray[:-2, 1:-1] + gray[2:, 1:-1] + gray[1:-1, :-2] + gray[1:-1, 2:]
        sharpness = min(math.log1p(float(np.var(lap)) * 10000) / 8.0, 1.0)
    brightness = float(np.mean(gray))
    clipped = float(np.mean((gray < 0.02) | (gray > 0.98)))
    exposure = max(0.0, 1.0 - abs(brightness - 0.5) * 1.2 - clipped * 0.5)
    resolution = min(math.log1p(image.width * image.height) / math.log1p(24_000_000), 1.0)
    return 0.55 * sharpness + 0.3 * exposure + 0.15 * resolution


def _cluster(items: list[dict[str, Any]], threshold: float) -> list[list[dict[str, Any]]]:
    """Greedy complete-link clustering; no group can span more than 20 minutes."""
    clusters: list[list[dict[str, Any]]] = []
    for item in sorted(items, key=lambda x: (x["basis"], x["when"], x["path"].casefold())):
        best, best_score = None, -1.0
        for cluster in reversed(clusters):
            if cluster[0]["basis"] != item["basis"]:
                continue
            if item["when"] - cluster[0]["when"] > MAX_WINDOW:
                continue
            scores = [float(np.dot(item["embedding"], other["embedding"])) for other in cluster]
            minimum = min(scores)
            if minimum >= threshold and minimum > best_score:
                best, best_score = cluster, minimum
        if best is None:
            clusters.append([item])
        else:
            best.append(item)
    return clusters


def build_review_plan(data_dir: Path = DATA_DIR, ranking: str = "fast", threshold: float = DEFAULT_SIMILARITY) -> dict[str, Any]:
    root = validate_folder(data_dir)
    if ranking not in {"fast", "aesthetic"}:
        raise ValueError("Unknown ranking mode.")
    if not 0.70 <= threshold <= 0.98:
        raise ValueError("The similarity threshold must be between 0.70 and 0.98.")
    paths = photo_files(root)
    dated, undated, unreadable = [], [], []
    models = None
    for path in paths:
        rel = path.relative_to(root).as_posix()
        try:
            digest = file_sha256(path)
            with Image.open(path) as raw:
                capture = capture_time(raw)
                image = ImageOps.exif_transpose(raw).convert("RGB")
                image.load()
        except (FileNotFoundError, PermissionError):
            raise
        except (OSError, ValueError, SyntaxError) as exc:
            # A broken image is displayed separately and is never marked for moving.
            unreadable.append({"path": rel, "error": str(exc)})
            continue
        item = {"path": rel, "hash": digest, "size": path.stat().st_size, "width": image.width, "height": image.height}
        if capture is None:
            item.update({"taken_at": None, "keep": True, "score": None})
            undated.append(item)
            continue
        if models is None:
            models = get_models()
        embedding = models.embedding(image)
        item.update({"when": capture[0], "basis": capture[1], "taken_at": capture[2], "embedding": embedding,
                     "score": models.aesthetic(embedding) if ranking == "aesthetic" else fast_quality(image)})
        dated.append(item)

    groups = []
    for cluster in _cluster(dated, threshold):
        ordered = sorted(cluster, key=lambda item: (-item["score"], item["path"].casefold()))
        members = []
        for index, item in enumerate(ordered):
            members.append({key: value for key, value in item.items() if key not in {"embedding", "when", "basis"}} | {"keep": index == 0})
        groups.append({"similar": len(members) > 1, "reason": None if len(members) > 1 else "No similar photo found in the 20-minute window.", "members": members})
    groups.sort(key=lambda group: (not group["similar"], group["members"][0]["path"].casefold()))
    for item in undated:
        groups.append({"similar": False, "reason": "No reliable capture date; review separately.", "members": [item]})
    return {"data_dir": str(root), "ranking": ranking, "threshold": threshold, "total_files": len(paths),
            "similar_groups": sum(1 for group in groups if group["similar"]), "undated_count": len(undated),
            "unreadable": unreadable, "groups": groups, "has_undo": _latest_run(root) is not None}


def _journal_dir(root: Path) -> Path:
    return folder_state(root) / "similarity_runs"


def _write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + "." + uuid.uuid4().hex + ".tmp")
    try:
        with tmp.open("x", encoding="utf-8") as handle:
            json.dump(data, handle, ensure_ascii=False, indent=2)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            tmp.unlink()


def _latest_run(root: Path) -> tuple[Path, dict] | None:
    pointer = _journal_dir(root) / "latest.json"
    if not pointer.exists():
        return None
    name = json.loads(pointer.read_text(encoding="utf-8")).get("journal", "")
    if not name or Path(name).name != name or not name.endswith(".json"):
        raise ValueError("Invalid move journal.")
    path = pointer.parent / name
    journal = json.loads(path.read_text(encoding="utf-8"))
    if journal.get("folder") != str(root):
        raise ValueError("The move journal belongs to a different folder.")
    if journal.get("undone"):
        return None
    return path, journal


def _inside(root: Path, rel: str) -> Path:
    path = root / rel
    if path.resolve(strict=False) == root or root not in path.resolve(strict=False).parents:
        raise ValueError(f"Invalid path: {rel}")
    return path


def _safe_parent(root: Path, directory: Path) -> None:
    for part in directory.relative_to(root).parts:
        root = root / part
        if _is_link(root):
            raise ValueError(f"A destination folder is a symbolic link or junction: {root}")
        root.mkdir(exist_ok=True)


def _unique_deleted_path(root: Path, rel: str) -> Path:
    destination = root / "Deleted" / rel
    _safe_parent(root, destination.parent)
    if not destination.exists():
        return destination
    for number in range(1, 1_000_000):
        candidate = destination.with_name(f"{destination.stem}_{number:03d}{destination.suffix}")
        if not candidate.exists():
            return candidate
    raise FileExistsError(f"Could not find an available name for {destination}")


def _move_no_replace(source: Path, destination: Path, expected_hash: str) -> None:
    """Move within the chosen folder without overwriting another file."""
    if file_sha256(source) != expected_hash:
        raise ValueError(f"A photo changed after review: {source}")
    if os.name == "nt":
        # Windows rename is atomic on one volume and fails if the target exists.
        # Unlike copy-then-delete it cannot discard a concurrent edit of source.
        os.rename(source, destination)
    else:
        # link() also fails when the destination exists; keep the extra link if
        # anything goes wrong rather than risk removing someone else's data.
        os.link(source, destination, follow_symlinks=False)
        if not os.path.samestat(source.stat(), destination.stat()):
            raise ValueError(f"A photo changed while it was being moved: {source}")
        source.unlink()


def move_reviewed(plan: dict, delete_paths: list[str], data_dir: Path = DATA_DIR) -> dict:
    root = validate_folder(data_dir)
    if str(root) != plan["data_dir"] or not isinstance(delete_paths, list) or not all(isinstance(p, str) for p in delete_paths):
        raise ValueError("Invalid review choices.")
    if len(delete_paths) != len(set(delete_paths)):
        raise ValueError("A photo was selected more than once.")
    reviewed = {m["path"]: m for g in plan["groups"] for m in g["members"]}
    if not set(delete_paths).issubset(reviewed):
        raise ValueError("A selected photo was not part of the reviewed plan.")
    current = {p.relative_to(root).as_posix() for p in photo_files(root)}
    expected = set(reviewed) | {item["path"] for item in plan["unreadable"]}
    if current != expected:
        raise ValueError("The folder contents changed. Please rescan and review again.")
    for path, item in reviewed.items():
        if file_sha256(_inside(root, path)) != item["hash"]:
            raise ValueError(f"A photo changed after review. Please rescan: {path}")
    if not delete_paths:
        return {"moved": 0, "folder": str(root / "Deleted")}

    run_id = datetime.now().strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:8]
    journal_path = _journal_dir(root) / f"{run_id}.json"
    journal = {"folder": str(root), "created_at": datetime.now().isoformat(timespec="seconds"), "undone": False, "moves": []}
    _write_json(journal_path, journal)
    _write_json(_journal_dir(root) / "latest.json", {"journal": journal_path.name})
    try:
        for rel in delete_paths:
            source = _inside(root, rel)
            destination = _unique_deleted_path(root, rel)
            move = {"original": rel, "deleted": destination.relative_to(root).as_posix(), "hash": reviewed[rel]["hash"], "status": "planned"}
            journal["moves"].append(move)
            _write_json(journal_path, journal)
            _move_no_replace(source, destination, move["hash"])
            move["status"] = "moved"
            actual_hash = file_sha256(destination)
            if actual_hash != move["hash"]:
                move["hash"] = actual_hash
                _write_json(journal_path, journal)
                raise ValueError(f"A photo changed while it was being moved. Use Undo last move to restore it: {rel}")
            _write_json(journal_path, journal)
    except Exception as exc:
        raise RuntimeError(f"The operation stopped after moving {sum(m['status'] == 'moved' for m in journal['moves'])} photo(s). Use Undo last move or inspect {root / 'Deleted'}. Details: {exc}") from exc
    return {"moved": len(delete_paths), "folder": str(root / "Deleted")}


def undo_last_move(data_dir: Path = DATA_DIR) -> dict:
    root = validate_folder(data_dir)
    latest = _latest_run(root)
    if latest is None:
        raise FileNotFoundError("No recent photo move is available to undo for this folder.")
    journal_path, journal = latest
    to_restore = []
    retained_copies = 0
    for move in journal["moves"]:
        original = _inside(root, move["original"])
        deleted = _inside(root, move["deleted"])
        if not move["deleted"].replace("\\", "/").casefold().startswith("deleted/"):
            raise ValueError("Invalid deleted-file path in move journal.")
        if original.exists():
            if move["status"] == "restored" and not deleted.exists() and file_sha256(original) == move["hash"]:
                continue
            if move["status"] in {"planned", "copied"} and file_sha256(original) == move["hash"]:
                if deleted.exists():
                    retained_copies += 1
                continue
            raise FileExistsError(f"Cannot undo without overwriting an existing file: {original}")
        if not deleted.is_file() or _is_link(deleted) or file_sha256(deleted) != move["hash"]:
            raise ValueError(f"A moved photo is missing or changed; no files were restored: {deleted}")
        to_restore.append((move, original, deleted))
    restored = 0
    for move, original, deleted in reversed(to_restore):
        _safe_parent(root, original.parent)
        _move_no_replace(deleted, original, move["hash"])
        move["status"] = "restored"
        restored += 1
        _write_json(journal_path, journal)
    journal["undone"] = True
    _write_json(journal_path, journal)
    return {"restored": restored, "retained_copies": retained_copies}
