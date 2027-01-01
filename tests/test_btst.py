#!/usr/bin/env python3
"""The BTST desk (btst/, run_btst.py, services/mongo.py), on fakes: an in-memory
MongoDB under the real MongoStore, a scripted model, the paper broker on a
scripted price, a fixed clock. No network, no orders.

  1. Reading a message: markers, the model's JSON, its numbers checked against
     the text and a strict read, the strict read standing in for a dead model
  2. The contract: the nearest expiry after today, NFO vs BFO
  3. The day: 15:15-15:30 only, one BTST a day, target 2 x (3 x SENSEX)
  4. The next day: up -> target held; down <= 20% -> held, out at 15:14;
     down > 20% -> about the same amount again, target = average + 10%
  5. Metrics on close, statistics per mode, restart safety
  6. The live order path on a fake SmartAPI
  7. The log: every line "LEVEL area | text", the reasons a trade was not
     taken, the /logs page and its filters
  8. Catching the target: websocket ticks, the LTP call while they are quiet,
     the exchange's day high for a touch between two looks, 1 s passes, live
     order checks at once on a touch, DAY targets dying at the close, and a
     restart in paper picking the trade up again
  9. Live, after the close: the target as an AMO at 16:01 for the next open
     (sent as NORMAL - Angel has no AMO variety), kept through the decision,
     cancelled (as NORMAL) before averaging down and at 15:14; rejected at the
     open -> a normal target; refused -> retried
"""
import copy
import os
import sys
from datetime import date, datetime
from types import SimpleNamespace

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from arb.config import CostModel                                # noqa: E402
from arb.instruments import IST                                  # noqa: E402
from btst import signal as S, stats                              # noqa: E402
from btst.broker import PaperBtstBroker                          # noqa: E402
from btst.contracts import find_option, tick_round               # noqa: E402
from btst.strategy import BtstStrategy                           # noqa: E402
from services.mongo import MongoStore                            # noqa: E402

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


# ── an in-memory MongoDB, enough of pymongo for MongoStore ───────────────────
def _get(doc, key):
    for part in key.split("."):                      # "recording.status" -> doc["recording"]["status"]
        doc = doc.get(part) if isinstance(doc, dict) else None
    return doc


def _match(doc, flt):
    for k, v in flt.items():
        val = _get(doc, k)
        if isinstance(v, dict):
            if "$in" in v and val not in v["$in"]:
                return False
            if "$nin" in v and val in v["$nin"]:
                return False
            if "$lte" in v and not (val is not None and val <= v["$lte"]):
                return False
            if "$gte" in v and not (val is not None and val >= v["$gte"]):
                return False
        elif val != v:
            return False
    return True


class _Cursor(list):
    def sort(self, key, direction=1):
        return _Cursor(sorted(self, key=lambda d: d.get(key) or "", reverse=direction < 0))

    def limit(self, n):
        return _Cursor(self[:n])


class _Coll:
    def __init__(self):
        self.docs = []

    def create_index(self, *a, **k):
        pass

    def insert_one(self, doc):
        self.docs.append(copy.deepcopy(doc))

    def find_one(self, flt, proj=None, sort=None):
        hits = [d for d in self.docs if _match(d, flt)]
        if sort:
            key, direction = sort[0]
            hits.sort(key=lambda d: d.get(key) or "", reverse=direction < 0)
        return copy.deepcopy(hits[0]) if hits else None

    def find(self, flt=None, proj=None):
        return _Cursor(copy.deepcopy(d) for d in self.docs if _match(d, flt or {}))

    def update_one(self, flt, upd, upsert=False):
        hit = next((d for d in self.docs if _match(d, flt)), None)
        if hit is None:
            if not upsert:
                return
            hit = dict(flt)
            self.docs.append(hit)
        for k, v in (upd.get("$set") or {}).items():
            hit[k] = copy.deepcopy(v)
        for k, v in (upd.get("$push") or {}).items():
            hit.setdefault(k, []).append(copy.deepcopy(v))


class _DB(dict):
    def __missing__(self, k):
        self[k] = _Coll()
        return self[k]


class _Client(dict):
    def __missing__(self, k):
        self[k] = _DB()
        return self[k]


# ── the scripted world ───────────────────────────────────────────────────────
SAMPLE = """#BTST TRADE ☄️☄️
NIFTY 22800 Call Buy 105++

🕯 Target   130   160   200+

Disclaimer - Only for Educational Purposes"""

MASTER = [
    {"name": "NIFTY", "instrumenttype": "OPTIDX", "symbol": "NIFTY22OCT2622800CE", "token": "1",
     "strike": "2280000.000000", "expiry": "22OCT2026", "lotsize": "65", "exch_seg": "NFO", "tick_size": "5.000000"},
    {"name": "NIFTY", "instrumenttype": "OPTIDX", "symbol": "NIFTY27OCT2622800CE", "token": "2",
     "strike": "2280000.000000", "expiry": "27OCT2026", "lotsize": "65", "exch_seg": "NFO", "tick_size": "5.000000"},
    {"name": "NIFTY", "instrumenttype": "OPTIDX", "symbol": "NIFTY03NOV2622800CE", "token": "3",
     "strike": "2280000.000000", "expiry": "03NOV2026", "lotsize": "65", "exch_seg": "NFO", "tick_size": "5.000000"},
    {"name": "NIFTY", "instrumenttype": "OPTIDX", "symbol": "NIFTY27OCT2622800PE", "token": "4",
     "strike": "2280000.000000", "expiry": "27OCT2026", "lotsize": "65", "exch_seg": "NFO", "tick_size": "5.000000"},
    {"name": "SENSEX", "instrumenttype": "OPTIDX", "symbol": "SENSEX29OCT2673000PE", "token": "9",
     "strike": "7300000.000000", "expiry": "29OCT2026", "lotsize": "20", "exch_seg": "BFO", "tick_size": "5.000000"},
]


class Model:
    def __init__(self, answer=None, boom=None):
        self.answer, self.boom, self.calls = answer, boom, 0

    def query_json(self, prompt, **k):
        self.calls += 1
        if self.boom:
            raise self.boom
        return dict(self.answer), {"model": "test", "elapsed_s": 0.1, "cost_usd": 0}


GOOD = {"is_btst_signal": True, "indices": "NIFTY", "strike_price": 22800, "side": "CE", "price": 105,
        "reason": "btst call"}

CLOCK = {"t": datetime(2026, 10, 22, 15, 16, 0, tzinfo=IST)}
PRICE = {"ltp": 105.0}


def at(y, mo, d, h, mi, s=0):
    CLOCK["t"] = datetime(y, mo, d, h, mi, s, tzinfo=IST)


# Sections 1-25 were written for the first top-up at -25% with the target cut 25%; they keep
# those as settings (both still are). Section 26 checks -30% with no cut (20 Nov - 7 Dec 2026, still
# a setting); section 31 the shipped rule: -30%, the target cut 25%, then trailing (owner, 7 Dec 2026).
OLD_TOPUP = {"topup_first_loss_pct": 25.0, "target_cut_pct": 25.0}
# The expiry hedge (owner, 26 Nov 2026) has its own section (29); the desks before it run without it.
NO_HEDGE = {"hedge_enabled": False}


def desk(model=None, cfg=None):
    store = MongoStore(client=_Client(), db_name="t")
    broker = PaperBtstBroker(lambda c: PRICE["ltp"], funds=1e9, log=lambda *_: None, today=lambda: CLOCK["t"].date())
    conf = {"lots": 1, "scan_start": "15:15", "scan_end": "15:30", "decide_at": "09:15:30", "exit_at": "15:14",
            "target_mult": {"default": 2.0, "SENSEX": 3.0}, "avg_down_loss_pct": 20.0, "avg_target_pct": 10.0,
            "markers": ["BTST", "Disclaimer"], "ai_fallback_regex": True, "ltp_poll_sec": 0, "trail_modify_gap_sec": 0,
            "gift_target_enabled": False, **OLD_TOPUP, **NO_HEDGE}
    conf.update(cfg or {})
    logs, sent = [], []
    st = BtstStrategy(conf, store, broker, lambda: MASTER, model or Model(GOOD), "test_channel",
                      log=logs.append, now=lambda: CLOCK["t"],
                      notifier=SimpleNamespace(send=sent.append), cost_model=CostModel.load())
    return st, store, broker, logs, sent


def msg(i, text, h, mi, day=22):
    return SimpleNamespace(id=i, raw_text=text, text=text, date=datetime(2026, 10, day, h, mi, tzinfo=IST))


# ═════════════════════════════════════════════════════════════════════════════
section("1. Reading a message")
r = S.parse(SAMPLE, llm=Model(GOOD))
check("the owner's sample: a signal, read by the model and agreeing with the strict read",
      r["is_signal"] and r["parsed_by"] == "ai"
      and r["signal"] == {"indices": "NIFTY", "strike_price": 22800.0, "side": "CE", "price": 105.0}, str(r["signal"]))
check("the strict read alone gets the same", S.strict_read(SAMPLE) ==
      {"indices": "NIFTY", "strike_price": 22800.0, "side": "CE", "price": 105.0})
m = Model(GOOD)
r = S.parse("Market update: NIFTY looks strong today", llm=m)
check("no BTST + Disclaimer markers: not a signal, the model is never asked", not r["is_signal"] and m.calls == 0)
WANT = {"indices": "NIFTY", "strike_price": 22800.0, "side": "CE", "price": 105.0}
r = S.parse(SAMPLE, llm=Model(dict(GOOD, strike_price=22900)))
check("the model's strike is not in the message: its answer is dropped, the template read stands in",
      r["is_signal"] and r["parsed_by"] == "template" and r["signal"] == WANT and "22900" in r["reason"], r["reason"])
r = S.parse(SAMPLE, llm=Model(dict(GOOD, price=130)))
check("the model took a target (130) for the buy price: the template's price after 'Buy' (105) is used",
      r["is_signal"] and r["parsed_by"] == "template" and r["signal"]["price"] == 105.0 and "disagree" in r["reason"],
      r["reason"][:100])
r = S.parse(SAMPLE, llm=Model(dict(GOOD, is_btst_signal=False, reason="a result post")))
check("the model says 'not a signal' to the exact signal template: the template read stands in",
      r["is_signal"] and r["parsed_by"] == "template" and r["signal"] == WANT, r["reason"][:100])
post = "BTST Also hit 125++ High 🎯\nNifty 22850 Call hit\nDisclaimer - Only for Educational Purposes"
r = S.parse(post, llm=Model(dict(GOOD, is_btst_signal=False, reason="a result post")))
check("...but a results post is not a signal when the model says so", not r["is_signal"]
      and "not a signal" in r["reason"])
r = S.parse(SAMPLE, llm=Model(boom=RuntimeError("429 quota")))
check("the model down (error, quota, timeout): the template read stands in",
      r["is_signal"] and r["parsed_by"] == "template" and r["signal"] == WANT, r["reason"][:80])
for bad in (None, "NIFTY 22800 CE", ["x"], {"indices": "NIFTY"}, {"is_btst_signal": "yes"}):
    r = S.parse(SAMPLE, llm=Model(bad))
    if not (r["is_signal"] and r["parsed_by"] == "template" and r["signal"] == WANT):
        break
check("the model answers something that is not the JSON asked for (None, text, a list, missing keys): "
      "the template read stands in, and parse never raises", r["is_signal"] and r["parsed_by"] == "template",
      f"{bad!r}: {r['reason'][:90]}")
r = S.parse(SAMPLE, llm=None)
check("no model configured: the template read", r["is_signal"] and r["parsed_by"] == "template")
loose = "BTST view\nNIFTY 22800 CE 105\nDisclaimer"
r = S.parse(loose, llm=Model(boom=RuntimeError("timeout")))
check("not the template but one clean line, and the model down: the strict read stands in",
      r["is_signal"] and r["parsed_by"] == "regex" and r["signal"]["price"] == 105.0, r["reason"][:80])
r = S.parse(loose, llm=Model(dict(GOOD, is_btst_signal=False, reason="a view, not a trade")))
check("...but with no template the model's 'not a signal' stands", not r["is_signal"])
r = S.parse(loose, llm=Model(dict(GOOD, price=22800)))
check("...and a disagreement with no template is no trade", not r["is_signal"] and "disagree" in r["reason"])
r = S.parse(SAMPLE, llm=Model(boom=RuntimeError("429 quota")), ai_fallback_regex=False)
check("...unless ai_fallback_regex is off", not r["is_signal"])
r = S.parse(SAMPLE, llm=Model(dict(GOOD, price=130)), ai_fallback_regex=False)
check("...(off: a disagreement is no trade)", not r["is_signal"])


class ChainModel:
    """Answers as `answers[model_name]`: an exception raises, a dict answers."""
    def __init__(self, answers):
        self.answers, self.asked = answers, []

    def query_json(self, prompt, model_name=None, **k):
        self.asked.append(model_name)
        a = self.answers.get(model_name)
        if isinstance(a, Exception):
            raise a
        return dict(a), {"model": model_name, "elapsed_s": 0.1, "cost_usd": 0}


cm = ChainModel({"new-flash": RuntimeError("503 UNAVAILABLE"), "old-flash": GOOD})
r = S.parse(SAMPLE, llm=cm, model=["new-flash", "old-flash"], ai_fallback_regex=False)
check("the models in turn (30 Nov 2026): the first down (503), the next reads the signal",
      r["is_signal"] and r["parsed_by"] == "ai" and cm.asked == ["new-flash", "old-flash"]
      and r["ai"]["meta"]["model"] == "old-flash" and "new-flash: RuntimeError" in r["ai"]["failed_first"][0],
      f"{cm.asked} {r['reason'][:80]}")
cm = ChainModel({"new-flash": GOOD, "old-flash": RuntimeError("never asked")})
r = S.parse(SAMPLE, llm=cm, model=["new-flash", "old-flash"])
check("...the first answers: the next is never asked", r["parsed_by"] == "ai" and cm.asked == ["new-flash"]
      and "failed_first" not in r["ai"])
cm = ChainModel({"new-flash": RuntimeError("503"), "old-flash": RuntimeError("504 DEADLINE_EXCEEDED")})
r = S.parse(SAMPLE, llm=cm, model=["new-flash", "old-flash"])
check("...all of them down: the template read stands in, both errors kept",
      r["is_signal"] and r["parsed_by"] == "template" and cm.asked == ["new-flash", "old-flash"]
      and "new-flash: RuntimeError: 503" in r["ai"]["error"] and "old-flash: RuntimeError: 504" in r["ai"]["error"],
      r["reason"][:120])
cm = ChainModel({None: GOOD})
r = S.parse(SAMPLE, llm=cm, model=None)
check("...no model named: the client's own model, asked once", r["parsed_by"] == "ai" and cm.asked == [None])
import json as _json
cfg_ai = _json.load(open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "config", "btst.json")))
check("config: gemini-3.8-flash first, gemini-3-flash-preview after it, 12 s a call, no retry",
      cfg_ai["ai_model"] == "gemini-3.8-flash" and cfg_ai["ai_fallback_models"] == ["gemini-3-flash-preview"]
      and cfg_ai["ai_timeout_sec"] == 12 and cfg_ai["ai_max_retries"] == 0)

REAL = [
    ('2026-05-15 15:23:46', '#BTST TRADE ☄️☄️\nNIFTY 23600 Put Buy 145++\n\n🕯 Target\xa0\xa0 170\xa0\xa0 200\xa0\xa0\xa0230+\n\nDisclaimer - Only for Educational Purposes'),
    ('2026-05-18 15:26:31', '#BTST TRADE ☄️☄️\nNIFTY 23650 Call Buy 95++\n\n🕯 Target\xa0\xa0 115\xa0\xa0 140\xa0\xa0\xa0175+\n\nDisclaimer - Only for Educational Purposes'),
    ('2026-05-19 15:22:26', '#BTST TRADE ☄️☄️\nSENSEX 75200 Put Buy 465++\n\n🕯 Target\xa0\xa0 500\xa0\xa0 540\xa0\xa0\xa0580+\n\nDisclaimer - Only for Educational Purposes'),
    ('2026-05-20 15:27:54', '#BTST TRADE ☄️☄️\nSensex 75400 Put Buy 330++\n\n🕯 Target\xa0\xa0 365\xa0\xa0 405\xa0\xa0\xa0445+\n\nDisclaimer - Only for Educational Purposes'),
    ('2026-05-21 15:26:29', '#BTST TRADE ☄️☄️\nNifty 23650 Call Buy 160++\n\n🕯 Target\xa0\xa0 185\xa0\xa0 220\xa0\xa0\xa0260+\n\nDisclaimer - Only for Educational Purposes'),
    ('2026-05-22 15:19:39', '#BTST TRADE ☄️☄️\nNifty 23750 Put Buy 140++\n\n🕯 Target\xa0\xa0 165\xa0\xa0 195\xa0\xa0\xa0230+\n\nDisclaimer - Only for Educational Purposes'),
    ('2026-10-12 15:35:46', '#BTST TRADE ☄️☄️\nNIFTY 22350 Put Buy 82++\n\n🕯 Target\xa0\xa0 105  \xa0135\xa0  166+\n\nDisclaimer - Only for Educational Purposes'),
    ('2026-10-13 15:33:00', '#BTST TRADE ☄️☄️\nSENSEX 73000 CALL Buy 475++\n\n🕯 Target\xa0\xa0 505  \xa0540\xa0  580+\n\nDisclaimer - Only for Educational Purposes'),
    ('2026-10-14 15:35:03', '#BTST TRADE ☄️☄️\nNIFTY 22600 PUT Buy 125++\n\n🕯 Target\xa0\xa0 150  \xa0180\xa0  215+\n\nDisclaimer - Only for Educational Purposes'),
    ('2026-10-15 15:38:10', '#BTST TRADE ☄️☄️\nNIFTY 22950 CALL Buy 115++\n\n🕯 Target\xa0\xa0 140  \xa0170\xa0  200+\n\nDisclaimer - Only for Educational Purposes'),
    ('2026-10-16 15:39:13', '#BTST TRADE ☄️☄️\nSENSEX 74800 CALL Buy 365++\n\n🕯 Target\xa0\xa0 405  \xa0440\xa0  480+\n\nDisclaimer - Only for Educational Purposes'),
    ('2026-10-19 15:37:05', '#BTST TRADE ☄️☄️\nSENSEX 73800 Put Buy 350++\n\n🕯 Target\xa0\xa0 380  \xa0420\xa0  460+\n\nDisclaimer - Only for Educational Purposes'),
    ('2026-10-21 15:37:17', '#BTST TRADE ☄️☄️\nNIFTY 22850 CALL Buy 115++\n\n🕯 Target\xa0\xa0 140\xa0 \xa0170\xa0\xa0 200+\n\nDisclaimer - Only for Educational Purposes'),
    ('2026-10-22 15:38:35', '#BTST TRADE ☄️☄️\nNIFTY 22800 Call Buy 105++\n\n🕯 Target\xa0\xa0 130  \xa0160\xa0  200+\n\nDisclaimer - Only for Educational Purposes'),
]

reads = [(at, S.template_read(t), S.parse(t, llm=Model(boom=RuntimeError("down")))) for at, t in REAL]
check(f"all {len(REAL)} real signals from the channel (May - Oct 2026) read by the template, model down",
      all(tr and p["is_signal"] and p["signal"] == tr for _, tr, p in reads),
      next((f"{at}: {p['reason']}" for at, tr, p in reads if not (tr and p["is_signal"])), ""))
check("...e.g. 15 May: NIFTY 23600 PE @ 145; 19 May: SENSEX 75200 PE @ 465; 13 Oct: SENSEX 73000 CE @ 475",
      reads[0][1] == {"indices": "NIFTY", "strike_price": 23600.0, "side": "PE", "price": 145.0}
      and reads[2][1] == {"indices": "SENSEX", "strike_price": 75200.0, "side": "PE", "price": 465.0}
      and reads[7][1] == {"indices": "SENSEX", "strike_price": 73000.0, "side": "CE", "price": 475.0})
VARIANTS = {
    "NIFTY INTRADAY Level\nLevel for Upside\n22850 CallBuy Above-   100++":
        {"indices": "NIFTY", "strike_price": 22850.0, "side": "CE", "price": 100.0},
    "#BTST TRADE\nBANK NIFTY 51,000 PE Buy @ 320++\nTarget 360\nDisclaimer":
        {"indices": "BANKNIFTY", "strike_price": 51000.0, "side": "PE", "price": 320.0},
    "#BTST TRADE\nNIFTY 50 22800 CE 28 OCT Buy 105++\nTarget 130\nDisclaimer":
        {"indices": "NIFTY", "strike_price": 22800.0, "side": "CE", "price": 105.0},
    "#BTST TRADE ☄️\nNifty 📌 22800 📌 Call Buy 105.5++\nTarget 130\nDisclaimer":
        {"indices": "NIFTY", "strike_price": 22800.0, "side": "CE", "price": 105.5},
    "#BTST TRADE\nFIN NIFTY 23500 Put Buy 90\nTarget 120\nDisclaimer":
        {"indices": "FINNIFTY", "strike_price": 23500.0, "side": "PE", "price": 90.0},
}
bad = {t: S.strict_read(t) for t, want in VARIANTS.items() if S.strict_read(t) != want}
check("variants read: 'CallBuy' with the index a line above, BANK NIFTY, 51,000, NIFTY 50, a date before 'Buy', "
      "emojis between, FIN NIFTY", not bad, str(bad))
NOT = ["Jay Shree Ram Trader's\nDisclaimer-\nBTST is always Risky, So Trade with less Quantity",
       "Nifty 22850 Call hit 🎯", "BTST Also hit 125++ High / 10 Point Profit", "✅💰 READY FOR BTST TRADE 🍾",
       "😀1ST TRADE - (BTST) 22800 CE / 75 POINT X 130 QTY"]
check("the channel's other posts do not read as the template (disclaimer, results, 'READY FOR BTST TRADE')",
      not any(S.template_read(t) for t in NOT), str([t for t in NOT if S.template_read(t)]))
put = SAMPLE.replace("NIFTY 22800 Call Buy 105", "SENSEX 73000 PUT buy 210")
check("PUT on SENSEX reads too", S.strict_read(put) ==
      {"indices": "SENSEX", "strike_price": 73000.0, "side": "PE", "price": 210.0})

section("1b. The scan runs to 15:40; a signal after the 15:30 close is saved, not traded")
at(2026, 10, 22, 15, 35, 50)
PRICE["ltp"] = 106.0
stL2, storeL2, brokerL2, logsL2, sentL2 = desk(cfg={"scan_end": "15:40", "market_close": "15:30"})
stL2.on_message(msg(50, SAMPLE, 15, 35))
stL2.step()
jL2 = storeL2.recent_jobs()
check("a signal posted 15:35 (scan to 15:40) is read and saved as a signal",
      storeL2.message_seen("test_channel", 50) and storeL2.recent_messages(5)[0]["is_signal"])
check("...but not traded: the day's job is 'rejected - after the market closed', nothing bought, Telegram told",
      len(jL2) == 1 and jL2[0]["status"] == "rejected" and "after the market closed" in jL2[0]["reject_reason"]
      and brokerL2.n == 0 and not storeL2.open_job() and any("NOT traded" in x for x in sentL2),
      str(jL2[:1] and jL2[0].get("reject_reason")))
at(2026, 10, 22, 15, 41)
stL2.on_message(msg(51, SAMPLE.replace("22800", "22900"), 15, 41))
stL2.step()
check("a message at 15:41 is not read; no 'no signal' day recorded (the day has its job)",
      not storeL2.message_seen("test_channel", 51) and not storeL2.day_recorded("2026-10-22"))

at(2026, 10, 22, 15, 36, 20)
stL3, storeL3, brokerL3, _, _ = desk(cfg={"scan_end": "16:00", "market_close": "15:45"})
stL3.on_message(msg(52, SAMPLE, 15, 36))
stL3.step()
jL3 = storeL3.open_job()
check("orders until 15:45 (the new hours): a signal at 15:36 is BOUGHT", jL3 and jL3["status"] == "open"
      and brokerL3.n >= 1, str(storeL3.recent_jobs()[:1] and storeL3.recent_jobs()[0].get("reject_reason")))
at(2026, 10, 22, 15, 44)
PRICE["ltp"] = 215.0
stL3.step()
check("...and its target is still watched until 15:45 (filled at 15:44)",
      storeL3.recent_jobs()[0]["status"] == "closed" and storeL3.recent_jobs()[0]["result"]["exit_reason"] == "target")
PRICE["ltp"] = 106.0
at(2026, 10, 22, 15, 46)
stL4, storeL4, brokerL4, _, sentL4 = desk(cfg={"scan_end": "16:00", "market_close": "15:45"})
stL4.on_message(msg(53, SAMPLE, 15, 45))
stL4.step()
check("a signal read at 15:46 is saved, not traded", storeL4.recent_jobs()[0]["status"] == "rejected"
      and brokerL4.n == 0 and "15:45" in storeL4.recent_jobs()[0]["reject_reason"])

section("2. The contract")
c = find_option(MASTER, "NIFTY", 22800, "CE", date(2026, 10, 22))
check("the nearest expiry AFTER today (today's 22 Oct contract settles tonight)",
      c and c["symbol"] == "NIFTY27OCT2622800CE" and c["exchange"] == "NFO" and c["lot_size"] == 65 and c["tick"] == 0.05,
      str(c))
s = find_option(MASTER, "SENSEX", 73000, "PE", date(2026, 10, 22))
check("SENSEX trades on BFO", s and s["exchange"] == "BFO" and s["lot_size"] == 20)
check("no such strike: None", find_option(MASTER, "NIFTY", 99999, "CE", date(2026, 10, 22)) is None)
check("a target on the tick, rounded up", tick_round(81.6667 * 1.1, 0.05) == 89.85)

section("3. The day: 15:15-15:30, one BTST a day")
at(2026, 10, 22, 15, 16)
PRICE["ltp"] = 106.0
st, store, broker, logs, sent = desk()
st.on_message(msg(1, SAMPLE, 15, 10))
st.on_message(msg(2, "BTST chat\nDisclaimer", 15, 16))
st.step()
check("a message posted before 15:15 is not read; one in the window is (and saved)",
      not store.message_seen("test_channel", 1) and store.message_seen("test_channel", 2) and not store.open_job())
st.on_message(msg(3, SAMPLE, 15, 16))
st.step()
j = store.open_job()
check("the signal at 15:16: BOUGHT one lot at market (paper fill at the LTP)",
      j and j["status"] == "open" and j["position"]["qty"] == 65 and j["position"]["avg_price"] == 106.0
      and j["contract"]["symbol"] == "NIFTY27OCT2622800CE", str((j or {}).get("position")))
check("...target 2 x the signal's price (210), a limit sell for the whole position",
      j["target_price"] == 210.0 and j["target_order"]["price_sent"] == 210.0 and j["target_order"]["qty"] == 65)
check("...buy and target orders, the message and the signal saved under the job id",
      [o["kind"] for o in j["orders"]] == ["buy", "target"] and j["message"]["msg_id"] == 3
      and j["signal"]["parsed_by"] == "ai" and j["job_id"].startswith("BTST-"))
check("...and Telegram told", any("BOUGHT" in x for x in sent))
st.on_message(msg(4, SAMPLE, 15, 20))
st.step()
check("a second signal the same day is ignored (one BTST a day)",
      len(store.recent_jobs()) == 1 and any("one BTST a day" in x for x in logs))
st.on_message(msg(5, SAMPLE, 15, 31))
st.step()
check("a message at 15:31 is not read", not store.message_seen("test_channel", 5))
logs3 = list(logs)                                               # section 7 reads the day's log

section("4a. Next day, up at the open: target held, hit")
at(2026, 10, 23, 9, 15, 40)
PRICE["ltp"] = 120.0
st.step()
j = store.open_job()
check("opened +13%: scenario hold, target stays 210, placed again for the day",
      j["decision"]["scenario"] == "hold" and j["target_price"] == 210.0
      and j["orders"][-1]["kind"] == "target_day2", str(j.get("decision")))
at(2026, 10, 23, 11, 0)
PRICE["ltp"] = 211.0
st.step()
done = store.get_job(j["job_id"])
r = done.get("result") or {}
check("the target fills: CLOSED at 210, target_hit, net = gross - exact charges",
      done["status"] == "closed" and r["exit_price"] == 210.0 and r["target_hit"]
      and abs(r["gross_pnl"] - (210 - 106) * 65) < 1e-6 and r["charges"] > 0
      and abs(r["net_pnl"] - (r["gross_pnl"] - r["charges"])) < 0.02, str(r)[:160])
check("...with the metrics: % of invested, slippage vs the signal, MFE, held hours, scenario",
      abs(r["pnl_pct"] - 100 * r["net_pnl"] / (106 * 65)) < 0.01 and r["entry_slippage_pct"] == round(100 / 105, 2)
      and r["max_ltp"] == 211.0 and r["scenario"] == "hold" and r["held_hours"] > 17, str(r)[:200])

section("4b. Next day, down 10%: held, out at 15:14")
at(2026, 10, 22, 15, 17)
PRICE["ltp"] = 100.0
st, store, broker, logs, sent = desk()
st.on_message(msg(10, SAMPLE, 15, 17))
st.step()
at(2026, 10, 23, 9, 15, 40)
PRICE["ltp"] = 90.0
st.step()
j = store.open_job()
check("opened -10% (above -25%): no top-up, the target stays 210", j["decision"]["scenario"] == "hold"
      and j["target_price"] == 210.0 and not j.get("topups"), str(j.get("decision")))
at(2026, 10, 23, 15, 14, 2)
PRICE["ltp"] = 95.0
st.step()
done = store.get_job(j["job_id"])
r = done.get("result") or {}
check("15:14: target cancelled, sold at market (95), CLOSED time_exit with a loss",
      done["status"] == "closed" and r["exit_reason"] == "time_exit" and r["exit_price"] == 95.0
      and r["net_pnl"] < 0 and [o["kind"] for o in done["orders"]][-2:] == ["target_cancel", "exit"], str(r)[:120])

section("4c. Next day, live: -25% -> +50%, target cut 25%, trailing; -50% -> +50% more, target average + 10%")
at(2026, 10, 22, 15, 18)
PRICE["ltp"] = 105.0
st, store, broker, logs, sent = desk()
st.on_message(msg(20, SAMPLE, 15, 18))
st.step()
at(2026, 10, 23, 9, 15, 5)
PRICE["ltp"] = 95.0
st.step()
j = store.open_job()
check("the open at 95 (-9.5% vs the buy 105): no top-up yet, the target 210 back in for the day",
      j["decision"]["scenario"] == "hold" and j["target_price"] == 210.0 and not j.get("topups"), str(j.get("decision")))
at(2026, 10, 23, 10, 0)
PRICE["ltp"] = 78.0
st.step()
j = store.open_job()
check("10:00 at 78 (-25.7%): +50% of Rs 6,825 -> 1 lot (65 @ 78); average 91.50; target 210 -> 157.50 (cut 25%); "
      "trailing from 78, floor 91.50 + 10% = 100.65",
      j["topped_pct"] == 50 and j["position"]["qty"] == 130 and j["position"]["avg_price"] == 91.5
      and j["target_price"] == 157.5 and j["trail"]["active"] and j["trail"]["ref"] == 78.0
      and j["trail"]["floor"] == 100.65 and j["decision"]["scenario"] == "topup_50",
      str({k: j.get(k) for k in ("topped_pct", "target_price", "trail")})[:200])
at(2026, 10, 23, 10, 30)
PRICE["ltp"] = 75.5
st.step()
check("...75.50, 2.5 points under that buy: the target 2 points lower, 155.50",
      store.open_job()["target_price"] == 155.5)
at(2026, 10, 23, 11, 0)
PRICE["ltp"] = 52.0
st.step()
j = store.open_job()
avg = round((6825 + 5070 + 3380) / 195, 2)
check(f"11:00 at 52 (-50.5%): the other 50% -> 1 lot (65 @ 52); 195 qty, average {avg}; target = average + 10% "
      f"= {tick_round(avg * 1.1)}; trailing ends",
      j["topped_pct"] == 100 and j["position"]["qty"] == 195 and j["position"]["avg_price"] == avg
      and j["target_price"] == tick_round(avg * 1.1) and not j["trail"]["active"] and len(j["topups"]) == 2
      and j["decision"]["scenario"] == "topup_100", str({k: j.get(k) for k in ("topped_pct", "target_price")}))
u2 = j["topups"][1]
check("each top-up saved with its before -> after: qty 130 -> 195, average 91.50 -> %.2f, target 155.50 -> %.2f, "
      "the floor, the loss and the order" % (avg, tick_round(avg * 1.1)),
      u2["qty_before"] == 130 and u2["qty_after"] == 195 and u2["avg_before"] == 91.5 and u2["avg_after"] == avg
      and u2["target_before"] == 155.5 and u2["target_after"] == tick_round(avg * 1.1) and u2["loss_pct"] > 50
      and u2["step"] == "second" and u2["order_id"] and j["topups"][0]["target_before"] == 210.0, str(u2))
at(2026, 10, 23, 11, 5)
PRICE["ltp"] = 40.0
st.step()
check("...no third top-up (100% is the most)", len(store.open_job()["topups"]) == 2)
at(2026, 10, 23, 13, 0)
PRICE["ltp"] = 87.0
st.step()
done = store.get_job(j["job_id"])
r = done.get("result") or {}
check("the target fills: CLOSED in profit on 195 qty, with the top-ups in the metrics",
      done["status"] == "closed" and r["target_hit"] and r["averaged"] and r["qty"] == 195 and r["net_pnl"] > 0
      and r["topped_pct"] == 100 and r["topups"] == 2, str(r)[:160])
check("a 1-lot trade: x + 10% is less than a lot at 78 (Rs 3,754 vs Rs 5,070) - 1 lot all the same (at least 1)",
      [u["qty"] for u in done["topups"]] == [65, 65])

section("4c2. Top-up size: the most lots within x + 10% (x = that % of the first amount), at least 1")
at(2026, 10, 22, 15, 18)
PRICE["ltp"] = 100.0
st, store, broker, logs, sent = desk(cfg={"lots": 4, "topup_tolerance_pct": 10})
st.on_message(msg(21, SAMPLE, 15, 18))
st.step()
at(2026, 10, 23, 9, 15, 5)
PRICE["ltp"] = 95.0
st.step()
at(2026, 10, 23, 10, 0)
PRICE["ltp"] = 75.0
st.step()
j = store.open_job()
check("4 lots (260 @ 100 = Rs 26,000); at 75: x = Rs 13,000, within Rs 14,300 -> 2 lots (Rs 9,750), not 3 (Rs 14,625)",
      j["position"]["entry_qty"] == 260 and [u["qty"] for u in j["topups"]] == [130],
      str([(u["qty"], u["price"]) for u in j.get("topups") or []]))
check("...the log gives the amount and the most it may cost",
      any("top up 50% of Rs 26,000 = Rs 13,000 -> 2 lot(s) = 130 qty" in x and "within Rs 14,300, at least 1" in x
          for x in logs))
at(2026, 10, 23, 11, 0)
PRICE["ltp"] = 50.0
st.step()
check("at 50: the other 50%, x = Rs 13,000 within Rs 14,300 -> 4 lots (Rs 13,000)",
      [u["qty"] for u in store.open_job()["topups"]] == [130, 260])
at(2026, 10, 22, 15, 18)
PRICE["ltp"] = 100.0
st, store, broker, logs, sent = desk(cfg={"lots": 4, "topup_tolerance_pct": 10})
st.on_message(msg(22, SAMPLE, 15, 18))
st.step()
at(2026, 10, 23, 9, 15, 5)
PRICE["ltp"] = 48.0
st.step()
check("opens at 48 (-52%): 100% at once, x = Rs 26,000 within Rs 28,600 -> 9 lots (Rs 28,080), not the nearest 8",
      [u["qty"] for u in store.open_job()["topups"]] == [585], str(store.open_job().get("topups")))

at(2026, 10, 22, 15, 18)
PRICE["ltp"] = 105.0
st, store, broker, logs, sent = desk()
st.on_message(msg(21, SAMPLE, 15, 18))
st.step()
at(2026, 10, 23, 9, 15, 5)
PRICE["ltp"] = 50.0
st.step()
j = store.open_job()
avg = round((6825 + 6500) / 195, 2)
check(f"a gap-down open at 50 (-52%): 100% at once -> 2 lots (130 @ 50, the most within Rs 7,508 (Rs 6,825 + 10%)); average {avg}; "
      f"target = average + 10% = {tick_round(avg * 1.1)}; no trailing",
      j["topped_pct"] == 100 and j["position"]["qty"] == 195 and j["target_price"] == tick_round(avg * 1.1)
      and not j.get("trail") and j["topups"][0]["step"] == "full", str({k: j.get(k) for k in ("topped_pct", "target_price")}))

section("4c3. Opened above -25%: the other 50% as a LIMIT BUY at -53%, not the -50% buy (paper)")
LIM = {"lots": 4, "topup_tolerance_pct": 10, "limit_topup_loss_pct": 53}


def lim_day(n, open_px):
    at(2026, 10, 22, 15, 18)
    PRICE["ltp"] = 100.0
    s_, st_, b_, lg_, sent_ = desk(cfg=LIM)
    s_.on_message(msg(n, SAMPLE, 15, 18))
    s_.step()
    at(2026, 10, 23, 9, 15, 5)
    PRICE["ltp"] = open_px
    s_.step()
    return s_, st_, b_, lg_, sent_


st, store, broker, logs, sent = lim_day(23, 95.0)
j = store.open_job()
lt = j.get("limit_topup") or {}
check("opened at 95 (-5%): a LIMIT BUY at 47.00 (-53%) for the other 50% - Rs 13,000, the most lots within "
      "Rs 14,300 at 47 = 4 lots (260); nothing bought at market",
      lt.get("ok") and lt["price"] == 47.0 and lt["qty"] == 260 and not j.get("topups")
      and broker.orders[lt["order_id"]]["side"] == "BUY" and broker.orders[lt["order_id"]]["status"] == "open", str(lt))
check("...said on Telegram", any("LIMIT BUY" in x and "47.00" in x for x in sent))
b2 = PaperBtstBroker(lambda c: PRICE["ltp"], log=lambda *_: None, today=lambda: CLOCK["t"].date())
b2.adopt(j)
check("...a restart (paper) takes the limit buy back with the target",
      b2.orders.get(lt["order_id"], {}).get("side") == "BUY" and b2.orders[lt["order_id"]]["price"] == 47.0
      and b2.orders[lt["order_id"]]["status"] == "open")
at(2026, 10, 23, 10, 0)
PRICE["ltp"] = 75.0
st.step()
j = store.open_job()
check("75 (-25%): the first 50% at market as before (2 lots), target cut 25%, trailing; the limit buy still resting",
      [u["step"] for u in j["topups"]] == ["first"] and j["topups"][0]["qty"] == 130 and j["trail"]["active"]
      and broker.orders[lt["order_id"]]["status"] == "open")
at(2026, 10, 23, 10, 30)
PRICE["ltp"] = 50.0
st.step()
j = store.open_job()
check("50 (-50%): no market buy - the -50% buy is skipped, the limit buy at 47 stands for it",
      len(j["topups"]) == 1 and j["position"]["qty"] == 390)
at(2026, 10, 23, 11, 0)
PRICE["ltp"] = 47.0
st.step()
j = store.open_job()
u = j["topups"][-1]
avgL = round((26000 + 9750 + 260 * 47) / 650, 2)
check(f"47: the limit buy fills - +260 @ 47; 650 qty, average {avgL}; the target NOT reset: it stays 132.50 "
      f"(trailed from 157.50) and trails on, its floor now the average + 10% = {tick_round(avgL * 1.1)}; 100% added",
      u["step"] == "limit" and u["qty"] == 260 and u["price"] == 47.0 and j["position"]["qty"] == 650
      and j["position"]["avg_price"] == avgL and j["target_price"] == 132.5 and j["trail"]["active"]
      and j["trail"]["floor"] == tick_round(avgL * 1.1) and j["topped_pct"] == 100
      and j["decision"]["scenario"] == "topup_limit" and j["limit_topup"]["booked"] == 260,
      str({k: j.get(k) for k in ("target_price", "topped_pct", "trail")})[:300])
check("...one target for the whole 650 resting, at 132.50", [(o["qty"], o["price"]) for o in broker.orders.values()
                                                             if o["side"] == "SELL" and o["status"] == "open"] == [(650, 132.5)])
at(2026, 10, 23, 11, 30)
PRICE["ltp"] = 40.0
st.step()
j = store.open_job()
check("...40: trailing on, 1 point per point below the first top-up's 75 - 157.50 - 35 = 122.50; no more buys",
      j["target_price"] == 122.5 and len(j["topups"]) == 2, str(j["target_price"]))

st, store, broker, logs, sent = lim_day(27, 75.0)
j = store.open_job()
check("opened at 75, exactly -25%: the limit buy at 47 goes in, and the first 50% at once",
      (j.get("limit_topup") or {}).get("ok") and [u["step"] for u in j["topups"]] == ["first"])
st, store, broker, logs, sent = lim_day(28, 45.0)
j = store.open_job()
check("opened at 45 (-55%): the rules as before - no limit buy, 100% at once, target = average + 10%",
      not j.get("limit_topup") and [u["step"] for u in j["topups"]] == ["full"]
      and j["target_price"] == tick_round(j["position"]["avg_price"] * 1.1) and not (j.get("trail") or {}).get("active"))

st, store, broker, logs, sent = lim_day(24, 70.0)
j = store.open_job()
check("opened at 70 (-30%): no limit buy - as before, 50% at once", not j.get("limit_topup")
      and [u["step"] for u in j["topups"]] == ["first"])
at(2026, 10, 23, 10, 0)
PRICE["ltp"] = 50.0
st.step()
check("...and the other 50% at market at 50 (-50%)", [u["step"] for u in store.open_job()["topups"]] == ["first", "second"])

st, store, broker, logs, sent = lim_day(25, 95.0)
ltC = store.open_job()["limit_topup"]
at(2026, 10, 23, 15, 14, 5)
PRICE["ltp"] = 90.0
st.step()
done = store.recent_jobs(1)[0]
check("15:14 with the limit buy resting: it is cancelled, then the 260 sold at market",
      done["status"] == "closed" and done["result"]["exit_reason"] == "time_exit" and done["result"]["qty"] == 260
      and broker.orders[ltC["order_id"]]["status"] == "cancelled" and broker.net_qty(done["contract"]) == 0
      and [o["kind"] for o in done["orders"]].index("limit_topup_cancel") < [o["kind"] for o in done["orders"]].index("exit"))

st, store, broker, logs, sent = lim_day(26, 120.0)
ltD = store.open_job()["limit_topup"]
at(2026, 10, 23, 11, 0)
PRICE["ltp"] = 215.0
st.step()
done = store.recent_jobs(1)[0]
check("the target fills with the limit buy resting: closed as a target hit, the limit buy cancelled, nothing left over",
      done["status"] == "closed" and done["result"]["exit_reason"] == "target"
      and broker.orders[ltD["order_id"]]["status"] == "cancelled" and broker.net_qty(done["contract"]) == 0
      and not any("Angel app" in x for x in sent))

section("4d. SENSEX: target 3 x")
at(2026, 10, 22, 15, 19)
PRICE["ltp"] = 210.0
st, store, broker, logs, sent = desk(model=Model({"is_btst_signal": True, "indices": "SENSEX",
                                                  "strike_price": 73000, "side": "PE", "price": 210, "reason": "x"}))
st.on_message(msg(30, put, 15, 19))
st.step()
j = store.open_job()
check("SENSEX 73000 PE @ 210: 1 lot (20) on BFO, target 630", j and j["position"]["qty"] == 20
      and j["contract"]["exchange"] == "BFO" and j["target_price"] == 630.0, str((j or {}).get("target_price")))

section("5. Restart safety and statistics")
st2, store2, _, logs2, sent2 = desk()
store2.insert_job({"job_id": "BTST-x", "status": "entering", "trade_date": "2026-10-22",
                   "created_at": "2026-10-22T15:16:00", "contract": {"symbol": "NIFTY27OCT2622800CE"}})
st2.resume()
check("a job left 'entering' by a crash is not retried: needs_review, and said",
      store2.get_job("BTST-x")["status"] == "needs_review" and any("not retried" in x for x in sent2))
jobs = [{"status": "closed", "mode": "paper", "trade_date": "2026-10-20", "result": {"net_pnl": 1000, "pnl_pct": 10,
         "invested": 10000, "target_hit": True, "exit_reason": "target", "charges": 60}},
        {"status": "closed", "mode": "paper", "trade_date": "2026-10-21", "result": {"net_pnl": -400, "pnl_pct": -4,
         "invested": 10000, "exit_reason": "time_exit", "averaged": True, "charges": 70}},
        {"status": "closed", "mode": "live", "trade_date": "2026-10-22", "result": {"net_pnl": 300, "pnl_pct": 3,
         "invested": 9000, "exit_reason": "time_exit", "charges": 50}},
        {"status": "rejected", "mode": "paper", "trade_date": "2026-10-23", "reject_reason": "no LTP"}]
p = stats.summary(jobs, "paper")
check("statistics per mode: paper 2 trades, 50% win, net Rs 600, PF 2.5, 1 target / 1 time exit, 1 averaged",
      p["trades"] == 2 and p["win_rate"] == 50.0 and p["net_pnl"] == 600 and p["profit_factor"] == 2.5
      and p["target_hits"] == 1 and p["time_exits"] == 1 and p["averaged"] == 1 and p["open_or_failed"] == 1, str(p))
check("...live kept apart", stats.summary(jobs, "live")["trades"] == 1 and stats.summary(jobs, "live")["net_pnl"] == 300)
rows = stats.by_day(jobs)
check("every day listed, newest first, with why a day was not traded",
      [x["date"] for x in rows] == ["2026-10-23", "2026-10-22", "2026-10-21", "2026-10-20"] and rows[0]["reason"] == "no LTP")

section("5b. No signal, no trade - and the day is still listed")
at(2026, 10, 22, 15, 20)
stq, storeq, brokerq, logsq, sentq = desk(model=Model(dict(GOOD, is_btst_signal=False, reason="a result post")))
stq.on_message(msg(40, "BTST Also hit 125++ High 🎯\nDisclaimer - Only for Educational Purposes", 15, 18))
stq.on_message(msg(41, "Good evening all", 15, 19))
stq.step()
check("15:20, only a non-signal message: nothing bought, no day record yet (the window is open)",
      not storeq.recent_jobs() and not storeq.day_recorded("2026-10-22") and brokerq.n == 0)
at(2026, 10, 22, 15, 30, 5)
stq.step()
stq.step()
d = storeq.days.find_one({"date": "2026-10-22"})
check("after 15:30: 'no signal - no trade' saved once, with the messages read",
      d and d["status"] == "no_signal" and d["messages_read"] == 2 and len(storeq.recent_days()) == 1
      and brokerq.n == 0 and any("no trade" in x for x in logsq), str(d))
at(2026, 10, 23, 9, 16)
stq.step()
check("the next morning: nothing to manage, nothing sent", brokerq.n == 0 and not storeq.open_job())
at(2026, 10, 24, 15, 35)                                         # a Saturday
stq.step()
check("a weekend is not a trading day: no record", not storeq.day_recorded("2026-10-24"))
at(2026, 10, 22, 15, 31)
check("a day with a trade (or a refused signal) is not marked 'no signal'",
      (st._record_quiet_day() or True) and not store.day_recorded("2026-10-22"))
rowsq = stats.by_day(storeq.recent_jobs(), storeq.recent_days())
check("the day list shows it", rowsq and rowsq[0]["date"] == "2026-10-22"
      and rowsq[0]["status"] == "no signal - no trade" and "2 messages" in rowsq[0]["reason"], str(rowsq[:1]))

from btst import web                                             # noqa: E402
sq = web.state(stq, storeq)
check("the page counts the days with no signal", sq["no_signal_days"] == 1 and sq["days"][0]["job_id"] == "")
state = web.state(st, store)
check("the page's state: mode, the open trade, both modes' statistics, every day, the messages",
      state["mode"] == "paper" and state["open_job"] and [s["mode"] for s in state["stats"]] == ["live", "paper"]
      and len(state["days"]) == 1 and state["messages"], str(list(state)))

import run_btst                                                  # noqa: E402
dm = run_btst.DailyMaster(loader=lambda: (MASTER, "cache (1.0h old)"), today=lambda: CLOCK["t"].date())
check("the scrip master as the desk loads it: load_scrip_master's (rows, source) -> the rows",
      dm() is MASTER and find_option(dm(), "NIFTY", 22800, "CE", date(2026, 10, 22)) is not None)
at(2026, 10, 22, 15, 16)
stx, storex, _, logsx, _ = desk()
stx.master_fn = lambda: (MASTER, "cache")       # the shape that crashed entry before
stx.on_message(msg(3, SAMPLE, 15, 16))
stx.step()
jx = storex.recent_jobs()[0]
check("a contract lookup that fails rejects the job (never left 'entering', which would block the day)",
      jx["status"] == "rejected" and "contract lookup" in jx["reject_reason"] and not storex.open_job(),
      jx.get("reject_reason", "")[:90])

section("6. The live order path (AngelBtstBroker over a fake SmartAPI)")
from btst.broker import AngelBtstBroker                          # noqa: E402


class FakeAngel:
    def __init__(self, fill=True, refuse=None):
        self.fill, self.refuse, self.placed, self.cancelled, self.n, self.rows = fill, refuse, [], [], 0, {}

    def ltpData(self, ex, sym, tok):
        return {"status": True, "data": {"ltp": 100.0}}

    def placeOrderFullResponse(self, p):
        self.placed.append(dict(p))
        if self.refuse:
            return {"status": False, "message": self.refuse, "errorCode": "AG7002", "data": ""}
        self.n += 1
        uid = f"u{self.n}"
        done = p["duration"] == "IOC"
        self.rows[uid] = {"orderid": str(self.n), "uniqueorderid": uid,
                          "orderstatus": ("complete" if self.fill else "cancelled") if done else "open",
                          "filledshares": p["quantity"] if (done and self.fill) else "0",
                          "averageprice": "101.5" if (done and self.fill) else "0", "text": ""}
        return {"status": True, "data": {"orderid": str(self.n), "uniqueorderid": uid}}

    def individual_order_details(self, uid):
        return {"status": True, "data": self.rows.get(uid)}

    def orderBook(self):
        return {"status": True, "data": list(self.rows.values())}

    def cancelOrder(self, oid, variety):
        self.cancelled.append(oid)
        for r in self.rows.values():
            if r["orderid"] == oid and r["orderstatus"] == "open":
                r["orderstatus"] = "cancelled"
        return {"status": True}

    def position(self):
        return {"status": True, "data": [{"tradingsymbol": "NIFTY27OCT2622800CE", "netqty": "65"}]}


C = find_option(MASTER, "NIFTY", 22800, "CE", date(2026, 10, 22))
api = FakeAngel()
lb = AngelBtstBroker(api, protection_pct=2.5, sleep=lambda s: None, log=lambda *_: None)
b = lb.buy_market(C, 65)
p0 = api.placed[0]
check("live BUY: a CARRYFORWARD (overnight) marketable limit, IOC, LTP + 2.5% on the tick, NFO",
      p0["producttype"] == "CARRYFORWARD" and p0["ordertype"] == "LIMIT" and p0["duration"] == "IOC"
      and p0["price"] == "102.50" and p0["exchange"] == "NFO" and p0["quantity"] == "65"
      and p0["transactiontype"] == "BUY", str(p0))
check("...the fill read back from Angel (65 @ 101.5), not assumed",
      b["ok"] and b["filled"] == 65 and b["avg_price"] == 101.5 and b["status"] == "complete")
t = lb.place_limit_sell(C, 65, 210.0)
p1 = api.placed[1]
check("live target: a LIMIT DAY sell at 210, CARRYFORWARD", t["ok"] and p1["ordertype"] == "LIMIT"
      and p1["duration"] == "DAY" and p1["price"] == "210.00" and p1["transactiontype"] == "SELL", str(p1))
st_ = lb.cancel(t)
check("cancel: the order reads cancelled", st_ and st_["status"] == "cancelled" and api.cancelled)
check("the account's net quantity from the position book", lb.net_qty(C) == 65)
api2 = FakeAngel(refuse="122.1.2.3 is not a registered IP")
r2 = AngelBtstBroker(api2, sleep=lambda s: None, log=lambda *_: None).buy_market(C, 65)
check("an unregistered IP (AG7002) is a refusal, said plainly", not r2["ok"] and "not registered" in r2["error"],
      r2["error"][:90])
api3 = FakeAngel(fill=False)
r3 = AngelBtstBroker(api3, sleep=lambda s: None, log=lambda *_: None).buy_market(C, 65)
check("an IOC that did not fill: not ok, nothing assumed held", not r3["ok"] and r3["filled"] == 0)

section("7. The log")
import json as _json                                             # noqa: E402
import re as _re                                                 # noqa: E402
import tempfile                                                  # noqa: E402
import urllib.request                                            # noqa: E402
from btst.logbook import Logbook                                 # noqa: E402

tagged = _re.compile(r"^(ERROR|WARN|TRADE|INFO)\s+[\w.-]+ \| ")
check("every line the strategy logs carries a level and an area", logs3 and all(tagged.match(x) for x in logs3),
      next((x for x in logs3 if not tagged.match(x)), ""))
has = lambda *words: any(all(w in x for w in words) for x in logs3)
check("...a message before 15:15 is counted as not read (outside the window)",
      has("INFO", "message", "outside today's 15:15-15:30 window"))
check("...each message read is logged, and why it was not a signal",
      has("message", "#2 posted 15:16") and has("signal", "#2 NOT a signal"))
check("...the model's answer, the signal, the contract, the funds check and the orders",
      has("ai", "#3 model answered") and has("signal", "#3 SIGNAL (ai)") and has("contract", "NIFTY27OCT2622800CE token")
      and has("entry", "funds check") and has("TRADE", "order", "BUY NIFTY27OCT2622800CE x65 at market")
      and has("TRADE", "order", "LIMIT 210.00 DAY (target)"))
check("...the second signal's refusal is a WARN with the reason", has("WARN", "signal", "one BTST a day"))

book = Logbook(echo=False)
book.log("INFO  message | #7 posted 15:16: hello")
book.log("WARN  signal | #7 NOT a signal - no markers")
book.log("TRADE order | BUY X x65 at market")
book.log("[test_channel #9 2026-10-22 15:17] line one\nline two failed")      # the reader's plain line
book.log("[telegram-user] not logged in yet - once, by hand")
book.log("ERROR manage | error: boom\nTraceback (most recent call last):\n  File \"x.py\", line 1\nValueError: boom")
book.log("WARN  mongo | could not connect to mongodb+srv://user:s3cretpw@cluster0.x.net/?appName=y key AIzaSyA1234567890abcdefghijk")
rows, src = book.lines(limit=50)
check("the ring buffer serves the page when there is no file: newest first",
      src.startswith("memory") and len(rows) == 7 and rows[0]["area"] == "mongo" and rows[-1]["area"] == "message",
      str([(r["level"], r["area"]) for r in rows]))
check("a channel message stays one entry (its second line too) and is never a warning",
      any(r["area"] == "channel" and r["level"] == "INFO" and "line two failed" in r["text"] for r in rows))
check("a plain 'not logged in' line from the Telegram reader is a WARN under telegram",
      any(r["area"] == "telegram" and r["level"] == "WARN" for r in rows))
check("a traceback stays with its ERROR line", any(r["level"] == "ERROR" and "ValueError: boom" in r["text"]
                                                    for r in rows))
check("secrets scrubbed: the MongoDB password and a Google key never reach the log",
      "s3cretpw" not in rows[0]["text"] and "AIzaSyA1234567890" not in rows[0]["text"] and "***@" in rows[0]["text"],
      rows[0]["text"])
check("filters: problems / trades / signals / text",
      {r["level"] for r in book.lines(group="errors")[0]} <= {"ERROR", "WARN"}
      and [r["area"] for r in book.lines(group="trades")[0]] == ["order"]
      and {r["area"] for r in book.lines(group="signals")[0]} == {"message", "signal", "channel"}
      and len(book.lines(q="#7")[0]) == 2)

fd, path = tempfile.mkstemp(suffix=".log")
with os.fdopen(fd, "w") as fh:                                   # what systemd appends: stdout and stderr
    fh.write(Logbook(echo=False).log("INFO  start | starting") + "\n")
    fh.write("Traceback (most recent call last):\n  File \"run_btst.py\", line 9, in main\nRuntimeError: no mongo\n")
    fh.write("[2026-10-21 15:20:00] INFO  message | yesterday\n")
fbook = Logbook(path=path, echo=False)
frows, fsrc = fbook.lines(limit=50)
check("from btst.log: an uncaught traceback (stderr) is one ERROR entry, its last line included",
      fsrc.endswith(".log") and len(frows) == 3 and frows[1]["level"] == "ERROR" and frows[1]["area"] == "crash"
      and frows[1]["text"].endswith("RuntimeError: no mongo"), str(frows))
check("...and the day filter keeps one day", [r["text"] for r in fbook.lines(day="2026-10-21")[0]] == ["yesterday"])
os.remove(path)

httpd = web.serve(st, store, lambda to, exit_trade=False: {"ok": False, "error": "test"}, port=0,
                  host="127.0.0.1", book=book)
base = f"http://127.0.0.1:{httpd.server_address[1]}"
get = lambda u: urllib.request.urlopen(base + u, timeout=10).read().decode()
home, page = get("/"), get("/logs")
api_l = _json.loads(get("/api/logs?group=errors&limit=100"))
st_json = _json.loads(get("/api/state"))
httpd.shutdown()
check("the desk has a View logs button opening /logs", 'href="/logs"' in home and "View logs" in home)
check("/logs is the log page, /api/logs its filtered lines with counts",
      "BTST Log" in page and api_l["source"].startswith("memory")
      and api_l["lines"] and all(r["level"] in ("ERROR", "WARN") for r in api_l["lines"])
      and api_l["counts"].get("ERROR") == 1, str(api_l)[:200])
check("the desk's state counts today's warnings and errors for the button",
      isinstance(st_json.get("log_problems_today"), int), str(st_json.get("log_problems_today")))

section("8. Catching the target")
from btst.ticks import PriceWatch, _Feed                         # noqa: E402

QUOTE = {"ltp": 150.0, "high": 160.0}
calls = {"rest": 0}


def rest_quote(c):
    calls["rest"] += 1
    return dict(QUOTE) if QUOTE.get("ltp") else None


def watch(**k):
    return PriceWatch(rest_quote=rest_quote, log=lambda *_: None, ltp_poll_sec=0, use_ws=False,
                      today=lambda: CLOCK["t"].date(), **k)


at(2026, 10, 23, 10, 0)
w = watch()
pb = PaperBtstBroker(w.price, log=lambda *_: None, watch=w, today=lambda: CLOCK["t"].date())
QUOTE.update(ltp=150.0, high=160.0)
t8 = pb.place_limit_sell(C, 65, 210.0)
QUOTE.update(ltp=180.0, high=160.0)
check("a target 210 rests while trades are below it", pb.order_state(t8)["status"] == "open" and w.peak() == 180.0)
QUOTE.update(ltp=185.0, high=212.0)          # touched 212 between two looks, back to 185 now
s8 = pb.order_state(t8)
check("a touch BETWEEN two looks is caught by the exchange's day high: filled at the target 210",
      s8["status"] == "complete" and s8["avg"] == 210.0 and w.peak() == 212.0, str(s8))

w2 = watch()
pb2 = PaperBtstBroker(w2.price, log=lambda *_: None, watch=w2, today=lambda: CLOCK["t"].date())
QUOTE.update(ltp=230.0, high=240.0)
t9 = pb2.place_limit_sell(C, 65, 210.0)
check("a target placed below the market fills at once, at the market (230), like a real limit sell",
      t9["status"] == "complete" and pb2.order_state(t9)["avg"] == 230.0)
QUOTE.update(ltp=150.0, high=245.0)          # a day high from before the mark is not a touch
w3 = watch()
w3.price(C)
w3.mark()
QUOTE.update(ltp=151.0, high=245.0)
w3.price(C)
check("a day high older than the target is not counted as a touch", w3.peak() == 151.0, str(w3.peak()))
at(2026, 10, 24, 9, 20)
check("...and a mark is for its own day (the day high resets overnight)", w3.peak() is None)

at(2026, 10, 23, 10, 0)
w4 = PriceWatch(rest_quote=rest_quote, log=lambda *_: None, ltp_poll_sec=0, use_ws=False,
                today=lambda: CLOCK["t"].date())
w4.follow(C)
feed = _Feed(w4, SimpleNamespace(), 4, log=lambda *_: None)
feed.register(C["token"])
calls["rest"] = 0
feed._on_data(None, {"token": str(C["token"]), "last_traded_price": 19875, "high_price_of_the_day": 20500,
                     "best_5_buy_data": [], "best_5_sell_data": []})
p4 = w4.price(C)
check("a websocket tick (paise) is the price, and no LTP call is made while ticks are fresh",
      p4 == 198.75 and w4.state()["source"] == "websocket" and calls["rest"] == 0, str(w4.state()))
w5 = watch()
w5.follow(C)
QUOTE.update(ltp=204.5, high=358.65)
w5.price(C)                                  # the LTP call: rupees
w5.mark()
f5 = _Feed(w5, SimpleNamespace(), 4, log=lambda *_: None)
f5.register(C["token"])
f5._on_data(None, {"token": str(C["token"]), "last_traded_price": 21785, "high_price_of_the_day": 35865,
                   "best_5_buy_data": [], "best_5_sell_data": []})
check("the same day high from the socket (paise) and the LTP call (rupees) is not a new high (VM, 23 Oct)",
      w5.peak() == 217.85, str(w5.peak()))
w4.last["at"] -= 10                          # the socket went quiet
calls["rest"] = 0
QUOTE.update(ltp=199.0, high=205.0)
check("...quiet for over ws_fresh_sec: the LTP call stands in", w4.price(C) == 199.0 and calls["rest"] == 1)


def desk8():
    store = MongoStore(client=_Client(), db_name="t8")
    pw = watch()
    br = PaperBtstBroker(pw.price, log=lambda *_: None, watch=pw, today=lambda: CLOCK["t"].date())
    conf = {"lots": 1, "scan_start": "15:15", "scan_end": "15:30", "decide_at": "09:15:30", "exit_at": "15:14",
            "target_mult": {"default": 2.0, "SENSEX": 3.0}, "avg_down_loss_pct": 20.0, "avg_target_pct": 10.0,
            "markers": ["BTST", "Disclaimer"], "ai_fallback_regex": True, "manage_poll_sec": 1, "poll_sec": 3,
            "gift_target_enabled": False, **OLD_TOPUP, **NO_HEDGE}
    lg = []
    s_ = BtstStrategy(conf, store, br, lambda: MASTER, Model(GOOD), "test_channel", log=lg.append,
                      now=lambda: CLOCK["t"], notifier=SimpleNamespace(send=lambda *_: None),
                      cost_model=CostModel.load(), prices=pw)
    return s_, store, br, pw, lg


at(2026, 10, 22, 15, 16)
QUOTE.update(ltp=106.0, high=110.0)
s8_, st8, br8, pw8, lg8 = desk8()
s8_.on_message(msg(3, SAMPLE, 15, 16))
s8_.step()
j8 = st8.open_job()
check("after the BUY the desk passes every 1 s (manage_poll_sec), not 3", j8 and s8_.wait_sec() == 1.0,
      str(s8_.wait_sec()))
at(2026, 10, 22, 15, 20)
QUOTE.update(ltp=190.0, high=212.0)          # the same afternoon: 212 traded between passes
s8_.step()
j8 = st8.get_job(j8["job_id"])
check("the same day, a touch of the target between passes: CLOSED as a target hit at 210",
      j8["status"] == "closed" and j8["result"]["exit_reason"] == "target" and j8["result"]["exit_price"] == 210.0
      and j8["result"]["max_ltp"] >= 212.0, str(j8.get("result", {}).get("exit_reason")))
check("...said in the log", any("reached the target" in x for x in lg8))
s8_.step()
check("no trade open: back to 3 s passes, websocket stopped", s8_.wait_sec() == 3.0)

at(2026, 10, 22, 15, 16)
QUOTE.update(ltp=106.0, high=110.0)
s9, st9, br9, pw9, lg9 = desk8()
s9.on_message(msg(3, SAMPLE, 15, 16))
s9.step()
j9 = st9.open_job()
at(2026, 10, 23, 9, 15, 10)                  # next morning, before decide_at
QUOTE.update(ltp=120.0, high=125.0)
s9.step()
j9o = st9.get_job(j9["job_id"])
check("yesterday's DAY target died at the close (as at the exchange); a new one for the day at the open",
      br9.orders[j9["target_order"]["order_id"]]["status"] == "cancelled" and j9o["target_order"]["kind"] == "target_day2"
      and st9.open_job(), str(j9o.get("target_order", {}).get("kind")))
at(2026, 10, 23, 9, 16)
s9.step()                                    # the decision: hold, the target 210 placed again for today
# a restart: a new paper broker and price watch, the same MongoDB
pw9c = watch()
s9b = BtstStrategy(s9.cfg, st9, PaperBtstBroker(pw9c.price, log=lambda *_: None, watch=pw9c,
                                                today=lambda: CLOCK["t"].date()),
                   lambda: MASTER, None, "test_channel", log=lg9.append, now=lambda: CLOCK["t"], prices=pw9c)
s9b.resume()
check("after a restart in paper the open trade is adopted: position and today's target back",
      s9b.broker.net_qty(C) == 65 and st9.get_job(j9["job_id"])["target_order"]["order_id"] in s9b.broker.orders)
at(2026, 10, 23, 10, 0)
QUOTE.update(ltp=150.0, high=160.0)
s9b.step()                                   # its first look: the day high so far is the baseline
at(2026, 10, 23, 11, 0)
QUOTE.update(ltp=200.0, high=211.0)
s9b.step()
j9 = st9.get_job(j9["job_id"])
check("...and its target is still caught after the restart (CLOSED target @ 210, not 'nothing left')",
      j9["status"] == "closed" and j9["result"]["exit_reason"] == "target" and j9["result"]["exit_price"] == 210.0,
      str(j9.get("result", {}).get("exit_reason")))


class CountingLive(PaperBtstBroker):
    mode = "live"

    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.checks = 0

    def order_state(self, order):
        self.checks += 1
        return super().order_state(order)


at(2026, 10, 22, 15, 16)
QUOTE.update(ltp=106.0, high=110.0)
sL, stL, _, pwL, lgL = desk8()
sL.broker = CountingLive(pwL.price, log=lambda *_: None, watch=pwL, today=lambda: CLOCK["t"].date())
sL.cfg["order_poll_sec"] = 60
sL.on_message(msg(3, SAMPLE, 15, 16))
sL.step()
for k in range(4):
    at(2026, 10, 22, 15, 17, k)
    QUOTE.update(ltp=120.0 + k, high=125.0)
    sL.step()
n_quiet = sL.broker.checks
at(2026, 10, 22, 15, 18)
QUOTE.update(ltp=150.0, high=211.0)
sL.step()
check("live: the order's state is not read every pass (order_poll_sec) - but at once when the price touches",
      n_quiet == 1 and sL.broker.checks == 2 and stL.recent_jobs()[0]["status"] == "closed",
      f"{n_quiet} quiet, {sL.broker.checks} total")

section("9. Live: the target as an AMO for the next open")
import run_bot                                                   # noqa: E402,F401  (live_funds)

RESTING = ("open", "after market order req received")
VARIETIES = ("NORMAL", "STOPLOSS", "ROBO")      # SmartAPI's order varieties - no AMO
BAD_VARIETY = {"status": False, "message": "Invalid Order Variety. Value should be NORMAL, STOPLOSS, ROBO",
               "errorcode": "AB1007", "data": None}
NOT_FOUND = {"status": False, "message": "OrderId not found", "errorcode": "AB2001", "data": None}


class Exchange:
    """A fake Angel: IOC fills at the price, DAY orders rest and die at the
    close; a NORMAL order sent outside market hours is an AMO and waits for the
    open; variety AMO is refused by every order API, as Angel does (3 Nov 2026).
    At 09:00 (send_amos) an AMO goes to the exchange as a NORMAL order with a
    new id - its uid stays, its old id is "OrderId not found" (4 Nov 2026)."""

    def __init__(self):
        self.px, self.high, self.rows, self.n, self.net = 106.0, 110.0, {}, 0, 0
        self.held = {}                                    # net quantity per trading symbol
        self.events, self.refuse_amo = [], 0
        self.freeze, self.book = None, None               # the freeze quantity; what IOCs can still find (None: all)

    def ltpData(self, ex, sym, tok):
        return {"status": True, "data": {"ltp": str(self.px), "high": str(self.high)}}

    def rmsLimit(self):
        return {"status": True, "data": {"availablecash": "1000000", "net": "1000000"}}

    def position(self):
        return {"status": True, "data": [{"tradingsymbol": k, "netqty": str(v)} for k, v in self.held.items()]}

    @staticmethod
    def after_hours():
        t = CLOCK["t"]
        return t.weekday() >= 5 or not (9 * 60 + 15 <= t.hour * 60 + t.minute < 15 * 60 + 45)

    def placeOrderFullResponse(self, p):
        if p["variety"] not in VARIETIES:
            self.events.append(("refused", p["variety"], p["transactiontype"], p["duration"], p["quantity"], p["price"]))
            return BAD_VARIETY
        if self.freeze and int(p["quantity"]) > self.freeze:
            self.events.append(("refused", "freeze", p["transactiontype"], p["duration"], p["quantity"], p["price"]))
            return {"status": False, "message": "Quantity is greater than the freeze quantity", "data": None}
        variety = "AMO" if p["duration"] != "IOC" and self.after_hours() else p["variety"]
        self.events.append(("place", variety, p["transactiontype"], p["duration"], p["quantity"], p["price"]))
        if variety == "AMO" and self.refuse_amo:
            self.refuse_amo -= 1
            return {"status": False, "message": "AMO window closed", "errorcode": "AB4036", "data": None}
        self.n += 1
        uid, q = f"u{self.n}", int(p["quantity"])
        row = {"orderid": str(self.n), "uniqueorderid": uid, "variety": variety, "side": p["transactiontype"],
               "sym": p["tradingsymbol"],
               "duration": p["duration"], "qty": q, "price": float(p["price"]), "orderstatus": "open",
               "filledshares": "0", "averageprice": "0", "text": "", "amo": variety == "AMO"}
        if p["duration"] == "IOC":
            f = q if self.book is None else min(q, self.book)
            if self.book is not None:
                self.book -= f
            row.update(orderstatus="complete" if f == q else "cancelled", filledshares=str(f),
                       averageprice=str(self.px) if f else "0")
            d = f if p["transactiontype"] == "BUY" else -f
            self.net += d
            self.held[p["tradingsymbol"]] = self.held.get(p["tradingsymbol"], 0) + d
        elif variety == "AMO":
            row["orderstatus"] = "after market order req received"
        self.rows[uid] = row
        return {"status": True, "data": {"orderid": str(self.n), "uniqueorderid": uid}}

    def individual_order_details(self, uid):
        return {"status": True, "data": self.rows.get(uid)}

    def orderBook(self):
        return {"status": True, "data": list(self.rows.values())}

    def cancelOrder(self, oid, variety):
        self.events.append(("cancel", oid, variety))
        if variety not in VARIETIES:
            return BAD_VARIETY
        row = next((r for r in self.rows.values() if r["orderid"] == oid), None)
        if row is None:
            return NOT_FOUND
        if row["orderstatus"] in RESTING:
            row["orderstatus"] = "cancelled"
        return {"status": True, "data": {"orderid": oid}}

    def _fill(self, r, px):
        r.update(orderstatus="complete", filledshares=str(r["qty"]), averageprice=str(px))
        self.net -= r["qty"]
        self.held[r["sym"]] = self.held.get(r["sym"], 0) - r["qty"]

    def close_day(self):
        for r in self.rows.values():
            if r["variety"] == "NORMAL" and r["duration"] == "DAY" and r["orderstatus"] == "open":
                r["orderstatus"] = "cancelled"            # the exchange's close

    def send_amos(self, reject_amo=False):
        """09:00: the AMOs to the exchange - NORMAL orders, each with a new id."""
        for r in self.rows.values():
            if r["amo"] and r["orderstatus"] == "after market order req received":
                if reject_amo:
                    r.update(orderstatus="rejected", text="price outside the operating range")
                    continue
                r.update(orderid=f"X{r['orderid']}", variety="NORMAL", orderstatus="open", sent=True)

    def open_market(self, px, reject_amo=False):
        self.send_amos(reject_amo)
        self.px = self.high = px
        for r in self.rows.values():
            if r.pop("sent", False) and r["orderstatus"] == "open" and r["side"] == "SELL" and px >= r["price"]:
                self._fill(r, px)                         # a sell below the opening price fills at the open

    def resting_sells(self):
        return [r for r in self.rows.values() if r["side"] == "SELL" and r["orderstatus"] in RESTING]

    def modifyOrder(self, p):
        self.events.append(("modify", p["orderid"], p["variety"], p["price"]))
        if p["variety"] not in VARIETIES:
            return BAD_VARIETY
        row = next((r for r in self.rows.values() if r["orderid"] == p["orderid"]), None)
        if row is None:
            return NOT_FOUND
        if row["orderstatus"] not in RESTING:
            return {"status": False, "message": "order not open", "data": None}
        row["price"] = float(p["price"])
        return {"status": True, "data": {"orderid": p["orderid"]}}

    def drop_amos(self):
        for r in self.rows.values():                      # what Angel does to an AMO over a weekend / holiday
            if r["amo"] and r["orderstatus"] == "after market order req received":
                r["orderstatus"] = "cancelled"

    def tick(self, px):
        self.px = px
        for r in self.rows.values():
            if r["side"] == "SELL" and r["orderstatus"] == "open" and px >= r["price"]:
                self._fill(r, r["price"])
            elif r["side"] == "BUY" and r["orderstatus"] == "open" and px <= r["price"]:
                r.update(orderstatus="complete", filledshares=str(r["qty"]), averageprice=str(r["price"]))
                self.net += r["qty"]                      # a resting limit buy reached
                self.held[r["sym"]] = self.held.get(r["sym"], 0) + r["qty"]


def live_desk(day=22, cfg=None):
    ex = Exchange()
    store = MongoStore(client=_Client(), db_name="amo")
    conf = {"lots": 1, "scan_start": "15:15", "scan_end": "15:30", "decide_at": "09:15:30", "exit_at": "15:14",
            "target_mult": {"default": 2.0, "SENSEX": 3.0}, "avg_down_loss_pct": 20.0, "avg_target_pct": 10.0,
            "markers": ["BTST", "Disclaimer"], "ai_fallback_regex": True, "ltp_poll_sec": 0, "order_poll_sec": 0,
            "amo_exit": True, "amo_at": "16:01", "amo_until": "08:55", "amo_tries": 3, "amo_retry_sec": 300,
            "gift_target_enabled": False, **OLD_TOPUP, **NO_HEDGE}
    conf.update(cfg or {})
    lg, sent = [], []
    s_ = BtstStrategy(conf, store, AngelBtstBroker(ex, sleep=lambda s: None, log=lambda *_: None), lambda: MASTER,
                      Model(GOOD), "test_channel", log=lg.append, now=lambda: CLOCK["t"],
                      notifier=SimpleNamespace(send=sent.append), cost_model=CostModel.load())
    at(2026, 10, day, 15, 16)
    s_.on_message(msg(3, SAMPLE, 15, 16, day=day))
    s_.step()
    return s_, store, ex, lg, sent


sA, stA, exA, lgA, sentA = live_desk()
jA = stA.open_job()
at(2026, 10, 22, 15, 45)
sA.step()
check("live entry: bought, DAY target 210 at the exchange; no AMO before 16:01",
      jA and jA["mode"] == "live" and exA.net == 65 and not stA.get_job(jA["job_id"]).get("amo"))
exA.close_day()
at(2026, 10, 22, 16, 1)
sA.step()
jA = stA.get_job(jA["job_id"])
amo_ev = [e for e in exA.events if e[0] == "place" and e[1] == "AMO"]
check("16:01: the target goes in as an AMO - SELL 65 LIMIT 210.00 DAY, for the next open (sent as NORMAL "
      "after the close; variety AMO never sent - Angel refuses it)",
      amo_ev == [("place", "AMO", "SELL", "DAY", "65", "210.00")]
      and not [e for e in exA.events if e[0] == "refused"], str(amo_ev))
check("...saved under the job id: job.amo, the target order (amo_target), the orders list; Telegram told",
      jA.get("amo", {}).get("order_id") and jA["target_order"]["kind"] == "amo_target"
      and jA["target_order"]["variety"] == "AMO" and "amo_target" in [o["kind"] for o in jA["orders"]]
      and any("AMO target" in x for x in sentA), str(jA.get("amo")))
at(2026, 10, 22, 16, 30)
sA.step()
check("...placed once", len([e for e in exA.events if e[0] == "place" and e[1] == "AMO"]) == 1)
exA.open_market(120.0)
at(2026, 10, 23, 9, 15, 5)
sA.step()
at(2026, 10, 23, 9, 16)
n_before = len([e for e in exA.events if e[0] == "place"])
sA.step()
jA = stA.get_job(jA["job_id"])
check("next day, opened +13%: hold - the AMO stays at the exchange, no second sell placed",
      jA["decision"]["scenario"] == "hold" and len([e for e in exA.events if e[0] == "place"]) == n_before
      and len(exA.resting_sells()) == 1)
at(2026, 10, 23, 15, 14, 5)
exA.px = 118.0
sA.step()
jA = stA.get_job(jA["job_id"])
liveA = exA.rows[jA["amo"]["uid"]]["orderid"]
check("15:14, not hit: the AMO cancelled - as NORMAL (Angel has no AMO variety), by its id at the exchange (read "
      "by its uid; the AMO's own id is not found after 09:00) - then sold at market; CLOSED time_exit, nothing left",
      liveA != jA["amo"]["order_id"] and [e for e in exA.events if e[0] == "cancel"] == [("cancel", liveA, "NORMAL")]
      and jA["status"] == "closed"
      and jA["result"]["exit_reason"] == "time_exit" and exA.net == 0 and not exA.resting_sells(),
      str([e for e in exA.events if e[0] == "cancel"]))

sB, stB, exB, lgB, _ = live_desk()
exB.close_day()
at(2026, 10, 22, 16, 1)
sB.step()
exB.open_market(232.0)                       # a gap up through the target at the open
at(2026, 10, 23, 9, 15, 3)
sB.step()
jB = stB.recent_jobs()[0]
check("a spike at the open: the AMO fills there (232) - CLOSED as a target hit before the decision",
      jB["status"] == "closed" and jB["result"]["exit_reason"] == "target" and jB["result"]["exit_price"] == 232.0
      and not jB.get("decision"), str(jB.get("result", {}).get("exit_price")))

sC, stC, exC, lgC, _ = live_desk()
exC.close_day()
at(2026, 10, 22, 16, 1)
sC.step()
exC.open_market(70.0)
at(2026, 10, 23, 9, 16)
sC.step()
jC = stC.recent_jobs()[0]
iC = next(i for i, e in enumerate(exC.events) if e[0] == "cancel")
iB = next(i for i, e in enumerate(exC.events) if e[0] == "place" and e[2] == "BUY" and i > iC - 1 and e[1] == "NORMAL"
          and i > 2)
rs = exC.resting_sells()
check("opened -34%: the AMO cancelled (as NORMAL) BEFORE the top-up buy; then one target for the whole position",
      exC.events[iC][2] == "NORMAL" and iC < iB and jC["decision"]["scenario"] == "topup_50"
      and len(rs) == 1 and rs[0]["qty"] == jC["position"]["qty"] and rs[0]["variety"] == "NORMAL"
      and rs[0]["price"] == jC["target_price"], str(exC.events[-4:]))

sD, stD, exD, lgD, sentD = live_desk()
exD.close_day()
at(2026, 10, 22, 16, 1)
sD.step()
exD.open_market(120.0, reject_amo=True)
at(2026, 10, 23, 9, 15, 5)
sD.step()
jD = stD.recent_jobs()[0]
rsD = exD.resting_sells()
check("the AMO rejected at the open: a normal target 210 placed at once, and said",
      len(rsD) == 1 and rsD[0]["variety"] == "NORMAL" and rsD[0]["price"] == 210.0
      and jD["target_order"]["kind"] == "target_day2" and any("rejected at the open" in x for x in sentD))
at(2026, 10, 23, 9, 16)
sD.step()
check("...and the decision keeps it (still one sell)", len(exD.resting_sells()) == 1
      and stD.recent_jobs()[0]["decision"]["scenario"] == "hold")

sE, stE, exE, lgE, sentE = live_desk()
exE.close_day()
exE.refuse_amo = 3
tries = []
for hh, mm in ((16, 1), (16, 3), (16, 6), (16, 12), (16, 30)):
    at(2026, 10, 22, hh, mm)
    sE.step()
    tries.append(len([e for e in exE.events if e[0] == "place" and e[1] == "AMO"]))
check("an AMO refused at 16:01 is retried every 5 min, 3 tries in all, then said",
      tries == [1, 1, 2, 3, 3] and any("no more tries" in x for x in sentE), str(tries))
exE.open_market(120.0)
at(2026, 10, 23, 9, 16)
sE.step()
rsE = exE.resting_sells()
check("...and the target goes in normally at the decision", len(rsE) == 1 and rsE[0]["variety"] == "NORMAL")

at(2026, 10, 22, 15, 16)
PRICE["ltp"] = 106.0
sP, stP, _, _, _ = desk()
sP.on_message(msg(3, SAMPLE, 15, 16))
sP.step()
at(2026, 10, 22, 16, 1)
sP.step()
check("paper places no AMO (live only)", stP.open_job() and not stP.open_job().get("amo"))

# the limit top-up, live (owner, 6 Nov 2026)
LIMC = {"limit_topup_loss_pct": 53, "topup_tolerance_pct": 10}


def live_open(cfg, open_px, patch=None):
    s_, st_, ex_, lg_, sent_ = live_desk(cfg=cfg)
    if patch:
        patch(ex_)
    ex_.close_day()
    at(2026, 10, 22, 16, 1)
    s_.step()
    ex_.open_market(open_px)
    at(2026, 10, 23, 9, 15, 5)
    s_.step()
    return s_, st_, ex_, lg_, sent_


sL, stL, exL, lgL, sentL = live_open(LIMC, 120.0)
jL = stL.open_job()
ltL = jL.get("limit_topup") or {}
check("live, opened at 120 (+13%): LIMIT BUY 65 @ 49.80 DAY at Angel (106 - 53%, rounded down; 1 lot), the AMO "
      "target kept", ltL.get("ok") and ("place", "NORMAL", "BUY", "DAY", "65", "49.80") in exL.events
      and len(exL.resting_sells()) == 1, str(ltL))
exL.px = 79.0
at(2026, 10, 23, 10, 0)
sL.step()
exL.px = 52.0
at(2026, 10, 23, 10, 30)
sL.step()
jL = stL.get_job(jL["job_id"])
iocs = [e for e in exL.events if e[0] == "place" and e[2] == "BUY" and e[3] == "IOC"]
check("79 (-25.5%): the first 50% at market; 52 (-51%): no second market buy (IOC buys: the entry, the first)",
      [u["step"] for u in jL["topups"]] == ["first"] and len(iocs) == 2, str(iocs))
exL.tick(49.5)
at(2026, 10, 23, 11, 0)
sL.step()
jL = stL.get_job(jL["job_id"])
avgLL = round((106 * 65 + 79 * 65 + 49.8 * 65) / 195, 2)
check(f"the limit buy fills at 49.80: booked - 195 @ {avgLL}; the old target cancelled, one SELL 195 at the same "
      f"trailed 130.50 at Angel; trailing on, floor {tick_round(avgLL * 1.1)} (the new average + 10%)",
      jL["position"]["qty"] == 195 and jL["position"]["avg_price"] == avgLL and jL["target_price"] == 130.5
      and [(r["qty"], r["price"]) for r in exL.resting_sells()] == [(195, 130.5)] and jL["trail"]["active"]
      and jL["trail"]["floor"] == tick_round(avgLL * 1.1) and jL["topups"][-1]["step"] == "limit" and exL.net == 195,
      str([(r["qty"], r["price"]) for r in exL.resting_sells()]))
at(2026, 10, 23, 15, 14, 5)
exL.px = 70.0
sL.step()
jL = stL.get_job(jL["job_id"])
check("...15:14: all 195 sold at market", jL["status"] == "closed" and jL["result"]["qty"] == 195 and exL.net == 0)

sM2, stM2, exM2, _, _ = live_open(LIMC, 120.0)
ltM2 = stM2.open_job()["limit_topup"]
at(2026, 10, 23, 15, 14, 5)
exM2.px = 110.0
sM2.step()
jM2 = stM2.recent_jobs(1)[0]
check("live, 15:14 with the limit buy resting: cancelled first (NORMAL), then the target, then SELL 65 at market; no "
      "buy left at Angel", jM2["status"] == "closed" and exM2.net == 0
      and ("cancel", ltM2["order_id"], "NORMAL") in exM2.events
      and not [r for r in exM2.rows.values() if r["side"] == "BUY" and r["orderstatus"] in RESTING])


sT, stT, exT, _, sentT = live_open(dict(LIMC, limit_cancel_retry_sec=0), 120.0)
ltT = stT.open_job()["limit_topup"]
exT.cancelOrder = lambda oid, variety: {"status": True, "data": {"orderid": oid}}    # accepted, not done
sT.broker.confirm_sec = 0.05
exT.tick(215.0)                                     # the target (210) fills
at(2026, 10, 23, 11, 0)
sT.step()
jT = stT.recent_jobs(1)[0]
check("the target hit, the limit buy's cancel not confirmed: closed as a target hit, said, the buy still at Angel",
      jT["status"] == "closed" and jT["result"]["exit_reason"] == "target" and not jT["limit_topup"]["final"]
      and any("did not confirm cancelled" in x for x in sentT)
      and [r["orderstatus"] for r in exT.rows.values() if r["side"] == "BUY" and r["duration"] == "DAY"] == ["open"])
del exT.cancelOrder                                 # Angel answers again
at(2026, 10, 23, 11, 0, 10)
sT.step()
jT = stT.recent_jobs(1)[0]
check("...cancelled again on the next pass until it is: now cancelled, nothing left at Angel",
      jT["limit_topup"]["final"] and jT["limit_topup"]["status"] == "cancelled"
      and not [r for r in exT.rows.values() if r["side"] == "BUY" and r["orderstatus"] in RESTING] and exT.net == 0,
      str(jT["limit_topup"]))


def refuse_limit(ex_):
    orig = ex_.placeOrderFullResponse
    ex_.placeOrderFullResponse = lambda p: ({"status": False, "message": "price outside the operating range",
                                             "errorcode": "AB4036", "data": None}
                                            if p["transactiontype"] == "BUY" and p["duration"] == "DAY" else orig(p))


sR, stR, exR, _, sentR = live_open(LIMC, 120.0, refuse_limit)
jR = stR.open_job()
check("live, the limit buy refused by Angel: said, and the -50% buy stands",
      jR.get("limit_topup") and not jR["limit_topup"]["ok"] and any("-50% top-up stands" in x for x in sentR))
exR.px = 79.0
at(2026, 10, 23, 10, 0)
sR.step()
exR.px = 52.0
at(2026, 10, 23, 10, 30)
sR.step()
check("...so at 79 the first 50%, at 52 the other 50% at market, as before",
      [u["step"] for u in stR.get_job(jR["job_id"])["topups"]] == ["first", "second"])

section("10. Owner's rules of 24 Oct 2026")
from btst.session import AngelSessions, Api as SessApi, auth_failed   # noqa: E402
from btst import holidays as H                                        # noqa: E402
from btst.strategy import BtstStrategy as _BS                         # noqa: E402

TCLK = {"t": 1000.0}


class FakeSmart:
    def __init__(self, n, bad_first=0, raise_first=0):
        self.n, self.bad, self.raise_ = n, bad_first, raise_first

    def ltpData(self, *a):
        if self.raise_:
            self.raise_ -= 1
            raise Exception("Invalid Token")
        if self.bad:
            self.bad -= 1
            return {"status": False, "errorcode": "AG8001", "message": "Invalid Token", "data": None}
        return {"status": True, "data": {"ltp": "101.0", "session": self.n}}


logins = {"n": 0, "fail": 0}


def login_fn():
    if logins["fail"]:
        logins["fail"] -= 1
        raise ConnectionError("login down")
    logins["n"] += 1
    return SimpleNamespace(api=FakeSmart(logins["n"]))


slog = []
at(2026, 10, 23, 8, 0)
ss = AngelSessions(login_fn, log=slog.append, now=lambda: CLOCK["t"], clock=lambda: TCLK["t"])
api_ = SessApi(ss)
api_.ltpData("NSE", "NIFTY", "1")
api_.ltpData("NSE", "NIFTY", "1")
check("one Angel login for the day, reused", logins["n"] == 1)
at(2026, 10, 23, 9, 13)
ss.daily("09:14")
n_before = logins["n"]
at(2026, 10, 23, 9, 14, 2)
TCLK["t"] += 4000
ss.daily("09:14")
at(2026, 10, 23, 9, 30)
ss.daily("09:14")
check("every trading day at 09:14: a fresh login before the open - once", n_before == 1 and logins["n"] == 2
      and any("daily refresh" in x for x in slog))
at(2026, 10, 24, 9, 20)
TCLK["t"] += 4000
ss.daily("09:14")
check("...not on a Saturday", logins["n"] == 2 and ss.refreshed_on.isoformat() == "2026-10-23")
api_.ltpData("NSE", "NIFTY", "1")
check("...where the day's first call logs in (a new day)", logins["n"] == 3)
TCLK["t"] += 4000
ss.api.bad = 1
r_ = api_.ltpData("NSE", "NIFTY", "1")
check("a call refused for its token (AG8001 Invalid Token): logs in again and is sent once more",
      r_["status"] is True and r_["data"]["session"] == 4 and ss.auth_refreshes == 1, str(r_))
TCLK["t"] += 4000
ss.api.raise_ = 1
r_ = api_.ltpData("NSE", "NIFTY", "1")
check("...the same for a call that raises 'Invalid Token'", r_["status"] is True and r_["data"]["session"] == 5
      and ss.auth_refreshes == 2, str(r_))
ss.api.bad = 5
r_ = api_.ltpData("NSE", "NIFTY", "1")
check("...but never a login storm: a token refused right after a login is not logged in again within 60 s",
      logins["n"] == 5 and r_["status"] is False)
check("auth errors told apart from others", auth_failed({"status": False, "errorcode": "AB1010"})
      and not auth_failed({"status": False, "errorcode": "AB2001", "message": "Order rejected"})
      and auth_failed(exc=Exception("Token Expired")) and not auth_failed(exc=Exception("timed out")))
at(2026, 10, 26, 9, 0)
TCLK["t"] += 4000
logins["fail"] = 5
try:
    ss.ensure()
except Exception:
    pass
calls_before = logins["fail"]
try:
    ss.ensure()
    blocked = False
except RuntimeError as e:
    blocked = "next try in" in str(e)
check("a failed login is not retried for 60 s (every call fails fast with the reason)",
      blocked and logins["fail"] == calls_before)
TCLK["t"] += 61
logins["fail"] = 0
check("...then tried again", ss.ensure() is not None and ss.failures == 1)

ans = {"status": "success", "data": [
    {"date": "2027-01-26", "holiday_type": "TRADING_HOLIDAY", "closed_exchanges": ["NSE", "NFO", "BSE", "BFO"]},
    {"date": "2027-03-22", "holiday_type": "TRADING_HOLIDAY", "closed_exchanges": ["MCX"]},
    {"date": "2027-04-01", "holiday_type": "SETTLEMENT_HOLIDAY", "closed_exchanges": ["NFO"]}]}
check("Upstox holidays: only trading holidays that close NFO/BFO", H.parse(ans) == ["2027-01-26"])
cache = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".holtest.json")
hl = []
Hd = H.Holidays(log=hl.append, fetch=lambda url: ans, cache=cache, now=lambda: CLOCK["t"])
Hd.refresh()
from arb.instruments import holidays as _hol, market_phase as _mp  # noqa: E402
check("...fetched and added to the desk's holidays (2027-01-26 is now a holiday)",
      "2027-01-26" in _hol() and _mp(datetime(2027, 1, 26, 10, 0, tzinfo=IST), "09:15", "15:45") == "holiday")
H2 = H.Holidays(log=hl.append, fetch=lambda url: (_ for _ in ()).throw(OSError("403")), cache=cache,
                now=lambda: CLOCK["t"])
H2.refresh()
check("...a failed fetch uses the cached answer", "cached" in H2.source and any("cached" in x for x in hl))
os.remove(cache)
check("the next trading day skips weekends and holidays (Fri 23 Oct -> Mon 26; Mon 9 Nov -> Wed 11, Diwali)",
      st._next_session(date(2026, 10, 23)) == date(2026, 10, 26)
      and st._next_session(date(2026, 11, 9)) == date(2026, 11, 11))

TIERS = {"topup_first_loss_pct": 25.0, "topup_first_pct": 50.0, "topup_second_loss_pct": 50.0,
         "target_cut_pct": 25.0, "floor_target_pct": 10.0, "trail_step_points": 1.0, "trail_modify_gap_sec": 0}


def paper_day(open_px, cfg=None):
    at(2026, 10, 22, 15, 16)
    PRICE["ltp"] = 106.0
    s_, st_, br_, lg_, sent_ = desk(cfg=dict(TIERS, **(cfg or {})))
    s_.on_message(msg(3, SAMPLE, 15, 16))
    s_.step()
    at(2026, 10, 23, 9, 16)
    PRICE["ltp"] = open_px
    s_.step()
    return s_, st_, br_, lg_


s60, st60, br60, lg60 = paper_day(79.0)            # -25.5% at the open
j60 = st60.open_job()
check("-25.5% at the open: +1 lot @ 79 (50% of Rs 6,890), average 92.50, target 157.50, trailing from 79, "
      "floor 92.50 + 10% = 101.75",
      j60["topped_pct"] == 50 and j60["position"]["qty"] == 130 and j60["position"]["avg_price"] == 92.5
      and j60["target_price"] == 157.5 and j60["trail"]["ref"] == 79.0 and j60["trail"]["floor"] == 101.75,
      str({k: j60.get(k) for k in ("target_price", "trail")})[:200])
oid60 = j60["target_order"]["order_id"]
at(2026, 10, 23, 9, 30)
PRICE["ltp"] = 76.6
s60.step()
j60 = st60.open_job()
check("2.4 points under the top-up buy: the target 2 points lower (155.50), the same order modified",
      j60["target_price"] == 155.5 and br60.orders[oid60]["price"] == 155.5 and len(j60["trail"]["steps"]) == 1
      and j60["target_history"][-1]["kind"] == "trail", str(j60["target_price"]))
at(2026, 10, 23, 9, 40)
PRICE["ltp"] = 85.0
s60.step()
check("...a bounce does not lift it back", st60.open_job()["target_price"] == 155.5)
at(2026, 10, 23, 9, 50)
PRICE["ltp"] = 60.0
s60.step()
check("...60 (-43%, not yet -50%): 19 points under 79 -> target 138.50", st60.open_job()["target_price"] == 138.5)
at(2026, 10, 23, 10, 0)
PRICE["ltp"] = 52.0
s60.step()
j60 = st60.open_job()
avg60 = round((6890 + 5135 + 3380) / 195, 2)
check(f"52 (-50.9%): the other 50% (65 @ 52) - average {avg60}, target = average + 10% = {tick_round(avg60 * 1.1)}, "
      f"trailing stopped",
      j60["topped_pct"] == 100 and j60["position"]["avg_price"] == avg60 and j60["target_price"] == tick_round(avg60 * 1.1)
      and not j60["trail"]["active"] and "top-up to 100%" in j60["trail"]["stop_reason"])
at(2026, 10, 23, 11, 0)
PRICE["ltp"] = 88.0
s60.step()
j60 = st60.recent_jobs()[0]
check("the price comes back over the target: CLOSED as a target hit, the trail and the top-ups saved",
      j60["status"] == "closed" and j60["result"]["exit_reason"] == "target" and j60["result"]["trailed"]
      and j60["result"]["trail_steps"] == 2 and j60["result"]["topups"] == 2, str(j60.get("result", {}).get("exit_price")))
check("every target change is in its history: entry, the day's, after each top-up, 2 trail steps",
      [h["kind"] for h in j60["target_history"]] == ["target", "target_day2", "target_after_topup_first", "trail",
                                                      "trail", "target_after_topup_second"],
      str([h["kind"] for h in j60["target_history"]]))
sF, stF, brF, _ = paper_day(79.0, {"topup_second_loss_pct": 95.0})
at(2026, 10, 23, 9, 30)
PRICE["ltp"] = 20.0
sF.step()
jF = stF.open_job()
check("trailing never goes under the new average + 10%: there it stops (101.75)",
      jF["target_price"] == 101.75 and not jF["trail"]["active"] and "floor" in jF["trail"]["stop_reason"],
      str(jF["target_price"]))
at(2026, 10, 23, 9, 40)
PRICE["ltp"] = 15.0
sF.step()
check("...and stays there", stF.open_job()["target_price"] == 101.75)

sLT, stLT, exLT, _, _ = live_desk(cfg=TIERS)
exLT.close_day()
at(2026, 10, 22, 16, 1)
sLT.step()
exLT.open_market(79.0)
at(2026, 10, 23, 9, 16)
sLT.step()
jLT = stLT.open_job()
n_place = len([e for e in exLT.events if e[0] == "place"])
at(2026, 10, 23, 9, 20)
exLT.px = 76.6
sLT.step()
jLT2 = stLT.open_job()
rsLT = exLT.resting_sells()
check("live: the trailing target is Angel's modifyOrder on the one resting sell - no second sell",
      jLT["decision"]["scenario"] == "topup_50" and len(rsLT) == 1 and rsLT[0]["price"] == jLT2["target_price"]
      and jLT2["target_price"] == round(jLT["target_price"] - 2, 2)
      and len([e for e in exLT.events if e[0] == "place"]) == n_place and any(e[0] == "modify" for e in exLT.events),
      f"{jLT['target_price']} -> {jLT2['target_price']}, resting {[r['price'] for r in rsLT]}")

sW, stW, exW, lgW, sentW = live_desk(day=23, cfg={"amo_at": "17:00"})     # a Friday
exW.close_day()
at(2026, 10, 23, 17, 0)
sW.step()
exW.drop_amos()                                    # Angel drops it on Saturday
at(2026, 10, 24, 17, 0, 5)
sW.step()
at(2026, 10, 25, 17, 0, 5)                         # Sunday: still there
sW.step()
jW = stW.open_job()
check("Friday entry: AMO at 17:00 Friday; dropped Saturday -> placed again Saturday 17:00; kept Sunday",
      [a["action"] for a in jW["amo_history"]] == ["placed", "placed", "kept"]
      and len([e for e in exW.events if e[0] == "place" and e[1] == "AMO"]) == 2
      and "cancelled" in jW["amo_history"][1]["why"], str([(a["slot"], a["action"]) for a in jW.get("amo_history", [])]))
at(2026, 10, 26, 8, 30)
sW.step()
check("...Monday 08:30: Sunday's check is done, nothing more", len(stW.open_job()["amo_history"]) == 3)
exW.open_market(120.0)
at(2026, 10, 26, 9, 16)
sW.step()
check("...Monday: the decision keeps the AMO (one sell at the exchange)",
      stW.open_job()["decision"]["scenario"] == "hold" and len(exW.resting_sells()) == 1)

at(2026, 10, 22, 15, 16)
PRICE["ltp"] = 106.0
sO, stO, brO, lgO, _ = desk()
sO.on_message(msg(3, SAMPLE, 15, 16))
sO.step()
at(2026, 10, 26, 9, 15, 10)                        # the desk was down all of Friday 23
PRICE["ltp"] = 99.0
sO.step()
jO = stO.recent_jobs()[0]
check("the desk down on the planned day (Fri): out at market at the next open, 'overdue_exit'",
      jO["status"] == "closed" and jO["result"]["exit_reason"] == "overdue_exit", str(jO.get("result", {}).get("exit_reason")))

at(2026, 10, 22, 15, 16)
PRICE["ltp"] = 106.0
sC1, stC1, brC1, lgC1, _ = desk()
sC1.on_message(msg(3, SAMPLE, 15, 16))
sC1.step()
at(2026, 10, 24, 11, 0)                            # Saturday: the market shut, the trade open
PRICE["ltp"] = 98.5
sC1.step()
jC1 = stC1.open_job()
rowC1 = [r for r in stats.by_day(stC1.recent_jobs()) if r["job_id"]][0]
check("market shut, a trade open: its last traded price fetched, P&L on it (98.50 vs 106: -7.08%, Rs -488)",
      jC1["last_ltp"] == 98.5 and "market closed" in jC1["last_ltp_source"] and rowC1["live_pct"] == -7.08
      and round(rowC1["live_pnl"]) == -488 and rowC1["now_source"] == jC1["last_ltp_source"], str(rowC1["live_pct"]))
PRICE["ltp"] = 97.0
sC1.step()
check("...not fetched again within 10 minutes", stC1.open_job()["last_ltp"] == 98.5)
sC2 = BtstStrategy(sC1.cfg, stC1, brC1, lambda: MASTER, None, "test_channel", log=lgC1.append, now=lambda: CLOCK["t"])
sC2.resume()
sC2.step()
check("...and fetched at once after a restart", stC1.open_job()["last_ltp"] == 97.0)

SZ = {"trade_amount": 15000, "amount_tolerance_pct": 5}
at(2026, 10, 22, 15, 16)
PRICE["ltp"] = 106.0
sS1, stS1, _, _, _ = desk(cfg=SZ)
sS1.on_message(msg(3, SAMPLE, 15, 16))
sS1.step()
jS1 = stS1.open_job()
check("Rs 15,000 +/- 5%: NIFTY @ 106, lot 65 (Rs 6,890) -> 2 lots = 130 qty, Rs 13,780 (never above Rs 15,750)",
      jS1 and jS1["lots"] == 2 and jS1["position"]["qty"] == 130 and "always below" in jS1["sizing"], str(jS1 and jS1.get("sizing")))
PRICE["ltp"] = 250.0
sS3, stS3, brS3, _, sentS3 = desk(cfg=SZ)
sS3.on_message(msg(3, SAMPLE, 15, 16))
sS3.step()
jS3 = stS3.recent_jobs()[0]
check("...one lot costing more than Rs 15,750 (65 x 250 = Rs 16,250): not traded, said, nothing bought",
      jS3["status"] == "rejected" and "not below" in jS3["reject_reason"] and brS3.n == 0
      and any("not below" in x for x in sentS3), jS3.get("reject_reason", ""))
check("...and the amount is the same every trade - no compounding (the config's Rs 15,000, not the P&L)",
      sS1._size({"lot_size": 65}, 106.0)[0] == 2 and sS1._size({"lot_size": 20}, 475.0)[0] == 1
      and sS1._size({"lot_size": 65}, 82.0)[0] == 2 and sS1._size({"lot_size": 65}, 115.0)[0] == 2)
check("the total stays strictly below Rs 15,750: 2 lots of exactly Rs 7,875 (= 15,750) -> 1 lot; Rs 7,874.95 -> 2",
      sS1._size({"lot_size": 25}, 315.0)[0] == 1 and sS1._size({"lot_size": 25}, 314.998)[0] == 2)
PRICE["ltp"] = 106.0

hb = Logbook(echo=False)
hb.hide("https://t.me/some_chan", "some_chan")
hb.log("INFO  channel | starting the reader on https://t.me/some_chan")
hb.log("[some_chan #12 23 Oct 15:36:13] #BTST TRADE")
hrows, _ = hb.lines()
check("the channel's link and name never reach the log view: replaced by 'channel'",
      all("some_chan" not in r["text"] for r in hrows) and any("[channel #12" in r["text"] for r in hrows),
      str([r["text"] for r in hrows]))
fd2, path2 = tempfile.mkstemp(suffix=".log")
with os.fdopen(fd2, "w") as fh:
    fh.write("[2026-10-23 15:38:51] INFO  channel | [some_chan #22932 23 Oct 15:36:13] old line\n")
hb2 = Logbook(path=path2, echo=False)
hb2.hide("some_chan")
check("...lines already in btst.log too", "some_chan" not in hb2.lines()[0][0]["text"])
os.remove(path2)
sst = web.state(st, store)
check("the page's state carries no channel name (no 'channel' key, none in messages or jobs)",
      "test_channel" not in _json.dumps(sst, default=str) and "channel" not in sst)

section("11. Switching paper <-> live")
from btst import modes                                           # noqa: E402

at(2026, 10, 22, 15, 16)
PRICE["ltp"] = 106.0
sM, stM, brM, lgM, sentM = desk()
sM.on_message(msg(3, SAMPLE, 15, 16))
sM.step()
paper_jid = stM.open_job()["job_id"]
exM = Exchange()
exM.px = 106.0
saved = []


def mk(to):
    return (AngelBtstBroker(exM, sleep=lambda s: None, log=lambda *_: None) if to == "live"
            else PaperBtstBroker(lambda c: PRICE["ltp"], log=lambda *_: None, today=lambda: CLOCK["t"].date()))


at(2026, 10, 22, 15, 20)
mlog = []
rM = modes.switch(sM, "live", make_broker=mk, save_mode=saved.append, notify=sentM.append, log=mlog.append)
jP = stM.get_job(paper_jid)
check("PAPER -> LIVE with a paper trade open: switched at once; the paper trade parked with its state saved",
      rM["ok"] and sM.broker.mode == "live" and saved == ["live"] and jP["status"] == "parked"
      and jP["parked"]["qty"] == 65 and jP["parked"]["avg_price"] == 106.0 and not stM.open_job()
      and "parked" in rM["note"], str(rM))
sM.cfg["markers"] = ["BTST", "Disclaimer"]
sM.on_message(msg(9, SAMPLE.replace("22800", "22850").replace("Call", "Call"), 15, 21))
MASTER_EXTRA = dict(MASTER[1], symbol="NIFTY27OCT2622850CE", token="9", strike="2285000.000000")
sM.master_fn = lambda: MASTER + [MASTER_EXTRA]
sM.llm = None
sM.step()
jL = stM.open_job()
check("...the parked paper trade does not block a live signal the same day: bought LIVE",
      jL and jL["mode"] == "live" and jL["contract"]["symbol"] == "NIFTY27OCT2622850CE" and exM.net > 0,
      str(stM.recent_jobs()[0].get("reject_reason") if not jL else jL["contract"]["symbol"]))
rM2 = modes.switch(sM, "paper", make_broker=mk, save_mode=saved.append, log=mlog.append)
check("LIVE -> PAPER with a live trade open, without the exit choice: refused, nothing changes",
      not rM2["ok"] and rM2.get("need_exit") and sM.broker.mode == "live" and stM.open_job()["job_id"] == jL["job_id"])
at(2026, 10, 22, 16, 30)
rM3 = modes.switch(sM, "paper", exit_trade=True, make_broker=mk, save_mode=saved.append, log=mlog.append)
check("...with the exit choice but the market shut: refused, still LIVE, the trade still open",
      not rM3["ok"] and "market is closed" in rM3["error"] and sM.broker.mode == "live" and stM.open_job())
at(2026, 10, 22, 15, 25)
exM.px = 112.0
rM4 = modes.switch(sM, "paper", exit_trade=True, make_broker=mk, save_mode=saved.append, log=mlog.append)
jL2 = stM.get_job(jL["job_id"])
jP2 = stM.get_job(paper_jid)
check("...with the exit choice in market hours: sold at market (closed 'mode_switch_exit'), then PAPER, "
      "and the parked paper trade resumed and taken back by the paper broker",
      rM4["ok"] and jL2["status"] == "closed" and jL2["result"]["exit_reason"] == "mode_switch_exit" and exM.net == 0
      and sM.broker.mode == "paper" and jP2["status"] == "open" and sM.broker.net_qty(jP2["contract"]) == 65
      and "resumed" in rM4["note"], str(rM4))
rM5 = modes.switch(sM, "paper", make_broker=mk, save_mode=saved.append, log=mlog.append)
check("switching to the mode it is already in changes nothing", rM5["ok"] and "already" in rM5["note"])
at(2026, 10, 22, 15, 26)
sQ, stQ, _, _, _ = desk()
rQ = modes.switch(sQ, "live", make_broker=mk, save_mode=saved.append, log=mlog.append)
rQ2 = modes.switch(sQ, "paper", make_broker=mk, save_mode=saved.append, log=mlog.append)
check("no trade open: a simple switch both ways", rQ["ok"] and rQ2["ok"] and sQ.broker.mode == "paper"
      and saved[-2:] == ["live", "paper"])
stateM = web.state(sM, stM)
check("the page's state lists parked trades", "parked" in stateM and isinstance(stateM["parked"], list))

fd3, path3 = tempfile.mkstemp(suffix=".log")
with os.fdopen(fd3, "w") as fh:
    fh.write("[2026-10-24 17:25:18] INFO  heartbeat | alive\n"
             "Exception occurred during processing of request from ('167.94.146.62', 51160)\n"
             "Traceback (most recent call last):\n  File \"/usr/lib/python3.12/socket.py\", line 707, in readinto\n"
             "ConnectionResetError: [Errno 104] Connection reset by peer\n")
wrows = Logbook(path=path3, echo=False).lines(group="errors")[0]
check("a scanner hanging up on the page (old tracebacks in btst.log) is not shown as an error",
      not wrows, str(wrows)[:200])
os.remove(path3)
wlog = []
srv = web._Server(("127.0.0.1", 0), web.make_handler(st, store, lambda to, exit_trade=False: {}, None))
srv.book = SimpleNamespace(log=wlog.append)
try:
    raise ConnectionResetError(104, "Connection reset by peer")
except ConnectionResetError:
    srv.handle_error(None, ("1.2.3.4", 1))
try:
    raise ValueError("bad request line")
except ValueError:
    srv.handle_error(None, ("1.2.3.4", 2))
srv.server_close()
check("...the page server ignores a client hang-up, and logs any other request error as one line",
      len(wlog) == 1 and "bad request line" in wlog[0] and "web |" in wlog[0], str(wlog))

section("11b. Exit the open trade from the page (btst/modes.py exit_trade, POST /api/exit)")
xlog = []
check("no trade open: nothing to exit", modes.exit_trade(desk()[0], log=xlog.append)["error"] == "no trade is open")
sX, stX, exX, lgX, sentX = live_desk()             # live: 65 @ 106, the DAY target 210 resting
jX = stX.open_job()
toX = jX["target_order"]["order_id"]
at(2026, 10, 22, 15, 50)
rX0 = modes.exit_trade(sX, log=xlog.append)
check("the market shut: refused - the trade still open, nothing cancelled or sold",
      not rX0["ok"] and "market is closed" in rX0["error"] and stX.open_job()
      and not [e for e in exX.events if e[0] == "cancel"], rX0["error"])
at(2026, 10, 22, 15, 20)
exX.px = 120.0
e0 = len(exX.events)
rX = modes.exit_trade(sX, log=xlog.append)
evX = exX.events[e0:]
sells = [i for i, e in enumerate(evX) if e[0] == "place" and e[2] == "SELL"]
jX = stX.get_job(jX["job_id"])
check("live: the target 210 cancelled first (NORMAL), then SELL 65 IOC at market; closed manual_exit @ 120",
      rX["ok"] and rX["exit_reason"] == "manual_exit" and rX["qty"] == 65 and rX["exit_price"] == 120.0
      and [e for e in evX if e[0] == "cancel"] == [("cancel", toX, "NORMAL")] and evX[0][0] == "cancel"
      and len(sells) == 1 and evX[sells[0]][3] == "IOC"
      and evX[sells[0]][4] == "65" and jX["status"] == "closed" and exX.net == 0 and not exX.resting_sells()
      and not stX.open_job(), str(evX))
check("...logged as asked from the page", any("exit asked from the page" in x for x in xlog))
sY, stY, exY, _, _ = live_desk()
exY.tick(215.0)                                     # the target fills at 210 before the desk looks
rY = modes.exit_trade(sY, log=xlog.append)
check("the target had already filled: closed as a target hit at 210, nothing sold at market",
      rY["ok"] and rY["exit_reason"] == "target" and rY["exit_price"] == 210.0
      and not [e for e in exY.events if e[0] == "place" and e[3] == "IOC" and e[2] == "SELL"] and exY.net == 0, str(rY))
sZ, stZ, exZ, _, _ = live_desk()
exZ.cancelOrder = lambda oid, variety: {"status": True, "data": {"orderid": oid}}    # accepted, never cancelled
sZ.broker.confirm_sec = 0
rZ = modes.exit_trade(sZ, log=xlog.append)
check("the cancel not confirmed: nothing sold (never two sells at once) - the trade still open, the target resting",
      not rZ["ok"] and "nothing sold" in rZ["error"] and stZ.open_job() and len(exZ.resting_sells()) == 1
      and exZ.net == 65, str(rZ))
at(2026, 10, 22, 15, 17)
PRICE["ltp"] = 106.0
sW, stW, _, _, _ = desk()
sW.on_message(msg(3, SAMPLE, 15, 17))
sW.step()
at(2026, 10, 23, 10, 0)
PRICE["ltp"] = 130.0
httpX = web.serve(sW, stW, lambda to, exit_trade=False: {}, port=0, host="127.0.0.1",
                  exit_now=lambda: modes.exit_trade(sW, log=xlog.append))
baseX = f"http://127.0.0.1:{httpX.server_address[1]}"
rW = _json.loads(urllib.request.urlopen(urllib.request.Request(baseX + "/api/exit", method="POST"), timeout=10).read())
homeX = urllib.request.urlopen(baseX + "/", timeout=10).read().decode()
httpX.shutdown()
check("paper, the next day: POST /api/exit sells at the price (130), closed manual_exit; the page has the Exit trade button",
      rW["ok"] and rW["exit_reason"] == "manual_exit" and rW["exit_price"] == 130.0 and not stW.open_job()
      and "Exit trade" in homeX and "exitTrade()" in homeX and "/api/exit?what=" in homeX, str(rW))

section("12. GIFT Nifty (information only)")
from btst import gift as G                                       # noqa: E402

check("GIFT direction: a fall is against a CE, a rise against a PE",
      G.against("CE", -80) == "against" and G.against("PE", 80) == "against" and G.against("CE", 60) == "with"
      and G.against("PE", -60) == "with" and G.against("CE", 0.4) == "flat")
GQ = {"price": 22683.0}
gcalls = {"n": 0, "fail": 0}


def fake_gift(today):
    gcalls["n"] += 1
    if gcalls["fail"]:
        gcalls["fail"] -= 1
        raise OSError("nseix down")
    return {"price": GQ["price"], "prev_close": 22565.0, "day_change": GQ["price"] - 22565.0, "underlying": 22600.0,
            "expiry": "27-Oct-2026", "high": 22795.5, "low": 22451.5}


at(2026, 10, 23, 15, 16)                            # a Friday CE trade
PRICE["ltp"] = 106.0
sG, stG, brG, lgG, sentG = desk()
sG.gift_fetch = fake_gift
sG.on_message(msg(3, SAMPLE, 15, 16, day=23))
sG.step()
at(2026, 10, 23, 15, 50)
sG.step()
jG = stG.open_job()
check("the entry day's close: GIFT Nifty's baseline saved (22,683)", jG["gift_close"]["price"] == 22683.0)
at(2026, 10, 24, 1, 0)                              # Saturday 01:00: not the next session's date
sG.step()
check("...no check on a night that is not before the next session (Saturday)", not stG.open_job().get("gift_check"))
at(2026, 10, 26, 1, 0, 5)                           # Monday 01:00
GQ["price"] = 22603.0
gcalls["fail"] = 1
sG.step()
check("Monday 01:00: a failed read is logged and does not stop anything", not stG.open_job().get("gift_check")
      and any("GIFT Nifty check not read" in x for x in lgG))
sG.gift_failed_at -= 400
at(2026, 10, 26, 1, 6)
sG.step()
jG = stG.open_job()
check("...read again 5 min later: -80 points since the close - AGAINST our CE, said on Telegram, saved",
      jG["gift_check"]["move"] == -80.0 and jG["gift_check"]["verdict"] == "against"
      and any("AGAINST our CE" in x for x in sentG), str(jG.get("gift_check")))
n_calls = gcalls["n"]
at(2026, 10, 26, 2, 0)
sG.step()
check("...once a night", gcalls["n"] == n_calls)
check("the page's next session is the trade's (Mon 26 at 02:00 for a Friday trade), not the day after today",
      web.state(sG, stG)["next_session"] == "2026-10-26")
check("...information only: the trade, its target and its orders are untouched",
      jG["status"] == "open" and jG["target_price"] == 210.0 and not jG.get("topups") and not jG.get("decision"))

section("13. Recording a trade's prices, and its chart")
import shutil                                                    # noqa: E402
from btst import recorder as REC                                 # noqa: E402

tmpdir = tempfile.mkdtemp(prefix="btst_rec_")
rc = REC.TickRecorder(folder=tmpdir)
base_s = datetime(2026, 10, 23, 10, 0, tzinfo=IST).timestamp()
wrote = [rc.record("J1", base_s, 100.0), rc.record("J1", base_s + 5, 100.0), rc.record("J1", base_s + 10, 101.5),
         rc.record("J1", base_s + 45, 101.5), rc.record("J1", base_s + 70, 99.0)]
tk = rc.read("J1")
check("the local file: a line when the price changes, or after 30 s unchanged", wrote == [True, False, True, True, True]
      and [p_ for _, p_ in tk] == [100.0, 101.5, 101.5, 99.0], str(wrote))
bb = REC.bars(tk)
check("1-minute bars from the ticks: open/high/low/close per minute",
      len(bb) == 2 and bb[0]["o"] == 100.0 and bb[0]["h"] == 101.5 and bb[0]["c"] == 101.5 and bb[1]["c"] == 99.0)
mg = REC.merge(bb, [{"t": bb[0]["t"], "o": 1, "h": 1, "l": 1, "c": 1}, {"t": bb[1]["t"] + 60000, "o": 98, "h": 98.5, "l": 97, "c": 98}])
check("...a minute with no ticks is filled from Angel's candle, a minute with ticks keeps them",
      len(mg) == 3 and mg[0]["c"] == 101.5 and mg[2]["src"] == "candle")
check("the gzip round trip gives the ticks back", REC.unzip(rc.compress("J1")) == tk)

rw = PriceWatch(rest_quote=None, log=lambda *_: None, use_ws=False, today=lambda: CLOCK["t"].date())
seen_ticks = []
rw.on_tick = lambda tok, px, ts: seen_ticks.append((tok, px))
rw.set_extra([{"token": "77", "symbol": "X77", "exchange": "NFO"}])
rw.see("77", 12.5, 13.0, "websocket")
rw.see("88", 9.0, 9.0, "websocket")
check("the socket's ticks for a recorded contract go to the recorder (others do not)", seen_ticks == [("77", 12.5)])
rw.last_ws_at = 0.0
rw.see("77", 12.6, 13.0, "websocket")
check("...and keep the socket counted as alive with no open trade (no restart every 90 s after an exit)",
      rw.last_ws_at > 0 and rw.ticks >= 1)


def rec_desk():
    at(2026, 10, 22, 15, 16)
    PRICE["ltp"] = 106.0
    s_, st_, br_, lg_, sent_ = desk()
    s_.recorder = REC.TickRecorder(folder=tmpdir)
    s_.candles_fn = lambda c, a, b: [{"t": int(datetime(2026, 10, 23, 14, 0, tzinfo=IST).timestamp() * 1000),
                                      "o": 150.0, "h": 151.0, "l": 149.0, "c": 150.5, "n": 0}] if a.date() == date(2026, 10, 23) else []
    s_.on_message(msg(3, SAMPLE, 15, 16))
    s_.step()
    return s_, st_, br_, lg_


sR, stR, brR, lgR = rec_desk()
jR = stR.open_job()
check("the buy starts the recording: until 15:45 of the next trading day", jR["recording"]["status"] == "recording"
      and jR["recording"]["until"] == "2026-10-23T15:45:00+05:30", str(jR.get("recording")))
tokR = jR["contract"]["token"]


def tick_at(h, m, sec, px):
    at(2026, 10, 23, h, m, sec)
    sR._on_tick(tokR, px, CLOCK["t"].timestamp())


sR.rec_checked = 0
sR.step()
check("...the contract is followed for it", tokR in sR.rec_map)
at(2026, 10, 22, 15, 20)
sR._on_tick(tokR, 107.0, CLOCK["t"].timestamp())
tick_at(9, 15, 5, 120.0)
at(2026, 10, 23, 9, 15, 6)
PRICE["ltp"] = 120.0
sR.step()
tick_at(10, 30, 0, 190.0)
tick_at(11, 0, 0, 211.0)
at(2026, 10, 23, 11, 0, 1)
PRICE["ltp"] = 211.0
sR.step()
check("the target hit at 11:00 closes the trade...", stR.get_job(jR["job_id"])["status"] == "closed")
sR.rec_checked = 0
at(2026, 10, 23, 13, 0)
sR.step()
tick_at(13, 0, 0, 230.0)
tick_at(15, 30, 0, 180.0)
check("...but the recording goes on past the exit (until 15:45)", stR.get_job(jR["job_id"])["recording"]["status"] == "recording"
      and tokR in sR.rec_map and len(sR.recorder.read(jR["job_id"])) == 6, str(len(sR.recorder.read(jR["job_id"]))))
live_chart = sR.chart(jR["job_id"])
check("while recording, the chart comes from the local file", live_chart["source"] == "recording" and len(live_chart["bars"]) == 6)
at(2026, 10, 23, 15, 48)
sR.rec_checked = 0
sR.step()
jR = stR.get_job(jR["job_id"])
tdoc = stR.get_ticks(jR["job_id"], raw=True)
check("after 15:45: saved to MongoDB - 6 prices, 7 one-minute bars (one gap from Angel's candles), gzipped, "
      "with the events; the local file removed",
      jR["recording"]["status"] == "saved" and tdoc["count"] == 6 and len(tdoc["bars"]) == 7
      and tdoc["candle_minutes"] == 1 and REC.unzip(tdoc["gz"])[-1][1] == 180.0
      and [e["kind"] for e in tdoc["events"]][0] == "buy" and tdoc["events"][-1]["kind"] == "exit"
      and not os.path.exists(sR.recorder.path(jR["job_id"])), str({k: tdoc.get(k) for k in ("count", "candle_minutes")}))
ch = sR.chart(jR["job_id"])
b_open = [b for b in ch["bars"] if b["open"]]
b_after = [b for b in ch["bars"] if not b["open"]]
check("the chart from MongoDB: P&L (price - average) x qty while open, the realised P&L after the exit, "
      "'if held' still moving",
      ch["source"] == "mongo" and b_open and b_open[-1]["pnl"] == round((211.0 - 106.0) * 65, 2)
      and b_after and b_after[-1]["pnl"] == ch["exit"]["net_pnl"] and b_after[-1]["hold_pnl"] == round((180 - 106) * 65, 2)
      and b_open[0]["target"] == 210.0, str([(b["c"], b["pnl"], b["hold_pnl"]) for b in ch["bars"]])[:300])
ex = ch["extremes"]
check("max profit / loss over the whole window: the best (+Rs 8,060 at 230, 13:00) came AFTER the exit at 211; "
      "the worst stayed +Rs 65 (107, right after the buy)",
      ex["max_profit"] == round((230 - 106) * 65, 2) and ex["max_profit_after_exit"] and ex["max_profit_price"] == 230.0
      and ex["max_loss"] == 65.0 and not ex["max_loss_after_exit"] and ex["max_profit_at"] == "2026-10-23T13:00+05:30",
      str(ex))
check("...tick by tick from the saved ticks, the chart and the saved figures alike",
      "tick by tick" in ex["basis"] and "tick by tick" in jR["recording"]["extremes"]["basis"]
      and jR["recording"]["extremes"]["max_profit"] == ex["max_profit"], str(ex["basis"]))
rowR =[r for r in stats.by_day(stR.recent_jobs()) if r.get("job_id") == jR["job_id"]][0]
check("...saved with the recording and shown in the trades table's row", rowR["extremes"]["max_profit"] == ex["max_profit"]
      and "recorded" in rowR["extremes"]["basis"])
check("the events for the markers: buy, the targets, the exit",
      [e["kind"] for e in ch["events"]][:1] == ["buy"] and ch["events"][-1]["kind"] == "exit"
      and any(e["kind"] == "target" for e in ch["events"]))
at(2026, 10, 22, 15, 16)
PRICE["ltp"] = 106.0
sN, stN, brN, lgN, _ = desk()                       # a desk without a recorder: the trade is not recorded
sN.on_message(msg(3, SAMPLE, 15, 16))
sN.step()
no_rec = not stN.open_job().get("recording")
sN2 = BtstStrategy(sN.cfg, stN, brN, lambda: MASTER, None, "test_channel", log=lgN.append, now=lambda: CLOCK["t"],
                   recorder=REC.TickRecorder(folder=tmpdir))
sN2.resume()
check("a restart with an open trade that was never recorded starts its recording (to the next session's 15:45)",
      no_rec and stN.open_job()["recording"]["status"] == "recording"
      and stN.open_job()["recording"]["until"] == "2026-10-23T15:45:00+05:30")
at(2026, 10, 22, 15, 16)
PRICE["ltp"] = 106.0
sK, stK, _, lgK, _ = desk()
sK.recorder = REC.TickRecorder(folder=tmpdir)
kcalls = {"n": 0}


def flaky_candles(c, a, b):
    kcalls["n"] += 1
    raise RuntimeError("Access denied because of exceeding access rate")


sK.candles_fn = flaky_candles
sK.on_message(msg(3, SAMPLE, 15, 16))
sK.step()
jK = stK.open_job()
sK._on_tick(jK["contract"]["token"], 106.5, CLOCK["t"].timestamp())
at(2026, 10, 23, 15, 48)
sK.rec_checked = 0
sK.step()
first = stK.get_job(jK["job_id"])["recording"]["status"]
for k in range(2):
    sK.rec_failed[jK["job_id"]] = 0.0
    sK.rec_checked = 0
    sK.step()
check("Angel's candles rate-limited: the save waits and tries again (the local file kept), then saves the ticks alone",
      first == "recording" and stK.get_job(jK["job_id"])["recording"]["status"] == "saved"
      and stK.get_ticks(jK["job_id"])["count"] == 1, f"{first} -> {stK.get_job(jK['job_id'])['recording']['status']}")
old = {"job_id": "OLD", "trade_date": "2026-10-01", "status": "closed", "mode": "paper",
       "position": {"qty": 50, "avg_price": 100.0, "entry_price": 100.0, "entry_qty": 50},
       "result": {"max_ltp": 130.0, "min_ltp": 80.0, "net_pnl": 500}, "contract": {"symbol": "X"}, "signal": {}}
rowO = stats.by_day([old])[0]
check("a trade without a recording: max profit / loss from the high and low seen while it was open",
      rowO["extremes"]["max_profit"] == 1500.0 and rowO["extremes"]["max_loss"] == -1000.0
      and "no recording" in rowO["extremes"]["basis"])
shutil.rmtree(tmpdir, ignore_errors=True)

section("14. A crash or downtime during a recording: the missing minutes from Angel's candles")
tmp2 = tempfile.mkdtemp(prefix="btst_gap_")
asks = []
NO_TRADE = {int(datetime(2026, 10, 23, 9, 40, tzinfo=IST).timestamp() * 1000)}


def gap_candles(c, a, b):
    asks.append((a, b))
    out, t = [], int(a.timestamp()) // 60 * 60_000
    while t < int(b.timestamp() * 1000):
        if t not in NO_TRADE:
            px = 120.0 if t != int(datetime(2026, 10, 23, 9, 30, tzinfo=IST).timestamp() * 1000) else 260.0
            out.append({"t": t, "o": px, "h": px + 1, "l": px - 1, "c": px, "n": 0})
        t += 60_000
    return out


at(2026, 10, 22, 15, 16)
PRICE["ltp"] = 106.0
sA, stA2, brA, lgA, _ = desk()
sA.recorder = REC.TickRecorder(folder=tmp2)
sA.candles_fn = gap_candles
sA.on_message(msg(3, SAMPLE, 15, 16))
sA.step()
jA2 = stA2.open_job()
tokA = jA2["contract"]["token"]
for mm in range(16, 46):                            # the entry day: a tick every minute to the close
    sA._on_tick(tokA, 106.0 + mm / 10, datetime(2026, 10, 22, 15, mm, 20, tzinfo=IST).timestamp())
for mm in range(15, 21):                            # the next morning 09:15 - 09:20 ...
    sA._on_tick(tokA, 110.0, datetime(2026, 10, 23, 9, mm, 20, tzinfo=IST).timestamp())
asks.clear()
# ... then the desk crashes; it is back at 10:00 - a new process, the same files
at(2026, 10, 23, 10, 0)
sB = BtstStrategy(sA.cfg, stA2, brA, lambda: MASTER, None, "test_channel", log=lgA.append, now=lambda: CLOCK["t"],
                  recorder=REC.TickRecorder(folder=tmp2), candles=gap_candles)
sB.resume()
sB.step()
cache = sB.recorder.read_candles(jA2["job_id"])
ticks_kept = len(sB.recorder.read(jA2["job_id"]))
check("after the crash every tick written before it is still there (36), and the minutes the desk was down "
      "(09:21 - 09:57) are filled from Angel's candles at once - one request",
      ticks_kept == 36 and len(asks) == 1 and asks[0][0].strftime("%H:%M") == "09:21"
      and len(cache["bars"]) == 36 and len(cache["checked"]) == 37, f"{ticks_kept} ticks, {len(asks)} asks, "
      f"{len(cache['bars'])} bars, {len(cache['checked'])} checked")
chA = sB.chart(jA2["job_id"])
check("the live chart: ticks + candles, the candle minutes marked", len(chA["bars"]) == 30 + 6 + 36
      and sum(1 for x in chA["bars"] if x.get("src") == "candle") == 36, str(len(chA["bars"])))
exA = sB.extremes(stA2.get_job(jA2["job_id"]))
check("...max profit counts the downtime too: 261 at 09:30 (a candle) - " + str(exA and exA.get("max_profit")),
      exA["max_profit_price"] == 261.0 and exA["max_profit_at"] == "2026-10-23T09:30+05:30" and exA["high"] == 261.0,
      str(exA))
n_asks = len(asks)
at(2026, 10, 23, 10, 3)
sB.step()
check("...not asked again within 5 minutes", len(asks) == n_asks)
sB.rec_backfill_at[jA2["job_id"]] = 0
at(2026, 10, 23, 10, 10)
sB.step()
check("5 minutes on, only the new silent minutes (09:58 - 10:07) are asked - never 09:40 again (no trade then)",
      len(asks) == n_asks + 1 and asks[-1][0].strftime("%H:%M") == "09:58"
      and int(datetime(2026, 10, 23, 9, 40, tzinfo=IST).timestamp() * 1000) in sB.recorder.read_candles(jA2["job_id"])["checked"],
      str([(x.strftime("%H:%M"), y.strftime("%H:%M")) for x, y in asks[-2:]]))
at(2026, 10, 23, 15, 48)
sB.rec_checked = 0
sB.step()
jA3 = stA2.get_job(jA2["job_id"])
tA = stA2.get_ticks(jA2["job_id"], raw=True)
check("the final save: the whole window from ticks + candles (every minute 09:15 - 15:45 there, but the no-trade "
      "one), the cache reused, its file removed",
      jA3["recording"]["status"] == "saved" and tA["count"] == 36 and len(tA["bars"]) == 30 + 389
      and tA["candle_minutes"] == 389 - 6 and not os.path.exists(sB.recorder.candles_path(jA2["job_id"])),
      f"{len(tA['bars'])} bars, {tA['candle_minutes']} from candles")
shutil.rmtree(tmp2, ignore_errors=True)

section("15. A top-up missed (the desk down, or a dip between two looks) is done when seen")
tmp3 = tempfile.mkdtemp(prefix="btst_miss_")
DIP = int(datetime(2026, 10, 23, 9, 40, tzinfo=IST).timestamp() * 1000)


def dip_candles(c, a, b):
    out, t = [], int(a.timestamp()) // 60 * 60_000
    while t < int(b.timestamp() * 1000):
        px = 75.0 if t == DIP else 92.0
        out.append({"t": t, "o": px + 2, "h": px + 3, "l": px, "c": px + 1, "n": 0})
        t += 60_000
    return out


at(2026, 10, 22, 15, 16)
PRICE["ltp"] = 105.0
sM1, stM1, brM1, lgM1, sentM1 = desk()
sM1.recorder = REC.TickRecorder(folder=tmp3)
sM1.candles_fn = dip_candles
sM1.on_message(msg(3, SAMPLE, 15, 16))
sM1.step()
jM = stM1.open_job()
tokM = jM["contract"]["token"]
at(2026, 10, 23, 9, 15, 5)
PRICE["ltp"] = 95.0
sM1.step()                                          # the open: -9.5%, hold
for mm in range(15, 21):
    sM1._on_tick(tokM, 95.0, datetime(2026, 10, 23, 9, mm, 30, tzinfo=IST).timestamp())
# the desk is down 09:21 - 10:00; the price touched 75 (-28.6%) at 09:40 and came back to 90
at(2026, 10, 23, 10, 0)
PRICE["ltp"] = 90.0
sM2 = BtstStrategy(sM1.cfg, stM1, brM1, lambda: MASTER, None, "test_channel", log=lgM1.append, now=lambda: CLOCK["t"],
                   notifier=SimpleNamespace(send=sentM1.append), recorder=REC.TickRecorder(folder=tmp3), candles=dip_candles)
sM2.broker = PaperBtstBroker(lambda c: PRICE["ltp"], log=lambda *_: None, today=lambda: CLOCK["t"].date())
sM2.resume()
sM2.step()                                          # the gap is filled from Angel's candles in this pass
at(2026, 10, 23, 10, 0, 2)
sM2.step()                                          # the next pass sees the dip
jM = stM1.open_job()
mt = (jM.get("missed_topups") or [{}])[0]
check("back at 10:00 after a crash: Angel's candles show the price touched 75 (-28.6%) at 09:40, but it is back at "
      "90 (-14%), outside the range - NOTHING bought; the target 210 -> 115.50 (the average 105 + 10%, safe); said",
      not jM.get("topups") and jM["target_price"] == 115.5 and mt.get("action") == "safe_target"
      and mt.get("low") == 75.0 and (mt.get("low_at") or "").startswith("2026-10-23T09:40") and mt.get("ltp") == 90.0
      and any("nothing bought" in x for x in sentM1) and jM["target_history"][-1]["kind"] == "safe_target",
      str({k: jM.get(k) for k in ("target_price", "missed_topups", "topped_pct")})[:300])
check("...and the session's low is kept on the trade (75, 09:40)", jM["session_low"] == 75.0
      and jM["session_low_day"] == "2026-10-23")
at(2026, 10, 23, 10, 5)
sM2.step()
check("...said once (the level is handled)", len(stM1.open_job()["missed_topups"]) == 1)
at(2026, 10, 23, 10, 30)
PRICE["ltp"] = 78.0
sM2.step()
jM = stM1.open_job()
check("a later LIVE fall to 78 (-25.7%): the normal 50% top-up; the target the larger of cut-25% and the floor "
      "(average + 10%)", jM.get("topped_pct") == 50 and jM["topups"][0]["price"] == 78.0
      and jM["target_price"] == tick_round(jM["position"]["avg_price"] * 1.1), str(jM.get("target_price")))
shutil.rmtree(tmp3, ignore_errors=True)

tmp4 = tempfile.mkdtemp(prefix="btst_miss2_")
DIP2 = int(datetime(2026, 10, 23, 9, 40, tzinfo=IST).timestamp() * 1000)


def deep_candles(c, a, b):
    out, t = [], int(a.timestamp()) // 60 * 60_000
    while t < int(b.timestamp() * 1000):
        px = 50.0 if t == DIP2 else 72.0
        out.append({"t": t, "o": px, "h": px + 1, "l": px, "c": px, "n": 0})
        t += 60_000
    return out


at(2026, 10, 22, 15, 16)
PRICE["ltp"] = 105.0
sD1, stD1, brD1, lgD1, sentD1 = desk()
sD1.recorder = REC.TickRecorder(folder=tmp4)
sD1.on_message(msg(3, SAMPLE, 15, 16))
sD1.step()
at(2026, 10, 23, 9, 15, 5)
PRICE["ltp"] = 95.0
sD1.step()
at(2026, 10, 23, 10, 0)
PRICE["ltp"] = 70.0                                 # back after a crash: it fell to 50 (-52%) at 09:40, now 70 (-33%)
sD2 = BtstStrategy(sD1.cfg, stD1, brD1, lambda: MASTER, None, "test_channel", log=lgD1.append, now=lambda: CLOCK["t"],
                   notifier=SimpleNamespace(send=sentD1.append), recorder=REC.TickRecorder(folder=tmp4), candles=deep_candles)
sD2.broker = PaperBtstBroker(lambda c: PRICE["ltp"], log=lambda *_: None, today=lambda: CLOCK["t"].date())
sD2.resume()
sD2.step()
at(2026, 10, 23, 10, 0, 2)
sD2.step()
jD = stD1.open_job()
check("missed a fall to 50 (-52%); back at 70 (-33%), inside the FIRST range: the 50% top-up at 70 (not the 100%)",
      jD.get("topped_pct") == 50 and jD["topups"][0]["price"] == 70.0 and jD["topups"][0]["step"] == "first",
      str(jD.get("topups")))
shutil.rmtree(tmp4, ignore_errors=True)

at(2026, 10, 22, 15, 16)
PRICE["ltp"] = 100.0
sT, stT, brT, lgT, _ = desk()
sT.recorder = REC.TickRecorder(folder=tempfile.mkdtemp(prefix="btst_tick_"))
sT.on_message(msg(3, SAMPLE, 15, 16))
sT.step()
jT = stT.open_job()
at(2026, 10, 23, 9, 15, 5)
PRICE["ltp"] = 95.0
sT.step()
sT.rec_checked = 0
sT.step()
sT._on_tick(jT["contract"]["token"], 74.0, datetime(2026, 10, 23, 9, 20, 1, tzinfo=IST).timestamp())   # between passes
at(2026, 10, 23, 9, 20, 2)
PRICE["ltp"] = 76.0                                 # the pass sees -24%
sT.step()
jT = stT.open_job()
check("a dip to 74 (-26%) between two looks (a websocket tick), the pass seeing 76 (-24%): topped up",
      jT.get("topped_pct") == 50 and jT["topups"][0]["missed"] and jT["topups"][0]["low"] == 74.0,
      str(jT.get("topups")))
shutil.rmtree(sT.recorder.folder, ignore_errors=True)

section("16. History: any day's trades")
dv1 = s60.day_view("2026-10-22")
dv2 = s60.day_view("2026-10-23")
dvw = s60.day_view("2026-10-24")
j60h = [j for j in dv1["jobs"] if j["job_id"] == j60["job_id"]]
check("the entry day lists the trade as 'entered', with its row (P&L, top-ups, extremes) and the day's messages",
      j60h and j60h[0]["role"] == "entered" and dv1["trading_day"] and dv1["rows"]
      and dv1["rows"][0]["job_id"] == j60["job_id"] and len(dv1["rows"][0]["topups"]) == 2 and dv1["messages"]
      and "channel" not in dv1["messages"][0], str([(j["job_id"], j["role"]) for j in dv1["jobs"]]))
check("...its next session lists it too ('next session'), closed, with the result",
      any(j["job_id"] == j60["job_id"] and j["role"] == "next session" and j["status"] == "closed"
          and j["result"]["exit_reason"] == "target" for j in dv2["jobs"]))
check("a Saturday: no trading day, no trade", not dvw["trading_day"] and dvw["phase"] == "weekend" and not dvw["jobs"])
check("a day with no signal shows its record", storeq.get_day("2026-10-22")["status"] == "no_signal"
      and stq.day_view("2026-10-22")["no_signal"]["messages_read"] == 2)

section("17. Principal and capital over time")
check("sizing from the principal: 10% of Rs 1,50,000 = Rs 15,000 a trade",
      desk(cfg={"principal": 150000, "trade_pct": 10})[0].trade_amount() == 15000.0
      and desk(cfg={"trade_amount": 12000})[0].trade_amount() == 12000.0)
caps = [{"job_id": "A", "mode": "paper", "status": "closed", "trade_date": "2026-10-20", "signal": {"indices": "NIFTY", "strike_price": 22800, "side": "CE"},
         "result": {"closed_at": "2026-10-21T15:14:00+05:30", "net_pnl": -6838.0, "pnl_pct": -30.3, "invested": 22560}},
        {"job_id": "B", "mode": "paper", "status": "closed", "trade_date": "2026-10-22",
         "result": {"closed_at": "2026-10-23T11:00:00+05:30", "net_pnl": 10000.0, "pnl_pct": 66.0, "invested": 15000}},
        {"job_id": "C", "mode": "live", "status": "closed", "trade_date": "2026-10-22",
         "result": {"closed_at": "2026-10-23T12:00:00+05:30", "net_pnl": 500.0}},
        {"job_id": "D", "mode": "paper", "status": "open", "trade_date": "2026-10-26"}]
cp = stats.capital(caps, 150000, "paper")
check("paper capital: Rs 1,50,000 -> 1,43,162 -> 1,53,162 (+2.11%); drawdown Rs 6,838 (4.56%); live kept apart",
      [c["capital"] for c in cp["curve"]] == [143162.0, 153162.0] and cp["capital"] == 153162.0 and cp["pct"] == 2.11
      and cp["max_drawdown"] == 6838.0 and cp["max_drawdown_pct"] == 4.56 and cp["low"] == 143162.0
      and stats.capital(caps, 150000, "live")["capital"] == 150500.0, str(cp)[:200])
sc = web.state(desk(cfg={"principal": 150000, "trade_pct": 10})[0], store)
check("the page's state: capital per mode (live, paper), the rules carry the principal and the trade amount",
      [c["mode"] for c in sc["capital"]] == ["live", "paper"] and sc["rules"]["trade_amount"] == 15000.0
      and sc["rules"]["principal"] == 150000)

# the principal set from the page (btst/modes.py set_principal, POST /api/principal)
clock0, px0 = CLOCK["t"], PRICE["ltp"]
at(2026, 10, 22, 15, 16)
PRICE["ltp"] = 106.0
sP, stP, _, lgP, sentP = desk(cfg={"principal": 150000, "trade_pct": 10, "amount_tolerance_pct": 10})
savedP, plog = [], []
bad = [modes.set_principal(sP, x, save=savedP.append, log=plog.append) for x in ("", "abc", "nan", "0", "999", "1e12", None)]
check("a principal that is not Rs 1,000 - 10 crore is refused: nothing saved, the size unchanged",
      not any(r["ok"] for r in bad) and not savedP and sP.trade_amount() == 15000.0, str(bad[1]))
rP = modes.set_principal(sP, "300000.4", save=savedP.append, notify=sentP.append, log=plog.append)
check("set to Rs 3,00,000: saved, each new trade 10% = Rs 30,000 (cap Rs 33,000), logged and on Telegram",
      rP["ok"] and rP["principal"] == 300000.0 and rP["was"] == 150000.0 and rP["trade_amount"] == 30000.0
      and rP["cap"] == 33000.0 and savedP == [300000.0] and sP.trade_amount() == 30000.0 and not rP["note"]
      and any("Rs 150,000 -> Rs 300,000" in x for x in plog) and any("300,000" in x for x in sentP), str(rP))
check("...the page's state carries the new principal and trade amount",
      web.state(sP, stP)["rules"]["principal"] == 300000.0 and web.state(sP, stP)["rules"]["trade_amount"] == 30000.0)
sP.on_message(msg(3, SAMPLE, 15, 16))
sP.step()
jP0 = stP.open_job()
check("...the next signal is sized on it: the most lots below Rs 33,000",
      jP0 and "for Rs 30,000 +/- 10%" in (jP0.get("sizing") or "") and "always below Rs 33,000" in jP0["sizing"]
      and jP0["position"]["entry_qty"] * jP0["position"]["entry_price"] < 33000, (jP0 or {}).get("sizing"))
rP2 = modes.set_principal(sP, 100000, save=savedP.append, log=plog.append)
check("set again with a trade open: allowed; the open trade keeps its size (said); the next trade Rs 10,000",
      rP2["ok"] and sP.trade_amount() == 10000.0 and "keeps its size" in rP2["note"]
      and stP.open_job()["position"]["qty"] == jP0["position"]["qty"], str(rP2))
httpP = web.serve(sP, stP, lambda to, exit_trade=False: {}, port=0, host="127.0.0.1",
                  set_principal=lambda a: modes.set_principal(sP, a, log=plog.append))
baseP = f"http://127.0.0.1:{httpP.server_address[1]}"
postP = lambda u: _json.loads(urllib.request.urlopen(urllib.request.Request(baseP + u, method="POST"), timeout=10).read())
rW, rW2, homeP = postP("/api/principal?amount=250000"), postP("/api/principal?amount=x"), \
    urllib.request.urlopen(baseP + "/", timeout=10).read().decode()
httpP.shutdown()
check("POST /api/principal sets it; a bad figure is refused; the page has the Set principal row",
      rW["ok"] and rW["trade_amount"] == 25000.0 and not rW2["ok"] and sP.trade_amount() == 25000.0
      and 'id="capin"' in homeP and "Set principal" in homeP and "/api/principal?amount=" in homeP, str(rW2))
pfile, pfile0 = os.path.join(tempfile.mkdtemp(), ".btst_principal"), run_btst.PRINCIPAL_FILE
run_btst.PRINCIPAL_FILE = pfile
none_yet = run_btst.read_principal()
open(pfile, "w").write("250000")
got_p = run_btst.read_principal()
open(pfile, "w").write("junk")
junk_p = run_btst.read_principal()
run_btst.PRINCIPAL_FILE = pfile0
check("a restart keeps it: .btst_principal over config/btst.json; none or junk - the config's stands",
      none_yet is None and got_p == 250000.0 and junk_p is None)
CLOCK["t"], PRICE["ltp"] = clock0, px0

section("18. Alerts to the Telegram channel (as the user, not the bot)")
from btst.notify import ChannelNotifier                          # noqa: E402

got, nlog, fails = [], [], {"n": 1}


def fake_send(text, channel=None, log=print):
    if "flaky" in text and fails["n"]:
        fails["n"] -= 1
        return False
    got.append((channel, text))
    return True


cn = ChannelNotifier(channel="Boom_bull", send_fn=fake_send, log=nlog.append, retry_sec=0).start()
for t in ("🌙 <b>BTST</b> BOUGHT x65", "flaky one", "🌙 <b>BTST</b> CLOSED"):
    cn.send(t)
cn.stop(wait=5)
check("alerts go to the channel named in .angel.env, in order; a failed send is tried once more",
      [t for _, t in got] == ["🌙 <b>BTST</b> BOUGHT x65", "flaky one", "🌙 <b>BTST</b> CLOSED"]
      and all(ch == "Boom_bull" for ch, _ in got) and cn.sent == 3 and cn.failed == 0, str(got))
got.clear()
cn2 = ChannelNotifier(channel="Boom_bull", send_fn=lambda *a, **k: False, log=nlog.append, retry_sec=0).start()
cn2.send("never")
cn2.stop(wait=5)
check("...two failures: logged and dropped, the desk goes on", cn2.failed == 1
      and any("not sent to the channel" in x for x in nlog))

section("19. GIFT Nifty from 09:11 to 09:15 sets the target (owner, 3 Nov 2026)")
GT = {"price": 22600.0, "fail": 0}


def gift_at(today):
    if GT["fail"]:
        GT["fail"] -= 1
        raise OSError("nseix down")
    return {"price": GT["price"], "prev_close": 22550.0, "day_change": GT["price"] - 22550.0, "underlying": 22600.0,
            "expiry": "27-Oct-2026", "high": GT["price"], "low": 22500.0}


def gift_desk(model=None, text=SAMPLE, cfg=None):
    """Bought at 106 on Thu 22 Oct, signal 105, target 210; GIFT Nifty 22,600 at the close and at 16:35."""
    at(2026, 10, 22, 15, 16)
    PRICE["ltp"] = 106.0
    s_, st_, br_, lg_, sent_ = desk(model=model, cfg={**TIERS, "gift_target_enabled": True, "gift_target_deduct": 0.2,
                                                      "gift_target_modify_gap_sec": 0, **(cfg or {})})
    s_.gift_fetch = gift_at
    GT.update(price=22600.0, fail=0)
    s_.on_message(msg(3, text, 15, 16))
    s_.step()
    at(2026, 10, 22, 15, 50)
    s_.step()
    at(2026, 10, 22, 16, 36)                    # GIFT's evening session open: the morning's baseline
    s_.step()
    return s_, st_, br_, lg_, sent_


def gift_0913(points, model=None, text=SAMPLE, cfg=None):
    s_, st_, br_, lg_, sent_ = gift_desk(model, text, cfg)
    GT["price"] = 22600.0 + points
    at(2026, 10, 23, 9, 13, 2)
    s_.step()
    return s_, st_, br_, lg_, sent_


s19, st19, br19, lg19, sent19 = gift_desk()
GT["price"] = 22790.0
at(2026, 10, 23, 9, 10, 30)
s19.step()
check("09:10: not yet - the target is 210, nothing decided", not st19.open_job().get("gift_target")
      and st19.open_job()["target_price"] == 210.0)
at(2026, 10, 23, 9, 13, 2)
s19.step()
j19 = st19.open_job()
g19 = j19.get("gift_target") or {}
check("09:13, GIFT +190 since its 16:35 open: min(3.9, 2 + 90/100 - 0.2) = 2.7 x the signal's 105 = 283.50, in at once",
      g19.get("action") == "raise" and g19.get("favour") == 190.0 and g19.get("mult") == 2.7
      and j19["target_price"] == 283.5 and j19["target_mult"] == 2.7 and g19.get("applied")
      and j19["target_history"][-1]["kind"] == "gift_target", str(g19)[:300])
check("...on the SIGNAL's price (105), not the buy (106): 2.7 x 105 = 283.50, not 2.7 x 106 = 286.20",
      j19["signal"]["price"] == 105 and j19["position"]["entry_price"] == 106.0 and j19["target_price"] == 283.5)
check("...said on Telegram, measured since 16:35 on the entry day",
      g19.get("measured") == "since 16:35 on the entry day" and any("2.7 x" in x and "283.50" in x for x in sent19))
reads19 = {r["kind"]: r for r in j19.get("gift_reads") or []}
check("every GIFT Nifty read kept on the job: the close and 16:35 at 22,600, the morning 22,790 (price, day "
      "change, expiry)",
      reads19.get("close", {}).get("price") == 22600.0 and reads19.get("morning", {}).get("price") == 22790.0
      and reads19["morning"]["day_change"] == 240.0
      and [r["kind"] for r in j19["gift_reads"]] == ["close", "base", "night", "morning"]
      and reads19["morning"]["expiry"] == "27-Oct-2026", str(j19.get("gift_reads"))[:300])
row19 = next(r for r in stats.by_day([j19]) if r.get("job_id") == j19["job_id"])
check("...and in the trades table's row: morning 22,790, +190, target 210 -> 283.50 at 2.7 x, the close 22,600",
      row19["gift"]["morning"] == 22790.0 and row19["gift"]["move"] == 190.0 and row19["gift"]["action"] == "raise"
      and row19["gift"]["target_before"] == 210.0 and row19["gift"]["target"] == 283.5 and row19["gift"]["mult"] == 2.7
      and row19["gift"]["close"] == 22600.0 and row19["gift"]["base"] == 22600.0
      and row19["timeline"]["gift"] == j19["gift_reads"], str(row19["gift"]))
at(2026, 10, 23, 9, 14)
s19.step()
check("...once a trade", len([h for h in st19.open_job()["target_history"] if h["kind"] == "gift_target"]) == 1)
at(2026, 10, 23, 9, 15, 40)
PRICE["ltp"] = 120.0
s19.step()
j19 = st19.open_job()
check("the open: the day's target goes in at 283.50, not 210",
      j19["orders"][-1]["kind"] == "target_day2" and j19["orders"][-1]["price"] == 283.5, str(j19["orders"][-1]))
at(2026, 10, 23, 11, 0)
PRICE["ltp"] = 295.0
s19.step()
r19 = st19.get_job(j19["job_id"]).get("result") or {}
check("...and it fills there: CLOSED at 283.50, a target hit", r19.get("exit_price") == 283.5 and r19.get("target_hit"))

for pts, mult, tp in ((160, 2.4, 252.0), (250, 3.3, 346.5), (310, 3.9, 409.5), (400, 3.9, 409.5)):
    s_, st_, *_ = gift_0913(pts)
    j_ = st_.open_job()
    check(f"GIFT +{pts}: {mult:g} x = {tp:.2f}" + (" (3.9 x at most)" if mult == 3.9 else
                                                   " (160 is enough)" if pts == 160 else ""),
          j_["gift_target"]["mult"] == mult and j_["target_price"] == tp, str(j_.get("gift_target"))[:200])
for pts, what in ((159, "+159: under 160"), (-190, "-190: against our CE")):
    s_, st_, br_, lg_, sent_ = gift_0913(pts)
    j_ = st_.open_job()
    check(f"GIFT {what} - the target stays 210, said so", j_["gift_target"]["action"] == "kept"
          and j_["target_price"] == 210.0 and any("the target stays 210.00" in x for x in sent_),
          str(j_.get("gift_target"))[:200])

s_, st_, *_ = gift_0913(190, cfg={"gift_target_deduct": 0.1})
check("gift_target_deduct is the setting: 0.1 -> 2.8 x = 294.00", st_.open_job()["gift_target"]["mult"] == 2.8
      and st_.open_job()["target_price"] == 294.0)

pe = SAMPLE.replace("Call Buy 105", "PUT buy 105")
s_, st_, *_ = gift_0913(-190, model=Model(dict(GOOD, side="PE")), text=pe)
j_ = st_.open_job()
check("a PE: GIFT -190 is in its favour - 2.7 x = 283.50", j_["signal"]["side"] == "PE"
      and j_["gift_target"]["favour"] == 190.0 and j_["target_price"] == 283.5, str(j_.get("gift_target"))[:200])

s_, st_, br_, lg_, sent_ = gift_0913(190)
at(2026, 10, 23, 9, 15, 40)
PRICE["ltp"] = 95.0
s_.step()
at(2026, 10, 23, 10, 0)
PRICE["ltp"] = 78.0
s_.step()
j_ = st_.open_job()
check("a top-up works from the new target: -26.4% -> +1 lot @ 78, target 283.50 cut 25% = 212.65, trailing from it",
      j_["topped_pct"] == 50 and j_["topups"][0]["target_before"] == 283.5 and j_["target_price"] == 212.65
      and j_["trail"]["initial"] == 212.65 and j_["trail"]["floor"] == 101.2,
      str({k: j_.get(k) for k in ("target_price", "trail")})[:200])
at(2026, 10, 23, 10, 30)
PRICE["ltp"] = 75.5
s_.step()
check("...and trails 1 point per point below the buy: 210.65", st_.open_job()["target_price"] == 210.65)

s_, st_, br_, lg_, sent_ = gift_desk()
GT.update(price=22790.0, fail=1)
at(2026, 10, 23, 9, 13, 2)
s_.step()
check("09:13, NSE IX down: logged, nothing decided yet", not st_.open_job().get("gift_target")
      and any("GIFT Nifty" in x and "not read" in x for x in lg_))
check("...the failed try is not saved - only prices fetched are",
      [r["kind"] for r in st_.open_job().get("gift_reads") or []] == ["close", "base"],
      str(st_.open_job().get("gift_reads")))
at(2026, 10, 23, 9, 13, 12)
s_.gift_failed_at -= 10
s_.step()
check("...not tried again 10 s later (every 20 s)", not st_.open_job().get("gift_target"))
at(2026, 10, 23, 9, 13, 24)
s_.gift_failed_at -= 12
s_.step()
j_ = st_.open_job()
check("...read again 22 s after the failure, before the open: 2.7 x = 283.50 - saved once",
      j_["gift_target"]["action"] == "raise" and j_["target_price"] == 283.5
      and [r["kind"] for r in j_["gift_reads"]] == ["close", "base", "morning"], str(j_.get("gift_target"))[:200])

s_, st_, br_, lg_, sent_ = gift_desk()
GT.update(price=22790.0, fail=100)
at(2026, 10, 23, 9, 13, 2)
s_.step()
at(2026, 10, 23, 9, 14, 30)
s_.gift_failed_at -= 100
s_.step()
check("09:14:30, still down: nothing decided", not st_.open_job().get("gift_target"))
at(2026, 10, 23, 9, 15, 5)
PRICE["ltp"] = 120.0
GT["fail"] = 0
s_.gift_failed_at -= 100
s_.step()
j_ = st_.open_job()
check("not read by 09:15 (the open): the target is not updated - 210 goes in for the day, said so",
      j_["gift_target"]["action"] == "unread" and j_["target_price"] == 210.0
      and j_["target_order"]["kind"] == "target_day2" and j_["target_order"]["price"] == 210.0
      and any("not read by 09:15" in x for x in sent_), str(j_.get("gift_target")))
check("...with how many morning reads were tried, and the last error", j_["gift_target"]["tries"] >= 2
      and "nseix down" in j_["gift_target"]["error"], str(j_["gift_target"]))
at(2026, 10, 23, 9, 16)
s_.step()
check("...not read after the open, even with NSE IX back", st_.open_job()["gift_target"]["action"] == "unread"
      and st_.open_job()["target_price"] == 210.0)

sL, stL, exL, lgL, sentL = live_desk(cfg={"gift_target_enabled": True, "gift_target_deduct": 0.2,
                                            "gift_target_modify_gap_sec": 0})
sL.gift_fetch = gift_at
GT.update(price=22600.0, fail=0)
at(2026, 10, 22, 15, 45)
sL.step()
exL.close_day()
at(2026, 10, 22, 16, 1)
sL.step()
at(2026, 10, 22, 16, 36)
sL.step()
amoL = stL.open_job()["amo"]
at(2026, 10, 23, 9, 0)
exL.send_amos()                                  # Angel sends the AMO to the exchange: a new order id
GT["price"] = 22790.0
at(2026, 10, 23, 9, 13, 2)
sL.step()
jL = stL.open_job()
liveL = exL.rows[amoL["uid"]]["orderid"]
check("live: the AMO waiting for the open is modified to 283.50 before the open - variety NORMAL (Angel refuses "
      "AMO on a modify), by its id at the exchange since 09:00 (read by its uid) - not a second sell",
      liveL != amoL["order_id"] and [e for e in exL.events if e[0] == "modify"] == [("modify", liveL, "NORMAL", "283.50")]
      and jL["target_price"] == 283.5 and len(exL.resting_sells()) == 1 and exL.resting_sells()[0]["price"] == 283.5,
      str([e for e in exL.events if e[0] == "modify"]))
exL.open_market(120.0)
at(2026, 10, 23, 9, 15, 5)
sL.step()
exL.tick(295.0)
at(2026, 10, 23, 9, 20)
sL.step()
rL = stL.get_job(jL["job_id"]).get("result") or {}
check("...kept at the open, and it fills at 283.50", rL.get("exit_price") == 283.5 and rL.get("target_hit"), str(rL)[:160])

from btst import chart as CH19                                   # noqa: E402

ms19 = lambda *a: int(datetime(*a, tzinfo=IST).timestamp() * 1000)
jx = {"trade_date": "2026-10-22", "position": {"qty": 65, "entry_qty": 65, "avg_price": 106.0, "entry_price": 106.0,
                                               "entry_at": "2026-10-22T15:16:00+05:30"},
      "result": {"closed_at": "2026-10-23T11:00:00+05:30"}}
bx = [{"t": ms19(2026, 10, 22, 15, 20), "o": 106, "h": 300.0, "l": 104.0, "c": 110},
      {"t": ms19(2026, 10, 23, 10, 0), "o": 150, "h": 200.0, "l": 140.0, "c": 190},
      {"t": ms19(2026, 10, 23, 12, 0), "o": 240, "h": 250.0, "l": 230.0, "c": 245}]
ex19 = CH19.extremes(jx, bx)
check("the next day's high, apart from the entry day's, after the exit too: 250 at 12:00 (the overall high 300 "
      "was the entry day)", ex19["high"] == 300.0 and ex19["day2_high"] == 250.0
      and ex19["day2_high_at"] == "2026-10-23T12:00+05:30", str(ex19)[:200])
check("...and the table row carries the signal's price and the target multiple for GIFT vs max target",
      row19["signal_price"] == 105 and row19["target_mult"] == 2.7)

check("the page has the rule's settings", all(k in web.state(s19, st19)["rules"]
                                            for k in ("gift_target_at", "gift_target_min_points",
                                                      "gift_target_max_mult", "gift_target_deduct")))

section("20. A special session: Muhurat trading, Sunday 8 Nov 2026, 14:20 - 15:40")
from btst import special as SP                                     # noqa: E402

MUH = {"2026-11-08": {"name": "Muhurat trading", "open": "14:20", "close": "15:40"}}
c21 = {"market_open": "09:15", "market_close": "15:45", "special_sessions": MUH}
sun, mon = date(2026, 11, 8), date(2026, 11, 9)
moved = {k: SP.at(c21, sun, k, v) for k, v in (("market_open", "09:15"), ("gift_target_at", "09:11"),
                                                ("gift_target_until", "09:15"), ("session_refresh_at", "09:14"),
                                                ("exit_at", "15:14"), ("scan_start", "15:15"), ("scan_end", "15:45"),
                                                ("market_close", "15:45"), ("amo_at", "17:00"))}
check("8 Nov: the times move with the session - GIFT Nifty for the target 14:16 (until 14:20), the login 14:19, "
      "out at 15:09, signals 15:10 - 15:40; the AMO time stays 17:00",
      moved == {"market_open": "14:20", "gift_target_at": "14:16", "gift_target_until": "14:20",
                "session_refresh_at": "14:19", "exit_at": "15:09", "scan_start": "15:10", "scan_end": "15:40",
                "market_close": "15:40", "amo_at": "17:00"}, str(moved))
check("...any time set on the day's line is used as set; Monday is as always",
      SP.at(dict(c21, special_sessions={"2026-11-08": dict(MUH["2026-11-08"], exit_at="15:00")}), sun,
            "exit_at", "15:14") == "15:00" and SP.at(c21, mon, "exit_at", "15:14") == "15:14")
ph = [SP.phase(c21, datetime(2026, 11, 8, h, m, tzinfo=IST)) for h, m in ((13, 0), (14, 10), (14, 20), (15, 39), (15, 40))]
check("a Sunday, open 14:20 - 15:40 (pre-open from 14:05); Saturday stays a weekend",
      ph == ["closed", "preopen", "open", "open", "closed"]
      and SP.phase(c21, datetime(2026, 11, 7, 11, 0, tzinfo=IST)) == "weekend", str(ph))
check("...a trading day; Saturday and the 10 Nov holiday are not",
      SP.trading_day(c21, sun) and SP.trading_day(c21, mon) and not SP.trading_day(c21, date(2026, 11, 7))
      and not SP.trading_day(c21, date(2026, 11, 10)))
check("...a line without both times is ignored", not SP.special({"special_sessions": {"2026-11-08": {"open": "14:20"}}}, sun))

MASTER += [{"name": "NIFTY", "instrumenttype": "OPTIDX", "symbol": "NIFTY09NOV2622800CE", "token": "21",
            "strike": "2280000.000000", "expiry": "09NOV2026", "lotsize": "65", "exch_seg": "NFO", "tick_size": "5.000000"}]


def nov(i, h, mi, d):
    return SimpleNamespace(id=i, raw_text=SAMPLE, text=SAMPLE, date=datetime(2026, 11, d, h, mi, tzinfo=IST))


m21 = {"scan_end": "15:45", "market_close": "15:45", "special_sessions": MUH}
at(2026, 11, 6, 15, 20)
PRICE["ltp"] = 100.0
s21, st21, b21, lg21, sent21 = desk(cfg=m21)
s21.on_message(nov(1, 15, 20, 6))
s21.step()
j21 = st21.open_job()
check("Friday 6 Nov: bought; its next session is Sunday's Muhurat (then Monday, then Wednesday past the 10th)",
      j21 and j21["contract"]["symbol"] == "NIFTY09NOV2622800CE" and s21._next_session(date(2026, 11, 6)) == sun
      and s21._next_session(sun) == mon and s21._next_session(mon) == date(2026, 11, 11))
at(2026, 11, 7, 11, 0)
s21.step()
at(2026, 11, 8, 13, 0)
s21.step()
st_ = s21.status()
check("Saturday, and Sunday before 14:20: nothing done; the page shows the session",
      not st21.get_job(j21["job_id"]).get("decision") and st_["market"] == "closed"
      and st_["special_sessions"][0]["exit_at"] == "15:09" and st_["rules"]["exit_at"] == "15:09")
at(2026, 11, 8, 14, 20, 5)
PRICE["ltp"] = 90.0
s21.step()
j21 = st21.get_job(j21["job_id"])
check("14:20: the session open - the decision (hold), the target placed again; 'out at 15:09' said",
      (j21.get("decision") or {}).get("scenario") == "hold" and j21["orders"][-1]["kind"] == "target_day2"
      and any("out at 15:09" in x for x in sent21), str(j21.get("decision")))
at(2026, 11, 8, 15, 8)
s21.step()
check("...still open at 15:08", st21.get_job(j21["job_id"])["status"] == "open")
at(2026, 11, 8, 15, 9, 1)
PRICE["ltp"] = 95.0
s21.step()
r21 = st21.get_job(j21["job_id"]).get("result") or {}
check("15:09: target not hit - sold at market, time_exit", r21.get("exit_reason") == "time_exit"
      and r21.get("exit_price") == 95.0, str(r21)[:120])
s21.on_message(nov(2, 15, 5, 8))
s21.on_message(nov(3, 15, 20, 8))
at(2026, 11, 8, 15, 20, 30)
PRICE["ltp"] = 100.0
s21.step()
k21 = st21.open_job()
check("a signal posted 15:05 is not read; one at 15:20 (in 15:10 - 15:40) is BOUGHT - trade date Sunday",
      not st21.message_seen("test_channel", 2) and k21 and k21["trade_date"] == "2026-11-08"
      and k21["position"]["qty"] == 65, str((k21 or {}).get("trade_date")))
at(2026, 11, 8, 15, 41)
s21.step()
check("15:41: the session over - nothing managed", not s21.managing and s21.status()["market"] == "closed")
at(2026, 11, 9, 9, 15, 40)
PRICE["ltp"] = 120.0
s21.step()
k21 = st21.get_job(k21["job_id"])
at(2026, 11, 9, 15, 10)
s21.step()
check("Monday: its session open at 09:15 as always; still held at 15:10 (out at 15:14)",
      (k21.get("decision") or {}).get("scenario") == "hold" and st21.get_job(k21["job_id"])["status"] == "open"
      and s21.c("exit_at") == "15:14")


def live21(send):
    """Live: bought Friday, the AMO target placed at 16:01; Sunday 14:20 the
    session opens - Angel sent the AMO (send) or not."""
    ex = Exchange()
    conf = dict(m21, scan_start="15:15", amo_at="16:01", amo_until="08:55", exit_at="15:14")
    ex.after_hours = lambda: SP.phase(dict(conf, market_close="15:45"), CLOCK["t"]) != "open"
    store = MongoStore(client=_Client(), db_name="sp")
    base = {"lots": 1, "decide_at": "09:15:30", "target_mult": {"default": 2.0}, "markers": ["BTST", "Disclaimer"],
            "ai_fallback_regex": True, "ltp_poll_sec": 0, "order_poll_sec": 0, "amo_exit": True, "amo_tries": 3,
            "amo_retry_sec": 300, "gift_target_enabled": False, **OLD_TOPUP, **NO_HEDGE}
    s_ = BtstStrategy(dict(base, **conf), store, AngelBtstBroker(ex, sleep=lambda s: None, log=lambda *_: None),
                      lambda: MASTER, Model(GOOD), "test_channel", log=[].append, now=lambda: CLOCK["t"],
                      notifier=SimpleNamespace(send=lambda *_: None), cost_model=CostModel.load())
    at(2026, 11, 6, 15, 20)
    s_.on_message(nov(1, 15, 20, 6))
    s_.step()
    ex.close_day()
    at(2026, 11, 6, 16, 1)
    s_.step()
    at(2026, 11, 7, 16, 1)
    s_.step()
    for r in ex.rows.values():
        if r["amo"] and send:
            r["exchtime"] = r["exchorderupdatetime"] = "08-Nov-2026 14:05:00"
        elif r["amo"]:                              # as Angel shows an AMO it holds (7 Nov 2026)
            r.update(orderstatus="open", exchtime="", exchorderupdatetime="")
    if send:
        ex.send_amos()
    ex.px = 110.0
    at(2026, 11, 8, 14, 20, 5)
    s_.step()
    return s_, store, ex


from btst.broker import _state as _bstate                         # noqa: E402

held = {"orderid": "11062be5c625AO", "variety": "AMO", "status": "open", "orderstatus": "open", "text": "",
        "exchorderupdatetime": "", "exchtime": "", "updatetime": "06-Nov-2026 17:00:02"}
check("an AMO Angel holds (its row on 7 Nov 2026: open, no exchange time) reads as not sent; at the exchange, "
      "or a row without those fields, it does not",
      _bstate(held)["not_sent"] and not _bstate(dict(held, exchtime="08-Nov-2026 14:05:00"))["not_sent"]
      and not _bstate({"orderstatus": "open"})["not_sent"]
      and _bstate({"orderstatus": "after market order req received"})["not_sent"])
sX, stX, exX = live21(send=False)
jX = stX.open_job()
amoX = [e for e in exX.events if e[0] == "place" and e[1] == "AMO"]
cx = [e for e in exX.events if e[0] == "cancel"]
rest = exX.resting_sells()
check("live: the AMO Angel did not send by the 14:20 open is cancelled, a normal target SELL 65 @ 210 put in - "
      "one sell at the exchange", len(amoX) == 1 and len(cx) == 1 and len(rest) == 1
      and rest[0]["variety"] == "NORMAL" and rest[0]["orderstatus"] == "open" and rest[0]["price"] == 210.0
      and jX["orders"][-1]["kind"] == "target_day2", str(exX.events[-4:]))
sY, stY, exY = live21(send=True)
check("...an AMO Angel did send is kept - no cancel, no second sell",
      not [e for e in exY.events if e[0] == "cancel"] and len(exY.resting_sells()) == 1
      and any(h["kind"] == "kept_at_open" for h in stY.open_job()["target_history"]))
exX.px = 120.0
at(2026, 11, 8, 15, 9, 1)
sX.step()
rX = stX.get_job(jX["job_id"]).get("result") or {}
check("...15:09: the target cancelled, sold at market", rX.get("exit_reason") == "time_exit" and exX.net == 0
      and not exX.resting_sells(), str(rX)[:120])

at(2026, 11, 8, 14, 19, 5)
TCLK["t"] += 4000
n21 = logins["n"]
ss.daily("14:19", SP.trading_day(c21, sun))
check("the Angel login is refreshed on the special session's day too (14:19)", logins["n"] == n21 + 1)

section("21. Above the freeze quantity: one order in several (owner, 9 Nov 2026)")
FZ = {"NIFTY": 1800, "SENSEX": 1000, "FINNIFTY": 1800}
fza = FakeAngel()
fzb = AngelBtstBroker(fza, freeze_qty=FZ, sleep=lambda s: None, log=lambda *_: None)
CS = find_option(MASTER, "SENSEX", 73000, "PE", date(2026, 10, 22))
check("NIFTY 1,800 = 27 lots of 65 (1,755) an order, the rest last; at or under it one order; SENSEX 1,000 = "
      "50 lots of 20; an index with no freeze set, or none at all, one order",
      fzb._slices(C, 1950) == [1755, 195] and fzb._slices(C, 1755) == [1755] and fzb._slices(C, 3510) == [1755, 1755]
      and fzb._slices(CS, 1200) == [1000, 200] and fzb._slices(dict(C, index="MIDCPNIFTY"), 5000) == [5000]
      and AngelBtstBroker(fza)._slices(C, 5000) == [5000])
b = fzb.buy_market(C, 1950)
check("a market BUY of 1,950: two IOCs, 1,755 then 195 - one order to the desk, both fills read back",
      [p["quantity"] for p in fza.placed] == ["1755", "195"] and b["ok"] and b["filled"] == 1950
      and b["avg_price"] == 101.5 and b["status"] == "complete" and b["order_id"] == "1 + 2" and len(b["legs"]) == 2, str(b)[:160])
t = fzb.place_limit_sell(C, 1950, 210.0)
st_ = fzb.order_state(t)
check("a target of 1,950: two LIMIT DAY sells at 210, one order (legs); open, nothing filled",
      t["ok"] and [(p["quantity"], p["price"], p["duration"]) for p in fza.placed[2:]] == [("1755", "210.00", "DAY"),
                                                                                       ("195", "210.00", "DAY")]
      and st_ == {"status": "open", "final": False, "filled": 0, "avg": 0.0, "text": "", "not_sent": False}, str(st_))
fza.rows["u3"].update(orderstatus="complete", filledshares="1755", averageprice="210")
st_ = fzb.order_state(t)
check("...one part filled: still open, 1,755 filled @ 210 - complete only when every part is",
      st_["status"] == "open" and not st_["final"] and st_["filled"] == 1755 and st_["avg"] == 210.0, str(st_))
st_ = fzb.cancel(t)
check("...cancel: only the part still open is cancelled; final, 1,755 filled",
      fza.cancelled == ["4"] and st_["final"] and st_["status"] == "cancelled" and st_["filled"] == 1755, str(st_))
fzr = FakeAngel()
_one = fzr.placeOrderFullResponse
fzr.placeOrderFullResponse = lambda p: _one(p) if not fzr.placed else {"status": False, "message": "RMS: blocked",
                                                                       "data": ""}
r_ = AngelBtstBroker(fzr, freeze_qty=FZ, sleep=lambda s: None, log=lambda *_: None).place_limit_sell(C, 1950, 210.0)
check("all or none: the second part refused - the first cancelled, the target not ok (never only partly in)",
      not r_["ok"] and "slice 2 of 2" in r_["error"] and "RMS: blocked" in r_["error"] and fzr.cancelled == ["1"]
      and fzr.rows["u1"]["orderstatus"] == "cancelled", str(r_.get("error")))


class Thin(FakeAngel):
    """IOCs find `room` units each (then nothing)."""
    def __init__(self, room):
        super().__init__()
        self.room = list(room)

    def placeOrderFullResponse(self, p):
        r = super().placeOrderFullResponse(p)
        f = min(int(p["quantity"]), self.room.pop(0) if self.room else 0)
        self.rows[r["data"]["uniqueorderid"]].update(filledshares=str(f), averageprice="101.5" if f else "0",
                                                      orderstatus="complete" if f == int(p["quantity"]) else "cancelled")
        return r


th = Thin([1000, 950])
b = AngelBtstBroker(th, freeze_qty=FZ, sleep=lambda s: None, log=lambda *_: None).buy_market(C, 1950)
check("a part that fills only some: the rest goes in the next order (1,755 -> 1,000 filled, then 950)",
      [p["quantity"] for p in th.placed] == ["1755", "950"] and b["filled"] == 1950 and b["status"] == "complete")
th = Thin([1755, 0])
b = AngelBtstBroker(th, freeze_qty=FZ, sleep=lambda s: None, log=lambda *_: None).buy_market(C, 1950)
check("...a part that fills nothing stops it: 1,755 of 1,950, ok (what filled is held)",
      [p["quantity"] for p in th.placed] == ["1755", "195"] and b["ok"] and b["filled"] == 1755
      and b["status"] == "cancelled")

exF = Exchange()
exF.freeze = 1800
stF = MongoStore(client=_Client(), db_name="fz")
sentF = []
sF = BtstStrategy({**NO_HEDGE, "principal": 1900000, "trade_pct": 10, "amount_tolerance_pct": 10, "scan_start": "15:15",
                   "scan_end": "15:30", "exit_at": "15:14", "target_mult": {"default": 2.0},
                   "markers": ["BTST", "Disclaimer"], "ai_fallback_regex": True, "ltp_poll_sec": 0, "order_poll_sec": 0,
                   "trail_modify_gap_sec": 0, "amo_exit": True, "amo_at": "16:01", "amo_until": "08:55",
                   "amo_tries": 3, "amo_retry_sec": 300, "gift_enabled": False, "limit_topup_loss_pct": 53.0,
                   **OLD_TOPUP},
                  stF, AngelBtstBroker(exF, freeze_qty={"NIFTY": 1800}, sleep=lambda s: None, log=lambda *_: None),
                  lambda: MASTER, Model(GOOD), "test_channel", log=[].append, now=lambda: CLOCK["t"],
                  notifier=SimpleNamespace(send=sentF.append), cost_model=CostModel.load())
places = lambda kind=None: [(e[2], e[3], e[4], e[5]) for e in exF.events if e[0] == "place" and (kind is None or e[1] == kind)]
at(2026, 10, 22, 15, 16)
sF.on_message(msg(3, SAMPLE, 15, 16))
sF.step()
jF = stF.open_job()
check("live, Rs 1,90,000 a trade at 106: 30 lots = 1,950 - bought as IOCs of 1,755 and 195; the job holds 1,950",
      places()[:2] == [("BUY", "IOC", "1755", "108.65"), ("BUY", "IOC", "195", "108.65")]
      and jF["position"]["qty"] == 1950 and exF.held["NIFTY27OCT2622800CE"] == 1950
      and any("2 orders - above the freeze quantity" in x for x in sentF), str(places()[:2]))
check("...the target: SELL 1,755 + 195 LIMIT 210 DAY, one target order of two parts; nothing refused",
      [(r["qty"], r["price"]) for r in exF.resting_sells()] == [(1755, 210.0), (195, 210.0)]
      and len(jF["target_order"]["legs"]) == 2 and not [e for e in exF.events if e[0] == "refused"])
exF.close_day()
at(2026, 10, 22, 16, 1)
sF.step()
check("16:01: the AMO target in two parts too (1,755 + 195 @ 210)",
      places("AMO") == [("SELL", "DAY", "1755", "210.00"), ("SELL", "DAY", "195", "210.00")], str(places("AMO")))
exF.open_market(100.0)
at(2026, 10, 23, 9, 15, 30)
sF.step()
jF = stF.get_job(jF["job_id"])
check("09:15 open at 100 (-5.7%): both AMO parts at the exchange - kept; the LIMIT BUY at -53% (49.80) is "
      "35 lots = 2,275 - in two, 1,755 + 520",
      any(h["kind"] == "kept_at_open" for h in jF["target_history"]) and not [e for e in exF.events if e[0] == "cancel"]
      and places()[-2:] == [("BUY", "DAY", "1755", "49.80"), ("BUY", "DAY", "520", "49.80")]
      and len(jF["limit_topup"]["legs"]) == 2, str(places()[-2:]))
exF.tick(79.0)
at(2026, 10, 23, 9, 30)
sF.step()
jF = stF.get_job(jF["job_id"])
cx = [e[1] for e in exF.events if e[0] == "cancel"]
check("79 (-25.5%): both AMO parts cancelled by their ids at the exchange, top-up 22 lots (1,430 - one order), "
      "the new target 157.50 for 3,380 in two (1,755 + 1,625)",
      sorted(cx) == ["X5", "X6"] and jF["position"]["qty"] == 3380 and jF["target_price"] == 157.5
      and [(r["qty"], r["price"]) for r in exF.resting_sells()] == [(1755, 157.5), (1625, 157.5)], str(cx))
exF.tick(70.0)
at(2026, 10, 23, 9, 40)
sF.step()
mods = [e for e in exF.events if e[0] == "modify"]
check("70: the target trails to 148.50 - both parts modified, no second sell",
      len(mods) == 2 and all(m[3] == "148.50" for m in mods) and len(exF.resting_sells()) == 2
      and {r["price"] for r in exF.resting_sells()} == {148.5}, str(mods))
exF.tick(49.0)
at(2026, 10, 23, 10, 0)
sF.step()
jF = stF.get_job(jF["job_id"])
check("49: the limit buy fills in both parts (2,275 @ 49.80) - booked; the target for all 5,655 in four "
      "(1,755 x 3 + 390)", jF["position"]["qty"] == 5655 and exF.held["NIFTY27OCT2622800CE"] == 5655
      and [r["qty"] for r in exF.resting_sells()] == [1755, 1755, 1755, 390], str([r["qty"] for r in exF.resting_sells()]))
exF.book = 4000
at(2026, 10, 23, 15, 14, 1)
sF.step()
jF = stF.get_job(jF["job_id"])
check("15:14 exit with only 4,000 to be had: 4,000 of 5,655 sold, the trade NOT closed - the other 1,655 next pass",
      jF["status"] == "open" and (jF.get("exit_sold") or {}).get("qty") == 4000
      and exF.held["NIFTY27OCT2622800CE"] == 1655 and not exF.resting_sells()
      and any("4000 of 5655 sold" in x and "other 1655" in x for x in sentF), str(jF.get("exit_sold")))
exF.book, exF.px = None, 60.0
at(2026, 10, 23, 15, 14, 5)
sF.step()
rF = stF.get_job(jF["job_id"]).get("result") or {}
avgF = round((4000 * 49.0 + 1655 * 60.0) / 5655, 2)
check("...next pass: the 1,655 sold (one order); closed at the average of every exit sell; nothing held, no "
      "order ever above the freeze", rF.get("exit_reason") == "time_exit" and exF.held["NIFTY27OCT2622800CE"] == 0
      and rF.get("qty") == 5655 and rF.get("exit_price") == avgF
      and all(int(e[4]) <= 1755 for e in exF.events if e[0] == "place")
      and not [e for e in exF.events if e[0] == "refused"], f"{rF.get('exit_price')} vs {avgF}")
one = {"side": "SELL", "filled": 1950, "avg_price": 200.0}
cm = CostModel.load()
check("charges: each part of a sliced order pays its brokerage (Rs 20 + GST)",
      abs(sF._cost([dict(one, legs=[{"qty": 1755}, {"qty": 195}])]) - sF._cost([one])
          - cm.brokerage_per_order * (1 + cm.gst_rate)) < 1e-6)

section("22. Max profit / max loss tick by tick (owner, 12 Nov 2026)")
from btst import recorder as REC22                                 # noqa: E402


def ms22(h, m, s, d=12):
    return int(datetime(2026, 11, d, h, m, s, tzinfo=IST).timestamp() * 1000)


# SENSEX 81600 PE, 12 Nov 2026: 445 at the open, the -25% top-up and the -53% fill all in the 09:15 minute
j22 = {"trade_date": "2026-11-11",
       "position": {"qty": 340, "avg_price": 291.26, "entry_qty": 120, "entry_price": 403.62,
                    "entry_at": "2026-11-11T15:26:59+05:30"},
       "topups": [{"at": "2026-11-12T09:15:17+05:30", "qty": 80, "price": 300.45, "pct": 50.0, "loss_pct": 25.19},
                  {"at": "2026-11-12T09:15:58+05:30", "qty": 140, "price": 189.7, "pct": 50.0, "loss_pct": 53.0}]}
t22 = [(ms22(15, 27, 2, 11), 403.5), (ms22(15, 28, 18, 11), 410.1), (ms22(15, 44, 42, 11), 368.95),
       (ms22(9, 15, 2), 445.0), (ms22(9, 15, 14), 301.95), (ms22(9, 15, 18), 302.2), (ms22(9, 15, 56), 186.15),
       (ms22(9, 15, 59), 191.85), (ms22(9, 16, 7), 215.75), (ms22(10, 0, 10), 46.9)]
b22 = REC22.bars(t22)
old22, new22 = CH19.extremes(j22, b22), CH19.extremes(j22, b22, t22)
check("minute bars alone: 445 read with the position at 09:15's end (340 @ 291.26) - the +52,272 the page showed",
      old22["max_profit"] == 52271.6, str(old22["max_profit"]))
check("tick by tick: 445 at 09:15:02 was held as 120 @ 403.62 - +4,965.60 (+10.25%)",
      new22["max_profit"] == 4965.6 and new22["max_profit_price"] == 445.0 and new22["max_profit_pct"] == 10.25
      and new22["max_profit_at"] == "2026-11-12T09:15+05:30" and "tick by tick" in new22["basis"], str(new22)[:300])
check("...the max loss as it was: 46.90 at 10:00 with 340 @ 291.26 - -83,082.40 (-83.90%)",
      new22["max_loss"] == -83082.4 and new22["max_loss_price"] == 46.9 and new22["max_loss_pct"] == -83.9
      and new22["high"] == 445.0 and new22["low"] == 46.9 and new22["day2_high"] == 445.0, str(new22)[:300])
m22 = REC22.merge(b22, [{"t": ms22(11, 0, 0), "o": 50.0, "h": 60.0, "l": 40.0, "c": 55.0}])
c22 = CH19.extremes(j22, m22, t22)
check("...a minute only Angel's candle has (the desk down) still counts: 40 at 11:00 - -85,428.40",
      c22["max_loss_price"] == 40.0 and c22["max_loss_at"] == "2026-11-12T11:00+05:30" and c22["max_loss"] == -85428.4
      and c22["candle_minutes"] == 1, str(c22)[:300])
check("the chart's figures are the same", CH19.build(j22, b22, t22)["extremes"] == new22)

section("23. GIFT Nifty's move from its 16:35 evening open on the entry day (owner, 12 Nov 2026)")
GB = {"price": 22600.0, "time": None, "days": []}


def gift_b(day):
    GB["days"].append(day)
    return {"price": GB["price"], "prev_close": 22550.0, "day_change": GB["price"] - 22550.0, "underlying": 22600.0,
            "expiry": "27-Oct-2026", "high": GB["price"], "low": 22500.0, "time": GB["time"]}


def friday_desk():
    """A CE bought at 106 on Fri 23 Oct (signal 105, target 210); GIFT Nifty 22,600 at the close."""
    at(2026, 10, 23, 15, 16)
    PRICE["ltp"] = 106.0
    s_, st_, br_, lg_, sent_ = desk(cfg={**TIERS, "gift_target_enabled": True, "gift_target_deduct": 0.2,
                                         "gift_target_modify_gap_sec": 0})
    s_.gift_fetch = gift_b
    GB.update(price=22600.0, time=None, days=[])
    s_.on_message(msg(3, SAMPLE, 15, 16, day=23))
    s_.step()
    at(2026, 10, 23, 15, 50)
    s_.step()
    return s_, st_, br_, lg_, sent_


s23, st23, _, lg23, sent23 = friday_desk()
at(2026, 10, 23, 16, 34, 50)
s23.step()
check("16:34:50: GIFT's evening session not open yet - no baseline", not st23.open_job().get("gift_base"))
GB.update(price=22610.0, time="2026-10-23T15:39:58+05:30")
n23 = len(GB["days"])
at(2026, 10, 23, 16, 35, 5)
s23.step()
check("16:35:05, its last trade still 15:39:58 (the day session's): not the baseline",
      not st23.open_job().get("gift_base") and len(GB["days"]) == n23 + 1)
at(2026, 10, 23, 16, 35, 15)
s23.step()
check("...not asked again within 30 s", len(GB["days"]) == n23 + 1)
GB.update(price=22650.0, time="2026-10-23T16:35:20+05:30")
s23.gift_base_try_at -= 30
at(2026, 10, 23, 16, 35, 40)
s23.step()
b23 = st23.open_job().get("gift_base") or {}
check("16:35:40, traded at 16:35:20: 22,650 is the baseline - the contract Monday's 09:11 reads (asked for Mon 26)",
      b23.get("price") == 22650.0 and GB["days"][-1] == date(2026, 10, 26)
      and [r["kind"] for r in st23.open_job()["gift_reads"]] == ["close", "base"], str(b23))
n23 = len(GB["days"])
at(2026, 10, 23, 16, 50)
s23.step()
check("...once", len(GB["days"]) == n23)
GB.update(price=22700.0, time="2026-10-24T02:44:59+05:30")
at(2026, 10, 26, 1, 0, 5)
s23.step()
gk23 = st23.open_job().get("gift_check") or {}
check("Monday 01:00 (information): +50 since Friday's 16:35, not +100 since the close",
      gk23.get("move") == 50.0 and gk23.get("measured") == "since 16:35 on the entry day", str(gk23)[:200])
GB.update(price=22840.0, time="2026-10-26T09:12:58+05:30")
at(2026, 10, 26, 9, 13, 2)
s23.step()
g23 = st23.open_job().get("gift_target") or {}
check("Monday 09:13, the weekend between: +190 since Friday's 16:35 (22,650 -> 22,840), not +240 since the close - "
      "2.7 x = 283.50", g23.get("base") == 22650.0 and g23.get("favour") == 190.0
      and g23.get("measured") == "since 16:35 on the entry day" and st23.open_job()["target_price"] == 283.5,
      str(g23)[:300])

s23b, st23b, _, lg23b, sent23b = friday_desk()
at(2026, 10, 23, 17, 0)                         # the desk down from 16:35 to 17:00
s23b.step()
check("not read by 17:00 (the desk down): no baseline, none taken later", not st23b.open_job().get("gift_base"))
GB.update(price=22840.0, time="2026-10-26T09:12:58+05:30")
at(2026, 10, 26, 9, 13, 2)
s23b.step()
g23b = st23b.open_job().get("gift_target") or {}
check("...Monday 09:13: +240 since the close is not used - the target stays 210, said so",
      g23b.get("action") == "kept" and g23b.get("favour") is None and st23b.open_job()["target_price"] == 210.0
      and any("16:35 price on the entry day was not read, the target stays 210.00" in x for x in sent23b),
      str(g23b)[:200] + str(sent23b[-1:]))

section("24. The option's expiry day as the next session: ONE limit buy, 100% at -87%, the target the average + 5% "
        "(owner, 26 Nov 2026; was 50% at -60% and 50% at -87%)")
XP = {"lots": 4, "topup_tolerance_pct": 10, "limit_topup_loss_pct": 53}


def xp_day(n, open_px, before_open=None):
    """260 @ 100 on Mon 26 Oct - the NIFTY 27 Oct option, so Tue 27 Oct, the next session, is its expiry day."""
    at(2026, 10, 26, 15, 18)
    PRICE["ltp"] = 100.0
    s_, st_, b_, lg_, sent_ = desk(cfg=XP)
    s_.on_message(msg(n, SAMPLE, 15, 18, day=26))
    s_.step()
    if before_open:
        before_open(b_)
    at(2026, 10, 27, 9, 15, 5)
    PRICE["ltp"] = open_px
    s_.step()
    return s_, st_, b_, lg_, sent_


def xp_px(h, mi, px, s_):
    at(2026, 10, 27, h, mi)
    PRICE["ltp"] = px
    s_.step()


def sells(b_):
    return [(o["qty"], o["price"]) for o in b_.orders.values() if o["side"] == "SELL" and o["status"] == "open"]


_shipped24 = _json.load(open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "config",
                                          "btst.json")))
check("config/btst.json: the expiry day's one top-up - 100% at -87%, then the average + 5%; the old -60% / -87% "
      "pair gone", _shipped24.get("expiry_topup_loss_pct") == 87.0 and _shipped24.get("expiry_topup_pct") == 100.0
      and _shipped24.get("expiry_target_pct") == 5.0 and "expiry_topup_first_loss_pct" not in _shipped24
      and "expiry_topup_second_loss_pct" not in _shipped24)
AVG_X = (100.0 * 260 + 13.0 * 2145) / 2405
TGT_X = tick_round(AVG_X * 1.05, 0.05, up=True)
sX, stX, bX, lgX, sentX = xp_day(40, 95.0)
jX = stX.open_job()
l1 = jX.get("limit_topup") or {}
check("opened at 95 on the option's expiry day: ONE LIMIT BUY at once - 100% of Rs 26,000 at 13.00 (-87%), the "
      "most lots within Rs 28,600 = 33 lots (2,145); no second, not the -53% one",
      jX["contract"]["expiry_date"] == "2026-10-27" and l1.get("ok") and l1["price"] == 13.0 and l1["qty"] == 2145
      and l1["loss_pct"] == 87.0 and l1["pct"] == 100.0 and not jX.get("limit_topup2") and not jX.get("topups")
      and [o["side"] for o in bX.orders.values() if o["status"] == "open"].count("BUY") == 1, str(l1)[:300])
check("...said so on Telegram (-87%, 100%; no -60%)",
      any("expires today" in x and "-87%" in x and "100%" in x and "-60%" not in x for x in sentX), str(sentX[-2:]))
for h_, m_, px_ in ((10, 0, 75.0), (10, 30, 50.0), (11, 0, 40.0), (11, 30, 20.0)):
    xp_px(h_, m_, px_, sX)
jX = stX.open_job()
check("75 (-25%), 50 (-50%), 40 (-60%), 20 (-80%): nothing bought - no -30% / -50% / -60% top-up, no cut, no "
      "trailing; the target stays 210", not jX.get("topups") and jX["target_price"] == 210.0 and not jX.get("trail")
      and jX["position"]["qty"] == 260, str(jX.get("topups")))
xp_px(12, 0, 13.0, sX)
jX = stX.open_job()
check(f"13 (-87%): the limit buy fills - 2,405 @ {AVG_X:.2f}; the target = the average + 5% = {TGT_X:.2f} for all "
      f"2,405; 100% added, no trailing", [u["step"] for u in jX["topups"]] == ["limit"]
      and jX["position"]["qty"] == 2405 and jX["position"]["avg_price"] == round(AVG_X, 2)
      and jX["target_price"] == TGT_X and jX["topped_pct"] == 100 and sells(bX) == [(2405, TGT_X)]
      and not jX.get("trail"), str({k: jX.get(k) for k in ("target_price", "position", "topped_pct")})[:300])
xp_px(12, 30, 9.0, sX)
check("...9 (-91%): nothing more", len(stX.open_job()["topups"]) == 1)
xp_px(13, 0, TGT_X, sX)
jX = stX.get_job(jX["job_id"])
check("...back to the target: closed, a target hit", jX["status"] == "closed" and jX["result"]["target_hit"]
      and jX["result"]["qty"] == 2405, str(jX.get("result", {}).get("exit_reason")))

sX, stX, bX, lgX, sentX = xp_day(41, 95.0)
xp_px(11, 0, 211.0, sX)
jX = stX.get_job(stX.recent_jobs(1)[0]["job_id"])
l1 = jX["limit_topup"]
check("211: the target fills before the -87% buy - closed, a target hit; the limit buy cancelled",
      jX["status"] == "closed" and jX["result"]["target_hit"] and bX.orders[l1["order_id"]]["status"] == "cancelled"
      and jX["limit_topup"]["final"], str((jX.get("result") or {}).get("exit_reason")))

sX, stX, bX, lgX, sentX = xp_day(42, 95.0)
jid_x, l1 = stX.open_job()["job_id"], stX.open_job()["limit_topup"]
xp_px(15, 14, 45.0, sX)
jX = stX.get_job(jid_x)
check("15:14 with the -87% buy resting: cancelled, the 260 sold at market",
      jX["status"] == "closed" and jX["result"]["exit_reason"] == "time_exit" and jX["result"]["qty"] == 260
      and bX.orders[l1["order_id"]]["status"] == "cancelled", str(jX.get("result"))[:200])

sX, stX, bX, lgX, sentX = xp_day(43, 10.0)
for mi in (16, 17):
    xp_px(9, mi, 10.0, sX)
jX = stX.open_job()
AVG_G = (100.0 * 260 + 10.0 * 2145) / 2405
check("opened at 10 (-90%): the limit buy fills at once at the market - 2,405 @ "
      f"{AVG_G:.2f}, the target {tick_round(AVG_G * 1.05, 0.05, up=True):.2f} (the average + 5%)",
      [u["step"] for u in jX["topups"]] == ["limit"] and jX["position"]["qty"] == 2405
      and jX["position"]["avg_price"] == round(AVG_G, 2)
      and jX["target_price"] == tick_round(AVG_G * 1.05, 0.05, up=True),
      str({k: jX.get(k) for k in ("topups", "target_price")})[:300])


def refuse_deep(b_):
    real = b_.place_limit_buy
    b_.place_limit_buy = lambda c, q, p: (dict(ok=False, error="price out of range", status="refused", side="BUY")
                                          if p < 20 else real(c, q, p))


sX, stX, bX, lgX, sentX = xp_day(44, 95.0, before_open=refuse_deep)
jX = stX.open_job()
check("the -87% limit buy refused: said so - bought at market at -87% instead",
      not jX["limit_topup"]["ok"] and any("was not placed" in x and "at market" in x for x in sentX))
xp_px(11, 0, 40.0, sX)
check("...40 (-60%): nothing", not stX.open_job().get("topups"))
xp_px(12, 0, 13.0, sX)
jX = stX.open_job()
check(f"...13 (-87%): 100% at market, 33 lots (2,145) - the target the average + 5% = {TGT_X:.2f}",
      [u["step"] for u in jX["topups"]] == ["full"] and jX["topups"][0]["qty"] == 2145
      and jX["topups"][0]["pct"] == 100.0 and jX["target_price"] == TGT_X and not jX.get("trail"),
      str(jX.get("topups"))[:300])
xp_px(12, 30, 9.0, sX)
check("...9: nothing more (100% is in)", len(stX.open_job()["topups"]) == 1)

st, store, broker, logs, sent = lim_day(45, 95.0)
j = store.open_job()
check("not the expiry day (a 27 Oct option on Fri 23 Oct): as before - one limit buy at -53%, no second",
      j["contract"]["expiry_date"] == "2026-10-27" and j["limit_topup"]["price"] == 47.0 and not j.get("limit_topup2"))
b3 = PaperBtstBroker(lambda c: PRICE["ltp"], log=lambda *_: None, today=lambda: CLOCK["t"].date())
sX, stX, bX, lgX, sentX = xp_day(46, 95.0)
b3.adopt(stX.open_job())
check("a restart (paper) takes the expiry day's limit buy back",
      sorted(o["price"] for o in b3.orders.values() if o["side"] == "BUY") == [13.0])
old_job = dict(stX.open_job(), limit_topup={**stX.open_job()["limit_topup"], "price": 40.0, "loss_pct": 60.0,
                                            "pct": 50.0},
               limit_topup2={**stX.open_job()["limit_topup"], "order_id": "OLD-2"})
b4 = PaperBtstBroker(lambda c: PRICE["ltp"], log=lambda *_: None, today=lambda: CLOCK["t"].date())
b4.adopt(old_job)
check("...a job from the old rule (two limit buys) is still adopted whole",
      sorted(o["price"] for o in b4.orders.values() if o["side"] == "BUY") == [13.0, 40.0])

section("25. GIFT Nifty 0 to 50 points our way at 09:11: the target down to 1.72 x (owner, 16 Nov 2026)")
s25, st25, br25, lg25, sent25 = gift_0913(30)
j25 = st25.open_job()
g25 = j25.get("gift_target") or {}
check("CE, GIFT +30 since 16:35: the target 210 (2 x) -> 1.72 x the signal's 105 = 180.60, in at once",
      g25.get("action") == "lower" and g25.get("rule") == "small" and g25.get("favour") == 30.0
      and g25.get("mult") == 1.72 and j25["target_price"] == 180.6 and j25["target_mult"] == 1.72
      and g25.get("applied") and j25["target_history"][-1]["kind"] == "gift_target"
      and j25["target_history"][-1]["previous"] == 210.0, str(g25)[:300])
check("...said on Telegram", any("+30 points" in x and "(0 to 50)" in x and "1.72 x" in x and "180.60" in x
                                 and "was 210.00" in x for x in sent25), str(sent25[-2:])[:300])
for pts, act, tp, why in ((0, "lower", 180.6, "0 (GIFT flat) counts"), (50, "lower", 180.6, "+50 counts"),
                          (51, "kept", 210.0, "+51: over 50, under 160"), (-1, "kept", 210.0, "-1: against our CE"),
                          (-30, "kept", 210.0, "-30: against our CE"), (159, "kept", 210.0, "+159: as before"),
                          (160, "raise", 252.0, "+160: raised as before")):
    s_, st_, br_, lg_, sent_ = gift_0913(pts)
    j_ = st_.open_job()
    check(f"GIFT {pts:+d} for a CE: {why} - target {tp:.2f}", j_["gift_target"]["action"] == act
          and j_["target_price"] == tp, str(j_.get("gift_target"))[:200])
    if pts in (51, -30):
        check(f"...said why ({pts:+d})", any("the target stays 210.00" in x and
                                             ("over 50, under 160" if pts == 51 else "against us") in x for x in sent_),
              str(sent_[-1:])[:200])
s_, st_, *_ = gift_0913(-30, model=Model(dict(GOOD, side="PE")), text=pe)
j_ = st_.open_job()
check("a PE: GIFT -30 is 30 points its way - 1.72 x = 180.60", j_["signal"]["side"] == "PE"
      and j_["gift_target"]["favour"] == 30.0 and j_["gift_target"]["action"] == "lower" and j_["target_price"] == 180.6,
      str(j_.get("gift_target"))[:200])
s_, st_, *_ = gift_0913(30, model=Model(dict(GOOD, side="PE")), text=pe)
check("...a PE, GIFT +30 is against it - the target stays 210", st_.open_job()["gift_target"]["favour"] == -30.0
      and st_.open_job()["target_price"] == 210.0)
s_, st_, *_ = gift_0913(30, cfg={"gift_target_small_mult": 1.8, "gift_target_small_points": 20})
check("the settings: gift_target_small_points 20 -> +30 is over it, the target stays",
      st_.open_job()["gift_target"]["action"] == "kept" and st_.open_job()["target_price"] == 210.0)
s_, st_, *_ = gift_0913(15, cfg={"gift_target_small_mult": 1.8})
check("...gift_target_small_mult 1.8 -> 189.00", st_.open_job()["target_price"] == 189.0)

at(2026, 10, 23, 9, 14)
s25.step()
check("...once a trade", len([h for h in st25.open_job()["target_history"] if h["kind"] == "gift_target"]) == 1)
at(2026, 10, 23, 9, 15, 40)
PRICE["ltp"] = 120.0
s25.step()
j25 = st25.open_job()
check("the open: the day's target goes in at 180.60, not 210",
      j25["orders"][-1]["kind"] == "target_day2" and j25["orders"][-1]["price"] == 180.6, str(j25["orders"][-1]))
at(2026, 10, 23, 11, 0)
PRICE["ltp"] = 185.0
s25.step()
r25 = st25.get_job(j25["job_id"]).get("result") or {}
check("...and it fills there: CLOSED at 180.60, a target hit", r25.get("exit_price") == 180.6 and r25.get("target_hit"),
      str(r25)[:200])
row25 = next(r for r in stats.by_day([st25.get_job(j25["job_id"])]) if r.get("job_id") == j25["job_id"])
check("...the trades table's row: +30, lower, 210 -> 180.60 at 1.72 x", row25["gift"]["action"] == "lower"
      and row25["gift"]["points"] == 30.0 and row25["gift"]["target_before"] == 210.0
      and row25["gift"]["target"] == 180.6 and row25["gift"]["mult"] == 1.72 and row25["target_mult"] == 1.72,
      str(row25["gift"]))

s_, st_, br_, lg_, sent_ = gift_0913(30)
at(2026, 10, 23, 9, 15, 40)
PRICE["ltp"] = 95.0
s_.step()
at(2026, 10, 23, 10, 0)
PRICE["ltp"] = 78.0
s_.step()
j_ = st_.open_job()
check("a top-up works from the lowered target: -26.4% -> target 180.60 cut 25% = 135.45, trailing from it",
      j_["topped_pct"] == 50 and j_["topups"][0]["target_before"] == 180.6 and j_["target_price"] == 135.45
      and j_["trail"]["initial"] == 135.45, str({k: j_.get(k) for k in ("target_price", "trail")})[:200])

sL, stL, exL, lgL, sentL = live_desk(cfg={"gift_target_enabled": True, "gift_target_modify_gap_sec": 0})
sL.gift_fetch = gift_at
GT.update(price=22600.0, fail=0)
at(2026, 10, 22, 15, 45)
sL.step()
exL.close_day()
at(2026, 10, 22, 16, 1)
sL.step()
at(2026, 10, 22, 16, 36)
sL.step()
amoL = stL.open_job()["amo"]
at(2026, 10, 23, 9, 0)
exL.send_amos()
GT["price"] = 22625.0
at(2026, 10, 23, 9, 13, 2)
sL.step()
jL = stL.open_job()
liveL = exL.rows[amoL["uid"]]["orderid"]
check("live, GIFT +25: the AMO waiting for the open is modified down to 180.60 - one sell, not a second",
      [e for e in exL.events if e[0] == "modify"] == [("modify", liveL, "NORMAL", "180.60")]
      and jL["target_price"] == 180.6 and len(exL.resting_sells()) == 1 and exL.resting_sells()[0]["price"] == 180.6,
      str([e for e in exL.events if e[0] == "modify"]))
check("the page has the new settings", all(k in web.state(s25, st25)["rules"]
                                         for k in ("gift_target_small_points", "gift_target_small_mult")))

section("26. The first top-up at -30%, the target not cut - only trailing 1 point per point (owner, 20 Nov - "
        "7 Dec 2026; still a setting)")
import json as _json                                              # noqa: E402
from btst import strategy as _strat                               # noqa: E402

_shipped = _json.load(open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                        "config", "btst.json")))
NEW = {"topup_first_loss_pct": 30.0, "target_cut_pct": 0.0}     # the shipped rule from 20 Nov to 7 Dec 2026
check("config/btst.json and the code's defaults: -30% (the cut: section 31)",
      _shipped["topup_first_loss_pct"] == 30.0 and _strat.RULE_DEFAULTS["topup_first_loss_pct"] == 30.0,
      str(_shipped["topup_first_loss_pct"]))


def new_day(n, open_px, cfg=None):
    """4 lots (260) @ 100 on Thu 22 Oct, signal 105, target 210; -30% / no cut (or `cfg`)."""
    at(2026, 10, 22, 15, 18)
    PRICE["ltp"] = 100.0
    s_, st_, b_, lg_, sent_ = desk(cfg={**LIM, **NEW, **(cfg or {})})
    s_.on_message(msg(n, SAMPLE, 15, 18))
    s_.step()
    at(2026, 10, 23, 9, 15, 5)
    PRICE["ltp"] = open_px
    s_.step()
    return s_, st_, b_, lg_, sent_


def px26(h, mi, px, s_):
    at(2026, 10, 23, h, mi)
    PRICE["ltp"] = px
    s_.step()


s26, st26, b26, lg26, sent26 = new_day(60, 72.0)
j26 = st26.open_job()
check("opened at 72 (-28%): above -30% - the LIMIT BUY at 47.00 (-53%) goes in, nothing bought at market "
      "(under the old -25% this was a top-up at the open)",
      (j26.get("limit_topup") or {}).get("price") == 47.0 and not j26.get("topups") and j26["target_price"] == 210.0,
      str(j26.get("limit_topup"))[:200])
check("...the open's message says -30% and no cut", any("at -30%" in x and "not cut" in x for x in sent26),
      str([x for x in sent26 if "session open" in x])[:300])
px26(9, 30, 75.0, s26)
px26(9, 40, 70.05, s26)
j26 = st26.open_job()
check("75 (-25%) and 70.05 (-29.95%): no top-up, the target stays 210", not j26.get("topups")
      and j26["target_price"] == 210.0 and not j26.get("trail"))
px26(10, 0, 70.0, s26)
j26 = st26.open_job()
avg26 = round((26000 + 195 * 70.0) / 455, 2)
fl26 = tick_round((26000 + 195 * 70.0) / 455 * 1.1, 0.05, up=True)
check(f"70 (-30%): +50% of Rs 26,000 -> 3 lots (195 @ 70); average {avg26}; the target NOT cut - 210 as it was; "
      f"trailing from 70, floor {fl26:.2f}",
      j26["topped_pct"] == 50 and j26["position"]["qty"] == 455 and j26["position"]["avg_price"] == avg26
      and j26["target_price"] == 210.0 and j26["trail"]["active"] and j26["trail"]["ref"] == 70.0
      and j26["trail"]["initial"] == 210.0 and j26["trail"]["floor"] == fl26 and j26["topups"][0]["step"] == "first"
      and j26["topups"][0]["target_after"] == 210.0, str({k: j26.get(k) for k in ("target_price", "trail")})[:300])
check("...said: not cut, 1 point lower per point", any("topped up 50%" in x and "not cut" in x and "210.00" in x
                                                       for x in sent26), str(sent26[-2:])[:300])
px26(10, 10, 69.5, s26)
check("69.50 (half a point under the buy): still 210", st26.open_job()["target_price"] == 210.0)
px26(10, 20, 65.0, s26)
check("65 (5 points under): 205", st26.open_job()["target_price"] == 205.0)
px26(10, 30, 68.0, s26)
check("...back to 68: stays 205 - it only comes down", st26.open_job()["target_price"] == 205.0)
px26(10, 40, 60.0, s26)
check("60: 200", st26.open_job()["target_price"] == 200.0)
px26(11, 0, 47.0, s26)
j26 = st26.open_job()
check("47 (-53%): the limit buy fills - the target not reset (200 for the whole position)",
      [u["step"] for u in j26["topups"]] == ["first", "limit"] and j26["target_price"] == 200.0, str(j26["target_price"]))
px26(11, 1, 47.0, s26)
j26 = st26.open_job()
check("...and trails on the next look: 210 - 23 = 187, the floor now the new average + 10%",
      j26["target_price"] == 187.0
      and j26["trail"]["active"] and j26["trail"]["floor"] < fl26,
      str({k: j26.get(k) for k in ("target_price", "trail")})[:300])

s_, st_, b_, lg_, sent_ = new_day(61, 60.0)
j_ = st_.open_job()
check("opened at 60 (-40%, a gap down past -30%): 50% at the open, no limit order; the target stays 210, trailing "
      "from 60", [u["step"] for u in j_.get("topups") or []] == ["first"] and not (j_.get("limit_topup") or {}).get("ok")
      and j_["target_price"] == 210.0 and j_["trail"]["ref"] == 60.0, str(j_.get("topups"))[:200])
px26(10, 0, 50.0, s_)
j_ = st_.open_job()
check("...then 50 (-50%): the other 50% - the target the new average + 10%, trailing ends",
      j_["topped_pct"] == 100 and not j_["trail"]["active"]
      and j_["target_price"] == tick_round(j_["position"]["avg_price"] * 1.1, 0.05, up=True), str(j_["target_price"]))

s_, st_, b_, lg_, sent_ = new_day(62, 45.0)
j_ = st_.open_job()
check("opened at 45 (-55%): 100% at once, the target the new average + 10% (as before)",
      [u["step"] for u in j_.get("topups") or []] == ["full"] and not j_.get("trail")
      and j_["target_price"] == tick_round(j_["position"]["avg_price"] * 1.1, 0.05, up=True), str(j_.get("topups"))[:200])

at(2026, 10, 26, 15, 18)
PRICE["ltp"] = 100.0
s_, st_, b_, lg_, sent_ = desk(cfg={**XP, **NEW})
s_.on_message(msg(63, SAMPLE, 15, 18, day=26))
s_.step()
at(2026, 10, 27, 9, 15, 5)
PRICE["ltp"] = 95.0
s_.step()
xp_px(10, 0, 70.0, s_)
j_ = st_.open_job()
check("the option's expiry day: -30% does nothing (its one level is -87%)",
      not j_.get("topups") and j_["target_price"] == 210.0 and (j_.get("limit_topup") or {}).get("price") == 13.0)

section("27. Out at 15:30; a new signal while the trade waits for it: sold at once, the new one entered "
        "(owner, 20 Nov 2026)")
X27 = {"exit_at": _shipped["exit_at"], "exit_for_new_signal": _shipped["exit_for_new_signal"]}
check("config/btst.json and the code's defaults: out at 15:30, sold for a new signal",
      X27 == {"exit_at": "15:30", "exit_for_new_signal": True} and _strat.RULE_DEFAULTS["exit_at"] == "15:30"
      and _strat.RULE_DEFAULTS["exit_for_new_signal"] is True, str(X27))


def day27(n, cfg=None):
    """4 lots (260) @ 100 on Thu 22 Oct, target 210; Fri 23 Oct opens at 95 (the -53% limit buy resting)."""
    at(2026, 10, 22, 15, 18)
    PRICE["ltp"] = 100.0
    s_, st_, b_, lg_, sent_ = desk(cfg={**LIM, **X27, **(cfg or {})})
    s_.on_message(msg(n, SAMPLE, 15, 18))
    s_.step()
    at(2026, 10, 23, 9, 15, 5)
    PRICE["ltp"] = 95.0
    s_.step()
    return s_, st_, b_, lg_, sent_


s27, st27, b27, lg27, sent27 = day27(80)
old27 = st27.open_job()
px26(15, 14, 96.0, s27)
check("15:14: not out any more - waiting for 15:30", st27.get_job(old27["job_id"])["status"] == "open")
px26(15, 29, 96.0, s27)
check("15:29: still open", st27.get_job(old27["job_id"])["status"] == "open")
px26(15, 30, 96.5, s27)
j_ = st27.get_job(old27["job_id"])
check("15:30: target not hit - sold at market, a time exit; the limit buy cancelled",
      j_["status"] == "closed" and j_["result"]["exit_reason"] == "time_exit" and j_["result"]["exit_price"] == 96.5
      and b27.orders[old27["limit_topup"]["order_id"]]["status"] == "cancelled", str(j_.get("result"))[:200])
check("...the open's message said out at 15:30", any("out at 15:30 if not hit" in x for x in sent27))

s27, st27, b27, lg27, sent27 = day27(81)
old27 = st27.open_job()
lim27 = old27["limit_topup"]["order_id"]
at(2026, 10, 23, 15, 20)
PRICE["ltp"] = 97.0
s27.on_message(msg(82, SAMPLE, 15, 20, day=23))
s27.step()
o_ = st27.get_job(old27["job_id"])
n_ = st27.open_job()
check("15:20, a new signal while Thursday's trade waits for 15:30: Thursday's sold at market at once (97, reason "
      "new_signal), its target and the limit buy cancelled",
      o_["status"] == "closed" and o_["result"]["exit_reason"] == "new_signal" and o_["result"]["exit_price"] == 97.0
      and b27.orders[lim27]["status"] == "cancelled" and o_["exit_requested"]["entered"],
      str((o_.get("result") or {}).get("exit_reason")) + " " + str(o_.get("exit_requested"))[:200])
check("...and the new signal entered in the same pass: a new job for Friday, bought at 97, target 210",
      n_ and n_["job_id"] != old27["job_id"] and n_["trade_date"] == "2026-10-23" and n_["status"] == "open"
      and n_["position"]["entry_price"] == 97.0 and n_["target_price"] == 210.0 and n_["message"]["msg_id"] == 82,
      str({k: (n_ or {}).get(k) for k in ("job_id", "trade_date", "target_price")}))
check("...said on Telegram: selling it at market for the new signal",
      any("waits for its 15:30 exit - selling it at market now" in x for x in sent27), str(sent27[-3:])[:300])
check("...counted with the timed exits, not as a target hit", stats.summary([o_])["time_exits"] == 1
      and not o_["result"]["target_hit"], str(stats.summary([o_]))[:200])
at(2026, 10, 23, 15, 25)
s27.on_message(msg(83, SAMPLE, 15, 25, day=23))
s27.step()
check("a third signal at 15:25: one BTST a day - ignored, Friday's new trade untouched",
      st27.open_job()["job_id"] == n_["job_id"] and any("one BTST a day" in x for x in lg27 + sent27))

s27, st27, b27, lg27, sent27 = day27(84, {"scan_end": _shipped["scan_end"]})
at(2026, 10, 23, 15, 31)
PRICE["ltp"] = 98.0
s27.step()
at(2026, 10, 23, 15, 35)
s27.on_message(msg(85, SAMPLE, 15, 35, day=23))
s27.step()
n_ = st27.open_job()
check("a signal after 15:30: Thursday's trade already out at 15:30 - the new one entered as before",
      n_ and n_["trade_date"] == "2026-10-23" and n_["message"]["msg_id"] == 85
      and st27.recent_jobs(5)[1]["result"]["exit_reason"] == "time_exit", str((n_ or {}).get("job_id")))

s27, st27, b27, lg27, sent27 = desk(cfg={**LIM, **X27})
at(2026, 10, 23, 15, 16)
PRICE["ltp"] = 100.0
s27.on_message(msg(86, SAMPLE, 15, 16, day=23))
s27.step()
first27 = st27.open_job()
at(2026, 10, 23, 15, 20)
s27.on_message(msg(87, SAMPLE, 15, 20, day=23))
s27.step()
check("a second signal the same day as the open trade's entry: not sold - one BTST a day, as before",
      st27.open_job()["job_id"] == first27["job_id"] and st27.open_job()["status"] == "open")

# live: the sell finds nothing the first time - tried again every pass, then the new signal
sL, stL, exL, lgL, sentL = live_desk(cfg=X27)
at(2026, 10, 22, 15, 45)
sL.step()
exL.close_day()
at(2026, 10, 22, 16, 1)
sL.step()
at(2026, 10, 23, 9, 0)
exL.send_amos()
exL.open_market(120.0)
at(2026, 10, 23, 9, 15, 5)
sL.step()
oldL = stL.open_job()
exL.px = 118.0
exL.book = 0                                    # nobody to buy from: the IOC sell finds nothing
at(2026, 10, 23, 15, 20)
sL.on_message(msg(90, SAMPLE, 15, 20, day=23))
sL.step()
check("live, 15:20 a new signal: the target cancelled, the IOC sell found nothing - still open, the signal waiting; "
      "no target put back in (the AMO was cancelled by our exit, not at the open)",
      stL.get_job(oldL["job_id"])["status"] == "open" and stL.get_job(oldL["job_id"])["exit_requested"]
      and not exL.resting_sells() and sL.pending_entry == oldL["job_id"] and stL.open_job()["job_id"] == oldL["job_id"],
      str(stL.get_job(oldL["job_id"]).get("exit_requested"))[:200])
sL2 = BtstStrategy(sL.cfg, stL, sL.broker, lambda: MASTER, Model(GOOD), "test_channel", log=lgL.append,
                   now=lambda: CLOCK["t"], notifier=SimpleNamespace(send=sentL.append), cost_model=CostModel.load())
sL2.resume()
check("...a restart keeps the waiting signal", sL2.pending_entry == oldL["job_id"]
      and any("selling it again, then that signal" in x for x in sentL))
exL.book = None
at(2026, 10, 23, 15, 20, 5)
sL2.step()
oL = stL.get_job(oldL["job_id"])
nL = stL.open_job()
check("...the next pass: sold (65 @ 118, new_signal) and the new signal bought - one position, the new one",
      oL["status"] == "closed" and oL["result"]["exit_reason"] == "new_signal" and nL and nL["job_id"] != oldL["job_id"]
      and nL["trade_date"] == "2026-10-23" and exL.held.get("NIFTY27OCT2622800CE") == 65,
      str(((oL.get("result") or {}).get("exit_reason"), exL.held)))

section("28. GIFT Nifty session by session: recorded, saved day-wise, live and on the chart (owner, 20 Nov 2026)")
from btst import giftrec as GR                                    # noqa: E402

IS = lambda *a: datetime(*a, tzinfo=IST)
check("the sessions: 06:30-15:40 and 16:35-02:45 (the evening one belongs to the day it started)",
      GR.session_at(IS(2026, 10, 22, 6, 29)) is None and GR.session_at(IS(2026, 10, 22, 6, 30))[0] == 1
      and GR.session_at(IS(2026, 10, 22, 15, 39))[0] == 1 and GR.session_at(IS(2026, 10, 22, 15, 40)) is None
      and GR.session_at(IS(2026, 10, 22, 16, 35))[0] == 2
      and GR.session_at(IS(2026, 10, 23, 1, 0))[1] == IS(2026, 10, 22, 16, 35)
      and GR.session_at(IS(2026, 10, 23, 2, 45)) is None)
GQ = {"price": 22600.0, "prev_close": 22550.0, "expiry": "27-Oct-2026", "time": None, "fail": 0, "days": []}


def gq(day):
    GQ["days"].append(day)
    if GQ["fail"]:
        GQ["fail"] -= 1
        raise OSError("nseix down")
    return {"price": GQ["price"], "prev_close": GQ["prev_close"], "expiry": GQ["expiry"],
            "time": GQ["time"] or CLOCK["t"].isoformat(timespec="seconds")}


gst = MongoStore(client=_Client(), db_name="g")
glog, gclock, GDIR = [], {"t": 0.0}, tempfile.mkdtemp()
grec = GR.GiftRecorder(gst, gq, cfg=lambda k, d=None: {"gift_record_sec": 60}.get(k, d), now=lambda: CLOCK["t"],
                       log=glog.append, clock=lambda: gclock["t"], folder=GDIR)


def gat(px, *a, step=61):
    at(*a)
    GQ["price"] = px
    gclock["t"] += step
    grec.pass_once()


gat(22600.0, 2026, 10, 22, 16, 36)
g1 = gst.gift_session("2026-10-22-S2")
check("Thu 16:36, the first session ever recorded: base NSE IX's previous close 22,550 (no session before), "
      "22,600 = +50 points; one minute saved",
      g1 and g1["base"] == 22550.0 and "no session recorded before" in g1["base_from"] and g1["change"] == 50.0
      and g1["points"] == [[int(IS(2026, 10, 22, 16, 36).timestamp() * 1000), 22600.0]] and g1["n"] == 1,
      str({k: (g1 or {}).get(k) for k in ("base", "base_from", "change", "n")}))
check("...the evening session reads tomorrow's contract (fetched for Fri 23 Oct)", GQ["days"][-1] == date(2026, 10, 23))
check("...live: recording, session 2, +50", grec.live["status"] == "recording" and grec.live["session"] == 2
      and grec.live["change"] == 50.0 and grec.live["last"] == 22600.0)
gat(22640.0, 2026, 10, 22, 16, 36, 40, step=10)
check("10 s later: not read again (every 60 s)", gst.gift_session("2026-10-22-S2")["last"] == 22600.0)
gat(22640.0, 2026, 10, 22, 16, 37, 30)
gat(22590.0, 2026, 10, 23, 2, 44, 10)
g1 = gst.gift_session("2026-10-22-S2")
check("16:37 22,640, Fri 02:44 22,590: three minutes, high 22,640, low 22,590, last 22,590 = +40",
      g1["n"] == 3 and len(g1["points"]) == 3 and g1["high"] == 22640.0 and g1["low"] == 22590.0
      and g1["last"] == 22590.0 and g1["change"] == 40.0, str({k: g1.get(k) for k in ("n", "high", "low", "change")}))
gat(22590.0, 2026, 10, 23, 2, 46)
check("02:46: the session over - saved as closed, said in the log; live: closed, next session 1 at 06:30",
      gst.gift_session("2026-10-22-S2")["closed"] is True and any("session 2" in x and "ended" in x for x in glog)
      and grec.live["status"] == "closed" and grec.live["next_session"] == 1
      and grec.live["next_open"].startswith("2026-10-23T06:30"), str(grec.live))
g1 = gst.gift_session("2026-10-22-S2")
check("...every price read is kept: gzipped into the session's document (3 - 16:36, 16:37:30, 02:44:10), the "
      "local file removed",
      g1.get("gz") and GR.unzip(g1["gz"]) == [(int(IS(2026, 10, 22, 16, 36).timestamp() * 1000), 22600.0),
                                              (int(IS(2026, 10, 22, 16, 37, 30).timestamp() * 1000), 22640.0),
                                              (int(IS(2026, 10, 23, 2, 44, 10).timestamp() * 1000), 22590.0)]
      and g1["ticks"] == 3 and not os.path.exists(os.path.join(GDIR, "2026-10-22-S2.csv")),
      str(GR.unzip(g1["gz"]) if g1.get("gz") else None))
gat(22700.0, 2026, 10, 23, 6, 31)
g2 = gst.gift_session("2026-10-23-S1")
check("Fri 06:31: session 1 from the evening's last price 22,590 - 22,700 = +110",
      g2["base"] == 22590.0 and "session 2" in g2["base_from"] and g2["change"] == 110.0
      and GQ["days"][-1] == date(2026, 10, 23), str({k: g2.get(k) for k in ("base", "base_from", "change")}))
grec2 = GR.GiftRecorder(gst, gq, cfg=lambda k, d=None: {"gift_record_sec": 60}.get(k, d), now=lambda: CLOCK["t"],
                        log=glog.append, clock=lambda: gclock["t"], folder=GDIR)
at(2026, 10, 23, 9, 0)
GQ["price"] = 22650.0
grec2.pass_once()
g2 = gst.gift_session("2026-10-23-S1")
check("a restart in the session: the same document, the same base - 22,650 = +60, two minutes",
      g2["base"] == 22590.0 and g2["change"] == 60.0 and g2["n"] == 2 and len(g2["points"]) == 2, str(g2.get("n")))
GQ["fail"] = 1
gclock["t"] += 61
at(2026, 10, 23, 9, 2)
grec2.pass_once()
check("NSE IX down: no crash, live says not read, said once in the log", grec2.live["status"] == "error"
      and "nseix down" in grec2.live["error"] and any("not read" in x for x in glog))
at(2026, 10, 23, 15, 39)
GQ["price"] = 22680.0
gclock["t"] += 61
grec2.pass_once()
at(2026, 10, 23, 15, 41)
grec2.pass_once()
grec = grec2                                       # the first recorder's process is gone
GQ["time"] = "2026-10-23T15:39:00+05:30"           # the weekend: NSE IX shows Friday's last quote
gat(22680.0, 2026, 10, 24, 6, 40)
check("Sat 06:40: the quote is Friday's - no trading, nothing recorded", gst.gift_session("2026-10-24-S1") is None
      and grec.live["status"] == "no_trading", str(grec.live))
GQ["time"] = None
gat(22720.0, 2026, 10, 26, 6, 31)
g3 = gst.gift_session("2026-10-26-S1")
check("Mon 06:31: from Friday's last session (15:39, 22,680) - the weekend skipped: +40", g3 and g3["base"] == 22680.0
      and "2026-10-23-S1" in g3["base_from"] and g3["change"] == 40.0, str({k: (g3 or {}).get(k) for k in ("base", "base_from")}))
GQ.update(expiry="24-Nov-2026", prev_close=22700.0)
gat(22800.0, 2026, 10, 26, 16, 36)
g4 = gst.gift_session("2026-10-26-S2")
check("a new contract (the month rolled over): NSE IX's previous close of it - 22,800 vs 22,700 = +100, said so",
      g4["base"] == 22700.0 and "new contract" in g4["base_from"] and g4["change"] == 100.0, str(g4.get("base_from")))
GQ.update(expiry="27-Oct-2026", prev_close=22550.0)
day23 = gst.gift_sessions_on("2026-10-23")
check("day-wise in MongoDB (btst_gift): Fri 23 Oct has its morning session; Thu 22 Oct its evening one",
      [d["session_id"] for d in day23] == ["2026-10-23-S1"]
      and [d["session_id"] for d in gst.gift_sessions_on("2026-10-22")] == ["2026-10-22-S2"])

# the desk: live on the page, the day's sessions in History, GIFT on the trade's chart
s28, st28, b28, lg28, sent28 = desk()
s28.store.gift = gst.gift
s28.gift_rec = grec
at(2026, 10, 22, 15, 18)
PRICE["ltp"] = 100.0
s28.on_message(msg(95, SAMPLE, 15, 18))
s28.step()
j28 = st28.open_job()
check("the page's state carries GIFT live", web.state(s28, st28)["gift_live"]["session"] == 2)
dv = s28.day_view("2026-10-23")
check("History of Fri 23 Oct: its GIFT session, without the minutes - closed at 22,680, +90",
      [g["session_id"] for g in dv["gift"]] == ["2026-10-23-S1"] and "points" not in dv["gift"][0]
      and dv["gift"][0]["change"] == 90.0 and dv["gift"][0]["closed"] is True, str(dv["gift"])[:200])
st28.update_job(j28["job_id"], set_={"recording": {"status": "recording", "until": "2026-10-23T15:45:00+05:30"}})
ch28 = s28.chart(j28["job_id"])
gp = ch28.get("gift") or {}
check("the trade's chart: GIFT from the buy (Thu 15:18) to the recording's end (Fri 15:45) - the evening and the "
      "morning session, each point's change since its own session's base",
      [x["session_id"] for x in gp.get("sessions") or []] == ["2026-10-22-S2", "2026-10-23-S1"]
      and gp["points"][0] == {"t": int(IS(2026, 10, 22, 16, 36).timestamp() * 1000), "p": 22600.0, "chg": 50.0, "s": 2}
      and gp["points"][-1]["chg"] == 90.0 and gp["points"][-1]["s"] == 1, str(gp.get("points"))[:300])
check("...GIFT at the buy: no minute before it - its first price", gp["at_buy"] == 22600.0)
check("the page draws it: the live tile, the chart, the day's table",
      all(k in web.PAGE for k in ('id="giftlive"', "function giftChart", "function giftDay", "function drawGift")))

lv0 = dict(s28.gift_rec.live)
s28.gift_rec.live = {"status": "recording", "session_id": "2026-10-23-S1", "session": 1,
                     "at": "2026-10-23T15:39:30+05:30", "last": 22685.0, "change": 95.0}
gp = s28.chart(j28["job_id"]).get("gift") or {}
check("...the session on now: its line ends at the price read seconds ago (15:39:30, 22,685 = +95), not at the "
      "last minute saved", gp["points"][-1] == {"t": int(IS(2026, 10, 23, 15, 39, 30).timestamp() * 1000),
                                                 "p": 22685.0, "chg": 95.0, "s": 1}, str(gp["points"][-2:]))
s28.gift_rec.live = lv0

# every 3 s: each new price kept, MongoDB written once a minute, a failure backs off
gst3, GDIR3, g3clock, g3log = MongoStore(client=_Client(), db_name="g3"), tempfile.mkdtemp(), {"t": 1000.0}, []
writes = []
_gp = gst3.gift_point
gst3.gift_point = lambda sid, set_, point=None: (writes.append(point), _gp(sid, set_, point))[1]
grec3 = GR.GiftRecorder(gst3, gq, cfg=lambda k, d=None: {"gift_record_sec": 3, "gift_save_sec": 60}.get(k, d),
                        now=lambda: CLOCK["t"], log=g3log.append, clock=lambda: g3clock["t"], folder=GDIR3)
GQ.update(time=None, fail=0, expiry="27-Oct-2026", prev_close=25000.0)


def g3(px, sec, step=3, minute=0):
    at(2026, 10, 27, 10, minute, sec)
    GQ["price"] = px
    g3clock["t"] += step
    grec3.pass_once()


for k, px in enumerate((25010.0, 25012.0, 25011.5, 25015.0, 25014.0)):
    g3(px, 3 * k)
check("every 3 s (10:00:00-10:00:12): 5 prices read, 5 kept in the local file; live at the newest (25,014, +14)",
      len(open(os.path.join(GDIR3, "2026-10-27-S1.csv")).read().splitlines()) == 5
      and grec3.live["last"] == 25014.0 and grec3.live["change"] == 14.0 and grec3.live["ticks"] == 5,
      str(grec3.live)[:200])
check("...MongoDB written once (the minute's point), not every 3 s", len(writes) == 1 and writes[0][1] == 25010.0,
      str(writes))
g3(25014.0, 14, step=1)
check("1 s later: not read (every 3 s)", grec3.live["ticks"] == 5)
GQ["time"] = "2026-10-27T10:00:12+05:30"
g3(25014.0, 15)
check("the same quote again (same time, same price): not kept twice", grec3.live["ticks"] == 5)
GQ["time"] = None
g3(25020.0, 2, minute=1)
check("10:01: a new minute - its point written", len(writes) == 2 and writes[-1][1] == 25020.0
      and grec3.live["ticks"] == 6)
GQ["fail"] = 2
g3(25020.0, 5, minute=1)
check("NSE IX fails: the next try in 6 s", grec3.live["status"] == "error" and grec3.wait == 6.0)
g3(25020.0, 8, minute=1)
check("...3 s later: not yet", GQ["fail"] == 1)
g3(25020.0, 11, minute=1)
check("...6 s: tried, failed again - next in 12 s", grec3.wait == 12.0 and GQ["fail"] == 0)
g3(25025.0, 23, step=12, minute=1)
check("...12 s: read - back to every 3 s, said in the log", grec3.wait is None and grec3.live["last"] == 25025.0
      and any("read again after 2 failure" in x for x in g3log))
grec4 = GR.GiftRecorder(gst3, gq, cfg=lambda k, d=None: {"gift_record_sec": 3}.get(k, d), now=lambda: CLOCK["t"],
                        log=g3log.append, clock=lambda: g3clock["t"], folder=GDIR3)
at(2026, 10, 27, 16, 0)
grec4.pass_once()
d3 = gst3.gift_session("2026-10-27-S1")
check("a stop in the session, the desk back after it: the file left behind gzipped into the session (7 prices), "
      "closed, the file removed",
      d3.get("gz") and len(GR.unzip(d3["gz"])) == 7 and d3["closed"] is True and d3["ticks"] == 7
      and not os.path.exists(os.path.join(GDIR3, "2026-10-27-S1.csv")), str(d3.get("ticks")))
from btst import gift as GF                                       # noqa: E402

fcalls, FDOWN = [], {"n": 0}


class _FResp:
    def __init__(self, body):
        self.body = body

    def read(self):
        return self.body.encode()

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class _FOp:
    def open(self, req, timeout=None):
        u = req.full_url.replace(GF.BASE, "")
        fcalls.append(u)
        if u == "/":
            return _FResp("<html>")
        if u.startswith("/api/getquotes/expiry"):
            return _FResp(_json.dumps({"data": ["27-Oct-2026", "24-Nov-2026"]}))
        if FDOWN["n"]:
            FDOWN["n"] -= 1
            raise OSError("reset")
        return _FResp(_json.dumps({"data": [{"LASTPRICE": "25,010.5", "PREVCLOSE": "25000",
                                             "TIMESTMP": "27-Oct-2026 10:00:03"}]}))


_bo = GF.urllib.request.build_opener
GF.urllib.request.build_opener = lambda *a: _FOp()
try:
    feed = GF.Feed(clock=lambda: 0.0)
    fq = [feed(date(2026, 10, 27)), feed(date(2026, 10, 27)), feed(date(2026, 10, 28))]
    n_warm = len(fcalls)
    FDOWN["n"] = 1
    try:
        feed(date(2026, 10, 27))
        fail_raised = False
    except OSError:
        fail_raised = True
    feed(date(2026, 10, 27))
finally:
    GF.urllib.request.build_opener = _bo
check("GIFT read every second (config/btst.json), the tile from /api/gift every second",
      _shipped["gift_record_sec"] == 1 and '"/api/gift"' in open(web.__file__).read()
      and "setInterval(giftTick, 1000)" in web.PAGE)
check("the feed: the site and the expiry list once, then one request a read (3 reads = 5 requests); 25,010.50 at "
      "10:00:03, the near month (24 Nov from 28 Oct)",
      n_warm == 5 and fcalls[0] == "/" and fcalls[1].startswith("/api/getquotes/expiry")
      and fq[0]["price"] == 25010.5 and fq[0]["time"] == "2026-10-27T10:00:03+05:30"
      and fq[0]["expiry"] == "27-Oct-2026" and fq[2]["expiry"] == "24-Nov-2026", str(fcalls))
check("...a failed read raises, and the next one starts afresh (the site's cookies again)",
      fail_raised and fcalls[-3] == "/" and fcalls[-2].startswith("/api/getquotes/expiry"), str(fcalls[-4:]))

# the base in step with Moneycontrol's previous close
gst5, GDIR5, g5clock, g5log = MongoStore(client=_Client(), db_name="g5"), tempfile.mkdtemp(), {"t": 5000.0}, []
MC = {"prev_close": 25550.0, "price": 25741.0, "fail": 0, "calls": 0}


def mcq():
    MC["calls"] += 1
    if MC["fail"]:
        MC["fail"] -= 1
        raise OSError("akamai")
    return {"prev_close": MC["prev_close"], "price": MC["price"]}


grec5 = GR.GiftRecorder(gst5, gq, cfg=lambda k, d=None: {"gift_record_sec": 1, "gift_base_sync_sec": 600}.get(k, d),
                        now=lambda: CLOCK["t"], log=g5log.append, clock=lambda: g5clock["t"], folder=GDIR5, base_fn=mcq)


def g5(px, h, mi, sec=0, step=1):
    at(2026, 11, 20, h, mi, sec)
    GQ["price"] = px
    g5clock["t"] += step
    grec5.pass_once()


GQ.update(time=None, fail=0, expiry="23-Nov-2026", prev_close=25480.0)
g5(25741.5, 14, 4)
d5 = gst5.gift_session("2026-11-20-S1")
check("the session's first read: the base Moneycontrol's previous close 25,550 (not NSE IX's 25,480) - 25,741.50 "
      "= +191.50, as Moneycontrol shows",
      d5["base"] == 25550.0 and d5["change"] == 191.5 and "Moneycontrol" in d5["base_from"]
      and grec5.live["change"] == 191.5 and MC["calls"] == 1, str({k: d5.get(k) for k in ("base", "base_from", "change")}))
g5(25745.0, 14, 4, 1)
g5(25746.0, 14, 9, 0, step=299)
check("every second after it: Moneycontrol not read again for 10 minutes", MC["calls"] == 1)
MC["prev_close"] = 25560.0
g5(25750.0, 14, 14, 2, step=301)
check("10 minutes on: read again - its previous close changed to 25,560, the base follows: +190, said in the log",
      MC["calls"] == 2 and grec5.live["base"] == 25560.0 and grec5.live["change"] == 190.0
      and gst5.gift_session("2026-11-20-S1")["base"] == 25560.0 and any("-> 25,560.00" in x for x in g5log),
      str(grec5.live)[:200])
MC.update(price=25850.0)
g5(25752.0, 14, 24, 3, step=600)
check("Moneycontrol 98 points from NSE IX (another contract?): not used, the base stays 25,560, said",
      grec5.live["base"] == 25560.0 and any("more than 25 points" in x for x in g5log))
MC.update(price=25752.0, fail=1)
g5(25753.0, 14, 34, 4, step=600)
check("Moneycontrol not read: the base stays, said once", grec5.live["base"] == 25560.0 and grec5.live["status"] ==
      "recording" and any("Moneycontrol not read" in x for x in g5log))
grec6 = GR.GiftRecorder(gst5, gq, cfg=lambda k, d=None: {"gift_record_sec": 1}.get(k, d), now=lambda: CLOCK["t"],
                        log=g5log.append, clock=lambda: g5clock["t"], folder=GDIR5, base_fn=mcq)
MC["prev_close"] = 25555.0
at(2026, 11, 20, 14, 40)
grec6.pass_once()
check("a restart: Moneycontrol read at once - 25,555", grec6.live["base"] == 25555.0)
at(2026, 11, 20, 15, 41)
grec6.pass_once()
MC.update(prev_close=25770.0, price=25790.0)
at(2026, 11, 20, 16, 36)
GQ["price"] = 25795.0
g5clock["t"] += 5
grec6.pass_once()
d6 = gst5.gift_session("2026-11-20-S2")
check("the evening session: Moneycontrol read at its first price (whatever it shows then - 25,770 = +25)",
      d6["base"] == 25770.0 and d6["change"] == 25.0, str({k: d6.get(k) for k in ("base", "base_from", "change")}))

section("29. The expiry hedge: the other side's cheap strike, 10% + 2.5% of the BTST, target 20 x, out at 15:30 "
        "(owner, 26 Nov 2026)")
from btst import hedge as H                                       # noqa: E402
from btst import modes as MODES                                   # noqa: E402

check("config/btst.json: the hedge on - SENSEX / BANKNIFTY Rs 4-12, the rest Rs 2.5-10, +5 when none; 10% + 2.5%; "
      "20 x; tried again every 300 s",
      _shipped24.get("hedge_enabled") is True
      and _shipped24.get("hedge_price_range") == {"SENSEX": [4.0, 12.0], "BANKNIFTY": [4.0, 12.0], "default": [2.5, 10.0]}
      and _shipped24.get("hedge_range_extend") == 5.0 and _shipped24.get("hedge_amount_pct") == 10.0
      and _shipped24.get("hedge_amount_extra_pct") == 2.5 and _shipped24.get("hedge_target_mult") == 20.0
      and _shipped24.get("hedge_target_retry_sec") == 300)


def _opt(name, strike, side, expiry, token, seg="NFO", lot="65"):
    return {"name": name, "instrumenttype": "OPTIDX", "symbol": f"{name}{expiry[:5]}{expiry[7:]}{strike}{side}",
            "token": token, "strike": f"{strike * 100}.000000", "expiry": expiry, "lotsize": lot, "exch_seg": seg,
            "tick_size": "5.000000"}


# NIFTY 27 Oct: PEs 22,000 - 22,700 and CEs 23,000 - 23,500; one 3 Nov PE (another expiry: never picked)
HMASTER = ([_opt("NIFTY", k, "PE", "27OCT2026", f"P{k}") for k in range(22000, 22800, 100)]
           + [_opt("NIFTY", k, "CE", "27OCT2026", f"C{k}") for k in range(23000, 23600, 100)]
           + [_opt("NIFTY", 22100, "PE", "03NOV2026", "P22100X")])
PX = {}
PE_PX = {"P22700": 60.0, "P22600": 35.0, "P22500": 18.0, "P22400": 9.5, "P22300": 5.0, "P22200": 2.55,
         "P22100": 1.2, "P22000": 0.6, "P22100X": 3.0}

# ── the choice alone (btst/hedge.py) ──────────────────────────────────────────
ch = H.chain(HMASTER, "NIFTY", "PE", "2026-10-27")
check("the chain: every 27 Oct NIFTY PE (8), lowest strike first, marked role hedge; the 3 Nov one left out",
      [c["strike"] for c in ch] == [22000.0 + 100 * i for i in range(8)] and all(c["role"] == "hedge" for c in ch)
      and "P22100X" not in [c["token"] for c in ch] and ch[0]["lot_size"] == 65 and ch[0]["tick"] == 0.05)
check("the bands: SENSEX and BANKNIFTY Rs 4-12, NIFTY and the rest Rs 2.5-10",
      H.price_band(_shipped24["hedge_price_range"], "SENSEX") == (4.0, 12.0)
      and H.price_band(_shipped24["hedge_price_range"], "BANKNIFTY") == (4.0, 12.0)
      and H.price_band(_shipped24["hedge_price_range"], "NIFTY") == (2.5, 10.0)
      and H.price_band(_shipped24["hedge_price_range"], "FINNIFTY") == (2.5, 10.0))
c_, p_, b_, e_ = H.pick(ch, PE_PX, 2.5, 10.0, 5.0)
check("the cheapest inside Rs 2.5-10 (9.5, 5, 2.55 - not 1.2 or 0.6 below it): 22,200 PE @ 2.55",
      c_["strike"] == 22200.0 and p_ == 2.55 and b_ == (2.5, 10.0) and not e_)
c_, p_, b_, e_ = H.pick(ch, PE_PX, 4.0, 12.0, 5.0)
check("...Rs 4-12 (SENSEX / BANKNIFTY): 5.00", p_ == 5.0 and c_["strike"] == 22300.0)
c_, p_, b_, e_ = H.pick(ch, {"P22700": 60.0, "P22600": 13.5, "P22500": 11.0, "P22400": 0.9}, 2.5, 10.0, 5.0)
check("none inside Rs 2.5-10: the top raised 5 - Rs 2.5-15 - the cheapest there, 11.00", p_ == 11.0
      and c_["strike"] == 22500.0 and b_ == (2.5, 15.0) and e_)
c_, p_, b_, e_ = H.pick(ch, {"P22700": 60.0, "P22600": 16.0, "P22400": 1.0}, 2.5, 10.0, 5.0)
check("none even in Rs 2.5-15: no contract", c_ is None and p_ is None and b_ == (2.5, 15.0))
c_, p_, b_, e_ = H.pick(ch, {"P22300": 5.0, "P22200": 5.0}, 2.5, 10.0, 5.0)
check("two at the same price: the one nearer the money (a PE's higher strike)", c_["strike"] == 22300.0)
chc = H.chain(HMASTER, "NIFTY", "CE", "2026-10-27")
c_, p_, b_, e_ = H.pick(chc, {"C23200": 4.0, "C23300": 4.0}, 2.5, 10.0, 5.0)
check("...a CE's lower strike", c_["strike"] == 23200.0)
check("the size: Rs 26,000 BTST, 2.55 x 65 - the most lots within Rs 3,250 (10% + 2.5%) = 19",
      H.size(26000, 2.55, 65, 10, 2.5) == (19, 2600.0, 3250.0, 165.75))
check("...Rs 10,000, a Rs 300 lot: 4 lots (Rs 1,200, within Rs 1,000 - 1,250)", H.size(10000, 15, 20, 10, 2.5)[0] == 4)
check("...one lot above the cap: 0 (no hedge)", H.size(6500, 14, 65, 10, 2.5)[0] == 0)


# ── the desk ─────────────────────────────────────────────────────────────────
def hdesk(cfg=None, quotes=True, broker_cls=PaperBtstBroker):
    """The desk of section 24 (260 @ 100 on Mon 26 Oct, the 27 Oct option) with the hedge on: the hedge's
    contracts priced from PX, the BTST's from PRICE."""
    store = MongoStore(client=_Client(), db_name="h")
    price = lambda c: PX.get(str(c["token"])) if c.get("role") == "hedge" else PRICE["ltp"]
    br = broker_cls(price, funds=1e9, log=lambda *_: None, today=lambda: CLOCK["t"].date())
    conf = {"lots": 4, "scan_start": "15:15", "scan_end": "15:30", "exit_at": "15:30",
            "target_mult": {"default": 2.0}, "markers": ["BTST", "Disclaimer"], "ai_fallback_regex": True,
            "ltp_poll_sec": 0, "trail_modify_gap_sec": 0, "order_poll_sec": 0, "gift_target_enabled": False,
            "gift_enabled": False, "topup_tolerance_pct": 10, "limit_topup_loss_pct": 53,
            "hedge_enabled": True, "hedge_price_range": {"SENSEX": [4.0, 12.0], "BANKNIFTY": [4.0, 12.0],
                                                         "default": [2.5, 10.0]},
            "hedge_range_extend": 5.0, "hedge_amount_pct": 10.0, "hedge_amount_extra_pct": 2.5,
            "hedge_target_mult": 20.0, "hedge_target_retry_sec": 300}
    conf.update(cfg or {})
    lg, sent_ = [], []
    q = (lambda cs: {c["token"]: PX[c["token"]] for c in cs if PX.get(c["token"])}) if quotes else None
    s_ = BtstStrategy(conf, store, br, lambda: MASTER + HMASTER, Model(GOOD), "test_channel", log=lg.append,
                      now=lambda: CLOCK["t"], notifier=SimpleNamespace(send=sent_.append),
                      cost_model=CostModel.load(), quotes=q)
    return s_, store, br, lg, sent_


def h_entry(n, px=None, cfg=None, quotes=True, day=26, model=None, text=SAMPLE, broker_cls=PaperBtstBroker):
    PX.clear()
    PX.update(PE_PX if px is None else px)
    at(2026, 10, day, 15, 18)
    PRICE["ltp"] = 100.0
    s_, st_, b_, lg_, sent_ = hdesk(cfg, quotes, broker_cls)
    if model:
        s_.llm = model
    s_.on_message(msg(n, text, 15, 18, day=day))
    s_.step()
    return s_, st_, b_, lg_, sent_


def h_at(s_, d, h, mi, btst=None, hedge=None, sec=0):
    at(2026, 10, d, h, mi, sec)
    if btst is not None:
        PRICE["ltp"] = btst
    if hedge is not None:
        PX["P22200"] = hedge
    s_.step()


sH, stH, bH, lgH, sentH = h_entry(90)
jH = stH.open_job()
hH = jH.get("hedge") or {}
check("a CE BTST whose option expires the next session: right after it, 22,200 PE x 1,235 (19 lots) @ 2.55 - the "
      "cheapest PE within Rs 2.5-10, Rs 3,149 within Rs 3,250 (10% + 2.5% of the Rs 26,000 BTST)",
      jH["position"]["qty"] == 260 and hH.get("status") == "open" and hH["contract"]["symbol"].endswith("22200PE")
      and hH["side"] == "PE" and hH["position"]["qty"] == 1235 and hH["position"]["avg_price"] == 2.55
      and hH["budget"]["cap"] == 3250.0 and hH["budget"]["lots"] == 19 and hH["band_used"] == [2.5, 10.0]
      and not hH["extended"] and hH["mode"] == "paper", str({k: hH.get(k) for k in ("status", "position", "budget")}))
check("...its target 51.00 (20 x 2.55) resting as a LIMIT sell", hH["target_price"] == 51.0
      and hH["target_order"]["ok"] and bH.orders[hH["target_order"]["order_id"]]["price"] == 51.0
      and bH.orders[hH["target_order"]["order_id"]]["status"] == "open" and hH["target_tries"] == 1)
check("...the strikes priced inside the band kept (2.55, 5, 9.5)", [x["ltp"] for x in hH["in_band"]] == [2.55, 5.0, 9.5])
check("...said on Telegram", any("EXPIRY HEDGE BOUGHT" in x and "22200PE" in x and "51.00" in x for x in sentH))
check("...its orders are its own: the BTST's job.orders has none of them (the BTST's charges stay the BTST's)",
      not any(str(o.get("kind", "")).startswith("hedge") for o in jH["orders"])
      and [o["kind"] for o in hH["orders"]] == ["hedge_buy", "hedge_target"])
check("...and the BTST's own target is untouched: 210 resting for its 260",
      jH["target_price"] == 210.0 and sorted(o["price"] for o in bH.orders.values()
                                             if o["side"] == "SELL" and o["status"] == "open") == [51.0, 210.0])
pairH = sH.status()["pair"]
check("the page: both trades at the top, with the P&L of each and the total",
      pairH and pairH["btst"]["symbol"] == jH["contract"]["symbol"] and pairH["hedge"]["symbol"].endswith("22200PE")
      and pairH["hedge"]["status"] == "open" and not pairH["expiry_today"] and pairH["expiry_date"] == "2026-10-27",
      str(pairH)[:300])
rowsH = sH.status()["hedges"]
check("...and in the hedges table", len(rowsH) == 1 and rowsH[0]["qty"] == 1235 and rowsH[0]["target_price"] == 51.0
      and rowsH[0]["target_status"].startswith("placed"))
h_at(sH, 26, 15, 40, hedge=3.0)
check("15:40 (entry day): the hedge's price kept (3.00), P&L +Rs 556", stH.open_job()["hedge"]["last_ltp"] == 3.0
      and sH.status()["pair"]["hedge"]["pnl"] == round((3.0 - 2.55) * 1235, 2))
h_at(sH, 27, 9, 15, btst=95.0, hedge=2.0, sec=5)
hH = stH.open_job()["hedge"]
check("the expiry day's open: yesterday's DAY target died at the close - placed again at once (try 2), a new order",
      hH["target_tries"] == 2 and hH["target_order"]["ok"] and hH["target_order"]["order_id"] != hH["orders"][1]["order_id"]
      and bH.orders[hH["target_order"]["order_id"]]["status"] == "open", str(hH.get("target_history"))[-300:])
check("...the BTST's one -87% limit buy beside it", (stH.open_job().get("limit_topup") or {}).get("price") == 13.0)
check("...the page now says it is the expiry day", sH.status()["pair"]["expiry_today"])
h_at(sH, 27, 11, 0, btst=30.0, hedge=20.0)
h_at(sH, 27, 12, 0, btst=14.0, hedge=52.0)
jH = stH.open_job()
hH = jH["hedge"]
check("52 on the expiry day: the hedge's target fills at 51.00 - closed, a target hit, 20 x; the BTST still open",
      hH["status"] == "closed" and hH["result"]["target_hit"] and hH["result"]["exit_price"] == 51.0
      and hH["result"]["times"] == 20.0 and jH["status"] == "open", str(hH.get("result"))[:300])
check("...its net = (51 - 2.55) x 1,235 less charges",
      0 < (51 - 2.55) * 1235 - hH["result"]["net_pnl"] < 300 and hH["result"]["gross_pnl"] == round((51 - 2.55) * 1235, 2),
      str(hH["result"]))
check("...said on Telegram", any("HEDGE CLOSED" in x and "target" in x for x in sentH))
h_at(sH, 27, 15, 30, btst=12.0)
jH = stH.get_job(jH["job_id"])
pairH = sH.status()["pair"]
check("15:30: the BTST out at market (time exit); the top shows both nets and the total",
      jH["status"] == "closed" and pairH["btst"]["net"] and pairH["total"] == round(
          jH["result"]["net_pnl"] + jH["hedge"]["result"]["net_pnl"], 2), str(pairH)[:200])
allH = stH.recent_jobs(10)
capH = stats.capital(allH, 200000, "paper")
sumH = stats.summary(allH, "paper")
check("the capital counts the hedge's net too (two entries: the hedge, the BTST)",
      capH["trades"] == 2 and any(x["hedge"] for x in capH["curve"])
      and capH["net"] == round(jH["result"]["net_pnl"] + jH["hedge"]["result"]["net_pnl"], 2), str(capH["curve"])[:300])
check("...the statistics keep them apart: 1 hedge, 1 hit, its net; BTST + hedges together",
      sumH["hedges"] == 1 and sumH["hedge_target_hits"] == 1 and sumH["hedge_net"] == jH["hedge"]["result"]["net_pnl"]
      and sumH["with_hedges_net"] == round(sumH["net_pnl"] + sumH["hedge_net"], 2) and sumH["trades"] == 1)
rowD = [r for r in stats.by_day(allH) if r.get("job_id") == jH["job_id"]][0]
check("...the trades table's row carries the hedge", rowD["hedge"]["status"] == "closed"
      and rowD["hedge"]["pnl"] == jH["hedge"]["result"]["net_pnl"])

# not hit: out at 15:30 with the BTST
sH, stH, bH, lgH, sentH = h_entry(91)
h_at(sH, 27, 9, 15, btst=95.0, hedge=2.0, sec=5)
h_at(sH, 27, 15, 29, btst=60.0, hedge=4.0)
check("15:29: still open", stH.open_job()["hedge"]["status"] == "open")
h_at(sH, 27, 15, 30, btst=60.0, hedge=4.1)
jH = stH.recent_jobs(1)[0]
hH = jH["hedge"]
tgt = hH["target_order"]
check("15:30 not hit: the target cancelled, the 1,235 sold at market at 4.10 (time exit) - with the BTST",
      hH["status"] == "closed" and hH["result"]["exit_reason"] == "time_exit" and hH["result"]["exit_price"] == 4.1
      and hH["result"]["qty"] == 1235 and bH.orders[tgt["order_id"]]["status"] == "cancelled"
      and jH["status"] == "closed" and jH["result"]["exit_reason"] == "time_exit", str(hH.get("result"))[:200])
check("...the paper account holds none of it", bH.net_qty(hH["contract"]) == 0)

# the target refused (above the upper circuit): tried again every 5 minutes; the price there: sold at market
REFUSE = {"n": 2}


def refuse_hedge_target(b_):
    real = b_.place_limit_sell

    def f(c, q, p):
        if c.get("role") == "hedge" and REFUSE["n"] > 0:
            REFUSE["n"] -= 1
            return dict(ok=False, error="price above the upper circuit", status="rejected", side="SELL")
        return real(c, q, p)
    b_.place_limit_sell = f


PX.clear()
PX.update(PE_PX)
at(2026, 10, 26, 15, 18)
PRICE["ltp"] = 100.0
sR, stR, bR, lgR, sentR = hdesk()
refuse_hedge_target(bR)
sR.on_message(msg(92, SAMPLE, 15, 18, day=26))
sR.step()
hR = stR.open_job()["hedge"]
check("the hedge's target refused (above the upper circuit): bought all the same, the refusal said once on Telegram",
      hR["status"] == "open" and not hR["target_order"]["ok"] and hR["target_tries"] == 1
      and sum("hedge target" in x and "refused" in x for x in sentR) == 1)
h_at(sR, 26, 15, 21)
check("...3 minutes later: not tried again yet", stR.open_job()["hedge"]["target_tries"] == 1)
h_at(sR, 26, 15, 23, sec=30)
hR = stR.open_job()["hedge"]
check("...5 minutes: tried again (refused again - not said on Telegram again)", hR["target_tries"] == 2
      and not hR["target_order"]["ok"] and sum("hedge target" in x and "refused" in x for x in sentR) == 1)
h_at(sR, 26, 15, 28, sec=40)
hR = stR.open_job()["hedge"]
check("...5 minutes more: placed (try 3), resting", hR["target_tries"] == 3 and hR["target_order"]["ok"]
      and bR.orders[hR["target_order"]["order_id"]]["status"] == "open"
      and [x["ok"] for x in hR["target_history"]] == [False, False, True])
REFUSE["n"] = 99
h_at(sR, 27, 9, 15, btst=95.0, hedge=2.0, sec=5)
hR = stR.open_job()["hedge"]
check("the next morning the new target is refused too", not hR["target_order"]["ok"] and hR["target_tries"] == 4)
h_at(sR, 27, 9, 17, hedge=51.5)
hR = stR.open_job()["hedge"]
check("...and the price reaches 51.00 with no order at the exchange: sold at market at once (target, watched)",
      hR["status"] == "closed" and hR["result"]["exit_reason"] == "target (watched)"
      and hR["result"]["exit_price"] == 51.5 and hR["result"]["target_hit"], str(hR.get("result"))[:200])

# none inside the band: the top raised 5
sE, stE, bE, lgE, sentE = h_entry(93, px={"P22700": 60.0, "P22600": 13.5, "P22500": 11.0, "P22400": 0.9})
hE = stE.open_job()["hedge"]
check("no PE within Rs 2.5-10: the band raised to Rs 2.5-15 - 22,500 PE @ 11, 4 lots (Rs 2,860 within Rs 3,250)",
      hE["status"] == "open" and hE["extended"] and hE["band_used"] == [2.5, 15.0] and hE["position"]["avg_price"] == 11.0
      and hE["position"]["qty"] == 260 and hE["target_price"] == 220.0)
sE, stE, bE, lgE, sentE = h_entry(94, px={"P22700": 60.0, "P22600": 16.0, "P22400": 1.0})
jE = stE.open_job()
check("none even within Rs 2.5-15: no hedge - said why; the BTST goes on as it is",
      jE["hedge"]["status"] == "skipped" and "nor up to Rs 15" in jE["hedge"]["reason"] and jE["status"] == "open"
      and jE["target_price"] == 210.0 and any("expiry hedge" in x and "not bought" in x for x in sentE))
sE, stE, bE, lgE, sentE = h_entry(95, px={"P22400": 14.0}, cfg={"lots": 1})
jE = stE.open_job()
check("one lot above the cap (Rs 6,500 BTST - Rs 812.50; 65 x 14 = Rs 910): no hedge",
      jE["hedge"]["status"] == "skipped" and "is above Rs 812" in jE["hedge"]["reason"], jE["hedge"].get("reason"))
sE, stE, bE, lgE, sentE = h_entry(96, quotes=False)
check("no quote source: no hedge, said", stE.open_job()["hedge"]["status"] == "skipped")
check("...a skipped hedge on the page's top: its reason", sE.status()["pair"]["hedge"]["status"] == "skipped")
sE, stE, bE, lgE, sentE = h_entry(97, day=23)
jE = stE.open_job()
check("not the expiry case (the 27 Oct option bought Fri 23 Oct - the next session is Mon 26): no hedge at all",
      "hedge" not in jE and jE["status"] == "open" and sE.status()["pair"] is None)
sE, stE, bE, lgE, sentE = h_entry(98, cfg={"hedge_enabled": False})
check("hedge_enabled false: no hedge", "hedge" not in stE.open_job())

# a PE BTST buys a CE
SAMPLE_PE = SAMPLE.replace("Call", "Put")
sP, stP, bP, lgP, sentP = h_entry(99, px={"C23000": 30.0, "C23100": 12.0, "C23200": 6.5, "C23300": 3.05,
                                          "C23400": 1.5, "C23500": 0.7},
                                  model=Model(dict(GOOD, side="PE")), text=SAMPLE_PE)
jP = stP.open_job()
check("a PE BTST: the hedge is a CE - 23,300 CE @ 3.05 (the cheapest within Rs 2.5-10), 16 lots",
      jP["contract"]["side"] == "PE" and jP["hedge"]["side"] == "CE" and jP["hedge"]["contract"]["strike"] == 23300.0
      and jP["hedge"]["position"]["avg_price"] == 3.05 and jP["hedge"]["position"]["qty"] == 16 * 65
      and jP["hedge"]["target_price"] == 61.0, str(jP.get("hedge", {}).get("position")))

# a restart (paper): the hedge and its resting target taken back
sH, stH, bH, lgH, sentH = h_entry(100)
hH = stH.open_job()["hedge"]
b5 = PaperBtstBroker(lambda c: PX.get(str(c["token"])) if c.get("role") == "hedge" else PRICE["ltp"],
                     log=lambda *_: None, today=lambda: CLOCK["t"].date())
sH.broker = b5
sH.resume()
check("a restart (paper): the open hedge and its resting target taken back",
      b5.net_qty(hH["contract"]) == 1235 and b5.orders[hH["target_order"]["order_id"]]["price"] == 51.0
      and b5.orders[hH["target_order"]["order_id"]]["side"] == "SELL")
h_at(sH, 26, 15, 30, hedge=52.0)
check("...and fills it on the next look", stH.open_job()["hedge"]["status"] == "closed")

# a live hedge on a switch to paper: sold first, like the live BTST
sL, stL, bL, lgL, sentL = h_entry(101, broker_cls=CountingLive)
jL = stL.open_job()
check("a live desk: the BTST and its hedge are live", jL["mode"] == "live" and jL["hedge"]["mode"] == "live")
r_ = MODES.switch(sL, "paper", log=lambda *_: None)
check("switch to paper without the exit: refused", not r_["ok"] and r_.get("need_exit"))
at(2026, 10, 26, 15, 25)
r_ = MODES.switch(sL, "paper", exit_trade=True, make_broker=lambda m: PaperBtstBroker(
    lambda c: PRICE["ltp"], log=lambda *_: None, today=lambda: CLOCK["t"].date()), log=lambda *_: None)
jL = stL.get_job(jL["job_id"])
check("...with it: the BTST and the hedge both sold at market, then paper",
      r_["ok"] and jL["status"] == "closed" and jL["hedge"]["status"] == "closed"
      and jL["hedge"]["result"]["exit_reason"] == "mode_switch_exit" and sL.broker.mode == "paper", str(r_))

# the live quotes for the strikes: getMarketData LTP, 50 a call
class QApi:
    def __init__(self):
        self.calls = []

    def getMarketData(self, mode, et):
        self.calls.append((mode, {k: list(v) for k, v in et.items()}))
        if len(self.calls) == 2:
            raise RuntimeError("rate limited")
        return {"status": True, "data": {"fetched": [{"symbolToken": t, "ltp": 1.0 + int(t) / 1000.0}
                                                     for v in et.values() for t in v], "unfetched": []}}


qa = QApi()
qb = AngelBtstBroker(qa, sleep=lambda s: None, log=lambda *_: None)
cs = [{"token": str(i), "exchange": "NFO"} for i in range(120)]
qr = qb.quotes(cs)
check("live: the strikes' prices 50 a call (120 -> 3 calls, LTP mode); a call that fails is left out, not raised",
      len(qa.calls) == 3 and all(m == "LTP" for m, _ in qa.calls) and [len(e["NFO"]) for _, e in qa.calls] == [50, 50, 20]
      and len(qr) == 70 and qr["0"] == 1.0 and "60" not in qr)

# the paper fill and the price of the hedge never move the BTST's watch
at(2026, 10, 26, 15, 20)
QUOTE.update(ltp=100.0, high=101.0)
wH = watch()
HC = dict(H.chain(HMASTER, "NIFTY", "PE", "2026-10-27")[2])
SIDEQ = {"ltp": 2.55, "high": 3.0}
wH.rest_quote = lambda c: dict(SIDEQ) if c.get("role") == "hedge" else dict(QUOTE)
pbH = PaperBtstBroker(wH.price, log=lambda *_: None, watch=wH, today=lambda: CLOCK["t"].date(), side_ltp=wH.side_price)
tB = pbH.place_limit_sell(C, 260, 210.0)
QUOTE.update(ltp=150.0, high=160.0)
pbH.ltp(C)
tH = pbH.place_limit_sell(HC, 1235, 51.0)
check("paper: the hedge priced by its own side price (2.55); the BTST's watch still on its contract, its peak "
      "160 (its new day high)", pbH.ltp(HC) == 2.55 and wH.token == str(C["token"]) and wH.peak() == 160.0,
      str(wH.state()))
SIDEQ.update(ltp=40.0, high=55.0)
for v in wH.side.values():
    v["rest_at"] = 0.0
pbH.ltp(HC)
check("...a new day high 55 after its target went in: the hedge's target fills at 51 - the BTST's (210) does not",
      pbH.order_state(tH)["status"] == "complete" and pbH.order_state(tB)["status"] == "open"
      and wH.side_peak(HC) == 55.0, str(wH.side))

section("30. The desk ON / OFF from the page, in place of stopping the service (owner, 3 Dec 2026)")
s30, st30, b30, lg30, sent30 = day27(90)          # Thu 22 Oct 260 @ 100; Fri 23 Oct opened at 95, the limit buy resting
j30 = st30.open_job()
tgt30, lim30 = j30["target_order"]["order_id"], j30["limit_topup"]["order_id"]
orders30 = len(b30.orders)
at(2026, 10, 23, 15, 10)
r30 = s30.set_enabled(False, by="the page")
check("OFF: ok, said on Telegram with the open trade left as it is",
      r30["ok"] and r30["changed"] and not s30.enabled
      and any("desk OFF" in x and "left as it is" in x for x in sent30), str(sent30[-1:])[:200])
st_30 = s30.status()
check("...the status says OFF (the page's chip and note)", st_30["enabled"] is False
      and "desk OFF since 15:10" in st_30["note"] and st_30["enabled_info"]["on"] is False, st_30["note"])
at(2026, 10, 23, 15, 20)
PRICE["ltp"] = 40.0                                  # -60%: a top-up at market if the desk were ON
s30.on_message(msg(91, SAMPLE, 15, 20, day=23))
s30.step()
m91 = st30.messages.find_one({"msg_id": 91})
check("OFF, 15:20: a signal posted in the window is put down as not read (desk_off) - no new job, no order",
      m91 and m91["desk_off"] and not m91["is_signal"] and st30.open_job()["job_id"] == j30["job_id"]
      and len(b30.orders) == orders30, str(m91 and m91.get("reason")))
px26(15, 30, 96.5, s30)
j_ = st30.get_job(j30["job_id"])
check("OFF, 15:30: not sold (no time exit), the target and the limit buy left resting, no top-up",
      j_["status"] == "open" and b30.orders[tgt30]["status"] == "open" and b30.orders[lim30]["status"] == "open"
      and len(b30.orders) == orders30 and j_["position"]["qty"] == 260, j_["status"])
check("...nothing managed: the pass waits poll_sec, not 1 s", not s30.managing and s30.wait_sec() == 3)
r30b = s30.set_enabled(False)
check("OFF twice: ok, nothing changed, nothing sent", r30b["ok"] and not r30b["changed"]
      and sum("desk OFF" in x for x in sent30) == 1)
http30 = web.serve(s30, st30, lambda to, exit_trade=False: {}, port=0, host="127.0.0.1",
                   set_enabled=lambda on: s30.set_enabled(on, by="the page"))
base30 = f"http://127.0.0.1:{http30.server_address[1]}"
post30 = lambda u: _json.loads(urllib.request.urlopen(urllib.request.Request(base30 + u, method="POST"),
                                                      timeout=10).read())
page30 = urllib.request.urlopen(base30 + "/", timeout=10).read().decode()
check("the page has the ON / OFF button (POST /api/enabled) and the DESK OFF chip",
      "toggleDesk()" in page30 and "/api/enabled?on=" in page30 and "DESK OFF" in page30 and "Turn desk ON" in page30)
try:
    urllib.request.urlopen(urllib.request.Request(base30 + "/api/enabled?on=maybe", method="POST"), timeout=10)
    bad30 = None
except urllib.error.HTTPError as e:
    bad30 = e.code
check("...on= anything but 1 / 0: refused (400), still OFF", bad30 == 400 and not s30.enabled, str(bad30))
at(2026, 10, 23, 15, 35)
PRICE["ltp"] = 97.0
on30 = post30("/api/enabled?on=1")
s30.step()
j_ = st30.get_job(j30["job_id"])
check("ON from the page at 15:35: said on Telegram; the trade past its 15:30 exit sold at market at once",
      on30["ok"] and on30["enabled"] and s30.enabled and any("desk ON" in x for x in sent30)
      and j_["status"] == "closed" and j_["result"]["exit_reason"] == "time_exit"
      and j_["result"]["exit_price"] == 97.0, str((j_.get("result") or {}).get("exit_reason")))
s30.on_message(msg(91, SAMPLE, 15, 20, day=23))      # a restart's reader reads the last messages again
s30.step()
check("...the signal from while it was OFF is never taken (not on ON, not on a restart's re-read)",
      st30.open_job() is None and not any(x.get("message", {}).get("msg_id") == 91 for x in st30.recent_jobs(10)),
      str(st30.open_job() and st30.open_job()["job_id"]))
http30.shutdown()

s31, st31, b31, lg31, sent31 = day27(92)
s31.set_enabled(False)
at(2026, 10, 23, 10, 0)
PRICE["ltp"] = 120.0
x31 = modes.exit_trade(s31, log=lambda *_: None)
check("OFF: the page's Exit trade still sells (an explicit ask)", x31["ok"] and x31["exit_price"] == 120.0
      and st31.get_job(x31.get("job_id") or st31.recent_jobs(1)[0]["job_id"])["status"] == "closed", str(x31))

section("31. The first top-up at -30%: the target cut 25%, then 1 point lower per point, never under the new "
        "average + 10% (owner, 7 Dec 2026)")
SHIP31 = {k: _shipped[k] for k in ("topup_first_loss_pct", "target_cut_pct", "floor_target_pct", "trail_step_points")}
check("config/btst.json and the code's defaults: -30%, the target cut 25%, floor the average + 10%, 1 point a step",
      SHIP31 == {"topup_first_loss_pct": 30.0, "target_cut_pct": 25.0, "floor_target_pct": 10.0,
                 "trail_step_points": 1.0}
      and _strat.RULE_DEFAULTS["target_cut_pct"] == 25.0 and _strat.RULE_DEFAULTS["topup_first_loss_pct"] == 30.0,
      str(SHIP31))
s31, st31, b31, lg31, sent31 = new_day(95, 72.0, cfg=SHIP31)
j31 = st31.open_job()
check("opened at 72 (-28%): the LIMIT BUY at 47.00 (-53%), the target 210; the open's message says the cut",
      (j31.get("limit_topup") or {}).get("price") == 47.0 and not j31.get("topups") and j31["target_price"] == 210.0
      and any("at -30%" in x and "cut the target 25%, then 1 point lower per point" in x for x in sent31),
      str([x for x in sent31 if "session open" in x])[:300])
px26(9, 40, 70.05, s31)
check("70.05 (-29.95%): nothing yet - 210", not st31.open_job().get("topups") and st31.open_job()["target_price"] == 210.0)
px26(10, 0, 70.0, s31)
j31 = st31.open_job()
fl31 = tick_round((26000 + 195 * 70.0) / 455 * 1.1, 0.05, up=True)
check(f"70 (-30%): +50% (195 @ 70) and the target 210 -> 157.50 (25% cut) at once; trailing from 70, floor {fl31:.2f}",
      j31["topped_pct"] == 50 and j31["position"]["qty"] == 455 and j31["target_price"] == 157.5
      and j31["topups"][0]["target_before"] == 210.0 and j31["topups"][0]["target_after"] == 157.5
      and j31["trail"]["active"] and j31["trail"]["ref"] == 70.0 and j31["trail"]["initial"] == 157.5
      and j31["trail"]["floor"] == fl31, str({k: j31.get(k) for k in ("target_price", "trail")})[:300])
check("...the resting sell is for all 455 at 157.50",
      (j31.get("target_order") or {}).get("price") == 157.5 and j31["target_history"][-1]["price"] == 157.5
      and j31["target_history"][-1]["qty"] == 455, str(j31.get("target_history", [])[-1:])[:300])
check("...said: cut 25%, then 1 point lower per point, never under the floor",
      any("topped up 50%" in x and "target 157.50 (cut 25%; then 1 point lower per point below 70.00, never under "
          f"{fl31:.2f})" in x for x in sent31), str([x for x in sent31 if "topped up" in x])[:300])
px26(10, 10, 69.5, s31)
check("69.50 (half a point under the top-up buy): still 157.50", st31.open_job()["target_price"] == 157.5)
px26(10, 20, 65.0, s31)
check("65 (5 points under): 152.50", st31.open_job()["target_price"] == 152.5)
px26(10, 30, 68.0, s31)
check("...back to 68: stays 152.50 - it only comes down", st31.open_job()["target_price"] == 152.5)
px26(10, 40, 60.0, s31)
check("60: 147.50", st31.open_job()["target_price"] == 147.5)
px26(11, 0, 47.0, s31)
px26(11, 1, 47.0, s31)
j31 = st31.open_job()
check("47 (-53%): the limit buy fills - not reset; trails on: 157.50 - 23 = 134.50, the floor now lower",
      [u["step"] for u in j31["topups"]] == ["first", "limit"] and j31["target_price"] == 134.5
      and j31["trail"]["active"] and j31["trail"]["floor"] < fl31,
      str({k: j31.get(k) for k in ("target_price", "trail")})[:300])

s_, st_, b_, lg_, sent_ = new_day(96, 72.0, cfg={**SHIP31, "target_cut_pct": 60.0})
px26(10, 0, 70.0, s_)
j_ = st_.open_job()
check(f"a cut that would go under the floor (210 - 60% = 84): the target is the floor {fl31:.2f}, no trailing",
      j_["target_price"] == fl31 and not j_.get("trail"), str({k: j_.get(k) for k in ("target_price", "trail")})[:200])

s_, st_, b_, lg_, sent_ = new_day(97, 60.0, cfg=SHIP31)
j_ = st_.open_job()
check("opened at 60 (-40%, past -30%): 50% at the open, the target 210 -> 157.50, trailing from 60",
      [u["step"] for u in j_.get("topups") or []] == ["first"] and j_["target_price"] == 157.5
      and j_["trail"]["ref"] == 60.0 and j_["trail"]["initial"] == 157.5, str(j_.get("topups"))[:200])
px26(10, 0, 50.0, s_)
j_ = st_.open_job()
check("...then 50 (-50%): the other 50% - the target the new average + 10%, trailing ends",
      j_["topped_pct"] == 100 and not j_["trail"]["active"]
      and j_["target_price"] == tick_round(j_["position"]["avg_price"] * 1.1, 0.05, up=True), str(j_["target_price"]))

at(2026, 10, 26, 15, 18)
PRICE["ltp"] = 100.0
s_, st_, b_, lg_, sent_ = desk(cfg={**XP, **SHIP31})
s_.on_message(msg(98, SAMPLE, 15, 18, day=26))
s_.step()
at(2026, 10, 27, 9, 15, 5)
PRICE["ltp"] = 95.0
s_.step()
xp_px(10, 0, 70.0, s_)
j_ = st_.open_job()
check("the option's expiry day: no cut - -30% does nothing, the target stays 210 (its one level is -87%)",
      not j_.get("topups") and j_["target_price"] == 210.0)
check("the page shows the 25% cut", web.state(s31, st31)["rules"]["target_cut_pct"] == 25.0)

section("32. GIFT Nifty turning against the trade: from 09:35, 100+ points against since its 09:11 price - sold "
        "at market if in profit or down less than 10% (owner, 7 Dec 2026)")
G32 = {k: _shipped[k] for k in ("gift_reversal_enabled", "gift_reversal_from", "gift_reversal_points",
                                "gift_reversal_max_loss_pct", "gift_reversal_fresh_sec", "gift_reversal_recover_pct")}
check("config/btst.json and the code's defaults: on, from 09:35, 100 points, -10%, GIFT fresh within 30 s; held: "
      "sold once better than -5% (owner, 23 Dec 2026)",
      G32 == {"gift_reversal_enabled": True, "gift_reversal_from": "09:35", "gift_reversal_points": 100,
              "gift_reversal_max_loss_pct": 10, "gift_reversal_fresh_sec": 30, "gift_reversal_recover_pct": 5}
      and all(_strat.RULE_DEFAULTS[k] == v for k, v in G32.items()), str(G32))


def gift32(s_, px, h, mi, read=None):
    """The recorder's latest GIFT Nifty price, read at h:mi (or `read` minutes earlier)."""
    r = datetime(2026, 10, 23, h, mi - (read or 0), tzinfo=IST)
    s_.gift_rec = SimpleNamespace(live={"status": "recording", "last": px, "at": r.isoformat(),
                                        "read_at": r.isoformat()})


def day32(n, open_px, cfg=None, ref=26000.0, side=None):
    """new_day's CE trade (100 x 260, signal 105, target 210), GIFT 26,000 at the 09:11 read."""
    s_, st_, b_, lg_, sent_ = new_day(n, open_px, cfg={**G32, **(cfg or {})})
    j_ = st_.open_job()
    gt = {"at": "2026-10-23T09:11:00+05:30", "price": ref, "action": "kept"} if ref else {"action": "unread"}
    upd = {"gift_target": gt}
    if side:
        upd["signal"] = dict(j_["signal"], side=side)
    st_.update_job(j_["job_id"], set_=upd)
    return s_, st_, j_["job_id"], sent_


s32, st32, id32, sent32 = day32(100, 102.0)
gift32(s32, 25880.0, 9, 30)
px26(9, 30, 104.0, s32)
check("09:30, GIFT 120 points down for our CE, the trade +4%: before 09:35 - nothing",
      st32.get_job(id32)["status"] == "open")
gift32(s32, 25920.0, 9, 36)
px26(9, 36, 104.0, s32)
check("09:36, GIFT 80 points down: under 100 - held", st32.get_job(id32)["status"] == "open")
gift32(s32, 25900.0, 9, 37)
px26(9, 37, 104.0, s32)
j_ = st32.get_job(id32)
check("09:37, GIFT 100 points down (26,000 -> 25,900), the trade +4%: sold at market at once (104), not waiting "
      "for the 210 target", j_["status"] == "closed" and j_["result"]["exit_reason"] == "gift_reversal"
      and j_["result"]["exit_price"] == 104.0, str(j_.get("result"))[:200])
check("...the resting limit top-up cancelled with it",
      (j_.get("limit_topup") or {}).get("final") is True, str(j_.get("limit_topup"))[:200])
check("...kept on the job and said on Telegram",
      (j_.get("gift_reversal") or {}).get("action") == "sold" and j_["gift_reversal"]["against"] == 100.0
      and j_["gift_reversal"]["ref"] == 26000.0 and j_["gift_reversal"]["gift"] == 25900.0
      and any("100 points against our CE" in x and "selling at market now" in x and "+4.0%" in x for x in sent32),
      str([x for x in sent32 if "GIFT" in x])[:300])

s_, st_, id_, sent_ = day32(101, 95.0)
gift32(s_, 25850.0, 9, 40)
px26(9, 40, 88.0, s_)
gift32(s_, 25850.0, 9, 41)
px26(9, 41, 87.0, s_)
j_ = st_.get_job(id_)
check("GIFT 150 down, the trade -12% then -13%: held - said once, the rules go on",
      j_["status"] == "open" and (j_.get("gift_reversal") or {}).get("action") == "held"
      and sum("held, the rules go on" in x for x in sent_) == 1, str(j_.get("gift_reversal"))[:200])
check("...the message says it is sold once better than -5%", any("better than -5%" in x for x in sent_))
gift32(s_, 25850.0, 9, 45)
px26(9, 45, 91.0, s_)
j_ = st_.get_job(id_)
check("...09:45, back to -9% with GIFT still 150 down: held - better than -10% is not enough once held (-5% now; "
      "owner, 23 Dec 2026)", j_["status"] == "open" and j_["gift_reversal"]["action"] == "held",
      str(j_.get("gift_reversal"))[:200])
gift32(s_, 25850.0, 9, 48)
px26(9, 48, 95.0, s_)
check("...09:48, -5.0% exactly: still held", st_.get_job(id_)["status"] == "open")
gift32(s_, 25850.0, 9, 50)
px26(9, 50, 96.0, s_)
j_ = st_.get_job(id_)
check("...09:50, back to -4% with GIFT still 150 down: sold at market (96)",
      j_["status"] == "closed" and j_["result"]["exit_reason"] == "gift_reversal" and j_["result"]["exit_price"] == 96.0
      and any("better than -5%, held since it was -10% or worse" in x for x in sent_), str(j_.get("result"))[:200])

s_, st_, id_, sent_ = day32(102, 100.0)
gift32(s_, 25850.0, 9, 40)
px26(9, 40, 88.0, s_)
gift32(s_, 25950.0, 9, 45)
px26(9, 45, 95.0, s_)
check("held at -12%; then GIFT back to 50 down and the trade -5%: not 100 against any more - stays open",
      st_.get_job(id_)["status"] == "open")

s_, st_, id_, sent_ = day32(103, 100.0)
gift32(s_, 25850.0, 9, 40, read=2)
px26(9, 40, 105.0, s_)
check("GIFT 150 down but read 2 minutes ago (the recorder stuck): nothing", st_.get_job(id_)["status"] == "open")
s_.gift_rec = SimpleNamespace(live={"status": "closed"})
px26(9, 41, 105.0, s_)
check("...GIFT not recording: nothing", st_.get_job(id_)["status"] == "open")

s_, st_, id_, sent_ = day32(104, 100.0, side="PE")
gift32(s_, 25850.0, 9, 40)
px26(9, 40, 105.0, s_)
check("a PE trade: GIFT 150 DOWN is for us - nothing", st_.get_job(id_)["status"] == "open")
gift32(s_, 26120.0, 9, 41)
px26(9, 41, 105.0, s_)
j_ = st_.get_job(id_)
check("...GIFT 120 UP is against a PE: sold", j_["status"] == "closed" and j_["result"]["exit_reason"] == "gift_reversal")

s_, st_, id_, sent_ = day32(105, 100.0, cfg={"gift_reversal_enabled": False})
gift32(s_, 25800.0, 9, 40)
px26(9, 40, 105.0, s_)
check("gift_reversal_enabled false: nothing", st_.get_job(id_)["status"] == "open")

s_, st_, id_, sent_ = day32(106, 100.0, ref=None)
gift32(s_, 25800.0, 9, 40)
px26(9, 40, 105.0, s_)
check("GIFT not read at 09:11 (no price to measure from): nothing", st_.get_job(id_)["status"] == "open")

s_, st_, id_, sent_ = day32(107, 72.0)
px26(10, 0, 70.0, s_)
j_ = st_.get_job(id_)
gift32(s_, 25880.0, 10, 5)
px26(10, 5, 80.0, s_)
j2 = st_.get_job(id_)
check(f"after the -30% top-up (average {j_['position']['avg_price']}): 80 is -20% on the first buy but "
      f"{100 * (80 - j_['position']['avg_price']) / j_['position']['avg_price']:.1f}% on the average - GIFT 120 down: sold",
      j_["topped_pct"] == 50 and j2["status"] == "closed" and j2["result"]["exit_reason"] == "gift_reversal",
      str(j2.get("result"))[:200])
check("the page has the rule and the exit's name", "GIFT turn" in web.PAGE and "gift_reversal" in web.PAGE
      and web.state(s32, st32)["rules"]["gift_reversal_points"] == 100)


section("33. Zero Hero: the expiry-day scanner, alerts and a paper trade - in the expiry service since 8 Dec; "
        "/zerohero through the desk's page (owner, 7-8 Dec 2026)")
import json as _json                                              # noqa: E402
import shutil as _shutil                                          # noqa: E402
import tempfile as _tempfile                                      # noqa: E402
import threading as _threading                                    # noqa: E402
import urllib.request as _urlreq                                  # noqa: E402
import zero_hero_scanner as Z                                     # noqa: E402
from btst import zerohero as ZH                                   # noqa: E402

_now33 = Z.now_ist
CLK33 = {"now": datetime(2026, 12, 8, 8, 50, tzinfo=IST)}
Z.now_ist = lambda: CLK33["now"]
DAY33 = {x.ts.replace(second=0): x for x in Z.demo_day("NIFTY", "trend", seed=3)}
M33 = [{"name": "NIFTY", "exch_seg": "NFO", "instrumenttype": "OPTIDX", "symbol": f"NIFTY08DEC26{int(k)}{sd}",
        "token": f"N{int(k)}{sd}", "strike": str(k * 100), "expiry": "08DEC2026", "lotsize": "65"}
       for k in next(iter(DAY33.values())).chain for sd in ("CE", "PE")]
M33 += [{"name": "SENSEX", "exch_seg": "BFO", "instrumenttype": "OPTIDX", "symbol": f"SENSEX10DEC2683400{sd}",
         "token": f"S83400{sd}", "strike": "8340000", "expiry": "10DEC2026", "lotsize": "20"} for sd in ("CE", "PE")]


class Api33:
    def __init__(self):
        self.calls = []

    def getMarketData(self, mode, ex):
        self.calls.append(sum(len(v) for v in ex.values()))
        snap = DAY33.get(CLK33["now"].replace(second=0))
        if snap is None:
            return {"status": False, "message": "no data", "errorcode": "AB2001"}
        rows = []
        for toks in ex.values():
            for t in toks:
                if t == "99926000":
                    rows.append({"symbolToken": t, "ltp": snap.spot})
                    continue
                q = snap.chain.get(float(t[1:-2]), {}).get(t[-2:]) if t.startswith("N") else None
                if q:
                    rows.append({"symbolToken": t, "ltp": q.ltp, "opnInterest": q.oi, "tradeVolume": q.volume,
                                 "depth": {"buy": [{"price": q.bid, "quantity": q.bid_qty}],
                                           "sell": [{"price": q.ask, "quantity": q.ask_qty}]}})
        return {"status": True, "data": {"fetched": rows}}


tmp33, cfg33, log33, tg33 = _tempfile.mkdtemp(), {}, [], []
api33 = Api33()
ms33 = MongoStore(client=_Client(), db_name="zh33")
zh33 = ZH.ZeroHeroDesk(api33, lambda: M33, cfg=lambda k, d=None: cfg33.get(k, d), log=log33.append,
                       notify=tg33.append, now=lambda: CLK33["now"], record_dir=tmp33, store=ms33)


def at33(desk, h, m, d=8):
    CLK33["now"] = datetime(2026, 12, d, h, m, tzinfo=IST)
    return desk.step()


at33(zh33, 8, 50)
check("before 09:00: waiting, the expiries not read yet", zh33.phase == "waiting" and not zh33.planned)
at33(zh33, 9, 5)
nx = zh33.state()["next"]
check("09:05 on Tue 8 Dec: NIFTY expires today (scanned), SENSEX next on Thu 10 Dec; no Angel call before 09:15",
      list(zh33.runs) == ["NIFTY"] and [(x["index"], x["today"]) for x in nx] == [("NIFTY", True), ("SENSEX", False)]
      and zh33.phase == "waiting" and not api33.calls, str(nx))
for h_, m_ in [(9, m) for m in range(16, 60)] + [(h, m) for h in range(10, 15) for m in range(60)] + \
        [(15, m) for m in range(30)]:
    w33 = at33(zh33, h_, m_)
r33 = zh33.runs["NIFTY"]
lv33 = [a["level"] for a in r33.alerts.rows]
check("09:16-15:29: a look a minute here; the spot first, then 2 REST calls a look (50 tokens a call), the "
      "next in about 20 s",
      zh33.phase == "scanning" and r33.looks == 374 and r33.errors == 0 and api33.calls[0] == 1 and set(api33.calls[1:]) == {50, 13}
      and 15 <= w33 <= 20, f"{r33.looks} {r33.errors} {sorted(set(api33.calls))} {w33}")
check("the synthetic trend day: a HERO ALERT, in the desk's log; Telegram off by default",
      "HERO ALERT" in lv33 and any("[HERO ALERT]" in x for x in log33) and not tg33, str(lv33))
at33(zh33, 15, 31)
st33 = zh33.state()
v33 = st33["runs"][0]
check("15:31: done; the page's state has the scores, triggers, strikes, the followed strike and the alerts",
      zh33.phase == "done" and v33["date"] == "2026-12-08" and v33["lot"] == 65 and set(v33["sides"]) == {"CE", "PE"}
      and set(v33["sides"]["CE"]["trig"]) == {"T1", "T2", "T3", "T4", "T5", "T6"} and v33["position"]
      and len(v33["alerts"]) == len(lv33) and _json.dumps(st33, default=str) and r33.fh is None)
sm33 = zh33.summary()
check("the button's summary: the HERO count and the last scores", sm33["heroes"] == lv33.count("HERO ALERT") >= 1
      and set(sm33["scores"]["NIFTY"]) == {"CE", "PE"}, str(sm33))
rec33 = os.path.join(tmp33, "NIFTY_2026-12-08.jsonl")
check("every look recorded for a replay", os.path.exists(rec33) and sum(1 for _ in open(rec33)) == 374)
c0 = v33["sides"]["CE"]["cands"][0]
check("the strike table: IV (intrinsic value) 0 for an OTM strike, TV (time value) = the LTP",
      c0["intrinsic"] == 0.0 and abs(c0["time_value"] - c0["ltp"]) < 1e-9, str(c0))

# the paper trade (owner, 8 Dec 2026): expiry day only, NIFTY from 13:30, one a day, kept per day with why
doc33 = ms33.zero_hero.find_one({"_id": "NIFTY-2026-12-08"})
tr33 = (doc33 or {}).get("trade") or {}
e33 = tr33.get("entry") or {}
buys33 = [a for a in r33.alerts.rows if a["level"] == "PAPER BUY"]
check("paper trade: one buy, at the first HERO setup from 13:30 (none at the 12:54 WATCH / before 13:30), the "
      "scanner's first strike, 2 lots at the ask",
      len(buys33) == 1 and "13:30:00" <= e33.get("t", "") <= "14:55:00" and tr33["qty"] == 130 and tr33["lots"] == 2
      and e33["price"] > 0 and e33["score"] >= 5 and {"T1", "T6"} <= set(e33["triggers"]), str(e33)[:300])
check("its record says which strategy and why: zero-hero v1, its rules, the score, triggers, spot, wall, IV / TV",
      doc33["strategy"] == "zero-hero v1" and doc33["rules"]["from"] == "13:30" and e33["why"].startswith("HERO setup at")
      and "intrinsic" in e33 and "time_value" in e33 and e33["spot"] > 0 and e33["cands"], str(doc33.get("rules")))
res33 = doc33.get("result") or {}
check("closed by the rules; the result after charges; the day's figures kept",
      doc33["status"] == "closed" and tr33["qty_open"] == 0 and sum(x["qty"] for x in tr33["exits"]) == 130
      and res33["charges"] > 0 and abs(res33["net"] - (res33["gross"] - res33["charges"])) < 0.02
      and doc33["day"]["looks"] == 374 and doc33["day"]["heroes"] >= 1 and doc33["day"]["max_score"]["CE"] >= 5,
      f"{[(x['at'], x['qty'], x['price'], x['why']) for x in tr33.get('exits', [])]} {res33}")
hs33 = zh33.state()
check("the page's history: the day and the summary (1 trade, net after charges)",
      hs33["history"][0]["_id"] == "NIFTY-2026-12-08" and hs33["history_summary"]["trades"] == 1
      and hs33["history_summary"]["net"] == res33["net"] and hs33["runs"][0]["paper"]["status"] == "closed")
log33c, tg33c = [], []
zh33c = ZH.ZeroHeroDesk(Api33(), lambda: M33, cfg=lambda k, d=None: cfg33.get(k, d), log=log33c.append,
                        notify=tg33c.append, now=lambda: CLK33["now"], record_dir=tmp33,
                        store=MongoStore(client=_Client(), db_name="zh33c"))
at33(zh33c, 15, 40)
dc = zh33c.runs["NIFTY"].paper
check("a restart after the close: the day played back from its recording gives the same paper trade, recorded, "
      "nothing said again", dc.status == "closed" and dc.trade["entry"]["t"] == e33["t"]
      and dc.trade["strike"] == tr33["strike"] and dc.result["net"] == res33["net"] and not tg33c
      and not any("PAPER BUY" in x for x in log33c), f"{dc.status} {dc.result}")

import datetime as _dt                                            # noqa: E402
_sv = []
_al = ZH._Alerts(lambda m: None)
_pp = ZH.Paper("SENSEX", "10-Dec-2026", 20, _dt.date(2026, 12, 10), lambda k, d=None: d, _al, _sv.append)
_eng = Z.Engine("SENSEX", _al)
for x_ in Z.demo_day("SENSEX", "trend", seed=1):
    _al.ts = x_.ts
    o_ = _eng.update(x_)
    if o_:
        _pp.look(x_, o_)
_pp.finalize()
check("SENSEX: from 12:00 (a setup at 12:50 taken), qty 2 lots of 20", _pp.trade and "12:00:00" <= _pp.trade["entry"]["t"]
      < "13:30:00" and _pp.trade["qty"] == 40 and _sv[-1]["status"] == "closed", str((_pp.trade or {}).get("entry", {}).get("t")))
_sv = []
_al = ZH._Alerts(lambda m: None)
_pp = ZH.Paper("NIFTY", "08-Dec-2026", 65, _dt.date(2026, 12, 8), lambda k, d=None: d, _al, _sv.append)
_eng = Z.Engine("NIFTY", _al)
for x_ in Z.demo_day("NIFTY", "dead", seed=1):
    _al.ts = x_.ts
    o_ = _eng.update(x_)
    if o_:
        _pp.look(x_, o_)
_pp.finalize()
check("a dead day: no trade - recorded with why (it did not look right, the best scores)",
      _pp.trade is None and _sv[-1]["status"] == "no_trade" and "did not look right" in _sv[-1]["no_trade"]
      and _sv[-1]["result"] is None, _sv[-1]["no_trade"])

with open(rec33) as fh_:
    keep33 = [ln for ln in fh_ if Z.Snapshot.from_json(ln).ts.hour < 13]
with open(rec33, "w") as fh_:
    fh_.writelines(keep33)
cfg33["zero_hero_telegram"] = True
log33b, tg33b = [], []
zh33b = ZH.ZeroHeroDesk(Api33(), lambda: M33, cfg=lambda k, d=None: cfg33.get(k, d), log=log33b.append,
                        notify=tg33b.append, now=lambda: CLK33["now"], record_dir=tmp33)
at33(zh33b, 13, 0)
rb = zh33b.runs["NIFTY"]
check("a restart at 13:00: the morning played back - the 09:20 and 12:00 anchors back, its alerts kept, none "
      "said again", rb.replayed == len(keep33) and len(rb.engine.anchors) == 2 and rb.alerts.rows
      and all(a["replayed"] for a in rb.alerts.rows) and not tg33b
      and not any("[WATCH]" in x or "[HERO" in x for x in log33b), f"{rb.replayed} {len(rb.alerts.rows)}")
for h_, m_ in [(h, m) for h in range(13, 15) for m in range(60) if (h, m) > (13, 0)]:
    at33(zh33b, h_, m_)
check("zero_hero_telegram on: a HERO ALERT after the restart goes to the alert channel",
      any("ZERO HERO" in x and "HERO ALERT" in x for x in tg33b), str(tg33b)[:200])
cfg33["zero_hero"] = False
check("zero_hero off in config: nothing read", zh33.step() == 60 and zh33.phase == "off")
cfg33["zero_hero"] = True
at33(zh33, 9, 30, d=9)
check("Wed 9 Dec: no expiry - nothing scanned, the next expiry shown (this master has no later NIFTY one)",
      zh33.phase == "no_expiry" and not zh33.runs
      and [(x["index"], x["date"]) for x in zh33.state()["next"]] == [("SENSEX", "2026-12-10")])

from btst import expiry_web as EW                                 # noqa: E402
srv33 = EW.serve(zh33b, None, port=0)
web.EXPIRY_URL = f"http://127.0.0.1:{srv33.server_address[1]}"
desk33 = web._Server(("127.0.0.1", 0), web.make_handler(SimpleNamespace(), None, None))
_threading.Thread(target=desk33.serve_forever, daemon=True).start()
b33 = f"http://127.0.0.1:{desk33.server_address[1]}"
p33 = _urlreq.urlopen(b33 + "/zerohero").read().decode()
j33 = _json.loads(_urlreq.urlopen(b33 + "/api/zerohero").read())
s33 = _json.loads(_urlreq.urlopen(b33 + "/api/zerohero/summary").read())
h33 = _urlreq.urlopen(b33 + "/").read().decode()
check("the web: the desk's page passes /zerohero and /api/zerohero to the expiry service; the ⚡ Zero Hero and "
      "📼 Expiry Data buttons on the desk's page",
      "<title>Zero Hero</title>" in p33 and j33["runs"][0]["index"] == "NIFTY" and s33["phase"] == zh33b.phase
      and 'id="zhbtn"' in h33 and 'href="/zerohero"' in h33 and 'id="exbtn"' in h33 and 'href="/expiry"' in h33)
check("the page: IV / TV columns, delta and implied vol, the paper trade card, its history and a CSV download",
      ">IV</th>" in p33 and ">TV</th>" in p33 and "Imp. vol" in p33 and "paperCard" in p33
      and "Paper trade history" in p33 and "downloadCsv" in p33 and "paper" in j33["runs"][0] and "history" in j33)
srv33.shutdown()
desk33.shutdown()
web.EXPIRY_URL = "http://127.0.0.1:9100"
Z.now_ist = _now33
_shutil.rmtree(tmp33)


section("34. The funds a signal can use: the morning's cash + today's sale credit, never above Angel's net "
        "(owner, 8 Dec 2026: 'baar baar fund galat kyo detect hota - fix karo')")
from btst.broker import AngelBtstBroker as _ABB, buying_power as _bp    # noqa: E402
RMS_8DEC = {"availablecash": "5751.7200", "availableintradaypayin": "0.0000", "availablelimitmargin": "0.0000",
            "collateral": "0.0000", "m2mrealized": "0.0000", "m2munrealized": "0.0000", "net": "51264.1046",
            "utiliseddebits": "-45512.3846", "utilisedexposure": None, "utilisedpayout": "5751.7200"}
v34, how34 = _bp(RMS_8DEC)
check("8 Dec 15:29 (a CE sold at 10:15): Rs 51,264 - the morning's Rs 5,752 + the day's credit Rs 45,512, as Angel's "
      "net; the SENSEX signal (Rs 28,157 needed) would have gone in", abs(v34 - 51264.10) < 0.01 and v34 > 28157
      and "today's credit 45,512" in how34, how34)
v34, how34 = _bp({"availablecash": "60000", "utiliseddebits": "10000", "net": "50000"})
check("premium already used today (debits above 0): the cash less it - Rs 50,000", v34 == 50000.0 and "used today" in how34, how34)
v34, how34 = _bp({"availablecash": "10000", "collateral": "40000", "utiliseddebits": "0", "net": "50000"})
check("pledged shares (collateral) in Angel's net cannot pay a premium: Rs 10,000, not 50,000", v34 == 10000.0, how34)
v34, _ = _bp({"availablecash": "20000", "availableintradaypayin": "15000", "utiliseddebits": "0", "net": "35000"})
check("money added today counts", v34 == 35000.0)
v34, _ = _bp({"availablecash": "20000", "utiliseddebits": "-30000", "net": "42000"})
check("never above Angel's own net (a credit Angel holds back)", v34 == 42000.0)
v34, _ = _bp({"availablecash": "20000"})
check("no net / debits in the answer: the cash as it is", v34 == 20000.0)
v34, _ = _bp({"availablecash": "5000", "utiliseddebits": "9000", "net": "-4000"})
check("more used than held: 0, never below", v34 == 0.0)
said34 = []


class _RmsApi:
    def __init__(self, answer=None, boom=None):
        self.answer, self.boom = answer, boom

    def rmsLimit(self):
        if self.boom:
            raise self.boom
        return self.answer


b34 = _ABB(_RmsApi({"status": True, "data": RMS_8DEC}), log=said34.append)
f34 = b34.funds()
check("the live broker's funds(): Rs 51,264, and the log says how it was worked out",
      abs(f34 - 51264.10) < 0.01 and any("today's credit 45,512" in x and "Angel's net 51,264" in x for x in said34),
      said34[-1] if said34 else "")
check("rmsLimit unreadable / refused: Rs 0 - not traded, as before",
      _ABB(_RmsApi(boom=OSError("net down")), log=said34.append).funds() == 0.0
      and _ABB(_RmsApi({"status": False, "message": "x"}), log=said34.append).funds() == 0.0)
import run_bot as _rb                                              # noqa: E402
check("trading-engine-dev's own live_funds untouched (the smaller of availablecash and net)",
      _rb.live_funds(_RmsApi({"status": True, "data": RMS_8DEC}))[0] == 5751.72)


section("35. Exit from the page: each position the desk holds (the BTST and its expiry hedge) or all of them - only "
        "the desk's own quantities, never a trade made in the Angel app (owner, 10 Dec 2026)")
s35, st35, b35, lg35, _ = h_entry(3501)
at(2026, 10, 26, 15, 25)
j35 = st35.open_job()
h35 = (j35 or {}).get("hedge") or {}
pos35 = MODES.open_positions(s35)
check("the dialog's list: the BTST and its hedge on the other side, each with the desk's quantity",
      j35 and h35.get("status") == "open" and [(p["kind"], p["side"]) for p in pos35] == [("btst", j35["contract"]["side"]),
                                                                                          ("hedge", h35["side"])]
      and pos35[0]["qty"] == int(j35["position"]["qty"]) and pos35[1]["qty"] == int(h35["position"]["qty"]), str(pos35))
btsym, hsym = j35["contract"]["symbol"], h35["contract"]["symbol"]
b35.pos[btsym] = b35.pos.get(btsym, 0) + 100            # the owner bought 100 more of the same CE in the Angel app
b35.pos["NIFTY27OCT2623900CE"] = 50                      # ... and another option of his own
hq35 = int(h35["position"]["qty"])
r35 = MODES.exit_hedge(s35, j35["job_id"], log=lg35.append)
j35b = st35.get_job(j35["job_id"])
check("Exit on the hedge alone: the hedge sold (its own quantity), closed manual_exit - the BTST still open",
      r35["ok"] and r35["kind"] == "hedge" and r35["qty"] == hq35 and j35b["hedge"]["status"] == "closed"
      and j35b["hedge"]["result"]["exit_reason"] == "manual_exit" and j35b["status"] == "open"
      and b35.pos.get(hsym, 0) == 0, str(r35))
check("...a second Exit on it: nothing open there", not MODES.exit_hedge(s35, j35["job_id"], log=lg35.append)["ok"])
bq35 = int(j35["position"]["qty"])
ra35 = MODES.exit_all(s35, log=lg35.append)
check("Exit all: what is left (the BTST) sold - only the desk's quantity; the 100 bought in the app and the other "
      "option stay", ra35["ok"] and [r["kind"] for r in ra35["results"]] == ["btst"] and ra35["results"][0]["qty"] == bq35
      and st35.get_job(j35["job_id"])["status"] == "closed" and b35.pos.get(btsym) == 100
      and b35.pos.get("NIFTY27OCT2623900CE") == 50, str(ra35)[:300])
check("...then nothing is the desk's: the list is empty, Exit all says so",
      MODES.open_positions(s35) == [] and not MODES.exit_all(s35, log=lg35.append)["ok"])

s35, st35, b35, lg35, _ = h_entry(3502)
at(2026, 10, 26, 15, 25)
j35 = st35.open_job()
b35.pos[j35["hedge"]["contract"]["symbol"]] += 40         # 40 more of the hedge's own option, bought in the app
ra35 = MODES.exit_all(s35, log=lg35.append)
j35b = st35.get_job(j35["job_id"])
check("Exit all with both open: the BTST (CE) and the hedge (PE) each sold, both closed manual_exit; the 40 of the "
      "hedge's option bought in the app stay",
      ra35["ok"] and sorted(r["kind"] for r in ra35["results"]) == ["btst", "hedge"] and j35b["status"] == "closed"
      and j35b["hedge"]["status"] == "closed" and j35b["result"]["exit_reason"] == "manual_exit"
      and j35b["hedge"]["result"]["exit_reason"] == "manual_exit"
      and b35.pos.get(j35["hedge"]["contract"]["symbol"]) == 40 and b35.pos.get(j35["contract"]["symbol"]) == 0,
      str(ra35)[:300])
check("...logged as ALL from the page, with the desk's own quantities", any("exit ALL asked from the page" in x
                                                                             for x in lg35))

s35, st35, b35, lg35, _ = h_entry(3503)
at(2026, 10, 26, 15, 50)
ra35 = MODES.exit_all(s35, log=lg35.append)
check("the market shut: Exit all refused, both still open", not ra35["ok"] and "market is closed" in ra35["error"]
      and st35.open_job() and st35.open_job()["hedge"]["status"] == "open")
at(2026, 10, 26, 15, 25)
h35 = st35.open_job()["hedge"]
s35.broker.mode = "live"
check("a hedge of the other mode (paper while LIVE): not sold from here",
      not MODES.exit_hedge(s35, st35.open_job()["job_id"], log=lg35.append)["ok"])
s35.broker.mode = "paper"
web35 = web.serve(s35, st35, lambda to, exit_trade=False: {}, port=0, host="127.0.0.1",
                  exit_now=lambda what="btst", job_id=None: (MODES.exit_all(s35, log=lg35.append) if what == "all" else
                                                             MODES.exit_hedge(s35, job_id, log=lg35.append) if what == "hedge"
                                                             else MODES.exit_trade(s35, log=lg35.append)),
                  positions=lambda: MODES.open_positions(s35))
b35u = f"http://127.0.0.1:{web35.server_address[1]}"
pl35 = _json.loads(urllib.request.urlopen(b35u + "/api/positions", timeout=10).read())
jid35 = st35.open_job()["job_id"]
rh35 = _json.loads(urllib.request.urlopen(urllib.request.Request(b35u + f"/api/exit?what=hedge&job={jid35}",
                                                                method="POST"), timeout=10).read())
ra35 = _json.loads(urllib.request.urlopen(urllib.request.Request(b35u + "/api/exit?what=all", method="POST"),
                                         timeout=10).read())
try:
    urllib.request.urlopen(urllib.request.Request(b35u + "/api/exit?what=everything", method="POST"), timeout=10)
    bad35 = None
except urllib.error.HTTPError as e:
    bad35 = e.code
home35 = urllib.request.urlopen(b35u + "/", timeout=10).read().decode()
web35.shutdown()
check("the page: GET /api/positions (2), POST /api/exit?what=hedge&job=, then ?what=all (the BTST); a bad what: 400",
      len(pl35) == 2 and rh35["ok"] and rh35["kind"] == "hedge" and ra35["ok"]
      and [r["kind"] for r in ra35["results"]] == ["btst"] and bad35 == 400 and not st35.open_job(), str(ra35)[:200])
check("the page: the Exit dialog - a row and an Exit for each, Exit all, the note that app trades stay",
      'id="exitModal"' in home35 and "exitOne(" in home35 and "exitAll()" in home35 and "/api/positions" in home35
      and "Angel app" in home35 and "Exit trades (" in home35)

section("36. Down more than 6% on the entry day: sold, the other side bought - target 2 x its price, no top-up, "
        "never again; too late: kept, the usual rules (owner, 23 Dec 2026)")
check("config/btst.json: the flip on, more than 6%, not started in the last 60 s before the close, looked at again "
      "every 10 s", _shipped24.get("flip_enabled") is True and _shipped24.get("flip_loss_pct") == 6.0
      and _shipped24.get("flip_stop_before_close_sec") == 60 and _shipped24.get("flip_retry_sec") == 10)

# NIFTY 27 Oct PEs 22,400 - 22,700 (the 22,800 PE is MASTER's token "4"), one 3 Nov PE (another expiry: never picked)
FMASTER = ([_opt("NIFTY", k, "PE", "27OCT2026", f"FP{k}") for k in range(22400, 22800, 100)]
           + [_opt("NIFTY", 22600, "PE", "03NOV2026", "FPX")])
FQ = {}
FQ_DAY = {"99926000": 22700.0, "FP22400": 30.0, "FP22500": 60.0, "FP22600": 98.0, "FP22700": 140.0, "FPX": 150.0}


def fdesk(cfg=None, funds=1e9):
    store = MongoStore(client=_Client(), db_name="f")
    price = lambda c: FQ.get(str(c["token"])) if str(c["token"]).startswith("FP") else PRICE["ltp"]
    br = PaperBtstBroker(price, funds=funds, log=lambda *_: None, today=lambda: CLOCK["t"].date())
    conf = {"lots": 2, "scan_start": "15:15", "scan_end": "15:30", "exit_at": "15:30", "target_mult": {"default": 2.0},
            "markers": ["BTST", "Disclaimer"], "ai_fallback_regex": True, "ltp_poll_sec": 0, "trail_modify_gap_sec": 0,
            "order_poll_sec": 0, "gift_target_enabled": False, "gift_enabled": False, "hedge_enabled": False,
            "topup_tolerance_pct": 10, "limit_topup_loss_pct": 53, "flip_retry_sec": 0}
    conf.update(cfg or {})
    lg, sent_ = [], []
    q = lambda cs: {str(c["token"]): FQ[str(c["token"])] for c in cs if str(c["token"]) in FQ}
    s_ = BtstStrategy(conf, store, br, lambda: MASTER + FMASTER, Model(GOOD), "test_channel", log=lg.append,
                      now=lambda: CLOCK["t"], notifier=SimpleNamespace(send=sent_.append),
                      cost_model=CostModel.load(), quotes=q)
    return s_, store, br, lg, sent_


def f_entry(n, quotes=None, cfg=None, buy=100.0):
    FQ.clear()
    FQ.update(FQ_DAY if quotes is None else quotes)
    at(2026, 10, 22, 15, 18)
    PRICE["ltp"] = buy
    s_, st_, b_, lg_, sent_ = fdesk(cfg)
    s_.on_message(msg(n, SAMPLE, 15, 18))
    s_.step()
    return s_, st_, b_, lg_, sent_


s36, st36, b36, lg36, sent36 = f_entry(3601)
j0 = st36.open_job()
check("the BTST of Thu 22 Oct: NIFTY27OCT2622800CE x130 @ 100, target 210",
      j0 and j0["contract"]["symbol"] == "NIFTY27OCT2622800CE" and j0["position"]["qty"] == 130
      and j0["target_price"] == 210.0)
at(2026, 10, 22, 15, 20)
PRICE["ltp"] = 98.8                                              # -5.9% from the signal's 105
s36.step()
check("98.80: down 5.9% from the signal's 105 (1.2% from the buy 100): nothing (more than 6% is the line)",
      st36.open_job()["job_id"] == j0["job_id"] and not st36.open_job().get("flip"))
at(2026, 10, 22, 15, 21)
PRICE["ltp"] = 98.0                                              # -6.67% from 105 (only -2% from the buy)
s36.step()
old36, new36 = st36.get_job(j0["job_id"]), st36.open_job()
check("98.00: down 6.67% from the signal's 105 - from the SIGNAL, not the buy (owner, 28 Dec 2026): the target "
      "cancelled, the BTST sold at market (98) - closed flip_loss",
      old36["status"] == "closed" and old36["result"]["exit_reason"] == "flip_loss"
      and old36["result"]["exit_price"] == 98.0 and old36["result"]["net_pnl"] < 0
      and [o["kind"] for o in old36["orders"]] == ["buy", "target", "target_cancel", "exit"], str(old36.get("result"))[:200])
check("...the other side bought: index 22,700, the 22,800 CE 100 above it -> the 22,600 PE 100 below (same expiry, "
      "not the 3 Nov one), 2 lots @ 98 - a job of its own, target 196 = 2 x its price",
      new36 and new36["job_id"] != j0["job_id"] and new36["flip_of"] == j0["job_id"] and new36["no_topup"]
      and new36["contract"]["symbol"] == "NIFTY27OCT2622600PE" and new36["contract"]["token"] == "FP22600"
      and "role" not in new36["contract"] and new36["position"]["qty"] == 130 and new36["position"]["avg_price"] == 98.0
      and new36["target_price"] == 196.0 and [o["kind"] for o in new36["orders"]] == ["buy", "target"]
      and new36["signal"]["side"] == "PE" and new36["signal"]["price"] == 98.0 and new36["trade_date"] == "2026-10-22"
      and not new36.get("hedge"), str({k: new36.get(k) for k in ("contract", "position", "target_price")})[:300])
check("...the BTST's record: where it went and why (index, the strike as far on the other side)",
      old36["flip"]["action"] == "flipped" and old36["flip"]["to"] == new36["job_id"] and old36["flip"]["spot"] == 22700.0
      and old36["flip"]["spot_how"] == "the index" and old36["flip"]["mirror"] == 22600.0
      and old36["flip"]["loss_pct"] == 6.67 and old36["flip"]["ref"] == 105.0 and old36["flip"]["ref_how"] == "signal"
      and old36["flip"]["avg"] == 100.0, str(old36.get("flip"))[:300])
check("...said from the signal's price", any("vs the signal's 105, bought 100.00" in x for x in sent36)
      and any("from the signal)" in x and "FLIP BOUGHT" in x for x in sent36))
check("...Telegram told: switching sides, then FLIP BOUGHT", any("switching sides" in x for x in sent36)
      and any("FLIP BOUGHT" in x for x in sent36))
FQ["FP22600"] = 80.0                                              # the flip down 18% the same day
at(2026, 10, 22, 15, 25)
s36.step()
check("the flip down 18% the same day: it never flips again",
      st36.open_job()["job_id"] == new36["job_id"] and len(st36.recent_jobs()) == 2)
at(2026, 10, 23, 9, 15, 40)
FQ["FP22600"] = 60.0                                              # -38.8%
s36.step()
j36 = st36.open_job()
check("Fri 23 Oct, opened -38.8%: the target back in (196) - no top-up, no limit buy (the flip's rule)",
      j36["decision"] and j36["target_price"] == 196.0 and not j36.get("topups") and not j36.get("limit_topup")
      and j36["orders"][-1]["kind"] == "target_day2" and any("no top-up" in x for x in sent36), str(j36.get("decision")))
at(2026, 10, 23, 11, 0)
FQ["FP22600"] = 40.0                                              # -59%
s36.step()
j36 = st36.open_job()
check("...down 59%: still nothing added, no trailing", not j36.get("topups") and j36["position"]["qty"] == 130
      and not (j36.get("trail") or {}).get("active") and float(j36.get("topped_pct") or 0) == 0)
at(2026, 10, 23, 15, 30, 2)
FQ["FP22600"] = 45.0
s36.step()
r36 = st36.get_job(new36["job_id"])["result"]
check("...out at 15:30 at market like any BTST: time_exit; flip_of in its metrics, nothing averaged",
      r36["exit_reason"] == "time_exit" and r36["flip_of"] == j0["job_id"] and not r36["averaged"] and r36["topups"] == 0,
      str(r36)[:200])

# 28 Dec 2026: BANKNIFTY 63500 PE, signal 310, bought 324.20 (+4.6%), flipped at 304 - -6.2% from the buy, -1.9%
# from the signal. Here: signal 105, bought 109
s36, st36, b36, lg36, sent36 = f_entry(3607, buy=109.0)
jq36 = st36.open_job()
at(2026, 10, 22, 15, 20)
PRICE["ltp"] = 102.0                                             # -6.4% from the buy 109, -2.9% from the signal 105
s36.step()
check("bought 109 on a signal of 105, now 102: -6.4% from the buy but -2.9% from the signal - nothing (28 Dec: "
      "this flipped)", st36.open_job()["job_id"] == jq36["job_id"] and not st36.open_job().get("flip")
      and [o["kind"] for o in st36.open_job()["orders"]] == ["buy", "target"])
at(2026, 10, 22, 15, 21)
PRICE["ltp"] = 98.5                                              # -6.19% from 105
s36.step()
oq36 = st36.get_job(jq36["job_id"])
check("...98.50: -6.19% from the signal's 105: switched", oq36["result"]["exit_reason"] == "flip_loss"
      and oq36["flip"]["loss_pct"] == 6.19 and oq36["flip"]["avg"] == 109.0
      and st36.open_job()["contract"]["symbol"] == "NIFTY27OCT2622600PE", str(oq36.get("flip"))[:200])

s36, st36, b36, lg36, sent36 = f_entry(3602)
jb36 = st36.open_job()
at(2026, 10, 22, 15, 44, 10)
PRICE["ltp"] = 90.0
s36.step()
j36 = st36.open_job()
check("down 10% at 15:44:10 - past 15:44 (60 s before the 15:45 close): nothing sold, the BTST kept, said once",
      j36["job_id"] == jb36["job_id"] and j36["flip"]["action"] == "kept" and j36["flip"]["why"] == "too late"
      and [o["kind"] for o in j36["orders"]] == ["buy", "target"] and sum("too late" in x for x in sent36) == 1)
at(2026, 10, 22, 15, 44, 40)
s36.step()
check("...and not said again", sum("too late" in x for x in sent36) == 1 and st36.open_job()["job_id"] == jb36["job_id"])
at(2026, 10, 23, 9, 15, 40)
PRICE["ltp"] = 65.0
s36.step()
j36 = st36.open_job()
check("...next day, opened -35%: the usual rules - the -30% top-up bought",
      j36["job_id"] == jb36["job_id"] and j36.get("topups") and j36["topups"][0]["step"] == "first", str(j36.get("topups")))

s36, st36, b36, lg36, sent36 = f_entry(3603, quotes={"99926000": 22700.0})
at(2026, 10, 22, 15, 22)
PRICE["ltp"] = 92.0
s36.step()
j36 = st36.open_job()
check("no price for the 22,600 PE: nothing sold - the BTST kept with its target, the reason said",
      j36["status"] == "open" and j36["flip"]["action"] == "waiting"
      and "no price for NIFTY27OCT2622600PE" in j36["flip"]["why"] and [o["kind"] for o in j36["orders"]] == ["buy", "target"]
      and any("not switched" in x for x in sent36), str(j36.get("flip"))[:200])
FQ["FP22600"] = 97.0
at(2026, 10, 22, 15, 23)
s36.step()
check("...its price there a minute later: switched",
      st36.get_job(j36["job_id"])["result"]["exit_reason"] == "flip_loss"
      and st36.open_job()["contract"]["symbol"] == "NIFTY27OCT2622600PE" and st36.open_job()["position"]["avg_price"] == 97.0)

s36, st36, b36, lg36, sent36 = f_entry(3604, quotes={"2": 93.5, "4": 193.5, "FP22600": 98.0})   # no index quote
at(2026, 10, 22, 15, 22)
PRICE["ltp"] = 93.5
s36.step()
o36 = st36.get_job(st36.recent_jobs()[-1]["job_id"])
check("the index not quoted: from the 22,800 CE and PE (22,800 + 93.5 - 193.5 = 22,700) - the 22,600 PE",
      o36["flip"]["spot_how"] == "put-call parity" and o36["flip"]["spot"] == 22700.0
      and st36.open_job()["contract"]["symbol"] == "NIFTY27OCT2622600PE", str(o36.get("flip"))[:200])

s36, st36, b36, lg36, sent36 = f_entry(3605)
b36._funds = 100.0                                               # the account nearly empty after the buy
at(2026, 10, 22, 15, 22)
PRICE["ltp"] = 93.5
s36.step()
j36 = st36.open_job()
check("not enough money for the other side (Rs 100 + the BTST's ~Rs 12,155 < ~Rs 13,377): nothing sold, kept",
      j36["contract"]["symbol"] == "NIFTY27OCT2622800CE" and j36["flip"]["action"] == "waiting"
      and "needs about" in j36["flip"]["why"], str(j36.get("flip"))[:200])

s36, st36, b36, lg36, sent36 = f_entry(3606, cfg={"flip_enabled": False})
at(2026, 10, 22, 15, 22)
PRICE["ltp"] = 80.0
s36.step()
check("flip_enabled false: down 20% on the entry day, kept as before",
      st36.open_job()["contract"]["symbol"] == "NIFTY27OCT2622800CE" and not st36.open_job().get("flip"))
# the BTST's expiry hedge on a flip: on the flip's side now - sold at market (owner, 28 Dec 2026)
sH36, stH36, bH36, lgH36, sentH36 = h_entry(3610, px=dict(PE_PX, **{"99926000": 22700.0}))
jH36 = stH36.open_job()
check("a CE BTST expiring the next session (Mon 26 Oct, the 27 Oct option): its 22,200 PE hedge bought",
      (jH36.get("hedge") or {}).get("status") == "open" and jH36["hedge"]["contract"]["symbol"].endswith("22200PE"))
h_at(sH36, 26, 15, 20, btst=98.0)                                # -6.67% from the signal's 105
oH36, nH36 = stH36.get_job(jH36["job_id"]), stH36.open_job()
hH36 = oH36["hedge"]
check("down 6.67% from the signal: switched to the 22,600 PE - and the BTST's 22,200 PE hedge (the flip's side now) "
      "sold at market in the same pass: its target cancelled first (never two sells), closed 'flip'",
      oH36["flip"]["action"] == "flipped" and nH36["contract"]["symbol"].endswith("22600PE")
      and hH36["status"] == "closed" and hH36["result"]["exit_reason"] == "flip"
      and hH36["result"]["exit_price"] == 2.55
      and [o["kind"] for o in hH36["orders"]] == ["hedge_buy", "hedge_target", "hedge_target_cancel", "hedge_exit"]
      and not [o for o in bH36.orders.values() if o["side"] == "SELL" and o["status"] == "open"
               and o["price"] == hH36["target_price"]], str({k: hH36.get(k) for k in ("status", "result")})[:300])
check("...said: FLIP BOUGHT names the hedge sold, then HEDGE CLOSED (flip)",
      any("FLIP BOUGHT" in x and "hedge NIFTY27OCT2622200PE sold at market" in x for x in sentH36)
      and any("HEDGE CLOSED" in x and "(flip)" in x for x in sentH36))
check("...the flip has no hedge of its own", not nH36.get("hedge"))
sH36, stH36, bH36, lgH36, sentH36 = h_entry(3611, px=dict(PE_PX, **{"99926000": 22700.0}))
jH36 = stH36.open_job()
PX.pop("P22200")                                                  # the hedge not priced: its sell not filled
h_at(sH36, 26, 15, 43, btst=98.0)
h_at(sH36, 26, 15, 43, sec=30)
hH36 = stH36.get_job(jH36["job_id"])["hedge"]
check("the hedge's sell not filled at the flip (no price): kept open, said once, tried every pass",
      stH36.get_job(jH36["job_id"])["flip"]["action"] == "flipped" and hH36["status"] == "open"
      and hH36["exit_failures"] == 2 and sum("hedge EXIT SELL" in x for x in sentH36) == 1, str(hH36.get("result")))
h_at(sH36, 26, 16, 0)
check("...the market closed: nothing tried", stH36.get_job(jH36["job_id"])["hedge"].get("exit_failures") == 2)
h_at(sH36, 27, 9, 15, hedge=1.1, sec=30)
hH36 = stH36.get_job(jH36["job_id"])["hedge"]
check("...Tue 27 Oct, the next open (its expiry day): sold at market (1.10) - its target of the 26th not placed again",
      hH36["status"] == "closed" and hH36["result"]["exit_reason"] == "flip" and hH36["result"]["exit_price"] == 1.1
      and [o["kind"] for o in hH36["orders"]][-1] == "hedge_exit"
      and not any(o["kind"] == "hedge_target" and str(o.get("at", ""))[:10] == "2026-10-27" for o in hH36["orders"]),
      str(hH36.get("result"))[:200])
sH36, stH36, bH36, lgH36, sentH36 = h_entry(3612, px=dict(PE_PX, **{"99926000": 22700.0}))
jH36 = stH36.open_job()
h_at(sH36, 26, 15, 20, btst=99.0)                                 # -5.7% from 105: no flip
check("no flip (-5.7% from the signal): the hedge untouched, its target resting",
      stH36.get_job(jH36["job_id"])["hedge"]["status"] == "open" and not stH36.get_job(jH36["job_id"]).get("flip"))
# paper, the real price watch: the BTST's price read by an LTP call a moment ago, the flip's must come at once
_pw = PriceWatch(rest_quote=lambda c: {"ltp": {"2": 93.5, "FP22600": 98.0}[str(c["token"])], "high": 0},
                use_ws=False, log=lambda *_: None, ltp_poll_sec=1.0, today=lambda: CLOCK["t"].date())
_pw0 = _pw.price({"token": "2", "symbol": "NIFTY27OCT2622800CE", "exchange": "NFO"})
check("the price watch: a new contract (the flip's) priced at once, though the last LTP call was a moment ago",
      _pw0 == 93.5 and _pw.price({"token": "FP22600", "symbol": "NIFTY27OCT2622600PE", "exchange": "NFO"}) == 98.0)
import shutil as _sh, subprocess as _sp, tempfile as _tf                      # noqa: E402
if _sh.which("node"):
    with _tf.NamedTemporaryFile("w", suffix=".js", delete=False) as _f:
        _f.write("\n".join(_re.findall(r"<script>(.*?)</script>", web.PAGE, _re.S)))
    _r = _sp.run([_sh.which("node"), "--check", _f.name], capture_output=True, text=True)
    check("the page's script parses (node --check)", _r.returncode == 0, _r.stderr[:300])
check("the page: the exit reason and the entry-day / flip rows",
      'flip_loss: "Down 6%+ from the signal\'s price on the entry day - switched to the other side"' in web.PAGE
      and 'flip: "The BTST switched sides - the hedge sold with it"' in web.PAGE
      and "from the signal's price" in web.PAGE
      and "<td>Entry day</td>" in web.PAGE and "<td>Flip</td>" in web.PAGE and "no top-up at any price" in web.PAGE)

section("37. 29 Dec 2026: an AMO entry for a late signal; a trade sold outside the desk; an expired option; a "
        "refused sell not sent every pass (owner, 29 Dec 2026)")
check("config/btst.json and the code's defaults: a refused exit sell again after 30 s; nothing sold after 15:31 on "
      "its expiry day", _shipped24.get("exit_reject_retry_sec") == 30 and _shipped24.get("expiry_sell_until") == "15:31")
C37 = {"exit_at": "15:30", "scan_end": "15:45", "gift_target_modify_gap_sec": 0}


def d37(cfg=None):
    s_, st_, b_, lg_, sent_ = desk(cfg={**C37, **(cfg or {})})
    s_.gift_fetch = gift_at
    GT.update(price=22600.0, fail=0)
    return s_, st_, b_, lg_, sent_


def bought37(n, cfg=None, day=22):
    at(2026, 10, day, 15, 18)
    PRICE["ltp"] = 100.0
    s_, st_, b_, lg_, sent_ = d37(cfg)
    s_.on_message(msg(n, SAMPLE, 15, 18, day=day))
    s_.step()
    return s_, st_, b_, lg_, sent_


# ── closed in the books: sold in the Angel app ──
s37, st37, b37, lg37, sent37 = bought37(3701)
j37 = st37.open_job()
st37.update_job(j37["job_id"], set_={"exit_requested": {"at": "2026-10-23T15:44:03+05:30", "what": "SENSEX ...",
                                                        "signal": {}, "message": {"id": 1, "date": "x", "text": ""}}})
at(2026, 10, 23, 19, 40)
ok37 = s37.close_outside(j37["job_id"], 6.95, at="2026-10-23T13:21:17+05:30", why="sold in the Angel app")
c37 = st37.get_job(j37["job_id"])
check("close_outside: closed 'sold outside the desk' @ 6.95 at 13:21:17 (Angel's time), no order sent, to be checked",
      ok37 and c37["status"] == "closed" and c37["result"]["exit_reason"] == "sold outside the desk"
      and c37["result"]["exit_price"] == 6.95 and c37["result"]["closed_at"] == "2026-10-23T13:21:17+05:30"
      and c37["result"]["needs_review"] and c37["orders"][-1]["kind"] == "outside_sell"
      and c37["result"]["net_pnl"] < 0 and st37.open_job() is None, str(c37.get("result"))[:300])
s37.resume()
check("...the signal it was being sold for is not entered from it after a restart",
      c37["exit_requested"]["entered"].startswith("not entered") and s37.pending_entry is None)

s37, st37, b37, lg37, sent37 = bought37(3702)
at(2026, 10, 23, 9, 15, 30)
s37.step()
j37 = st37.open_job()
to37 = j37["target_order"]
at(2026, 10, 23, 13, 21, 20)
PRICE["ltp"] = 95.0
s37.step()
b37.pos[j37["contract"]["symbol"]] = 0                          # sold in the Angel app, the target cancelled there
b37.orders[to37["order_id"]]["status"] = "cancelled"
at(2026, 10, 23, 13, 21, 25)
s37.step()
c37 = st37.get_job(j37["job_id"])
check("the target found cancelled and the account holding none: sold outside the desk - closed in the books (the "
      "last price, 95), said; no target placed again, no sell sent",
      c37["status"] == "closed" and c37["result"]["exit_reason"] == "sold outside the desk"
      and c37["result"]["exit_price"] == 95.0 and not [o for o in c37["orders"] if o.get("kind") in ("exit", "target_day2")
                                                      and o.get("at", "") >= "2026-10-23T13:21"]
      and any("sold outside the" in x for x in sent37), str(c37.get("result"))[:200])

s37, st37, b37, lg37, sent37 = bought37(3703)
at(2026, 10, 23, 9, 15, 30)
s37.step()
j37 = st37.open_job()
b37.orders[j37["target_order"]["order_id"]]["status"] = "cancelled"   # cancelled, the trade still held
at(2026, 10, 23, 11, 0)
s37.step()
s37.step()
check("...cancelled but still held: kept open (only a sale outside closes it), the account asked once",
      st37.open_job()["job_id"] == j37["job_id"] and st37.open_job().get("outside_checked") == j37["target_order"]["order_id"])

# ── a refused sell: again only after exit_reject_retry_sec ──
s37, st37, b37, lg37, sent37 = bought37(3704)
at(2026, 10, 23, 9, 15, 30)
s37.step()
sells37 = []


def _rej37(c, q):
    sells37.append(q)
    return {"ok": False, "status": "rejected", "error": "Insufficient Funds", "filled": 0}


b37.sell_market = _rej37
for sec in (0, 1, 2, 5, 9):
    at(2026, 10, 23, 15, 30, sec)
    s37.step()
check("15:30, the exit sell refused by Angel (Insufficient Funds): sent once in 10 s of passes, not every pass "
      "(29 Dec: 527 sells), Telegram told once",
      len(sells37) == 1 and sum("EXIT SELL" in x for x in sent37) == 1 and st37.open_job()["exit_fail"]["n"] == 1,
      str(sells37))
s37.cfg["exit_reject_retry_sec"] = 0
at(2026, 10, 23, 15, 30, 40)
s37.step()
check("...after the wait: tried again, only logged this time", len(sells37) == 2
      and sum("EXIT SELL" in x for x in sent37) == 1 and st37.open_job()["exit_fail"]["n"] == 2)

# ── its option expired: closed in the books, not in the way of a new signal ──
s37, st37, b37, lg37, sent37 = bought37(3705, day=21)
j37 = st37.open_job()
check("Wed 21 Oct: the 22 Oct option (it expires the next session)", j37["contract"]["expiry_date"] == "2026-10-22")
at(2026, 10, 22, 9, 15, 30)
s37.step()
sells37.clear()
b37.sell_market = _rej37
at(2026, 10, 22, 15, 30, 0)
s37.step()
at(2026, 10, 22, 15, 30, 50)
s37.step()
check("its expiry day: the 15:30 exit sell refused - still open at 15:30:50", st37.open_job()["job_id"] == j37["job_id"])
at(2026, 10, 22, 15, 31, 0)
s37.step()
c37 = st37.get_job(j37["job_id"])
check("...15:31: it stopped trading at 15:30 - closed in the books as expired at its last price, to be checked, "
      "said; no sell after 15:31",
      c37["status"] == "closed" and c37["result"]["exit_reason"] == "expired (not sold - check the Angel app)"
      and c37["result"]["needs_review"] and len(sells37) == 1 and any("expired 2026-10-22" in x for x in sent37),
      str(c37.get("result"))[:200])

s37, st37, b37, lg37, sent37 = bought37(3706, day=21)
j37 = st37.open_job()
at(2026, 10, 22, 9, 15, 30)
s37.step()
b37.sell_market = _rej37
at(2026, 10, 22, 15, 30, 0)
s37.step()
del b37.sell_market                                              # the paper broker's own sell again
at(2026, 10, 22, 15, 44, 3)
s37.on_message(msg(3707, SAMPLE, 15, 44, day=22))
s37.step()
n37 = st37.open_job()
check("a signal at 15:44 while the expired trade is still open: that one closed as expired, the new one bought "
      "(29 Dec: the SENSEX call was lost to it)",
      st37.get_job(j37["job_id"])["result"]["exit_reason"].startswith("expired") and n37
      and n37["job_id"] != j37["job_id"] and n37["trade_date"] == "2026-10-22" and n37["position"]["qty"] == 65,
      str(n37 and n37.get("status")))

# ── the AMO entry ──
SIG37 = {"indices": "NIFTY", "strike_price": 22800.0, "side": "CE", "price": 105.0}
M37 = {"id": 3710, "date": datetime(2026, 10, 22, 15, 44, 3, tzinfo=IST), "text": SAMPLE}


def amo37(cfg=None):
    s_, st_, b_, lg_, sent_ = d37({"gift_target_enabled": True, **(cfg or {})})
    st_.save_gift_session({"session_id": "2026-10-22-S2", "day": "2026-10-22", "session": 2,
                           "start": "2026-10-22T16:35:00+05:30", "first": 22600.0,
                           "first_at": "2026-10-22T16:35:04+05:30", "expiry": "27-Oct-2026"})
    at(2026, 10, 22, 19, 45)
    PRICE["ltp"] = 110.0
    jid_ = s_.amo_entry(SIG37, {"parsed_by": "ai"}, M37)
    return s_, st_, b_, lg_, sent_, jid_


at(2026, 10, 22, 15, 40)
s37, st37, b37, lg37, sent37 = d37()
check("amo_entry while the market is open: not placed", s37.amo_entry(SIG37, {"parsed_by": "ai"}, M37) is None
      and any("only after the close" in x for x in lg37))
s37, st37, b37, lg37, sent37, jid37 = amo37()
a37 = st37.get_job(jid37)
check("19:45 Thu 22 Oct: the 15:44 signal NIFTY 22800 CE @ 105 as an AMO BUY LIMIT 105 for the Fri 23 Oct open - "
      "the day's BTST (status amo_entry), target 210 = 2 x, GIFT's 16:35 open 22,600 kept as the base",
      a37["status"] == "amo_entry" and a37["trade_date"] == "2026-10-22" and a37["contract"]["symbol"] == "NIFTY27OCT2622800CE"
      and a37["amo_entry"]["price"] == 105.0 and a37["amo_entry"]["qty"] == 65 and a37["amo_entry"]["for_day"] == "2026-10-23"
      and a37["amo_entry"]["order"]["variety"] == "AMO" and a37["orders"][0]["kind"] == "amo_buy"
      and a37["target_price"] == 210.0 and a37["gift_base"]["price"] == 22600.0
      and st37.open_job() is None and st37.job_for_trade_date("2026-10-22")["job_id"] == jid37
      and any("AMO BUY placed" in x for x in sent37), str({k: a37.get(k) for k in ("status", "amo_entry")})[:300])
check("...one a day: a second one refused", s37.amo_entry(SIG37, {"parsed_by": "ai"}, M37) is None)
at(2026, 10, 22, 19, 46)
s37.step()
check("...the evening: nothing bought, the page's note says it waits for the open",
      st37.get_job(jid37)["status"] == "amo_entry" and "AMO BUY NIFTY27OCT2622800CE x65 @ 105" in s37.status_note
      and b37.orders[a37["amo_entry"]["order"]["order_id"]]["status"] == "open")
GT["price"] = 22790.0
at(2026, 10, 23, 9, 13, 2)
s37.step()
a37 = st37.get_job(jid37)
check("Fri 09:13: GIFT +190 since its 16:35 open - the target 2.7 x 105 = 283.50 before the buy (the usual rule), "
      "no order yet", a37["status"] == "amo_entry" and a37["target_price"] == 283.5
      and (a37.get("gift_target") or {}).get("applied") and len(a37["orders"]) == 1, str(a37.get("gift_target"))[:200])
PRICE["ltp"] = 104.0
at(2026, 10, 23, 9, 15, 5)
s37.step()
a37 = st37.get_job(jid37)
check("09:15, 104: the AMO buy fills at 105 - an open BTST of 22 Oct, 65 @ 105, said",
      a37["status"] == "open" and a37["position"]["qty"] == 65 and a37["position"]["avg_price"] == 105.0
      and any("AMO BUY FILLED" in x for x in sent37), str(a37.get("position")))
at(2026, 10, 23, 9, 15, 6)
s37.step()
a37 = st37.get_job(jid37)
check("...the next pass: the open's decision and the target 283.50 at the exchange - the usual rules",
      a37.get("decision") and a37["orders"][-1]["kind"] == "target_day2" and a37["target_order"]["price"] == 283.5)
PRICE["ltp"] = 120.0
at(2026, 10, 23, 15, 30, 2)
s37.step()
r37 = st37.get_job(jid37)["result"]
check("...out at 15:30 at market like any BTST", r37["exit_reason"] == "time_exit" and r37["exit_price"] == 120.0)
row37 = next(r for r in stats.by_day([a37]) if r.get("job_id") == jid37)
check("...the trades table's row has the AMO entry", row37["amo_entry"]["price"] == 105.0
      and row37["amo_entry"]["for_day"] == "2026-10-23")

s37, st37, b37, lg37, sent37, jid37 = amo37()
PRICE["ltp"] = 118.0
for hm in ((9, 15, 5), (12, 0, 0)):
    at(2026, 10, 23, *hm)
    s37.step()
check("never down to 105: the AMO buy rests", st37.get_job(jid37)["status"] == "amo_entry")
at(2026, 10, 23, 15, 30, 1)
s37.step()
a37 = st37.get_job(jid37)
check("...15:30: cancelled - not filled, no trade, said", a37["status"] == "not_filled" and "15:30 reached" in
      a37["reject_reason"] and st37.open_job() is None and any("not filled" in x for x in sent37))

s37, st37, b37, lg37, sent37, jid37 = amo37()
PRICE["ltp"] = 118.0
at(2026, 10, 23, 9, 15, 5)
s37.step()
PRICE["ltp"] = 110.0                                             # still above its 105: not filled
at(2026, 10, 23, 15, 20)
s37.on_message(msg(3711, SAMPLE, 15, 20, day=23))
s37.step()
a37, n37 = st37.get_job(jid37), st37.open_job()
check("a new signal at 15:20 while it still rests: the AMO buy cancelled (not filled) and the new signal bought",
      a37["status"] == "not_filled" and "the new signal" in a37["reject_reason"] and n37
      and n37["trade_date"] == "2026-10-23" and n37["position"]["avg_price"] == 110.0, str(a37.get("reject_reason")))

s37, st37, b37, lg37, sent37, jid37 = amo37()
PRICE["ltp"] = 118.0
at(2026, 10, 23, 9, 15, 5)
s37.step()
PRICE["ltp"] = 100.0                                             # it reaches 105 just as the signal comes
at(2026, 10, 23, 15, 21)
s37.on_message(msg(3712, SAMPLE, 15, 21, day=23))
s37.step()
a37, n37 = st37.get_job(jid37), st37.open_job()
check("...filled just before the cancel: an open trade of 22 Oct - sold for the new signal, the new one bought",
      a37["status"] == "closed" and a37["result"]["exit_reason"] == "new_signal" and n37
      and n37["trade_date"] == "2026-10-23", str(a37.get("result"))[:200])

s37, st37, b37, lg37, sent37, jid37 = amo37()
b2_ = PaperBtstBroker(lambda c: PRICE["ltp"], funds=1e9, log=lambda *_: None, today=lambda: CLOCK["t"].date())
s2_ = BtstStrategy(s37.cfg, st37, b2_, lambda: MASTER, Model(GOOD), "test_channel", log=lg37.append,
                   now=lambda: CLOCK["t"], notifier=SimpleNamespace(send=sent37.append), cost_model=CostModel.load())
s2_.gift_fetch = gift_at
at(2026, 10, 22, 21, 0)
s2_.resume()
PRICE["ltp"] = 103.0
at(2026, 10, 23, 9, 15, 5)
s2_.step()
check("paper, a restart in the night: the AMO buy adopted from MongoDB, filled at the open",
      st37.get_job(jid37)["status"] == "open" and any("resuming the AMO entry" in x for x in lg37 + sent37))

# ── the expiry hedge past 15:31 ──
sH37, stH37, bH37, lgH37, sentH37 = h_entry(3720)
jH37 = stH37.open_job()
PX.pop("P22200")                                                  # no price: its exit sell fails
h_at(sH37, 27, 15, 30, sec=5)
check("the hedge on its expiry day, its 15:30 sell not filled: still open",
      stH37.get_job(jH37["job_id"])["hedge"]["status"] == "open")
h_at(sH37, 27, 15, 31, sec=0)
hH37 = stH37.get_job(jH37["job_id"])["hedge"]
check("...15:31: closed as expired (to be checked) - no more sells", hH37["status"] == "closed"
      and hH37["result"]["exit_reason"].startswith("expired") and hH37["result"]["needs_review"], str(hH37.get("result"))[:200])
check("the page: the new exit names and the AMO entry row",
      '"sold outside the desk": "Sold outside the desk (Angel app) - check it"' in web.PAGE
      and 'amo = r.status === "amo_entry"' in web.PAGE)

section("38. 30 Dec 2026: a signal entered at the next open at market, only if GIFT Nifty is its way (owner: "
        "'kal market khulte hi agar GIFT signal ki direction mein hai to market price par trade le lena, baaki "
        "rules same')")


def open38(cfg=None):
    s_, st_, b_, lg_, sent_ = d37({"gift_target_enabled": True, "gift_target_modify_gap_sec": 0, **(cfg or {})})
    st_.save_gift_session({"session_id": "2026-10-22-S2", "day": "2026-10-22", "session": 2,
                           "start": "2026-10-22T16:35:00+05:30", "first": 22600.0,
                           "first_at": "2026-10-22T16:35:04+05:30", "expiry": "27-Oct-2026"})
    at(2026, 10, 22, 19, 45)
    PRICE["ltp"] = 110.0
    jid_ = s_.amo_entry(SIG37, {"parsed_by": "owner"}, M37, market=True)
    return s_, st_, b_, lg_, sent_, jid_


s38, st38, b38, lg38, sent38, jid38 = open38()
a38 = st38.get_job(jid38)
check("19:45: the open entry set - the day's BTST (status amo_entry), no order at the broker tonight, target 210 = "
      "2 x the signal's 105, GIFT's 16:35 open 22,600 the base, said",
      a38["status"] == "amo_entry" and a38["amo_entry"]["how"] == "market_if_gift" and not a38["orders"]
      and not b38.orders and a38["target_price"] == 210.0 and a38["gift_base"]["price"] == 22600.0
      and a38["amo_entry"]["for_day"] == "2026-10-23" and any("OPEN ENTRY set" in x for x in sent38),
      str(a38.get("amo_entry")))
at(2026, 10, 22, 19, 46)
s38.step()
check("...the evening: nothing bought, the note says at market at the open if GIFT is the signal's way",
      st38.get_job(jid38)["status"] == "amo_entry" and "OPEN ENTRY NIFTY27OCT2622800CE" in s38.status_note
      and not b38.orders, s38.status_note)
GT["price"] = 22640.0
at(2026, 10, 23, 9, 13, 2)
s38.step()
a38 = st38.get_job(jid38)
check("Fri 09:13: the usual GIFT rule first (+40: 1.72 x = 180.60), still no order",
      a38["status"] == "amo_entry" and a38["target_price"] == 180.6 and not b38.orders, str(a38.get("gift_target"))[:200])
GT["price"] = 22660.0
PRICE["ltp"] = 125.0
at(2026, 10, 23, 9, 15, 1)
s38.step()
a38 = st38.get_job(jid38)
g38 = a38["amo_entry"].get("gift_open") or {}
check("09:15:01: GIFT +60 since 22,600 for our CE - bought at market at once at 125, sized on 125; an open BTST of "
      "22 Oct; GIFT's open read kept", a38["status"] == "open" and a38["position"]["avg_price"] == 125.0
      and a38["orders"][-1]["kind"] == "open_buy" and g38.get("with") and g38.get("favour") == 60.0
      and g38.get("src") == "at the open" and any("BOUGHT AT THE OPEN" in x for x in sent38)
      and a38["trade_date"] == "2026-10-22", str(g38))
at(2026, 10, 23, 9, 15, 3)
s38.step()
a38 = st38.get_job(jid38)
check("...the next pass: the open's decision, the target 180.60 at the exchange - the usual rules",
      a38.get("decision") and a38["orders"][-1]["kind"] == "target_day2" and a38["target_order"]["price"] == 180.6,
      str(a38["orders"][-1])[:200])
row38 = next(r for r in stats.by_day([a38]) if r.get("job_id") == jid38)
check("...the trades table's row says how it was entered", row38["amo_entry"]["how"] == "market_if_gift"
      and row38["amo_entry"]["gift_open"]["favour"] == 60.0)

s38, st38, b38, lg38, sent38, jid38 = open38()
GT["price"] = 22560.0
PRICE["ltp"] = 95.0
at(2026, 10, 23, 9, 15, 1)
s38.step()
a38 = st38.get_job(jid38)
check("GIFT -40 since its 16:35 open for our CE at the open: not bought - no trade, said why",
      a38["status"] == "not_filled" and not b38.orders and "not the signal's way" in a38["reject_reason"]
      and any("OPEN ENTRY NIFTY27OCT2622800CE not bought" in x for x in sent38), a38.get("reject_reason"))
check("...flat (0) is not its way either", (lambda r: r["status"] == "not_filled")(
    (lambda t: (GT.update(price=22600.0), at(2026, 10, 23, 9, 15, 1), t[0].step(), t[1].get_job(t[5]))[-1])(open38())))

s38, st38, b38, lg38, sent38, jid38 = open38()
GT["price"] = 22700.0
at(2026, 10, 23, 9, 12, 0)
s38.step()
GT["fail"] = 5
PRICE["ltp"] = 112.0
at(2026, 10, 23, 9, 15, 1)
s38.step()
a38 = st38.get_job(jid38)
check("GIFT not read at the open: the 09:11 read (+100) decides - bought",
      a38["status"] == "open" and (a38["amo_entry"]["gift_open"] or {}).get("src") == "the 09:11 read", str(a38.get("amo_entry"))[:300])

s38, st38, b38, lg38, sent38, jid38 = open38()
GT["price"] = 22700.0
real38 = b38.buy_market
b38.buy_market = lambda c, q: {"ok": False, "error": "RMS: margin", "filled": 0, "status": "rejected"}
PRICE["ltp"] = 112.0
at(2026, 10, 23, 9, 15, 1)
s38.step()
a38 = st38.get_job(jid38)
check("the market buy refused: still waiting, tried again (said once)", a38["status"] == "amo_entry"
      and a38["amo_entry"]["tries"] == 1 and a38["amo_entry"]["gift_open"]["with"])
b38.buy_market = real38
at(2026, 10, 23, 9, 15, 9)
s38.step()
check("...the next try fills", st38.get_job(jid38)["status"] == "open")
s38, st38, b38, lg38, sent38, jid38 = open38()
GT["price"] = 22700.0
b38.buy_market = lambda c, q: {"ok": False, "error": "RMS: margin", "filled": 0, "status": "rejected"}
for hm in ((9, 15, 1), (9, 20, 0)):
    at(2026, 10, 23, *hm)
    s38.step()
check("...never filled by 09:20: no trade", st38.get_job(jid38)["status"] == "not_filled"
      and "not done by 09:20" in st38.get_job(jid38)["reject_reason"])

s38, st38, b38, lg38, sent38, jid38 = open38()
s2_ = BtstStrategy(s38.cfg, st38, b38, lambda: MASTER, Model(GOOD), "test_channel", log=lg38.append,
                   now=lambda: CLOCK["t"], notifier=SimpleNamespace(send=sent38.append), cost_model=CostModel.load())
s2_.gift_fetch = gift_at
at(2026, 10, 22, 21, 0)
s2_.resume()
check("a restart in the night: the open entry resumed (no order adopted)",
      any("resuming the open entry" in x for x in lg38 + sent38) and not b38.orders)
GT["price"] = 22700.0
PRICE["ltp"] = 111.0
at(2026, 10, 23, 9, 15, 2)
s2_.step()
check("...bought at the open after it", st38.get_job(jid38)["status"] == "open")
s38, st38, b38, lg38, sent38, jid38 = open38()
check("a cancel (a new signal first): nothing at the broker - no trade", s38._amo_entry_stop(st38.get_job(jid38), "x")
      and st38.get_job(jid38)["status"] == "not_filled")
check("the page: the open entry's row", 'ae.how === "market_if_gift"' in web.PAGE and "Open entry" in web.PAGE)

section("39. 1 Jan 2027: the desk stuck 4.5 h in one Angel call (SmartApi's GETs have no timeout) - the GETs given "
        "SmartApi's own 7 s, and a watchdog that says when the main loop stops")
import socket as _sock39                                          # noqa: E402
import time as _time39                                           # noqa: E402
import btst.session                                              # noqa: E402,F401
from btst import angelhttp as AH, watchdog as WD                  # noqa: E402
from SmartApi.smartConnect import SmartConnect as _SC39           # noqa: E402

check("the desk's session modules patch SmartConnect's GET once", getattr(_SC39, "_btst_get_timeout", False)
      and AH.patch() is False)
_srv39 = _sock39.socket()
_srv39.bind(("127.0.0.1", 0))
_srv39.listen(5)                                                  # accepts, never answers: no TLS handshake
_sc39 = _SC39(api_key="x", timeout=1)
_sc39._rootUrl = f"https://127.0.0.1:{_srv39.getsockname()[1]}"
_t39 = _time39.time()
_r39 = _sc39.individual_order_details("uid-1")
_el39 = _time39.time() - _t39
_srv39.close()
check("a server that takes the connection and never answers (the 11:24 handshake): individual_order_details gives "
      "up after its timeout and returns None - the desk reads the order as unreadable and goes on",
      _r39 is None and _el39 < 5, f"{_r39} in {_el39:.1f}s")
_seen39 = {}
_rg39 = AH.requests.get


def _fake_get39(url, **k):
    _seen39.update(k)
    return SimpleNamespace(status_code=200, text='{"status": true, "data": {"orderstatus": "open"}}')


AH.requests.get = _fake_get39
try:
    _ok39 = _SC39(api_key="x").individual_order_details("uid-2")
finally:
    AH.requests.get = _rg39
check("...an answer reads as before; the timeout is SmartApi's own (7 s)", _ok39["data"]["orderstatus"] == "open"
      and _seen39.get("timeout") == 7.0, str({k: v for k, v in _seen39.items() if k != "headers"}))

CLK39, LOG39, TG39 = {"t": 1000.0}, [], []
dog39 = WD.Watchdog(LOG39.append, TG39.append, 180, clock=lambda: CLK39["t"])
dog39.beat()
CLK39["t"] += 100
check("the watchdog: a pass 100 s ago - quiet", dog39.check() is False and not LOG39 and not TG39)
CLK39["t"] += 90
check("...no pass for 190 s: one ERROR with where the main thread is, one Telegram alert",
      dog39.check() is True and "ERROR" in LOG39[-1] and "Where:" in LOG39[-1] and "File" in LOG39[-1]
      and len(TG39) == 1 and "BTST DESK STUCK" in TG39[0], LOG39[-1][:300])
CLK39["t"] += 600
check("...said once per stall", dog39.check() is False and len(TG39) == 1)
dog39.beat()
check("...a pass again: said, and watched again from there", "running again after 13.2 min" in LOG39[-1]
      and "RUNNING AGAIN" in TG39[-1] and dog39.stalled_at is None and dog39.check() is False, LOG39[-1])
_R39 = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_rb39 = open(os.path.join(_R39, "run_btst.py")).read()
check("run_btst.py: the watchdog started, beaten after every pass; watchdog_alert_sec 180 in config",
      "WD.start(dog, stop)" in _rb39 and "strategy.step()\n        dog.beat()" in _rb39
      and _json.load(open(os.path.join(_R39, "config", "btst.json")))["watchdog_alert_sec"] == 180)

print(f"\n{'=' * 64}\n  {PASS} passed, {FAIL} failed\n{'=' * 64}")
sys.exit(1 if FAIL else 0)
