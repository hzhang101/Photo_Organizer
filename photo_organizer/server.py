"""Local review UI: inspect the flatten plan, execute, or restore."""

from __future__ import annotations

import io
import json
import hashlib
import subprocess
import threading
import traceback
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from PIL import Image

from photo_organizer.engine import (
    DATA_DIR,
    build_plan,
    execute_plan,
    restore_original,
    validate_folder,
)

HOST = "127.0.0.1"
PORT = 8765
SELECTIONS = {"default": DATA_DIR.resolve()}
PLANS = {}
OPERATION_LOCK = threading.RLock()


def choose_folder() -> Path | None:
    # The embedded Python installation does not include tkinter. Windows' own
    # folder picker runs in an STA PowerShell process on the local computer.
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
    payload = json.dumps(plan, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()

PAGE = r"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>Photo Organizer Review</title>
  <style>
    :root {
      --bg: #f4f1ea;
      --ink: #1c1917;
      --muted: #57534e;
      --line: #d6d3d1;
      --card: #fffcf7;
      --keep: #166534;
      --drop: #9f1239;
      --accent: #1d4ed8;
    }
    * { box-sizing: border-box; }
    body {
      margin: 0;
      font-family: "Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif;
      background: var(--bg);
      color: var(--ink);
    }
    header {
      position: sticky;
      top: 0;
      z-index: 2;
      background: #fff;
      border-bottom: 1px solid var(--line);
      padding: 16px 24px;
      display: flex;
      flex-wrap: wrap;
      gap: 12px 24px;
      align-items: center;
      justify-content: space-between;
    }
    h1 { font-size: 18px; margin: 0; font-weight: 650; }
    .stats { color: var(--muted); font-size: 13px; }
    .actions { display: flex; gap: 8px; flex-wrap: wrap; }
    button {
      border: 1px solid var(--line);
      background: #fff;
      color: var(--ink);
      padding: 8px 14px;
      border-radius: 6px;
      cursor: pointer;
      font-size: 14px;
    }
    button.primary {
      background: var(--accent);
      border-color: var(--accent);
      color: #fff;
    }
    button.danger { color: var(--drop); }
    button:disabled { opacity: 0.5; cursor: not-allowed; }
    main { padding: 20px 24px 64px; max-width: 1100px; margin: 0 auto; }
    .banner {
      background: #fff;
      border: 1px solid var(--line);
      padding: 12px 14px;
      margin-bottom: 16px;
      font-size: 14px;
    }
    .group {
      background: var(--card);
      border: 1px solid var(--line);
      margin-bottom: 16px;
      padding: 14px;
    }
    .group-head {
      display: flex;
      justify-content: space-between;
      gap: 12px;
      flex-wrap: wrap;
      margin-bottom: 10px;
    }
    .tag {
      display: inline-block;
      font-size: 12px;
      padding: 2px 8px;
      border: 1px solid var(--line);
      margin-right: 6px;
    }
    .tag.dup { border-color: var(--drop); color: var(--drop); }
    .members {
      display: grid;
      grid-template-columns: repeat(auto-fill, minmax(220px, 1fr));
      gap: 10px;
    }
    .card {
      border: 1px solid var(--line);
      background: #fff;
      padding: 8px;
    }
    .card img {
      width: 100%;
      height: 140px;
      object-fit: cover;
      background: #e7e5e4;
      display: block;
    }
    .meta { font-size: 12px; color: var(--muted); margin-top: 6px; word-break: break-all; }
    .keep { color: var(--keep); font-weight: 600; }
    .drop { color: var(--drop); }
    code { font-size: 12px; }
  </style>
</head>
<body>
  <header>
    <div>
      <h1>Photo Organizer Review</h1>
      <div class="stats">Current folder: <span id="folder">data</span></div>
      <div class="stats" id="stats">Scanning the data folder…</div>
    </div>
    <div class="actions">
      <button type="button" id="choose">Choose photo folder…</button>
      <button type="button" id="reload">Rescan</button>
      <button type="button" id="restore" class="danger">Restore original files</button>
      <button type="button" id="execute" class="primary">Approve and organize</button>
    </div>
  </header>
  <main>
    <div class="banner" id="banner">
      Files are compared by content (SHA-256). One copy of each identical file is kept and organized by year and month. A restorable backup is saved before any changes.
    </div>
    <div id="groups"></div>
  </main>
  <script>
    let selection = "default";
    let reviewedToken = null;
    let currentFolder = "";
    const escapeHtml = value => String(value).replace(/[&<>"']/g, char => ({"&":"&amp;", "<":"&lt;", ">":"&gt;", '"':"&quot;", "'":"&#39;"}[char]));
    async function post(path, body) {
      const response = await fetch(path, {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(body)});
      const data = await response.json();
      if (!response.ok) throw new Error(data.error || "Operation failed.");
      return data;
    }
    async function fetchPlan(selected) {
      const res = await fetch("/api/plan?selection=" + encodeURIComponent(selected));
      const data = await res.json();
      if (!res.ok) throw new Error(data.error || "Scan failed.");
      return data;
    }

    function render(plan) {
      currentFolder = plan.data_dir;
      document.getElementById("folder").textContent = currentFolder;
      document.getElementById("restore").disabled = !plan.has_snapshot;
      document.getElementById("execute").disabled = !plan.total_files;
      const stats = document.getElementById("stats");
      stats.textContent =
        plan.total_files + " photos, " +
        plan.unique_contents + " unique files, " +
        plan.duplicate_groups + " duplicate groups; " +
        plan.files_to_remove + " copies will be removed." +
        (plan.has_snapshot ? " A backup exists." : " A backup will be created before organizing.");

      const root = document.getElementById("groups");
      root.innerHTML = "";
      const ordered = [...plan.groups].sort((a, b) => Number(b.duplicate) - Number(a.duplicate));
      for (const group of ordered) {
        const wrap = document.createElement("section");
        wrap.className = "group";
        const tag = group.duplicate
          ? '<span class="tag dup">Duplicate group · keep 1</span>'
          : '<span class="tag">Unique file</span>';
        wrap.innerHTML =
          '<div class="group-head"><div>' + tag +
          '<strong>Destination</strong> <code>' + escapeHtml(group.dest) + '</code></div>' +
          '<div class="meta">Content fingerprint ' + group.hash.slice(0, 16) + '…</div></div>' +
          '<div class="members"></div>';
        const members = wrap.querySelector(".members");
        for (const member of group.members) {
          const card = document.createElement("div");
          card.className = "card";
          const label = member.keep
            ? '<div class="keep">Keep and move</div>'
            : '<div class="drop">Remove duplicate</div>';
          card.innerHTML =
            '<img alt="" src="/api/image?selection=' + encodeURIComponent(selection) + '&amp;rel=' + encodeURIComponent(member.path) + '" />' +
            label +
            '<div class="meta">' + escapeHtml(member.path) + '<br>' +
            member.taken_at + ' · ' + member.size + ' bytes</div>';
          members.appendChild(card);
        }
        root.appendChild(wrap);
      }
    }

    async function reload() {
      const selected = selection;
      reviewedToken = null;
      document.getElementById("execute").disabled = true;
      const plan = await fetchPlan(selected);
      if (selected !== selection) return;
      reviewedToken = plan.review_token;
      render(plan);
    }

    document.getElementById("choose").onclick = async () => {
      const btn = document.getElementById("choose");
      btn.disabled = true;
      try {
        const data = window.pywebview?.api
          ? await window.pywebview.api.choose_folder()
          : await post("/api/choose-folder", {});
        if (data.cancelled) return;
        selection = data.selection;
        currentFolder = data.folder;
        document.getElementById("folder").textContent = currentFolder;
        document.getElementById("groups").innerHTML = "";
        document.getElementById("stats").textContent = "Scanning the selected folder…";
        await reload();
      } catch (err) { alert(err.message); }
      finally { btn.disabled = false; }
    };
    document.getElementById("reload").onclick = () => reload().catch(err => alert(err.message));
    document.getElementById("execute").onclick = async () => {
      if (!reviewedToken || !confirm("Organize this folder?\n" + currentFolder + "\nOnly one copy of each duplicate will be kept. Original files will be backed up first.")) return;
      const btn = document.getElementById("execute");
      btn.disabled = true;
      try {
        const data = await post("/api/execute", {selection, review_token: reviewedToken});
        alert("Organization complete. Kept " + data.plan_summary.unique_contents + " photos and removed " + data.plan_summary.files_to_remove + " duplicate copies.");
        await reload();
      } catch (err) {
        reviewedToken = null;
        alert(err.message);
      } finally {
        btn.disabled = !reviewedToken;
      }
    };
    document.getElementById("restore").onclick = async () => {
      if (!confirm("Restore this folder to its state before the most recent organization?\n" + currentFolder)) return;
      try {
        const data = await post("/api/restore", {selection});
        alert("Original files restored. The previous folder contents were backed up to: " + data.flattened_backup);
        await reload();
      } catch (err) {
        alert(err.message);
      }
    };

    reload().catch(err => {
      document.getElementById("stats").textContent = err.message;
    });
  </script>
</body>
</html>
"""


def _json_bytes(payload: dict, status: int = 200) -> tuple[int, bytes, str]:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    return status, body, "application/json; charset=utf-8"


def _safe_image(rel: str, folder: Path) -> Path:
    candidate = (folder / rel).resolve()
    root = folder.resolve()
    if root not in candidate.parents and candidate != root:
        raise ValueError("invalid path")
    if not candidate.is_file():
        raise FileNotFoundError(rel)
    return candidate


def _thumb_jpeg(path: Path) -> bytes:
    with Image.open(path) as image:
        image = image.convert("RGB")
        image.thumbnail((480, 480))
        buf = io.BytesIO()
        image.save(buf, format="JPEG", quality=80)
        return buf.getvalue()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args) -> None:  # noqa: A003
        print(f"{self.address_string()} - {format % args}")

    def _send(self, status: int, body: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        try:
            if parsed.path == "/":
                self._send(200, PAGE.encode("utf-8"), "text/html; charset=utf-8")
                return
            if parsed.path == "/api/plan":
                selection = parse_qs(parsed.query).get("selection", ["default"])[0]
                with OPERATION_LOCK:
                    plan = build_plan(selected_folder(selection))
                    token = plan_token(plan)
                    PLANS[selection] = (token, plan)
                status, body, ctype = _json_bytes({**plan, "review_token": token})
                self._send(status, body, ctype)
                return
            if parsed.path == "/api/image":
                query = parse_qs(parsed.query)
                rel = query.get("rel", [""])[0]
                folder = selected_folder(query.get("selection", ["default"])[0])
                jpeg = _thumb_jpeg(_safe_image(rel, folder))
                self._send(200, jpeg, "image/jpeg")
                return
            self._send(404, b"not found", "text/plain")
        except Exception as exc:
            status, body, ctype = _json_bytes({"error": str(exc)}, 500)
            self._send(status, body, ctype)

    def do_POST(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        try:
            origin = self.headers.get("Origin")
            port = self.server.server_address[1]
            if origin and origin not in {f"http://{HOST}:{port}", f"http://localhost:{port}"}:
                raise ValueError("Requests from other websites are not allowed.")
            if self.headers.get_content_type() != "application/json":
                raise ValueError("Invalid request.")
            length = int(self.headers.get("Content-Length", "0"))
            if length > 8192:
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
                status, body, ctype = _json_bytes(result)
                self._send(status, body, ctype)
                return
            if parsed.path == "/api/execute":
                selection = request.get("selection", "")
                with OPERATION_LOCK:
                    if getattr(self.server, "closing", False):
                        raise RuntimeError("The application is closing.")
                    folder = selected_folder(selection)
                    token, plan = PLANS.get(selection, (None, None))
                    if not token or request.get("review_token") != token or plan_token(build_plan(folder)) != token:
                        raise ValueError("The review plan has expired. Please rescan and review.")
                    result = execute_plan(plan, folder)
                    PLANS.pop(selection, None)
                status, body, ctype = _json_bytes(result)
                self._send(status, body, ctype)
                return
            if parsed.path == "/api/restore":
                selection = request.get("selection", "")
                with OPERATION_LOCK:
                    if getattr(self.server, "closing", False):
                        raise RuntimeError("The application is closing.")
                    result = restore_original(selected_folder(selection))
                    PLANS.pop(selection, None)
                status, body, ctype = _json_bytes(result)
                self._send(status, body, ctype)
                return
            self._send(404, b"not found", "text/plain")
        except Exception as exc:
            traceback.print_exc()
            status, body, ctype = _json_bytes({"error": str(exc)}, 500)
            self._send(status, body, ctype)


def main() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    server = ThreadingHTTPServer((HOST, PORT), Handler)
    print(f"Review UI: http://{HOST}:{PORT}/")
    print("Approve the plan in the browser, then click execute.")
    print("Restore: browser button, or python restore_photos.py")
    server.serve_forever()


if __name__ == "__main__":
    main()
