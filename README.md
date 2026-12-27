# Similar Photo Review

Photo Organizer helps you find and review similar photos on your own computer. It groups photos of related scenes taken within a maximum **20-minute total span**, suggests one photo to keep, and lets you make the final keep/move choice for every photo.

## How to use it

1. Open **Photo Organizer** from the desktop shortcut, then click **Choose photo folder**.
2. Choose **Fast: sharpness and exposure** or **Local AI aesthetic suggestion** under Ranking. Both modes use a local scene-similarity model; the ranking choice changes how the suggested keep is picked.
3. Review each group. At most five photos appear in a row, and larger groups continue on another row. Click a photo for a larger view.
4. Check **Keep** for each photo you want to retain. Unchecked photos are marked **Move to Deleted**. You can keep more than one photo in a group, or change any suggestion.
5. Click **Confirm and proceed** and confirm the move. Kept photos remain in their original locations; unchecked photos move to `Deleted` inside the folder you selected. Original subfolders are preserved there, and a suffix is added to avoid overwriting an existing file.

**Undo last move** restores the most recent batch to its original locations. It refuses to overwrite existing or changed files. Keep the `Deleted` folder and the app's move records if you may want to undo; deleting those files prevents recovery. The app skips the selected folder's `Deleted` directory in later scans.

Photos without a reliable EXIF original capture time are shown separately and kept by default. File modification dates are not used as capture dates. Unreadable files are reported and left untouched. Capture times with recorded timezone offsets are compared after conversion to UTC; photos without offsets are compared separately because their timezones are unknown.

The similarity threshold is an estimate, not proof that photos show the same scene. Use **Broader matches** or **Stricter matches** to adjust it, and review the suggestions carefully. Fast ranking uses sharpness, exposure and resolution heuristics. AI aesthetic ranking uses a trained predictor, but artistic preference is subjective; neither mode reliably detects every blink, expression or blur.

## Privacy and local models

No photos are sent to an online service. The Windows installer includes the local CLIP vision model and aesthetic predictor. The source version needs the models downloaded once; afterward analysis runs offline. The quantized CLIP model is approximately 89 MB. The `models` folder contains the model licenses, and `tools/download_models.py` downloads pinned model files and verifies their SHA-256 checksums. The ONNX file is excluded from Git because of its size.

## Start the source version

From the project folder in PowerShell:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe tools\download_models.py
.\.venv\Scripts\python.exe desktop_app.py
```

The old browser-only entry point, `review_photos.py`, also works. It serves the review page at <http://127.0.0.1:8765/> while the terminal stays open.

## Restore from PowerShell

To undo the latest photo move for the default `data/` folder:

```powershell
.\.venv\Scripts\python.exe restore_photos.py
```

For another folder, supply its full path:

```powershell
.\.venv\Scripts\python.exe restore_photos.py "C:\Users\YourName\Pictures\My Photos"
```

Older versions also created full-folder snapshots. To restore one of those, add `--legacy-snapshot`; the script asks for explicit confirmation because a legacy restore replaces the current folder after backing it up. Legacy snapshots remain separate from the new move history.

## Windows installer and rebuild

The 64-bit Windows installer is `installer-output/PhotoOrganizer-Setup-1.1.1.exe`. It includes Python and both AI models, and offers a desktop shortcut. If Microsoft Edge WebView2 Runtime is missing, setup will download and install it, requiring internet. The installer is not digitally signed, so Windows may display a security warning.

The installed app stores move records and older snapshot backups under `%LOCALAPPDATA%\Photo Organizer\backups`; uninstalling leaves those records and backups in place. The development version uses `.photo_flatten_state/` in the project folder. Histories are separate and are not automatically imported.

To rebuild on 64-bit Windows with the project's portable Python environment:

```powershell
.\.venv\Scripts\python.exe -m pip install setuptools wheel
.\.venv\Scripts\python.exe -m pip install --no-build-isolation -r requirements-build.txt
.\.venv\Scripts\python.exe tools\download_models.py
.\build_installer.ps1 -InnoCompiler "C:\Path\To\Inno Setup\ISCC.exe"
```

Install the Inno Setup compiler and place the official signed WebView2 Evergreen Bootstrapper at `tools\MicrosoftEdgeWebview2Setup.exe` first. The build script verifies the bootstrapper signature. The generated installer, personal photos and move/backup records are excluded by `.gitignore`.
