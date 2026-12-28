import argparse
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "src")]
from qtrading.paper.backup import restore


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", required=False, type=Path)
    parser.add_argument("--account-run-id", required=True)
    parser.add_argument("--backup", required=True, type=Path)
    args = parser.parse_args()
    try:
        destination = args.db or args.backup.parent / ("restored-" + args.backup.name + ".db")
        print(restore(args.backup, destination, args.account_run_id))
    except Exception as exc:
        sys.exit(f"RECOVERY_REQUIRED {exc}")


if __name__ == "__main__":
    main()
