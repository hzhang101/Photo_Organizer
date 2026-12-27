"""Download the pinned local models for development or rebuilding the installer."""

from __future__ import annotations

import hashlib
import os
import tempfile
from pathlib import Path
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parent.parent / "models"
FILES = {
    "clip-vit-b32-int8.onnx": (
        "https://huggingface.co/Xenova/clip-vit-base-patch32/resolve/d15189d7028b43f1d3e65039190477f6af591c2a/onnx/vision_model_int8.onnx",
        "0ab0c1b3ace708e539633af1744d5a95247fe4e14d3e08ff197ef82a6cb9bd93",
    ),
    "aesthetic-v1-vit-b32.f32": (
        "https://raw.githubusercontent.com/Synapsr/Pelli-Instant/4168ee578fadf8ce921248190cc4ec4c8bff28ef/crates/cull-ml/assets/laion_aesthetic_linear_vit_b_32.f32",
        "dba6421aa35c4489c02b02d8d2a3ad9a495d50f85d35eef521fd551619bbb2ac",
    ),
}


def digest(path: Path) -> str:
    result = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            result.update(chunk)
    return result.hexdigest()


def main() -> None:
    ROOT.mkdir(parents=True, exist_ok=True)
    for name, (url, expected) in FILES.items():
        destination = ROOT / name
        if destination.exists():
            if digest(destination) != expected:
                raise RuntimeError(f"Existing model has the wrong checksum; inspect or move it before retrying: {destination}")
            print(f"Verified {name}")
            continue
        print(f"Downloading {name}...")
        temp_name = None
        try:
            with tempfile.NamedTemporaryFile(dir=ROOT, prefix=".model-download-", delete=False) as temp:
                temp_name = Path(temp.name)
                with urlopen(url, timeout=60) as response:
                    while chunk := response.read(1024 * 1024):
                        temp.write(chunk)
            if digest(temp_name) != expected:
                raise RuntimeError(f"Checksum mismatch for {name}")
            # Never overwrite a file another process created while downloading.
            os.link(temp_name, destination)
        finally:
            if temp_name is not None and temp_name.exists():
                temp_name.unlink()
        print(f"Downloaded and verified {name}")


if __name__ == "__main__":
    main()
