"""Interactive opt-in grouped consent for the pinned 28 initialization corrections."""
from contextlib import closing
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import re
import sys
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from validation import operator_review as review
from qtrading.paper.market_data import receipts as store

require = store.require


def numbers(text, limit):
    if not text.strip():
        return set()
    result = set()
    for part in text.split(","):
        match = re.fullmatch(r"([1-9][0-9]?)(?:\s*-\s*([1-9][0-9]?))?", part.strip())
        require(match, "Use numbers or ranges separated by commas.")
        start = int(match[1])
        end = int(match[2] or start)
        require(start <= end <= limit, f"Choose increasing ranges within 1-{limit}.")
        result.update(range(start, end + 1))
    return result


def prompt_numbers(prompt, allowed, limit):
    while True:
        text = input(prompt)
        try:
            chosen = numbers(text, limit)
            require(chosen <= allowed, "Choose only numbers from the available set.")
            return chosen
        except ValueError as exc:
            print(exc)


def reason_for(item):
    field = item["fields"]
    if field == "volume":
        basis = "Six-field correction supported by the original and replacement minute witnesses"
    elif field == "spread":
        basis = "Spread correction corroborated by repeated history and tick evidence"
    else:
        basis = f"Verified {field} correction from repeated history, minutes and ticks"
    if item["regime"]:
        basis += ", including the reviewed regime change"
    return f"{basis}. Initialization only."


def table(items, selected, done):
    print("Advice: Approve for initialization, Review for a regime change, or Signed.")
    print("\n # Symbol Session    Advice  Field       Original -> Replacement")
    for n in sorted(selected):
        i = items[n-1]
        advice = "Signed" if n in done else "Review" if i["regime"] else "Approve"
        first = True
        for name, old, new in zip(("Open","High","Low","Close","Spread","Tick volume"),
                                  i["original"], i["replacement"]):
            if old == new:
                continue
            title = f"{n:2} {i['symbol']} {i['session']} {advice:<7}" if first else " " * 28
            prefix = f"{title} {name:<11} "
            line = f"{prefix}{old} -> {new}"
            if len(line) > 79:
                line = f"{prefix}{old}\n{' ' * len(prefix)}-> {new}"
            print(line)
            first = False


def make_plan(items, selected):
    require(selected and set(selected) <= set(range(1, len(items)+1)), "invalid selection")
    group = uuid.uuid4().hex
    return [dict(number=n, item=items[n-1], reference=f"INIT-{group}-{n:02d}",
                 reason=reason_for(items[n-1])) for n in sorted(set(selected))]


def group_hash(plan, scope):
    return sha256(store.encode(dict(purpose="initialization-only-v1", scope=scope, rows=plan))).hexdigest()


def phrase(plan, scope):
    return f"{scope} APPROVE {len(plan)} {group_hash(plan, scope)[:12].upper()}"


def verified(book, key, items, scope):
    require(book.execute("PRAGMA integrity_check").fetchall() == [("ok",)], "receipt store integrity")
    done, groups, refs = set(), {}, set()
    for n, item in enumerate(items, 1):
        receipt = store.lookup(book, *review.identity(item))
        if receipt is None:
            continue
        store.verify_receipt(receipt, item, key, scope)
        body = receipt["body"]
        done.add(n)
        refs.add(body["reference"])
        if "group_sha256" in body:
            groups.setdefault(body["group_sha256"], []).append(
                dict(number=n, item=item, reference=body["reference"], reason=body["reason"]))
    require(len(done) == book.execute("SELECT count(*) FROM receipts").fetchone()[0],
            "unknown receipt")
    for digest, members in groups.items():
        require(group_hash(members, scope) == digest, "incomplete or changed group")
    return done, refs


def saved(items, scope):
    root = store.ROOT
    exists = (root / "receipts.sqlite").exists()
    require(exists == (root / "operator.key").exists(), "incomplete receipt store")
    if not exists:
        return set()
    book, key = store.open_book(root)
    with closing(book):
        book.execute("BEGIN")
        return verified(book, key, items, scope)[0]


