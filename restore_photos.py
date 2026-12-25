"""Restore a folder to the snapshot taken before its latest flattening."""

import argparse
from pathlib import Path

from photo_organizer.engine import restore_original


def main() -> None:
    parser = argparse.ArgumentParser(description="Restore the original photos from a snapshot.")
    parser.add_argument("folder", nargs="?", type=Path, help="Folder to restore (defaults to data)")
    args = parser.parse_args()
    result = restore_original(args.folder) if args.folder else restore_original()
    print("Restored original photos from snapshot.")
    print(f"data dir: {result['data_dir']}")
    print(f"snapshot: {result['from_snapshot']}")
    print(f"flattened backup: {result['flattened_backup']}")


if __name__ == "__main__":
    main()
