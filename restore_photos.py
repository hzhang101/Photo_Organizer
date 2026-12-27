"""Undo a recent photo move, or explicitly restore a legacy snapshot."""

import argparse
from pathlib import Path

from photo_organizer.engine import restore_original
from photo_organizer.similarity import undo_last_move


def main() -> None:
    parser = argparse.ArgumentParser(description="Undo the most recent photo move.")
    parser.add_argument("folder", nargs="?", type=Path, help="Folder to restore (defaults to data)")
    parser.add_argument("--legacy-snapshot", action="store_true", help="Restore an old full-folder snapshot instead of undoing a move")
    args = parser.parse_args()
    if args.legacy_snapshot:
        print("A legacy restore replaces the current folder with the older snapshot; the current folder is backed up first.")
        if input("Type RESTORE to proceed: ").strip() != "RESTORE":
            print("Cancelled.")
            return
        result = restore_original(args.folder) if args.folder else restore_original()
        print(f"Restored from: {result['from_snapshot']}")
        print(f"Previous folder backup: {result['flattened_backup']}")
    else:
        result = undo_last_move(args.folder) if args.folder else undo_last_move()
        print(f"Restored {result['restored']} photo(s).")
        if result["retained_copies"]:
            print(f"Extra copies left in Deleted for inspection: {result['retained_copies']}")


if __name__ == "__main__":
    main()
