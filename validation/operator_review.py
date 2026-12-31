"""Interactive, receipt-only front end to scripts.review_paper_corrections."""
import argparse
from contextlib import closing
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts import review_paper_corrections as production


def identity(item):
    return item["symbol"], item["session"]


def inventory():
    root = production.PRIVATE
    print("Verifying original history, candidate prefixes, saved minutes and ticks. Please wait.")
    items = production.reviewed(root.parent)
    production.check(len(items) == len(set(map(identity, items))) == 28, "unexpected inventory")
    return sorted(items, key=lambda i: (i["session"], i["symbol"]))


def pending(items):
    root = production.PRIVATE
    exists = (root / "receipts.sqlite").exists()
    production.check(exists == (root / "operator.key").exists(), "incomplete receipt store")
    if not exists:
        return items
    book, key = production.open_book(root)
    remaining = []
    with closing(book):
        book.execute("BEGIN")
        production.check(book.execute("PRAGMA integrity_check").fetchall() == [("ok",)], "receipt integrity")
        for item in items:
            receipt = production.lookup(book, *identity(item))
            if receipt is None:
                remaining.append(item)
            else:
                production.verify_receipt(receipt, item, key, "OPERATOR")
        count = book.execute("SELECT count(*) FROM receipts").fetchone()[0]
        production.check(count == len(items) - len(remaining), "unknown receipt")
    return remaining


def display(item):
    symbol, session = identity(item)
    folder = production.PRIVATE / "decisions-for-review"
    production.check(production.fingerprint(folder / "manifest.json") == production.MANIFEST
                     and production.fingerprint(folder / f"{symbol}-{session}.json") == item["evidence"],
                     "review files changed")
    print(f"\n{symbol}   {session}   Changed fields: {item['fields']}")
    print("Saved evidence verified. Spread is in price units.")
    print(f"{'Field':<15}{'Original':>23}{'Replacement':>23}")
    labels = ("Open", "High", "Low", "Close", "Spread", "Tick volume")
    for label, old, new in zip(labels, item["original"], item["replacement"]):
        print(f"{label:<15}{str(old):>23}{str(new):>23}", "*" if old != new else "")
    print("Regime change:", item["regime"], " Eligible crossing change:", item["signal"])
    print("Candidate SHA-256", item["series"])
    print("Evidence SHA-256 ", item["evidence"])
    if len(item["replacement"]) == 6:
        print("Six-field witness including tick volume")
        print("Original M1   ", item["original_minutes"])
        print("Replacement M1", item["replacement_minutes"])


def decide(item):
    symbol, session = identity(item)
    phrase = f"OPERATOR APPROVE {symbol} {session}"
    ref = input("Unique decision reference (blank cancels) > ").strip()
    if not ref:
        return False
    reason = input("Reason for accepting this correction (blank cancels) > ").strip()
    if not reason or input(f"Type {phrase} exactly or press Enter to cancel > ") != phrase:
        return False
    # Preserve the production revalidation after the operator has seen the item.
    items = inventory()
    production.check(item in items, "evidence changed during review")
    if item in pending(items):
        book, key = production.open_book(production.PRIVATE, create=True)
        with closing(book):
            receipt = production.issue(book, key, item, ref, reason, phrase, scope="OPERATOR")
            production.verify_receipt(receipt, item, key, "OPERATOR")
    production.check(item not in pending(items), "receipt not persisted")
    print("Verified saved receipt for", symbol, session)
    return True


def run(status_only=False):
    print("Initialization evidence only. No promotion, activation or trading.")
    if not status_only and not (sys.stdin.isatty() and sys.stdout.isatty()):
        raise ValueError("interactive console required")
    items = inventory()
    todo = pending(items)
    print(len(items) - len(todo), "verified receipts before review.")
    if not status_only and todo:
        try:
            for number, item in enumerate(todo, 1):
                print(f"\nReview {number} of {len(todo)} remaining at startup")
                display(item)
                while True:
                    choice = input("[A] Review approval   [D] Defer   [C] Cancel and stop > ").strip().upper()
                    if choice in ("A", "D", "C", ""):
                        break
                if choice in ("C", ""):
                    break
                if choice == "A" and not decide(item):
                    print("Cancelled. No decision written for this item.")
                    break
        except (KeyboardInterrupt, EOFError):
            print("\nInterrupted. Checking saved receipts.")
        items = inventory()
        todo = pending(items)
    print(f"\nVerified receipts: {len(items)-len(todo)}/{len(items)}. Unresolved: {len(todo)}")
    for item in todo:
        print(*identity(item), item["fields"])
    print("Reopen to resume. No initialization data promoted.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--status", action="store_true", help="verify and list only")
    try:
        run(parser.parse_args().status)
    except Exception as exc:
        print("Review stopped. Evidence or receipt verification failed.", type(exc).__name__)
        raise SystemExit(1) from None
