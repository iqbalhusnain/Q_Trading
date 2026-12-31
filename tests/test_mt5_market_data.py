import ast
from contextlib import closing
from pathlib import Path
import sqlite3
import sys
from types import SimpleNamespace as NS

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT/"src"), str(ROOT/"scripts")]
from qtrading.paper.market_data.mt5_adapter import Adapter, mapping, compatible, weekend
from qtrading.paper.market_data.market_cache import open_cache, refresh, load, gaps
from qtrading.paper.market_data.audit import indicators, require_fx, inspect

NOW = 1704700800


class Terminal:
    TIMEFRAME_D1 = 16408
    connected = True
    def initialize(self, **kw):
        assert set(kw) == {"timeout"}
        return self.connected
    def shutdown(self):
        pass
    def terminal_info(self):
        return NS(connected=self.connected, login="PRIVATE")
    def symbols_get(self):
        return [NS(name="XAUUSDm")]
    def symbol_info(self, name):
        return NS(currency_base="XAU", currency_profit="USD", digits=3, point=.001,
                  trade_tick_size=.01, trade_contract_size=100, volume_min=.01,
                  volume_max=50, volume_step=.01, visible=True)
    def symbol_info_tick(self, name):
        return self.tick
    def copy_rates_from_pos(self, name, frame, start, count):
        if frame == 1:
            assert start == 0
            return [dict(self.rows[-2],tick_volume=1),dict(self.rows[-2],time=self.rows[-1]["time"]-60,tick_volume=1),
                    dict(self.rows[-1],close=3)]
        assert (frame,start) == (self.TIMEFRAME_D1,0)
        self.count = count
        return self.rows[-count:]


@pytest.fixture
def feed():
    t = Terminal()
    t.tick = NS(time_msc=NOW*1000, bid=2, ask=3)
    t.rows = [dict(time=NOW-i*86400, open=2, high=4, low=1, close=3, spread=20, tick_volume=2)
              for i in range(20,-1,-1)]
    return t


def test_safety_boundary(feed):
    adapter = Adapter(feed)
    for name in ("order_send","order_check","login","dispatch","call","api","positions_get"):
        assert not hasattr(adapter,name)
    directory = ROOT/"src/qtrading/paper/market_data"
    for file in directory.glob("*.py"):
        tree = ast.parse(file.read_text())
        for node in ast.walk(tree):
            if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id=="api":
                assert node.attr in {"initialize","shutdown","terminal_info","symbols_get","symbol_info",
                    "symbol_info_tick","copy_rates_from_pos","TIMEFRAME_D1","symbols","daily","specification","quote",
                    "copy_ticks_range","COPY_TICKS_ALL"}
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                assert node.func.id not in {"getattr","eval","exec","__import__"}


def test_safety_privacy_reconnect(feed):
    a = Adapter(feed)
    assert a.connect()
    feed.connected = False
    assert not a.connect()
    feed.connected = True
    assert a.connect()
    rows = inspect(a, {"XAUUSD":.001}, {"XAUUSD":100}, {}, NOW, 60)
    assert rows[0]["status"] == "READY" and "PRIVATE" not in str(rows)
    assert rows[0]["contract"] == 100
    assert not compatible("XAUUSD", dict(rows[0], contract=0))


def test_safety_account_isolation(tmp_path, feed):
    from qtrading.paper.account import PortfolioAccount
    path = tmp_path/"account.db"
    a = PortfolioAccount.create(path, account_run_id="test", environment="SYNTHETIC_TEST")
    before = list(a.conn.iterdump())
    with pytest.raises(ValueError):
        open_cache(path)
    with closing(open_cache(tmp_path/"cache")) as c:
        refresh(c, Adapter(feed), "X", "X", .001, NOW)
    assert list(a.conn.iterdump()) == before
    a.close()


