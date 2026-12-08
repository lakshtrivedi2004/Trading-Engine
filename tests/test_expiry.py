"""The expiry service (owner, 8 Dec 2026): the desk's session shared, the scrip master streamed, the expiry-day
recorder (strikes at 09:15, every tick, every second's chain / greeks / derived figures, the minute file, the
REST fallback, a restart, gzip / GCS / MongoDB after the close), its pages through the desk's proxy - and the
desk itself untouched. No network, no login: a fake Angel, a fake websocket, a fake clock.

    venv/bin/python tests/test_expiry.py
"""
import copy
import datetime as dt
import gzip
import json
import os
import shutil
import stat
import sys
import tempfile
import threading
import urllib.error
import urllib.request
from types import SimpleNamespace

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

import zero_hero_scanner as Z                                    # noqa: E402
from btst import expiry_web as EW, expiryrec as ER, sharedsession as SS, web   # noqa: E402
from btst.master_stream import option_rows                       # noqa: E402
from btst.session import AngelSessions                           # noqa: E402

PASS = FAIL = 0


def check(label, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  PASS  {label}" + (f" | {detail}" if detail else ""))
    else:
        FAIL += 1
        print(f"  FAIL  {label}" + (f" | {detail}" if detail else ""))


def section(t):
    print(f"\n[{t}]")


class _Coll:
    def __init__(self):
        self.docs = {}

    def find(self, flt=None, proj=None):
        return [copy.deepcopy(d) for d in self.docs.values()]

    def find_one(self, flt):
        d = self.docs.get(flt.get("_id"))
        return copy.deepcopy(d) if d else None

    def update_one(self, flt, upd, upsert=False):
        self.docs.setdefault(flt["_id"], {"_id": flt["_id"]}).update(copy.deepcopy(upd["$set"]))


TMP = tempfile.mkdtemp()
IST = Z.IST

# ----------------------------------------------------------------------------------------------------------
section("1. The desk's session shared: written 0600 after each login, read by the service - no login of its own")
path = os.path.join(TMP, "sess.json")
creds = SimpleNamespace(api_key="K", client_id="C1", telegram_bot_token=None, telegram_chat_id=None)
angel = SimpleNamespace(api=SimpleNamespace(access_token="raw1"), jwt="Bearer raw1", refresh="r1", feed_token="f1",
                        creds=creds)
SS.write(angel, path)
check("the file is the owner's only (0600) and holds the tokens", stat.S_IMODE(os.stat(path).st_mode) == 0o600
      and json.load(open(path))["feed_token"] == "f1")


class FakeSmart:
    made = []

    def __init__(self, **k):
        self.k = k
        FakeSmart.made.append(self)
        self.calls = 0

    def getMarketData(self, mode, ex):
        self.calls += 1
        if self.k["access_token"] == "raw1":
            return {"status": False, "message": "Invalid Token", "errorcode": "AG8001"}
        return {"status": True, "data": {"fetched": []}, "tok": self.k["access_token"]}


sh = SS.SharedSession(creds, path=path, smart_cls=FakeSmart, log=lambda m: None)
s1 = sh.session()
check("the service's session: the desk's jwt / feed token, a SmartConnect on its access token",
      s1.jwt == "Bearer raw1" and s1.feed_token == "f1" and FakeSmart.made[-1].k["access_token"] == "raw1"
      and FakeSmart.made[-1].k["userId"] == "C1")
r = sh.api.getMarketData("FULL", {})
check("a token refusal and no newer session: the refusal returned, nothing logged in", r.get("errorcode") == "AG8001")
os.utime(path, (1, 1))
angel.api.access_token, angel.jwt, angel.feed_token = "raw2", "Bearer raw2", "f2"
SS.write(angel, path)
r = sh.api.getMarketData("FULL", {})
check("the desk's new session (09:14 refresh): picked up; the same session object updated for the websocket",
      r.get("tok") == "raw2" and s1.jwt == "Bearer raw2" and s1.feed_token == "f2" and sh.reloads >= 1)
check("MarketFeed's 'login' re-reads the desk's file instead of logging in", s1.login() is s1)
said = []
ok_sess = AngelSessions(lambda: angel, log=said.append, on_login=lambda a: (_ for _ in ()).throw(OSError("disk")))
check("the desk: a failing session-share never fails its login (logged as a WARN)",
      ok_sess.ensure() is angel.api and any("not shared" in x for x in said))

# ----------------------------------------------------------------------------------------------------------
section("2. The scrip master streamed: index options only, object by object (the 46 MB file never whole)")
mp = os.path.join(TMP, "master.json")
rows = [{"token": str(i), "symbol": f"NIFTY08DEC26{26000 + 50 * i}CE", "name": "NIFTY", "expiry": "08DEC2026",
         "strike": str((26000 + 50 * i) * 100), "lotsize": "65", "instrumenttype": "OPTIDX", "exch_seg": "NFO",
         "x": {"nested": [1, 2, {"a": "]"}]}} for i in range(300)]
rows += [{"token": "e1", "symbol": "RELIANCE-EQ", "name": "RELIANCE", "instrumenttype": "", "exch_seg": "NSE"},
         {"token": "f1", "symbol": "NIFTY26DECFUT", "name": "NIFTY", "instrumenttype": "FUTIDX", "exch_seg": "NFO"}]
with open(mp, "w") as fh:
    fh.write("[\n" + ",\n  ".join(json.dumps(x) for x in rows) + "\n]")
got = option_rows(mp, chunk=1000)
check("300 NIFTY options kept, the equity and the future left; only the fields needed",
      len(got) == 300 and "x" not in got[0] and got[-1]["token"] == "299")

# ----------------------------------------------------------------------------------------------------------
section("3. The recorder on NIFTY's expiry day (Tue 8 Dec 2026): 09:15 strikes, the socket, every second")
DAY = {s.ts.replace(second=0): s for s in Z.demo_day("NIFTY", "trend", seed=2)}
S0 = next(iter(DAY.values()))
M = [{"name": "NIFTY", "exch_seg": "NFO", "instrumenttype": "OPTIDX", "symbol": f"NIFTY08DEC26{int(k)}{sd}",
      "token": f"N{int(k)}{sd}", "strike": str(k * 100), "expiry": "08DEC2026", "lotsize": "65"}
     for k in S0.chain for sd in ("CE", "PE")]
M += [{"name": "SENSEX", "exch_seg": "BFO", "instrumenttype": "OPTIDX", "symbol": f"SENSEX10DEC2683400{sd}",
       "token": f"S{sd}", "strike": "8340000", "expiry": "10DEC2026", "lotsize": "20"} for sd in ("CE", "PE")]
CLK = {"now": dt.datetime(2026, 12, 8, 9, 5, tzinfo=IST)}
_real_now = Z.now_ist
Z.now_ist = lambda: CLK["now"]
clock = lambda: CLK["now"].timestamp()


def snap_at():
    return DAY.get(CLK["now"].replace(second=0)) or DAY[min(DAY, key=lambda t: abs((t - CLK["now"]).total_seconds()))]


class FakeApi:
    def __init__(self):
        self.md, self.greek_calls, self.greek_answer = 0, 0, None

    def getMarketData(self, mode, ex):
        self.md += 1
        s = snap_at()
        out = []
        for toks in ex.values():
            for t in toks:
                if t == "99926000":
                    out.append({"symbolToken": t, "ltp": s.spot})
                elif t.startswith("N"):
                    q = s.chain.get(float(t[1:-2]), {}).get(t[-2:])
                    if q:
                        out.append({"symbolToken": t, "ltp": q.ltp, "opnInterest": q.oi, "tradeVolume": q.volume,
                                    "depth": {"buy": [{"price": q.bid, "quantity": q.bid_qty}],
                                              "sell": [{"price": q.ask, "quantity": q.ask_qty}]}})
        return {"status": True, "data": {"fetched": out}}

    def optionGreek(self, p):
        self.greek_calls += 1
        if self.greek_answer is not None:
            return self.greek_answer
        assert p == {"name": "NIFTY", "expirydate": "08DEC2026"}, p
        return {"status": True, "data": [{"name": "NIFTY", "expiry": "08DEC2026", "strikePrice": f"{k:.6f}",
                                          "optionType": sd, "delta": "0.25" if sd == "CE" else "-0.25",
                                          "gamma": "0.0012", "theta": "-9.5", "vega": "1.1",
                                          "impliedVolatility": "14.5", "tradeVolume": "100"}
                                         for k in S0.chain for sd in ("CE", "PE")]}


API = FakeApi()
SHARED = SimpleNamespace(api=API, session=lambda: SimpleNamespace(at=1.0, jwt="J", feed_token="F", creds=creds),
                         state=lambda: {"file": "x"})


class FakeFeed:
    made = []

    def __init__(self, rec, sess, capacity, **k):
        self.rec, self.sess, self.capacity, self.k, self.regs = rec, sess, capacity, k, []
        self.connected, self.stopped = threading.Event(), False
        FakeFeed.made.append(self)

    def register(self, tok, et):
        self.regs.append((tok, et))

    def start(self):
        self.connected.set()
        return self

    def stop(self):
        self.stopped = True


def push_ticks(rec, n_each=2):
    """The socket's ticks for the index and every subscribed option, at the synthetic day's prices now."""
    s = snap_at()
    for tok, _ in FakeFeed.made[-1].regs:
        for _i in range(n_each):
            if tok == "99926000":
                rec.on_tick({"token": tok, "last_traded_price": round(s.spot * 100), "exchange_timestamp": 1})
                continue
            q = s.chain.get(float(tok[1:-2]), {}).get(tok[-2:])
            if q:
                rec.on_tick({"token": tok, "last_traded_price": round(q.ltp * 100), "open_interest": q.oi,
                             "volume_trade_for_the_day": q.volume, "last_traded_quantity": 65,
                             "average_traded_price": round(q.ltp * 100), "total_buy_quantity": 1000,
                             "total_sell_quantity": 900, "exchange_timestamp": 1,
                             "best_5_buy_data": [{"price": round(q.bid * 100), "quantity": q.bid_qty}],
                             "best_5_sell_data": [{"price": round(q.ask * 100), "quantity": q.ask_qty}]})


CFG = {"expiry_indices": ["NIFTY", "BANKNIFTY", "SENSEX"], "zero_hero_indices": ["NIFTY", "SENSEX"],
       "expiry_greeks_sec": 1, "expiry_gcs_bucket": "test-bucket"}
C = lambda k, d=None: CFG.get(k, d)
LOG, UP = [], []
STORE = SimpleNamespace(expiry_days=_Coll(), db={})
EDIR = os.path.join(TMP, "expiry")


def upload(bucket, prefix, paths):
    UP.append((bucket, prefix, [os.path.basename(p) for p in paths]))
    return {os.path.basename(p): f"gs://{bucket}/{prefix}/{os.path.basename(p)}" for p in paths}


rec = ER.ExpiryRecorder(SHARED, lambda: M, cfg=C, log=LOG.append, store=STORE, now=lambda: CLK["now"], dirpath=EDIR,
                        feed_cls=FakeFeed, upload=upload, zh_scores=lambda i: {"CE": 3, "PE": 1}, clock=clock)


def at(h, m, s=0):
    CLK["now"] = dt.datetime(2026, 12, 8, h, m, s, tzinfo=IST)
    return rec.step()


at(8, 55)
check("before 09:00: waiting, nothing read", rec.phase == "waiting" and not rec.planned)
at(9, 5)
check("09:05: only today's expiring index - NIFTY (SENSEX on Thu 10 Dec; BANKNIFTY not in this master)",
      list(rec.days) == ["NIFTY"] and [x["index"] for x in rec.next] == ["NIFTY", "SENSEX"] and API.md == 0
      and not FakeFeed.made)
at(9, 15, 1)
d = rec.days["NIFTY"]
m = d.meta
check("09:15: the index from REST, the ATM and 20 strikes above / below, CE + PE - kept in meta.json",
      m and len(m["strikes"]) == 41 and m["strikes"][20] == m["atm"] and abs(m["atm"] - m["spot"]) <= 25
      and os.path.exists(os.path.join(EDIR, "NIFTY_2026-12-08", "meta.json")) and not m["late"],
      f"spot {m and m['spot']} atm {m and m['atm']} {m and (m['strikes'][0], m['strikes'][-1])}")
check("Zero Hero's +-3% strikes on the same socket (here inside the 41); 82+ options, one websocket",
      len(d.legs) >= 82 and len(FakeFeed.made) == 1 and len(FakeFeed.made[0].regs) == len(d.legs) + 1
      and FakeFeed.made[0].k["correlation_id"] == "expiryrec01" and ("99926000", 1) in FakeFeed.made[0].regs)
d.read_greeks(API)
check("Angel's option greeks read (name NIFTY, expiry 08DEC2026)", len(d.greeks) == 2 * len(S0.chain)
      and d.greeks[(m["atm"], "CE")][0] == 14.5)
for sec in range(2, 62):
    CLK["now"] = dt.datetime(2026, 12, 8, 9, 15, sec, tzinfo=IST) if sec < 60 else dt.datetime(2026, 12, 8, 9, 16, sec - 60, tzinfo=IST)
    push_ticks(rec)
    rec.step()
rec._flush_ticks()
for f in d.files.values():
    f.flush()
dp = os.path.join(EDIR, "NIFTY_2026-12-08")
ticks = open(os.path.join(dp, "ticks.csv")).read().splitlines()
chain = open(os.path.join(dp, "chain_1s.csv")).read().splitlines()
der = open(os.path.join(dp, "derived_1s.csv")).read().splitlines()
mins = open(os.path.join(dp, "minutes.jsonl")).read().splitlines()
check("every tick recorded (ticks.csv: time, price, qty, OI, best bid / ask)",
      ticks[0] == ER.TICK_COLS and len(ticks) - 1 == d.counts["ticks"] and d.counts["ticks"] >= 60 * 2 * len(d.legs) * 0.9,
      f"{len(ticks) - 1} ticks")
c1 = [dict(zip(ER.CHAIN_COLS.split(","), ln.split(","))) for ln in chain[-len(d.legs) - 5:]]
c1 = next(r for r in c1 if r["strike"] == f"{m['atm']:.0f}" and r["side"] == "CE")
check("every second, each option (chain_1s.csv): price, book, OI, Angel's greeks and the model's IV / delta / gamma",
      chain[0] == ER.CHAIN_COLS and d.counts["seconds"] >= 59 and len(chain) - 1 >= 59 * len(d.legs) * 0.95
      and c1["iv"] == "14.5" and c1["m_iv"] != "" and float(c1["bid"]) > 0, str(c1))
dl = dict(zip(ER.DERIVED_COLS.split(","), der[-1].split(",")))
ceatm = S0.chain[float(dl["atm"])]
check("every second, the derived figures (derived_1s.csv): straddle = ATM CE + PE, PCR, walls, max pain, ATM IV, "
      "net GEX, Zero Hero's scores",
      dl["src"] == "ws" and abs(float(dl["straddle"]) - (float(dl["ce_atm"]) + float(dl["pe_atm"]))) < 0.01
      and float(dl["pcr_oi"]) > 0 and dl["max_pain"] != "" and dl["call_wall"] != "" and dl["put_wall"] != ""
      and dl["atm_iv"] != "" and float(dl["atm_iv_angel"]) == 14.5 and dl["net_gex"] != "" and dl["zh_ce"] == "3"
      and int(dl["ticks"]) > 0, str({k: dl[k] for k in ("spot", "atm", "straddle", "pcr_oi", "max_pain", "net_gex", "gamma_flip", "iv_skew")}))
m1 = json.loads(mins[0])
check("a line a minute (minutes.jsonl): the index OHLC, each option's OHLC / volume / OI / IV / delta",
      m1["t"] == "09:15" and len(m1["spot"]) == 4 and len(m1["o"]) >= 82 and len(next(iter(m1["o"].values()))) == 8
      and "straddle" in m1["d"])
# the real socket class (arb.feed.MarketFeed underneath): its messages reach ticks.csv - the index and a strike
rf = ER._RecFeed(rec, SimpleNamespace(jwt="J", feed_token="F", creds=creds), 8, correlation_id="t", log=lambda m: None)
atm_ce = d.by_key[(m["atm"], "CE")]
rf.register("99926000", 1)
rf.register(atm_ce, 2)
n0 = d.counts["ticks"]
rf._on_data(None, {"token": "99926000", "last_traded_price": 2612345, "exchange_timestamp": 1765183000000,
                   "volume_trade_for_the_day": 0, "open_interest": 0})
rf._on_data(None, {"token": atm_ce, "last_traded_price": 9925, "last_traded_quantity": 130, "open_interest": 15080,
                   "volume_trade_for_the_day": 1200, "exchange_timestamp": 1765183000123,
                   "best_5_buy_data": [{"price": 9920, "quantity": 650}], "best_5_sell_data": [{"price": 9930, "quantity": 325}]})
rec._flush_ticks()
d.files["ticks"].flush()
last2 = [dict(zip(ER.TICK_COLS.split(","), ln.split(","))) for ln in open(os.path.join(dp, "ticks.csv")).read().splitlines()[-2:]]
check("the websocket's own ticks (arb.feed.MarketFeed -> the recorder) saved: the INDEX and the STRIKE, each "
      "with its price, time, book, OI",
      d.counts["ticks"] == n0 + 2 and last2[0]["token"] == "99926000" and float(last2[0]["ltp"]) == 26123.45
      and last2[0]["exch_ms"] == "1765183000000" and last2[1]["token"] == atm_ce and float(last2[1]["ltp"]) == 99.25
      and float(last2[1]["bid"]) == 99.2 and float(last2[1]["ask"]) == 99.3 and last2[1]["oi"] == "15080"
      and rf.ticks == 2 and rec.latest["99926000"][0] == 26123.45, str(last2))
toks = [t for k, s, t in d.legs if abs(k - m["atm"]) <= 300]
qz = rec.quotes("NIFTY", toks)
check("Zero Hero's quotes from the same socket (no REST of its own while it ticks)",
      qz is not None and qz[0] > 0 and len(qz[1]) == len(toks) and qz[1][toks[0]].bid > 0)
g = rec.greek("NIFTY", m["atm"], "CE")
check("the greeks Zero Hero shows: Angel's while fresh", g and g["src"] == "Angel" and g["iv"] == 14.5)
API.greek_answer = {"status": False, "message": "Access denied because of exceeding access rate", "errorcode": "AB1019"}
d.read_greeks(API)
check("Angel's greeks refused for the rate: the next try later (1 s -> 2 s), the model's kept meanwhile",
      d.greeks_every == 2.0 and any("greeks not read" in x for x in LOG))
API.greek_answer = None
far = [t for k, s, t in d.all_legs if k > max(m["strikes"])][:4]
rec.quotes("NIFTY", toks + far)
at(9, 17, 2)
check("Zero Hero needs strikes off the socket (the index moved): added, the socket started again with them",
      len(FakeFeed.made) == 2 and FakeFeed.made[0].stopped and any(t in [x for x, _ in FakeFeed.made[1].regs] for t in far))
md0 = API.md
CLK["now"] = dt.datetime(2026, 12, 8, 9, 18, 0, tzinfo=IST)
rec.step()
check("the socket quiet (no tick for 10 s+): the chain by REST, the seconds still written (src rest)",
      API.md > md0 and rec.days["NIFTY"].last_src == "rest" and rec.quotes("NIFTY", toks) is None)

# a restart in the day: the same strikes, appended
rec2 = ER.ExpiryRecorder(SHARED, lambda: M, cfg=C, log=LOG.append, store=STORE, now=lambda: CLK["now"], dirpath=EDIR,
                         feed_cls=FakeFeed, upload=upload, clock=clock)
CLK["now"] = dt.datetime(2026, 12, 8, 9, 30, 0, tzinfo=IST)
push_ticks(rec)
rec2.step()
check("a restart at 09:30: the 09:15 strikes kept (meta.json), not picked again", rec2.days["NIFTY"].meta["atm"] == m["atm"]
      and rec2.days["NIFTY"].meta["picked_at"] == m["picked_at"] and rec2.days["NIFTY"].counts["minutes"] >= 1)
rec2._end_day()

# the close: socket off; 15:50 gzip, GCS, MongoDB
at(15, 31, 5)
check("15:31: the socket stopped, the files closed", rec.feed is None and not d.files and rec.phase == "done")
at(15, 50, 1)
for _ in range(100):
    if d.finalized or not d.finalizing:
        break
    threading.Event().wait(0.05)
fin = (d.meta or {}).get("finalized") or {}
names = sorted(fin.get("files") or {})
check("15:50 (after the BTST window): each file gzipped, the raw removed",
      names == ["chain_1s.csv.gz", "derived_1s.csv.gz", "minutes.jsonl.gz", "ticks.csv.gz"]
      and not os.path.exists(os.path.join(dp, "ticks.csv")) and os.path.exists(os.path.join(dp, "ticks.csv.gz"))
      and gzip.open(os.path.join(dp, "ticks.csv.gz"), "rt").readline().strip() == ER.TICK_COLS, str(names))
check("... uploaded to GCS under expiry/NIFTY/2026-12-08/ (meta.json too)",
      UP and UP[0][0] == "test-bucket" and UP[0][1] == "expiry/NIFTY/2026-12-08" and "meta.json" in UP[0][2]
      and fin["gcs"]["ticks.csv.gz"] == "gs://test-bucket/expiry/NIFTY/2026-12-08/ticks.csv.gz")
doc = STORE.expiry_days.docs.get("NIFTY-2026-12-08") or {}
check("... and kept in MongoDB expiry_days: the strikes, the files, GCS, the minute file", doc.get("atm") == m["atm"]
      and doc.get("minutes_gz") and doc["gcs"]["minutes.jsonl.gz"].startswith("gs://") and fin.get("done")
      and doc["files"]["ticks.csv.gz"]["rows"] == d.counts["ticks"] + rec2.days["NIFTY"].counts["ticks"])
UP.clear()
rec._sweep(dt.date(2026, 12, 8), 16 * 3600)
check("done once: a later sweep sends nothing again", not UP)
# a day kept while no bucket was set: sent once a bucket is set
CFG["expiry_gcs_bucket"] = ""
d.meta["finalized"] = {}
d.save_meta()
os.utime(os.path.join(dp, "meta.json"))


def fin_when(cond):
    for _ in range(200):
        f = json.load(open(os.path.join(dp, "meta.json"))).get("finalized") or {}
        if cond(f):
            return f
        threading.Event().wait(0.05)
    return f


rec._sweep(dt.date(2026, 12, 9), 10 * 3600)
m_nob = fin_when(lambda f: f.get("gcs_note"))
CFG["expiry_gcs_bucket"] = "test-bucket"
rec._sweep(dt.date(2026, 12, 9), 10 * 3601)
m_b = fin_when(lambda f: f.get("gcs"))
check("no bucket set: kept on the VM (pending); a bucket set later: the next sweep sends it",
      m_nob.get("gcs_pending") and not m_nob.get("gcs") and UP and m_b.get("gcs") and not m_b.get("gcs_pending"),
      f"{m_nob.get('gcs_note')} -> {len(UP)} upload(s)")

# ----------------------------------------------------------------------------------------------------------
section("4. The pages: /expiry and its JSON in the service, through the desk's page; the desk's own code untouched")
days = rec.recorded_days()
dv = rec.day_view("NIFTY", "2026-12-08")
cv = rec.chain_view("NIFTY", "2026-12-08", "09:16")
ov = rec.option_view("NIFTY", "2026-12-08", m["atm"], "PE")
check("the views: the days, a day (minutes), the chain at 09:16, one option's minutes",
      days[0]["index"] == "NIFTY" and len(dv["minutes"]) >= 3 and dv["meta"]["atm"] == m["atm"]
      and cv["t"] == "09:16" and len(cv["rows"]) >= 41 and "CE" in cv["rows"][0] and "09:15" in cv["times"]
      and len(ov["rows"]) >= 3 and ov["cols"][0] == "t")
mz = SimpleNamespace(state=lambda: {"phase": "done", "runs": []}, summary=lambda: {"phase": "done", "scores": {}})
srv = EW.serve(mz, rec, port=0)
web.EXPIRY_URL = f"http://127.0.0.1:{srv.server_address[1]}"
desk = web._Server(("127.0.0.1", 0), web.make_handler(SimpleNamespace(), None, None))
threading.Thread(target=desk.serve_forever, daemon=True).start()
B = f"http://127.0.0.1:{desk.server_address[1]}"
pg = urllib.request.urlopen(B + "/expiry").read().decode()
js = json.loads(urllib.request.urlopen(B + "/api/expiry/day?index=NIFTY&date=2026-12-08").read())
ch = json.loads(urllib.request.urlopen(B + "/api/expiry/chain?index=NIFTY&date=2026-12-08").read())
op = json.loads(urllib.request.urlopen(B + f"/api/expiry/option?index=NIFTY&date=2026-12-08&strike={m['atm']}&side=CE").read())
st = json.loads(urllib.request.urlopen(B + "/api/expiry/state").read())
check("through the desk's page (port 9000): /expiry, the day, the chain, an option, the state",
      "<title>Expiry Data</title>" in pg and js["meta"]["index"] == "NIFTY" and ch["rows"] and op["rows"]
      and st["phase"] == "done")
srv.shutdown()
try:
    urllib.request.urlopen(B + "/expiry")
    down = None
except urllib.error.HTTPError as e:
    down = (e.code, e.read().decode())
try:
    urllib.request.urlopen(B + "/api/zerohero/summary")
    down2 = None
except urllib.error.HTTPError as e:
    down2 = e.code
check("the service down: the desk's page says so (503), quickly - the desk itself carries on",
      down and down[0] == 503 and "not running" in down[1] and down2 == 503)
desk.shutdown()
web.EXPIRY_URL = "http://127.0.0.1:9100"
src_btst = open(os.path.join(ROOT, "run_btst.py")).read()
src_web = open(os.path.join(ROOT, "btst", "web.py")).read()
cfg_btst = json.load(open(os.path.join(ROOT, "config", "btst.json")))
unit = open(os.path.join(ROOT, "deployment", "trading-expiry.service")).read()
check("the desk runs none of it: no Zero Hero / recorder in run_btst.py or its config; web.py only passes the pages on",
      "zerohero" not in src_btst and "expiryrec" not in src_btst and "ZH_PAGE" not in src_web
      and not any(k.startswith("zero_hero") or k in ("expiry_record", "expiry_indices", "expiry_gcs_bucket") for k in cfg_btst)
      and "sharedsession.write" in src_btst)
check("the service's unit: capped memory, low CPU / IO weight, the first the kernel stops (not the desk)",
      "MemoryMax=" in unit and "MemoryHigh=" in unit and "OOMScoreAdjust=900" in unit and "Nice=10" in unit)
ex = open(os.path.join(ROOT, "run_expiry.py")).read()
check("the service never logs in to Angel (no AngelSession / generateSession)", "AngelSession(" not in ex
      and "generateSession" not in ex and "generateSession" not in open(os.path.join(ROOT, "btst", "expiryrec.py")).read())

Z.now_ist = _real_now
shutil.rmtree(TMP)
print(f"\n{'=' * 64}\n  {PASS} passed, {FAIL} failed\n{'=' * 64}")
sys.exit(1 if FAIL else 0)
