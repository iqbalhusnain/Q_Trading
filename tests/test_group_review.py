"""Synthetic, private temporary books only. No terminal or account access."""
from contextlib import closing
from copy import deepcopy
from datetime import datetime, timezone
import sqlite3
from pathlib import Path
import sys
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from validation import group_review as g


@pytest.fixture
def items(tmp_path, monkeypatch):
    monkeypatch.setattr(g.store, "ROOT", tmp_path)
    monkeypatch.setattr(g.store, "MANIFEST", "a"*64)
    result = []
    for n in range(28):
        symbol = "GBPCHF" if n == 27 else "MOCK" + chr(65+n//26) + chr(65+n%26)
        session = "2026-12-29" if n < 18 else "2026-12-30"
        t = int(datetime.fromisoformat(session).replace(tzinfo=timezone.utc).timestamp())
        old = [1,2,1,1,0]
        new = [1,2,1,1.1,0]
        if n >= 18:
            new = old + [11]
            old = old + [10]
        result.append(dict(company="fixture", server="fixture", symbol=symbol, broker=symbol,
                           stamp=t, cutoff=t, session=session, manifest=g.store.MANIFEST,
                           original=old, replacement=new, original_binding="b"*64,
                           series="c"*64, evidence="d"*64, original_minutes="e"*64,
                           replacement_minutes="f"*64, fields="close" if n < 18 else "volume",
                           regime=False, signal=False))
    monkeypatch.setattr(g.review, "inventory", lambda: deepcopy(result))
    return result


def sign(items, plan):
    g.commit(items, plan, g.phrase(plan, "LAB"), "LAB")


@pytest.mark.parametrize("text", ["0","29","3-1","1,,3","1-","-2","all","1;4"])
def test_bad_selection(text):
    with pytest.raises(ValueError):
        g.numbers(text,28)


def test_partial_restart_and_volume(items):
    ids = g.numbers("1-10,12,15-28,28",28) - g.numbers("2,5-7",28)
    plan = g.make_plan(items,ids)
    plan[0]["reason"] = "Operator edited this reason"
    sign(items,plan)
    assert g.saved(deepcopy(items),"LAB") == ids
    book, key = g.store.open_book(g.store.ROOT)
    with closing(book):
        row = g.store.lookup(book,"GBPCHF","2026-12-30")
        g.store.verify_receipt(row,items[-1],key,"LAB")
        assert row["body"]["item"]["replacement"][-1] == 11
        assert row["body"]["item"]["original_minutes"] == "e"*64
        assert g.store.lookup(book,*g.review.identity(items[0]))["body"]["reason"] == plan[0]["reason"]
        assert len({p["reference"] for p in plan}) == len(ids)
    with pytest.raises(ValueError,match="scope"):
        g.saved(items,"OPERATOR")
    with pytest.raises(ValueError,match="already approved"):
        sign(items,plan)
    with pytest.raises(ValueError,match="already approved"):
        sign(items,g.make_plan(items,{1,2}))
    assert g.saved(items,"LAB") == ids
    sign(items,g.make_plan(items,set(range(1,29))-ids))
    assert g.saved(items,"LAB") == set(range(1,29))


@pytest.mark.parametrize("field", ["reason","selection","volume","evidence","reference"])
def test_confirmation_bound_to_exact_review(items,field):
    plan = g.make_plan(items,{1,28})
    answer = g.phrase(plan,"LAB")
    if field == "selection":
        plan.pop()
    elif field == "volume":
        plan[-1]["item"]["replacement"][-1] += 1
    elif field == "evidence":
        plan[0]["item"]["evidence"] = "0"*64
    else:
        plan[0][field] += " modified"
    with pytest.raises(ValueError,match="confirmation"):
        g.commit(items,plan,answer,"LAB")
    assert not g.saved(items,"LAB")


def test_changed_on_disk_after_consent(items,monkeypatch):
    fresh = deepcopy(items)
    fresh[-1]["replacement_minutes"] = "1"*64
    monkeypatch.setattr(g.review,"inventory",lambda: fresh)
    with pytest.raises(ValueError,match="evidence changed"):
        sign(items,g.make_plan(items,{1,28}))
    assert not g.saved(items,"LAB")


def test_atomic_failure_and_retry(items):
    sign(items,g.make_plan(items,{1}))
    book,_ = g.store.open_book(g.store.ROOT,True)
    with closing(book):
        book.execute("""CREATE TRIGGER stop_test BEFORE INSERT ON receipts
                        WHEN NEW.symbol='GBPCHF' BEGIN SELECT RAISE(ABORT,'interruption'); END""")
    plan = g.make_plan(items,{2,3,28})
    with pytest.raises(sqlite3.IntegrityError):
        sign(items,plan)
    assert g.saved(items,"LAB") == {1}
    book,_ = g.store.open_book(g.store.ROOT,True)
    with closing(book):
        book.execute("DROP TRIGGER stop_test")
    sign(items,plan)
    assert g.saved(items,"LAB") == {1,2,3,28}


@pytest.mark.parametrize("responses", [
    [""], ["1-28","1-28"], ["1-28","2-27","1","new reason","NO"],
])
def test_cancel_without_any_store(items, monkeypatch, responses, capsys):
    monkeypatch.setattr(sys.stdin,"isatty",lambda:True)
    monkeypatch.setattr(sys.stdout,"isatty",lambda:True)
    monkeypatch.setattr(g.review,"display",lambda item: print(item["symbol"]))
    answers = iter(responses)
    monkeypatch.setattr("builtins.input",lambda prompt: next(answers))
    g.run()
    text = capsys.readouterr().out
    if responses[-1]=="NO":
        assert "Selected: 1, 28" in text and "new reason" in text
    assert not list(g.store.ROOT.iterdir())


def test_missing_group_member_detected(items):
    sign(items,g.make_plan(items,{1,2}))
    book,_ = g.store.open_book(g.store.ROOT,True)
    with closing(book), book:
        book.execute("DROP TRIGGER immutable_delete")
        book.execute("DELETE FROM receipts WHERE symbol=?", (items[0]["symbol"],))
    with pytest.raises(ValueError,match="incomplete"):
        g.saved(items,"LAB")


def test_interactive_summary_and_one_consent(items, monkeypatch, capsys):
    monkeypatch.setattr(sys.stdin,"isatty",lambda:True)
    monkeypatch.setattr(sys.stdout,"isatty",lambda:True)
    monkeypatch.setattr(g.review, "display", lambda item: print(item["symbol"]))
    original = g.commit
    selected = []
    def lab(source, plan, answer, scope):
        assert scope == "OPERATOR" and answer == g.phrase(plan, scope)
        selected.extend(r["number"] for r in plan)
        assert plan[0]["reason"] == "Edited for testing"
        original(source, plan, g.phrase(plan, "LAB"), "LAB")
    def saved(source, scope):
        return lab_saved(source,"LAB")
    lab_saved = g.saved
    monkeypatch.setattr(g, "saved", saved)
    monkeypatch.setattr(g, "commit", lab)
    answers = iter(["1-3,28", "2", "1", "Edited for testing"])
    def respond(prompt):
        if prompt.startswith("Type "):
            return prompt.split(" exactly")[0][5:]
        return next(answers)
    monkeypatch.setattr("builtins.input", respond)
    g.run()
    assert selected == [1,3,28]
    text = capsys.readouterr().out
    assert "Selected: 1, 3, 28" in text and "Unresolved: 25" in text
    assert all(len(line) <= 79 for line in text.split("FINAL REVIEW")[0].splitlines()
               if " -> " in line)


def test_compact_table_preserves_precision(items, capsys):
    items[0]["original"][4] = 0.00011000000000000002
    items[0]["replacement"][4] = 0.00013000000000000002
    g.table(items, {1}, set())
    text = capsys.readouterr().out
    assert all(len(line) <= 79 for line in text.splitlines())
    assert all(str(items[0][name][4]) in text for name in ("original","replacement"))


def test_existing_individual_receipt_survives_full_range(items):
    book, key = g.store.open_book(g.store.ROOT, True)
    first = items[0]
    with closing(book):
        prior = g.store.issue(book, key, first, "individual", "fixture",
                              "LAB APPROVE " + " ".join(g.review.identity(first)), scope="LAB")
    done = g.saved(items, "LAB")
    assert done == {1}
    selected = g.numbers("1-28", 28) - done
    sign(items, g.make_plan(items, selected))
    assert len(g.saved(items, "LAB")) == 28
    book, _ = g.store.open_book(g.store.ROOT)
    with closing(book):
        assert g.store.lookup(book, *g.review.identity(first)) == prior