@pytest.mark.parametrize("name", ["EURUSD","EURUSD.a","EURUSDm","EURUSD.pro","xEURUSD"])
def test_mapping(name):
    assert mapping("EURUSD",{name},{}) == name


def test_mapping_priority():
    names = {"EURUSD.a","EURUSDm"}
    with pytest.raises(ValueError, match="AMBIGUOUS"):
        mapping("EURUSD", names, {})
    with pytest.raises(ValueError, match="MISSING"):
        mapping("USDJPY", names, {})
    config = {"EURUSD":"EURUSDm"}
    assert mapping("EURUSD", names, config) == "EURUSDm"
    assert mapping("EURUSD", names|{"EURUSD"}, config) == "EURUSD"


@pytest.mark.parametrize("bid,ask,offset,status", [
    (1,2,1,"INVALID_QUOTE"), (2,1,0,"INVALID_QUOTE"), (0,1,0,"INVALID_QUOTE"),
    (1,2,-500,"STALE_QUOTE"), (float("nan"),1,0,"INVALID_QUOTE")])
def test_quotes(feed,bid,ask,offset,status):
    feed.tick = NS(bid=bid,ask=ask,time_msc=(NOW+offset)*1000)
    assert Adapter(feed).quote("X", NOW, 60)[1] == status


def test_weekend(feed):
    assert weekend(1704542400)
    assert Adapter(feed).quote("X", NOW+500, 60, True)[1] == "MARKET_CLOSED"


def test_incremental_restart(tmp_path, feed):
    db = tmp_path/"cache"
    def update():
        with closing(open_cache(db)) as c:
            return refresh(c, Adapter(feed), "x","X",.001,NOW)
    feed.rows[-1]["close"] = -1
    first = update()
    assert NOW not in first and len(first)==20 and first[max(first)][4] == .02
    assert update()==first and feed.count==10
    feed.rows[-2]["close"] = 2
    with pytest.raises(ValueError, match="REVISED"):
        update()
    with closing(open_cache(db)) as c:
        assert load(c,"x")==first
        assert c.execute("SELECT count(*) FROM revisions").fetchone()[0]==1


def test_delayed_sessions(feed,tmp_path):
    feed.rows[-2]["time"] += 3600
    del feed.rows[-6:-3]
    with closing(open_cache(tmp_path/"cache")) as c:
        bars = refresh(c,Adapter(feed),"x","X",.001,NOW)
        assert max(bars)==NOW-86400+3600 and gaps(bars)
        feed.rows.append(feed.rows[-1])
        with pytest.raises(ValueError,match="INVALID_BAR"):
            refresh(c,Adapter(feed),"x","X",.001,NOW)


def test_fx_and_warmup():
    rows = [dict(symbol="EURJPY",status="READY")]
    require_fx(rows)
    assert rows[0]["status"]=="MISSING_FX"
    assert not indicators(range(1,596))[0]["warm"]
    assert indicators(range(1,597))[0]["warm"]


def test_interrupted_cache(feed, tmp_path):
    path = tmp_path/"journal"
    with closing(open_cache(path)) as c:
        c.execute("BEGIN IMMEDIATE")
        c.execute("INSERT INTO completed_d1 VALUES ('X',1,'[]',2)")
    with closing(open_cache(path)) as c:
        assert not load(c, "X")
        assert len(refresh(c,Adapter(feed),"X","X",.001,NOW)) == 20


def test_changed_bar_stays_blocked(feed, tmp_path):
    with closing(open_cache(tmp_path/"cache")) as c:
        args = Adapter(feed), {"XAUUSD":.001}, {"XAUUSD":100}, {}, NOW, 60, c
        assert inspect(*args, sync=True)[0]["status"] == "INSUFFICIENT_HISTORY"
        feed.rows[-2]["close"] = 1.5
        assert inspect(*args, sync=True)[0]["status"] == "REVISED_BAR"
        assert inspect(*args)[0]["status"] == "REVISED_BAR"
