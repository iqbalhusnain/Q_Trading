import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "src")]
from qtrading.paper.recovery import validate


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", required=True, type=Path)
    parser.add_argument("--account-run-id", required=True)
    args = parser.parse_args()
    try:
        print(json.dumps(validate(args.db, args.account_run_id), indent=2))
    except Exception as exc:
        sys.exit(f"RECOVERY_REQUIRED {exc}")


if __name__ == "__main__":
    main()
