"""Run the photo review page in a self-contained Windows application window."""

from __future__ import annotations

import ctypes
import threading
import traceback
import uuid
from pathlib import Path


def message(text: str, title: str = "Photo Organizer") -> None:
    ctypes.windll.user32.MessageBoxW(None, text, title, 0x30)


def main() -> None:
    import webview

    from photo_organizer.server import (
        DATA_DIR, HOST, Handler, OPERATION_LOCK, SELECTIONS,
        ThreadingHTTPServer, validate_folder,
    )

    DATA_DIR.mkdir(parents=True, exist_ok=True)
    http = ThreadingHTTPServer((HOST, 0), Handler)
    http.closing = False
    thread = threading.Thread(target=http.serve_forever, daemon=True)
    thread.start()

    def before_close() -> bool:
        if not OPERATION_LOCK.acquire(blocking=False):
            message("An operation is still in progress. Please wait for it to finish before closing the application.")
            return False
        try:
            http.closing = True
        finally:
            OPERATION_LOCK.release()
        return True

    class DesktopAPI:
        _window = None

        def choose_folder(self) -> dict:
            with OPERATION_LOCK:
                if http.closing:
                    raise RuntimeError("The application is closing.")
                selected = self._window.create_file_dialog(webview.FileDialog.FOLDER)
                if not selected:
                    return {"cancelled": True}
                folder = validate_folder(Path(selected[0]))
                selection = uuid.uuid4().hex
                SELECTIONS[selection] = folder
                return {"selection": selection, "folder": str(folder)}

    try:
        port = http.server_address[1]
        api = DesktopAPI()
        window = webview.create_window("Photo Organizer", f"http://{HOST}:{port}/", js_api=api, width=1200, height=800, min_size=(720, 500))
        api._window = window
        window.events.closing += before_close
        webview.start(gui="edgechromium")
    finally:
        http.shutdown()
        http.server_close()
        thread.join()


if __name__ == "__main__":
    try:
        main()
    except Exception:
        details = traceback.format_exc()
        try:
            from photo_organizer.engine import USER_DATA_DIR
        except Exception:
            USER_DATA_DIR = Path.home() / "AppData" / "Local" / "Photo Organizer"
        log = USER_DATA_DIR / "desktop-error.log"
        try:
            log.parent.mkdir(parents=True, exist_ok=True)
            log.write_text(details, encoding="utf-8")
        except OSError:
            pass
        message(f"The application could not start. Please check the error log:\n{log}")
