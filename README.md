# Photo Organizer and Restore Tool

This local tool organizes photos in a folder you select on the review webpage. It defaults to the project's `data/` folder. It compares files using SHA-256 content hashes, groups files with identical content, and keeps one copy of each.

## Features

- Choose a folder using the Windows folder picker and recursively scan its JPG, PNG, GIF, WebP, BMP, TIFF, and HEIC images.
- Review each group, its thumbnails, original paths, and the proposed files to keep or remove. You must approve the plan before any files are changed.
- Organize retained images as `selected-folder/year/month/filename.jpg`. A numeric suffix is added when different files would otherwise have the same destination name.
- Back up the entire selected folder before each operation. Each folder has its own backup history under `.photo_flatten_state/`. Existing backups of `data/` remain available.
- Restore the snapshot from before the latest organization. The folder's current contents are backed up first, and the webpage displays their backup location.

## Start from the desktop

Double-click **Photo Organizer** on the Windows desktop. The review page opens in its own application window; click **Choose photo folder** to select the photos to review. Close the application window to shut down its local server. If an operation is in progress, wait for it to finish before closing.

The shortcut uses this project folder and its `.venv` environment, so keep the folder in its current location. It is a local shortcut, not a standalone installer.

## Start the review page from PowerShell

Open PowerShell and run the following from the project folder:

```powershell
.\.venv\Scripts\python.exe review_photos.py
```

Open <http://127.0.0.1:8765/> in your browser. Click **Choose photo folder** and select a folder in the Windows dialog. If the dialog is hidden behind another window, check the taskbar. The page displays the selected path and scans its contents.

Review the destinations and copies marked for removal, then click **Approve and organize**. Opening or refreshing the webpage does not change your photos. If the folder changes after you review the plan, rescan and review it again.

## Restore from PowerShell

To restore the default `data/` folder:

```powershell
.\.venv\Scripts\python.exe restore_photos.py
```

To restore another folder, provide its full path:

```powershell
.\.venv\Scripts\python.exe restore_photos.py "C:\Users\YourName\Pictures\My Photos"
```

Restoration requires a snapshot created by an earlier organization. Keep `.photo_flatten_state/` so that the original folder structure can be restored.

## Windows installer

The 64-bit Windows installer is `installer-output/PhotoOrganizer-Setup-1.0.0.exe`. It installs the application for the current user and offers a desktop shortcut. Python is included; if Microsoft Edge WebView2 Runtime is missing, setup will download and install it, which requires an internet connection. The installer is not digitally signed, so Windows may display a security warning.

The installed application stores backups under `%LOCALAPPDATA%\Photo Organizer\backups`, separate from both the installed application and the development project's `.photo_flatten_state/`. Uninstalling the application leaves these backups in place. Backups made with the development version remain in the project folder and are not automatically imported.

To rebuild on 64-bit Windows using this project's portable Python environment, first install the build dependencies:

```powershell
.\.venv\Scripts\python.exe -m pip install setuptools wheel
.\.venv\Scripts\python.exe -m pip install --no-build-isolation -r requirements-build.txt
```

Install the Inno Setup compiler and download the official WebView2 Evergreen Bootstrapper to `tools\MicrosoftEdgeWebview2Setup.exe`. Then run:

```powershell
.\build_installer.ps1 -InnoCompiler "C:\Path\To\Inno Setup\ISCC.exe"
```

The build script verifies Microsoft's signature on the bootstrapper. The generated installer and the personal `data/` and `.photo_flatten_state/` folders are excluded by `.gitignore`. Before publishing to GitHub, review the repository contents and attach the installer to a GitHub Release separately.
