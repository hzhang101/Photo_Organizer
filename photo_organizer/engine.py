"""Scan, plan, flatten, and restore photos under data/."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
import uuid
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any

from PIL import Image
from PIL.ExifTags import IFD
from pillow_heif import register_heif_opener

register_heif_opener()

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".tif", ".tiff", ".heic"}
SKIP_DIR_NAMES = {".photo_flatten_state", "__pycache__", ".organizing"}

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if getattr(sys, "frozen", False):
    # Installed applications can be read-only; personal photos and backups
    # must live outside both the executable bundle and its installation folder.
    USER_DATA_DIR = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "Photo Organizer"
    DATA_DIR = USER_DATA_DIR / "data"
    STATE_DIR = USER_DATA_DIR / "backups"
else:
    USER_DATA_DIR = PROJECT_ROOT
    DATA_DIR = PROJECT_ROOT / "data"
    STATE_DIR = PROJECT_ROOT / ".photo_flatten_state"
SNAPSHOT_DIR = STATE_DIR / "snapshot"
FLATTENED_BACKUP_DIR = STATE_DIR / "last_flattened_backup"
MANIFEST_PATH = STATE_DIR / "manifest.json"


def validate_folder(folder: Path) -> Path:
    folder = folder.expanduser().resolve(strict=True)
    if not folder.is_dir():
        raise ValueError("Please select an existing folder.")
    state = STATE_DIR.resolve()
    if folder == Path(folder.anchor) or folder == state or folder in state.parents or state in folder.parents:
        raise ValueError("Cannot select a drive root or a folder containing the application's backups. Please select a photo folder.")
    return folder


def folder_state(data_dir: Path) -> Path:
    folder = data_dir.resolve()
    if folder == DATA_DIR.resolve():
        return STATE_DIR
    key = hashlib.sha256(str(folder).casefold().encode("utf-8")).hexdigest()
    return STATE_DIR / "folders" / key


def latest_snapshot(data_dir: Path) -> Path | None:
    state = folder_state(data_dir)
    pointer = state / "latest.json"
    if pointer.exists():
        name = json.loads(pointer.read_text(encoding="utf-8"))["snapshot"]
        if Path(name).name != name:
            raise ValueError("Invalid backup record.")
        snapshot = state / "snapshots" / name
        if snapshot.is_dir():
            return snapshot
        raise FileNotFoundError("No backup was found for this folder.")
    legacy = state / "snapshot"
    return legacy if legacy.is_dir() else None


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def iter_image_files(root: Path) -> list[Path]:
    photos: list[Path] = []
    if not root.exists():
        return photos
    for path in root.rglob("*"):
        if path.is_symlink():
            raise ValueError(f"Please remove the symbolic link from the folder first: {path}")
        if not path.is_file():
            continue
        if any(part in SKIP_DIR_NAMES for part in path.parts):
            continue
        if path.suffix.lower() in IMAGE_EXTS:
            photos.append(path)
    return sorted(photos)


def read_exif_datetime(path: Path) -> datetime | None:
    try:
        with Image.open(path) as image:
            exif = image.getexif()
            if not exif:
                return None
            raw = exif.get(306)
            try:
                exif_ifd = exif.get_ifd(IFD.Exif)
                raw = exif_ifd.get(36867) or exif_ifd.get(36868) or raw
            except Exception:
                pass
    except Exception:
        return None
    if not raw:
        return None
    text = str(raw).strip().split(".")[0]
    for fmt in ("%Y:%m:%d %H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y:%m:%d"):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    return None


def photo_taken_at(path: Path) -> datetime:
    return read_exif_datetime(path) or datetime.fromtimestamp(path.stat().st_mtime)


def canonical_stem(paths: list[Path]) -> str:
    stems = [p.stem for p in paths]
    counts: dict[str, int] = defaultdict(int)
    for stem in stems:
        counts[stem] += 1
    ranked = sorted(
        stems,
        key=lambda stem: (-counts[stem], len(stem), stem.lower()),
    )
    stem = ranked[0]
    cleaned = re.sub(r"[^\w\-]+", "_", stem, flags=re.UNICODE).strip("_")
    return cleaned or "photo"


def relative_posix(path: Path, root: Path) -> str:
    return path.resolve().relative_to(root.resolve()).as_posix()


def build_plan(data_dir: Path = DATA_DIR) -> dict[str, Any]:
    data_dir = validate_folder(data_dir)
    grouped: dict[str, list[Path]] = defaultdict(list)
    for path in iter_image_files(data_dir):
        grouped[file_sha256(path)].append(path)

    groups: list[dict[str, Any]] = []
    used_dest: dict[str, int] = {}

    for content_hash, paths in sorted(grouped.items(), key=lambda item: item[0]):
        paths = sorted(paths, key=lambda p: (len(p.parts), str(p).lower()))
        keeper = paths[0]
        taken = photo_taken_at(keeper)
        year = f"{taken.year:04d}"
        month = f"{taken.month:02d}"
        stem = canonical_stem(paths)
        ext = keeper.suffix.lower()
        if ext == ".jpeg":
            ext = ".jpg"

        key = f"{year}/{month}/{stem}{ext}"
        serial = used_dest.get(key, 0) + 1
        used_dest[key] = serial
        if serial == 1:
            dest_name = f"{stem}{ext}"
        else:
            dest_name = f"{stem}_{serial:03d}{ext}"

        dest_rel = f"{year}/{month}/{dest_name}"
        members = []
        for path in paths:
            members.append(
                {
                    "path": relative_posix(path, data_dir),
                    "size": path.stat().st_size,
                    "taken_at": photo_taken_at(path).strftime("%Y-%m-%d %H:%M:%S"),
                    "keep": path == keeper,
                }
            )
        groups.append(
            {
                "hash": content_hash,
                "duplicate": len(paths) > 1,
                "keep_count": 1,
                "drop_count": len(paths) - 1,
                "year": year,
                "month": month,
                "dest": dest_rel,
                "canonical_name": dest_name,
                "members": members,
            }
        )

    duplicate_groups = sum(1 for g in groups if g["duplicate"])
    total_files = sum(len(g["members"]) for g in groups)
    keep_files = len(groups)
    return {
        "data_dir": str(data_dir),
        "total_files": total_files,
        "unique_contents": keep_files,
        "duplicate_groups": duplicate_groups,
        "files_to_remove": total_files - keep_files,
        "has_snapshot": latest_snapshot(data_dir) is not None,
        "has_manifest": (folder_state(data_dir) / "manifest.json").exists(),
        "groups": groups,
    }


def ensure_snapshot(data_dir: Path = DATA_DIR) -> Path:
    state = folder_state(data_dir)
    snapshots = state / "snapshots"
    snapshots.mkdir(parents=True, exist_ok=True)
    name = datetime.now().strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:8]
    snapshot = snapshots / name
    shutil.copytree(data_dir, snapshot, symlinks=True)
    return snapshot


def execute_plan(plan: dict[str, Any] | None = None, data_dir: Path = DATA_DIR) -> dict[str, Any]:
    data_dir = validate_folder(data_dir)
    plan = plan or build_plan(data_dir)
    if plan != build_plan(data_dir):
        raise ValueError("The folder contents have changed. Please rescan and review.")
    if not plan["groups"]:
        raise ValueError("There are no photos in this folder.")

    staging = data_dir / ".organizing"
    if staging.exists():
        raise FileExistsError(f"A temporary folder already exists. Please check it first: {staging}")
    original_files = {m["path"].casefold() for g in plan["groups"] for m in g["members"]}
    destinations = set()
    for group in plan["groups"]:
        target = data_dir / group["dest"]
        key = group["dest"].casefold()
        if key in destinations or (target.exists() and (not target.is_file() or key not in original_files)):
            raise FileExistsError(f"Destination path conflict: {target}")
        destinations.add(key)
    snapshot = ensure_snapshot(data_dir)
    # Compare against the snapshot before touching source files.
    for group in plan["groups"]:
        for member in group["members"]:
            if file_sha256(snapshot / member["path"]) != group["hash"]:
                raise ValueError("A file changed during backup. Please rescan.")
    if plan != build_plan(data_dir):
        # Snapshot creation changes only backup state, not the proposed operations.
        fresh = build_plan(data_dir)
        if plan["groups"] != fresh["groups"]:
            raise ValueError("The folder contents have changed. Please rescan and review.")
    (folder_state(data_dir) / "latest.json").write_text(json.dumps({"snapshot": snapshot.name}), encoding="utf-8")
    staging.mkdir(parents=True)

    copied: list[dict[str, Any]] = []
    for group in plan["groups"]:
        keeper_rel = next(m["path"] for m in group["members"] if m["keep"])
        source = data_dir / keeper_rel
        dest = staging / group["dest"]
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, dest)
        copied.append(
            {
                "hash": group["hash"],
                "dest": group["dest"],
                "kept_from": keeper_rel,
                "removed": [m["path"] for m in group["members"] if not m["keep"]],
            }
        )

    for path in iter_image_files(data_dir):
        if staging in path.parents or path == staging:
            continue
        path.unlink()

    for dest_file in staging.rglob("*"):
        if dest_file.is_file():
            target = data_dir / dest_file.relative_to(staging)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(dest_file), str(target))
    shutil.rmtree(staging, ignore_errors=True)

    _remove_empty_dirs(data_dir)

    manifest = {
        "executed_at": datetime.now().isoformat(timespec="seconds"),
        "data_dir": str(data_dir),
        "snapshot": str(snapshot),
        "operations": copied,
        "plan_summary": {
            "total_files": plan["total_files"],
            "unique_contents": plan["unique_contents"],
            "files_to_remove": plan["files_to_remove"],
        },
    }
    (folder_state(data_dir) / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return manifest


def restore_original(data_dir: Path = DATA_DIR) -> dict[str, Any]:
    data_dir = validate_folder(data_dir)
    snapshot = latest_snapshot(data_dir)
    if snapshot is None:
        raise FileNotFoundError("No original snapshot was found. Please organize this folder through the webpage first.")
    state = folder_state(data_dir)
    backups = state / "restore_backups"
    backups.mkdir(parents=True, exist_ok=True)
    backup = backups / (datetime.now().strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:8])
    staging_restore = Path(tempfile.mkdtemp(prefix=".photo-restore-", dir=data_dir.parent)) / "restored"
    try:
        shutil.copytree(snapshot, staging_restore, symlinks=True)
        shutil.move(str(data_dir), str(backup))
        try:
            shutil.move(str(staging_restore), str(data_dir))
        except Exception:
            shutil.move(str(backup), str(data_dir))
            raise
    finally:
        shutil.rmtree(staging_restore.parent, ignore_errors=True)

    return {
        "restored": True,
        "data_dir": str(data_dir),
        "from_snapshot": str(snapshot),
        "flattened_backup": str(backup),
    }


def _remove_empty_dirs(root: Path) -> None:
    dirs = sorted((p for p in root.rglob("*") if p.is_dir()), key=lambda p: len(p.parts), reverse=True)
    for directory in dirs:
        if directory.name in SKIP_DIR_NAMES:
            continue
        try:
            directory.rmdir()
        except OSError:
            pass
