"""Local review interface for comparing and safely moving similar photos."""

from __future__ import annotations

import hashlib
import io
import json
import subprocess
import threading
import traceback
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from PIL import Image, ImageOps

from photo_organizer.engine import DATA_DIR, validate_folder
from photo_organizer.similarity import build_review_plan, move_reviewed, undo_last_move

HOST = "127.0.0.1"
PORT = 8765
SELECTIONS = {"default": DATA_DIR.resolve()}
PLANS = {}
OPERATION_LOCK = threading.RLock()
PAGE = Path(__file__).with_name("review.html").read_text(encoding="utf-8")


def choose_folder() -> Path | None:
    script = r"""Add-Type -AssemblyName System.Windows.Forms
$dialog = New-Object System.Windows.Forms.FolderBrowserDialog
$dialog.Description = 'Select the folder containing your photos'
$dialog.ShowNewFolderButton = $false
if ($dialog.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK) {
    [Console]::OutputEncoding = [System.Text.Encoding]::UTF8
    [Console]::Write($dialog.SelectedPath)
}
$dialog.Dispose()"""
    result = subprocess.run(
        ["powershell.exe", "-NoProfile", "-STA", "-Command", script],
        capture_output=True, encoding="utf-8", errors="replace", check=True,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    return validate_folder(Path(result.stdout.strip())) if result.stdout.strip() else None


def selected_folder(selection: str) -> Path:
    try:
        return SELECTIONS[selection]
    except KeyError:
        raise ValueError("The folder selection has expired. Please select it again.") from None


def plan_token(plan: dict) -> str:
    return hashlib.sha256(json.dumps(plan, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


def _json_bytes(payload: dict, status: int = 200) -> tuple[int, bytes, str]:
    return status, json.dumps(payload, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8"


def _safe_image(rel: str, folder: Path) -> Path:
    root = folder.resolve()
    candidate = (root / rel).resolve()
    if root not in candidate.parents or not candidate.is_file():
        raise ValueError("Invalid image path.")
    if candidate.relative_to(root).parts[0].casefold() == "deleted":
        raise ValueError("Deleted photos are not available in the review.")
    return candidate


def _image_jpeg(path: Path, full: bool = False) -> bytes:
    with Image.open(path) as original:
        image = ImageOps.exif_transpose(original).convert("RGB")
        if not full:
            image.thumbnail((480, 480), Image.Resampling.LANCZOS)
        buffer = io.BytesIO()
        image.save(buffer, format="JPEG", quality=92 if full else 80)
        return buffer.getvalue()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args) -> None:
        print(f"{self.address_string()} - {format % args}")

    def _send(self, status: int, body: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        try:
            if parsed.path == "/":
                self._send(200, PAGE.encode("utf-8"), "text/html; charset=utf-8")
                return
            query = parse_qs(parsed.query)
            selection = query.get("selection", ["default"])[0]
            if parsed.path == "/api/plan":
                ranking = query.get("ranking", ["fast"])[0]
                threshold = float(query.get("threshold", ["0.84"])[0])
                with OPERATION_LOCK:
                    plan = build_review_plan(selected_folder(selection), ranking, threshold)
                    token = plan_token(plan)
                    PLANS[selection] = (token, plan)
                self._send(*_json_bytes({**plan, "review_token": token}))
                return
            if parsed.path == "/api/image":
                rel = query.get("rel", [""])[0]
                image = _image_jpeg(_safe_image(rel, selected_folder(selection)), query.get("size", [""])[0] == "full")
                self._send(200, image, "image/jpeg")
                return
            self._send(404, b"not found", "text/plain")
        except Exception as exc:
            self._send(*_json_bytes({"error": str(exc)}, 500))

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        try:
            origin = self.headers.get("Origin")
            port = self.server.server_address[1]
            if origin and origin not in {f"http://{HOST}:{port}", f"http://localhost:{port}"}:
                raise ValueError("Requests from other websites are not allowed.")
            if self.headers.get_content_type() != "application/json":
                raise ValueError("Invalid request.")
            length = int(self.headers.get("Content-Length", "0"))
            if length < 0 or length > 4 * 1024 * 1024:
                raise ValueError("Request is too large.")
            request = json.loads(self.rfile.read(length) or b"{}")
            if parsed.path == "/api/choose-folder":
                with OPERATION_LOCK:
                    if getattr(self.server, "closing", False):
                        raise RuntimeError("The application is closing.")
                    folder = choose_folder()
                if folder is None:
                    result = {"cancelled": True}
                else:
                    selection = uuid.uuid4().hex
                    SELECTIONS[selection] = folder
                    result = {"selection": selection, "folder": str(folder)}
                self._send(*_json_bytes(result))
                return
            if parsed.path == "/api/execute":
                selection = request.get("selection", "")
                with OPERATION_LOCK:
                    if getattr(self.server, "closing", False):
                        raise RuntimeError("The application is closing.")
                    folder = selected_folder(selection)
                    token, plan = PLANS.get(selection, (None, None))
                    if not token or request.get("review_token") != token:
                        raise ValueError("The review plan has expired. Please rescan and review.")
                    result = move_reviewed(plan, request.get("delete"), folder)
                    PLANS.pop(selection, None)
                self._send(*_json_bytes(result))
                return
            if parsed.path == "/api/restore":
                selection = request.get("selection", "")
                with OPERATION_LOCK:
                    if getattr(self.server, "closing", False):
                        raise RuntimeError("The application is closing.")
                    result = undo_last_move(selected_folder(selection))
                    PLANS.pop(selection, None)
                self._send(*_json_bytes(result))
                return
            self._send(404, b"not found", "text/plain")
        except Exception as exc:
            traceback.print_exc()
            self._send(*_json_bytes({"error": str(exc)}, 500))


def main() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    server = ThreadingHTTPServer((HOST, PORT), Handler)
    print(f"Review UI: http://{HOST}:{PORT}/")
    print("Select a folder, review the suggestions, then confirm your choices.")
    server.serve_forever()


if __name__ == "__main__":
    main()
