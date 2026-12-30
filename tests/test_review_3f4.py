"""No terminal, account or real approval is used in these tests."""
from contextlib import closing
from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT/"scripts"), str(ROOT/"src")]
from validation.review_3f4 import preflight
from paper_app import synchronized
from qtrading.paper.market_data.market_cache import open_cache
from qtrading.paper.market_data.readiness import decision, digest, record
from qtrading.paper.runtime.bridge import eligible
from qtrading.paper.runtime.scheduler import POINTS


@pytest.mark.parametrize("field", ["server", "company", "symbol", "session", "digest",
                                   "source", "database", "contract", "classification"])
def test_binding(field):
    row = dict(classification="A", symbol="AUDCAD")
    preflight(row, row.copy(), "mock decision")
    with pytest.raises(ValueError):
        preflight(row, dict(row, **{field:"changed"}), "mock decision")
    with pytest.raises(ValueError):
        preflight(row, row, "")


def test_review_isolation(tmp_path):
    path = tmp_path/"review"
    bars = {1:[1.]}
    with closing(open_cache(path)) as c:
        for s in ("a","b"):
            record(c,s,bars,"pending")
        with pytest.raises(ValueError):
            record(c,"a",{1:[2.]},"mock",digest(bars))
        for _ in range(2):
            record(c,"a",bars,"mock",digest(bars))
    with closing(open_cache(path)) as c:
        assert c.execute("select count(*) from decisions").fetchone()==(3,)
        assert decision(c,"b",bars)=="REVIEW_REQUIRED"
        assert decision(c,"a",{**bars,2:[3.]})=="APPROVED"
        assert decision(c,"a",{1:[2.]})=="REVIEW_REQUIRED"


@pytest.mark.parametrize("issue", ["missing","expired","unstable","27","unsynced"])
def test_held(issue):
    def sample(t):
        return dict(observed=f"1970-01-01T00:00:0{t}Z",status="CONNECTED",instruments=[
            dict(symbol=s,broker=s,history_digest="stable",status="READY",compatible=True,
                 warm=True,session_check="COMPLETE",revision_block=False,source_utc=0,
                 decision_fx="OK",mark_fx="OK",revision="APPROVED") for s in POINTS])
    samples=[sample(i) for i in range(3)]
    assert eligible(samples,True,True,4)
    if issue=="missing":
        samples.pop()
    if issue=="27":
        samples[-1]["instruments"].pop()
    if issue=="unstable":
        samples[1]["instruments"][0]["history_digest"]="other"
    assert not eligible(samples,issue!="unsynced",True,62 if issue=="expired" else 4)


def test_stripchart_alone(monkeypatch):
    from types import SimpleNamespace
    def run(args,**kwargs):
        return SimpleNamespace(returncode=0, stdout=(b"Leap Indicator: 3\nSource: NTP\nLast Successful Sync Time: unknown"
                                if "/query" in args else b"+0.001s "*3))
    monkeypatch.setattr("paper_app.subprocess.run",run)
    assert not synchronized()


@pytest.mark.parametrize("case", ["valid","empty","duplicate","symbol","session","digest","reference"])
def test_decision_list(case):
    from validation.review_3f4 import verify_request
    item = dict(symbol="ABCDEF", session="2026-12-29", digest="a"*64, classification="A")
    request = dict(item, reference="mock")
    if case=="valid":
        verify_request([item], [item], [request])
        return
    if case in ("symbol","session","digest","reference"):
        request[case]=""
    with pytest.raises(ValueError):
        verify_request([item], [item], [] if case=="empty" else [request]*(2 if case=="duplicate" else 1))