def commit(items, plan, confirmation, scope):
    require(scope in ("OPERATOR", "LAB") and plan and confirmation == phrase(plan, scope),
            "incorrect confirmation")
    digest = group_hash(plan, scope)
    numbers_ = [row["number"] for row in plan]
    require(numbers_ == sorted(set(numbers_)) and 1 <= numbers_[0] <= numbers_[-1] <= 28,
            "invalid selection")
    require(len(items) == 28 and all(i["manifest"] == store.MANIFEST for i in items),
            "unexpected manifest")
    for row in plan:
        require(store.encode(row["item"]) == store.encode(items[row["number"]-1]),
                "selection changed")
        store.validate(row["item"])
        require(row["reason"].strip() and row["reference"].strip(), "missing decision")
    # A second complete production verification follows consent. A concurrent
    # writer cannot change the decision set between the locked check and commit.
    fresh = review.inventory()
    require(store.encode(items) == store.encode(fresh) and group_hash(plan, scope) == digest,
            "evidence changed after review")
    book, key = store.open_book(store.ROOT, create=True)
    with closing(book), book:
        book.execute("BEGIN IMMEDIATE")
        done, refs = verified(book, key, fresh, scope)
        require(done.isdisjoint(numbers_), "already approved, reopen review")
        now = datetime.now(timezone.utc).isoformat()
        for row in plan:
            item = row["item"]
            require(row["reference"] not in refs, "duplicate decision reference")
            refs.add(row["reference"])
            body = dict(version=1, scope=scope, item=item, reference=row["reference"],
                        reason=row["reason"], confirmed=True, utc=now, group_sha256=digest)
            book.execute("INSERT INTO receipts VALUES (?,?,?,?)",
                         (*review.identity(item), store.encode(body).decode(), store.seal(key, body)))
        require(verified(book, key, fresh, scope)[0] == done.union(numbers_), "receipt verification")
    require(done.union(numbers_) <= saved(fresh, scope), "reopen verification")


def summary(plan, scope):
    print("\nFINAL REVIEW - only the records below. No promotion or activation.")
    print("Manifest SHA-256", store.MANIFEST)
    for row in plan:
        print("\nRecord", row["number"], row["reference"])
        review.display(row["item"])
        print("Reason:", row["reason"])
    print("\nSelected:", ", ".join(str(row["number"]) for row in plan))
    print("Group SHA-256", group_hash(plan, scope))


def run():
    require(sys.stdin.isatty() and sys.stdout.isatty(), "interactive console required")
    scope = "OPERATOR"
    items = review.inventory()
    done = saved(items, scope)
    all_rows = set(range(1, len(items)+1))
    available = all_rows - done
    print("Verified saved evidence. Changed values only. Spread is in price units.")
    table(items, all_rows, done)
    if not available:
        print("All receipts verified. No unresolved corrections.")
        return
    print("Nothing preselected. Unselected or excluded records remain pending.")
    print("Examples: 1-28 or 1-10,12,15-28. Signed rows are skipped.")
    selected = prompt_numbers("Select numbers (blank cancels) > ", all_rows, len(items)) - done
    if selected:
        selected -= prompt_numbers("Exclude/defer numbers (blank for none) > ", selected, len(items))
    if not selected:
        print("No pending records selected. Nothing written.")
        return
    plan = make_plan(items, selected)
    for row in plan:
        print(f"{row['number']:2} {row['item']['symbol']} {row['item']['session']}  {row['reason']}")
    edits = prompt_numbers("Edit reasons for numbers (blank keeps all defaults) > ", selected, len(items))
    for row in plan:
        if row["number"] in edits:
            value = input(f"Reason for #{row['number']} (blank keeps default) > ").strip()
            if value:
                require(value.isprintable(), "invalid reason")
                row["reason"] = value
    summary(plan, scope)
    expected = phrase(plan, scope)
    answer = input(f"Type {expected} exactly to sign this selection. Anything else cancels > ")
    if answer != expected:
        print("Cancelled. No receipts written.")
        return
    commit(items, plan, answer, scope)
    done = saved(items, scope)
    print(f"Verified receipts: {len(done)}/28. Unresolved: {28-len(done)}")
    for n in sorted(all_rows - done):
        print(n, *review.identity(items[n-1]))
    print("No initialization data promoted.")


if __name__ == "__main__":
    try:
        run()
    except (KeyboardInterrupt, EOFError):
        print("\nInterrupted. Reopen to verify committed receipts before continuing.")
        raise SystemExit(1) from None
    except Exception as exc:
        print("Verification or transaction failed.", type(exc).__name__)
        raise SystemExit(1) from None
