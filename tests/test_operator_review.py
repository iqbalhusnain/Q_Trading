"""No genuine receipt, key, broker connection or promotion."""
from datetime import datetime, timezone
import sys
from pathlib import Path
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from validation import operator_review as ui


@pytest.fixture
def fixture(tmp_path, monkeypatch):
    p = ui.production
    monkeypatch.setattr(p, "PRIVATE", tmp_path)
    directory = tmp_path / "decisions-for-review"
    directory.mkdir()
    manifest = directory / "manifest.json"
    manifest.write_text("mock manifest")
    monkeypatch.setattr(p, "MANIFEST", p.fingerprint(manifest))
    items = []
    for j in range(28):
        symbol = "GBPCHF" if j == 0 else "TEST" + "AB"[j // 26] + chr(65 + j % 26)
        session = "2026-12-30" if j < 10 else "2026-12-29"
        path = directory / f"{symbol}-{session}.json"
        path.write_text("mock " + symbol)
        t = int(datetime.fromisoformat(session).replace(tzinfo=timezone.utc).timestamp())
        items.append(dict(symbol=symbol, broker=symbol, company="mock", server="fixture",
                          session=session, stamp=t, cutoff=t, fields="volume", signal=False,
                          regime=False, original=[1,2,1,1,0,7], replacement=[1,2,1,1,0,8],
                          original_minutes="a"*64, replacement_minutes="b"*64,
                          original_binding="c"*64, series="d"*64, manifest=p.MANIFEST,
                          evidence=p.fingerprint(path)))
    monkeypatch.setattr(p, "reviewed", lambda home: items)
    # Use LAB signatures exclusively, even for the simulated interactive flow.
    issue, verify = p.issue, p.verify_receipt
    def lab(book, key, item, ref, reason, phrase, *, scope):
        assert scope == "OPERATOR" and phrase == "OPERATOR APPROVE " + " ".join(ui.identity(item))
        return issue(book,key,item,ref,reason,phrase.replace("OPERATOR","LAB"),scope="LAB")
    monkeypatch.setattr(p, "issue", lab)
    monkeypatch.setattr(p, "verify_receipt", lambda r,i,k,s: verify(r,i,k,"LAB"))
    return items


def answers(monkeypatch, *values):
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True)
    seq = iter(values)
    def read(prompt):
        value = next(seq)
        if value is KeyboardInterrupt:
            raise KeyboardInterrupt
        return value
    monkeypatch.setattr("builtins.input", read)


def test_defer_cancel_and_status(fixture, monkeypatch, capsys):
    answers(monkeypatch, "D", "C")
    ui.run()
    text = capsys.readouterr().out
    assert "Unresolved: 28" in text and "Review 2" in text and "Original" in text
    ui.run(True)
    assert not (ui.production.PRIVATE / "operator.key").exists()


def test_chronological_reopen_and_volume(fixture, monkeypatch, capsys):
    items = ui.inventory()
    assert all(i["session"] == "2026-12-29" for i in items[:18])
    assert items[18]["symbol"] == "GBPCHF"
    answers(monkeypatch, *(["D"] * 18), "A", "test", "isolated", "OPERATOR APPROVE GBPCHF 2026-12-30",
            KeyboardInterrupt)
    ui.run()
    assert "Verified receipts: 1/28" in capsys.readouterr().out
    assert items[18] not in ui.pending(items)
    answers(monkeypatch, *(["D"] * 27))
    ui.run()
    text = capsys.readouterr().out
    assert "GBPCHF" not in text and "Unresolved: 27" in text
    items[18]["replacement"][-1] += 1
    with pytest.raises(ValueError):
        ui.pending(items)


@pytest.mark.parametrize("values", [("",), ("ref",""), ("ref","reason","APPROVE"),
                                    ("ref","reason","OPERATOR APPROVE GBPCHF 2026-12-29")])
def test_no_inferred_consent(fixture, monkeypatch, values):
    answers(monkeypatch, *values)
    assert not ui.decide(fixture[0])
    assert len(ui.pending(fixture)) == 28


def test_edit_during_prompt(fixture,monkeypatch):
    prior = fixture[0].copy()
    answers(monkeypatch, "ref", "reason", "OPERATOR APPROVE GBPCHF 2026-12-30")
    fixture[0]["evidence"] = "0"*64
    with pytest.raises(ValueError, match="changed"):
        ui.decide(prior)
    with pytest.raises(ValueError, match="changed"):
        ui.display(fixture[0])
    assert len(ui.pending(fixture)) == 28


def test_redirected_input_rejected(fixture,monkeypatch):
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)
    with pytest.raises(ValueError, match="interactive"):
        ui.run()


def test_all_individual_lab_decisions_and_reopen(fixture, monkeypatch, capsys):
    seq = []
    for index, item in enumerate(ui.inventory()):
        seq.extend(["A", f"fixture-{index}", "isolated lab",
                    "OPERATOR APPROVE " + " ".join(ui.identity(item))])
    answers(monkeypatch, *seq)
    ui.run()
    text = capsys.readouterr().out
    assert text.count("Verified saved receipt for") == 28
    assert "Verified receipts: 28/28. Unresolved: 0" in text
    answers(monkeypatch)
    ui.run()
    assert "Verified receipts: 28/28. Unresolved: 0" in capsys.readouterr().out
