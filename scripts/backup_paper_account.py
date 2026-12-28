import argparse
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "src")]
from qtrading.paper.backup import backup


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", required=True, type=Path)
    parser.add_argument("--account-run-id", required=True)
    parser.add_argument("--directory", required=True, type=Path)
    parser.add_argument("--retention", nargs=3, type=int, default=(7, 4, 3), metavar=("DAILY","WEEKLY","MONTHLY"))
    args = parser.parse_args()
    try:
        print(backup(args.db, args.directory, args.account_run_id, args.retention))
    except Exception as exc:
        sys.exit(f"RECOVERY_REQUIRED {exc}")


if __name__ == "__main__":
    main()
