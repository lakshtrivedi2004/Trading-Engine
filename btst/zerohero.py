"""Zero Hero (owner, 7 Dec 2026) - in the expiry service (run_expiry.py) since 8 Dec, not in the BTST desk.

zero_hero_scanner.py's Engine on each expiry day for the index that expires that day (NIFTY on its weekly
expiry, SENSEX on its): 09:15 - 15:30, a look at the option chain every zero_hero_interval_sec (20) s, on
the BTST desk's Angel session (btst/sharedsession.py - no login of its own). The prices come from the expiry
recorder's websocket (btst/expiryrec.py - one socket for both) and by REST only while it has none: the index
spot and the expiry's strikes within +-3% of spot. Angel's option greeks (or the model's) are shown for the
suggested strikes and kept with the paper trade.

Alerts only - it never places an order. The page /zerohero shows it (btst/web.py). Every alert also goes in
the desk's log (area "zerohero") and, with zero_hero_telegram on, to the alert channel. Each look is kept in
data/zero_hero/<INDEX>_<date>.jsonl: a restart in the day plays the file back first (the 09:20 and 12:00
anchors and the alerts already given come back, nothing is said twice), and zero_hero_scanner.py --replay
plays it later.

Paper trade (owner, 8 Dec 2026) - strategy "zero-hero v1", one a day per index, on paper only:
  entry   the first look from zero_hero_paper_from (SENSEX 12:00, NIFTY 13:30) to zero_hero_paper_until (14:55)
          where a side has the HERO setup - score 5+ of 8 with T1 (move beats the straddle), T6 (volatility
          expanding) and T2 (OI wall broken) or T4 (cheap strike igniting); both sides: the higher score. No
          setup in that time: no trade that day ("if it does not look right, no trade").
  strike  the scanner's first suggestion: the OTM strike nearest the target premium (Rs 2.5 NIFTY, Rs 4 SENSEX);
          zero_hero_paper_lots (2) lots, bought at the ask (the LTP when there is no book).
  exits   half at 3x; the rest when it falls to half its peak after reaching 2x, when the move fails (back
          inside the broken OI wall), or at zero_hero_paper_exit_at (15:10). Sold at the bid.
Every day is kept in MongoDB zero_hero_days (one document per index per expiry day, _id "NIFTY-2026-12-08"):
the strategy and its rules, why the trade was taken (the score, the triggers, the spot, the wall, the
straddle, the volatility, the strike's intrinsic and time value), every exit, the peak, the result after
charges - or why there was no trade - and the day's figures, for the history on the page.

Config (config/btst.json): zero_hero (true), zero_hero_indices (["NIFTY", "SENSEX"]), zero_hero_interval_sec
(20), zero_hero_band_pct (3), zero_hero_telegram (false), zero_hero_record (true), zero_hero_paper (true),
zero_hero_paper_from ({"NIFTY": "13:30", "SENSEX": "12:00"}), zero_hero_paper_until ("14:55"),
zero_hero_paper_exit_at ("15:10"), zero_hero_paper_lots (2).
"""
import html
import os
import threading
import time
from types import SimpleNamespace

import zero_hero_scanner as Z
from arb.costs import leg_cost
from arb.instruments import now_ist
from btst.logbook import fmt

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DIR = os.path.join(ROOT, "data", "zero_hero")
PLAN_AT = 9 * 60            # the day's expiries read from 09:00 (the scrip master of the day)
START = 9 * 60 + 15         # the first look
END = Z.SETTLE_END          # 15:30: the expiring contracts stop trading
STRATEGY = "zero-hero v1"
COLLECTION = "zero_hero_days"
TG_LEVELS = ("HERO ALERT", "EXIT", "PAPER BUY", "PAPER SELL")


def _mins(ts):
    return ts.hour * 60 + ts.minute + ts.second / 60.0


def _hm(text):
    h, m = str(text).split(":")[:2]
    return int(h) * 60 + int(m)


def hero_setup(s):
    """The HERO setup on one side of a look: score 5+ with T1 and T6 and (T2 or T4)."""
    t = s["trig"]
    return s["score"] >= Z.TH["hero"] and t["T1"] and t["T6"] and (t["T2"] or t["T4"])


def intrinsic(side, strike, spot):
    return max(0.0, (spot - strike) if side == "CE" else (strike - spot))


class _Alerts(Z.Alerter):
    """The scanner's alerts kept for the page, written to the desk's log, and (if asked) sent to Telegram.
    While a day's recording is played back (live False) they are kept only: they were said when they happened."""

    def __init__(self, log, notify=None):
        super().__init__(None, None, beep=False, quiet=True)
        self._log, self._notify = log, notify
        self.rows, self.status_line, self.live = [], "", True
        self.ts = None                      # the look being scored: an alert's time

    def status(self, line):
        self.status_line = line

    def alert(self, level, text):
        self.sent.append(f"[{level}] {text}")
        self.rows.append({"at": (self.ts or now_ist()).isoformat(timespec="seconds"), "level": level, "text": text,
                          "replayed": not self.live})
        if not self.live:
            return
        self._log(fmt("INFO", "zerohero", f"[{level}] {text}"))
        if self._notify and level in TG_LEVELS:
            try:
                self._notify(f"⚡ <b>ZERO HERO · {html.escape(level)}</b>\n{html.escape(text)}")
            except Exception as e:
                self._log(fmt("WARN", "zerohero", f"Telegram send failed: {e!r}"))


class _Run:
    """One index on its expiry day."""

    def __init__(self, index, src, engine, alerts, record, paper=None):
        self.index, self.src, self.engine, self.alerts, self.record = index, src, engine, alerts, record
        self.paper = paper
        self.last = None                    # the Engine's last scored look
        self.looks = self.errors = 0
        self.last_at = self.last_error = self.error_said_at = None
        self.replayed = 0
        self.fh = None

    def score(self, snap):
        self.alerts.ts = snap.ts
        out = self.engine.update(snap)
        if out:
            self.last = out
            if self.paper is not None:
                self.paper.look(snap, out)


class Paper:
    """The day's one paper trade on an index (strategy zero-hero v1) and the day's figures; saved through
    save(doc) - MongoDB zero_hero_days - at the entry, at each exit and when the day ends."""

    def __init__(self, index, expiry, lot, day, cfg, alerts, save, cost_model=None, greeks_fn=None):
        self.index, self.expiry, self.lot, self.day, self.alerts, self._save = index, expiry, lot, day, alerts, save
        self.cm, self.greeks_fn = cost_model, greeks_fn
        frm = cfg("zero_hero_paper_from", {"NIFTY": "13:30", "SENSEX": "12:00"})
        self.frm = str(frm.get(index, frm.get("default", "13:30")) if isinstance(frm, dict) else frm)
        self.until = str(cfg("zero_hero_paper_until", "14:55"))
        self.exit_at = str(cfg("zero_hero_paper_exit_at", "15:10"))
        self.lots = max(1, int(cfg("zero_hero_paper_lots", 2)))
        self.on = bool(cfg("zero_hero_paper", True))
        self.id = f"{index}-{day.isoformat()}"
        self.status = "watching" if self.on else "off"
        self.trade, self.result, self.no_trade, self.final = None, None, None, False
        self.stats = {"looks": 0, "first_spot": None, "high": None, "low": None, "last_spot": None,
                      "max_score": {"CE": 0, "PE": 0}, "window_best": {"CE": 0, "PE": 0}, "window_looks": 0,
                      "setups": 0, "first_setup_at": None}

    def rules(self):
        return {"strategy": STRATEGY, "from": self.frm, "until": self.until, "exit_at": self.exit_at,
                "lots": self.lots, "qty": self.lots * self.lot, "one_a_day": True,
                "entry": f"the first look {self.frm}-{self.until} with the HERO setup: score {Z.TH['hero']}+ of 8 with "
                         f"T1 and T6 and (T2 or T4); both sides: the higher score; no setup - no trade",
                "strike": f"the OTM strike nearest Rs {Z.INDEX_CONFIG[self.index]['target']:g} (the scanner's first "
                          f"suggestion), bought at the ask",
                "exits": f"half at 3x; the rest at half its peak after 2x, when the move fails (back inside the "
                         f"broken OI wall), or at {self.exit_at}; sold at the bid"}

    def _say(self, level, text):
        self.alerts.alert(level, text)

    # -- each look
    def look(self, snap, out):
        t, st = out["t"], self.stats
        spot = out["spot"]
        st["looks"] += 1
        st["first_spot"] = st["first_spot"] or spot
        st["high"] = max(st["high"] or spot, spot)
        st["low"] = min(st["low"] or spot, spot)
        st["last_spot"] = spot
        for side, s in out["sides"].items():
            st["max_score"][side] = max(st["max_score"][side], s["score"])
        inside = _hm(self.frm) <= t <= _hm(self.until) + 0.5
        setups = [(s["score"], s["r_side"], side) for side, s in out["sides"].items() if hero_setup(s) and s["cands"]]
        if inside:
            st["window_looks"] += 1
            for side, s in out["sides"].items():
                st["window_best"][side] = max(st["window_best"][side], s["score"])
            if setups:
                st["setups"] += 1
                st["first_setup_at"] = st["first_setup_at"] or Z.hhmm(t)
        if self.trade is not None:
            if self.status == "open":
                self._manage(snap, out, t)
        elif self.status == "watching" and inside and setups:
            self._enter(snap, out, t, max(setups)[2])

    def _enter(self, snap, out, t, side):
        s = out["sides"][side]
        c = s["cands"][0]
        k = c["strike"]
        q = snap.chain.get(k, {}).get(side)
        if q is None:
            return
        px = q.ask if q.ask > 0 else q.ltp
        if px <= 0:
            return
        qty = self.lots * self.lot
        fired = [x for x, v in s["trig"].items() if v]
        iv = intrinsic(side, k, out["spot"])
        why = (f"HERO setup at {Z.hhmm(t)[:5]}: {side} score {s['score']}/8 [{','.join(fired)}], spot "
               f"{out['spot']:,.2f}, move/straddle {s['r_side']:+.2f}, "
               + (f"broken OI wall {s['broken'][0]:.0f}" if s["broken"] else
                  (f"OI wall {s['wall']:.0f}" if s["wall"] else "no wall"))
               + f", IV x{out['iv_ratio']:.2f} RV x{out['rv_ratio']:.2f}")
        self.trade = {
            "side": side, "strike": k, "lots": self.lots, "qty": qty, "qty_open": qty, "half": False,
            "entry": {"at": snap.ts.isoformat(timespec="seconds"), "t": Z.hhmm(t), "price": px, "ltp": q.ltp,
                      "bid": q.bid, "ask": q.ask, "spot": out["spot"], "score": s["score"], "triggers": fired,
                      "trig": dict(s["trig"]), "r_side": s["r_side"], "r_anchor": out["r_anchor"], "r30": out["r30"],
                      "iv_ratio": out["iv_ratio"], "rv_ratio": out["rv_ratio"], "straddle": out["straddle"],
                      "wall": s["wall"], "broken": [s["broken"][0], Z.hhmm(s["broken"][1])] if s["broken"] else None,
                      "intrinsic": iv, "time_value": q.ltp - iv, "dist_straddles": c["dist_straddles"],
                      "p_itm": c["p_itm"], "low20": c["low20"], "cands": s["cands"], "why": why,
                      "greeks": self._greeks(k, side)},
            "exits": [], "peak": {"price": q.ltp, "at": Z.hhmm(t)}, "low": {"price": q.ltp, "at": Z.hhmm(t)},
            "now": None}
        self.status = "open"
        self._mark(q, out, t)
        self._say("PAPER BUY", f"{Z.hhmm(t)} {self.index} {k:.0f}{side} x{qty} ({self.lots} lot"
                               f"{'s' if self.lots > 1 else ''}) @ Rs{px:.2f} [{STRATEGY}] - {why}")
        self.save()

    def _greeks(self, k, side):
        if self.greeks_fn is None:
            return None
        try:
            return self.greeks_fn(k, side)
        except Exception:
            return None

    def _mark(self, q, out, t):
        tr = self.trade
        iv = intrinsic(tr["side"], tr["strike"], out["spot"])
        tr["now"] = {"t": Z.hhmm(t), "ltp": q.ltp, "bid": q.bid, "ask": q.ask, "spot": out["spot"],
                     "intrinsic": iv, "time_value": q.ltp - iv}
        if q.ltp > tr["peak"]["price"]:
            tr["peak"] = {"price": q.ltp, "at": Z.hhmm(t)}
        if 0 < q.ltp < tr["low"]["price"]:
            tr["low"] = {"price": q.ltp, "at": Z.hhmm(t)}

    def _sell(self, qty, why, q, out, t):
        tr = self.trade
        px = q.bid if q.bid > 0 else q.ltp
        iv = intrinsic(tr["side"], tr["strike"], out["spot"])
        tr["exits"].append({"at": Z.hhmm(t), "why": why, "qty": qty, "price": px, "ltp": q.ltp,
                            "spot": out["spot"], "intrinsic": iv, "time_value": q.ltp - iv})
        tr["qty_open"] -= qty
        e = tr["entry"]["price"]
        self._say("PAPER SELL", f"{Z.hhmm(t)} {self.index} {tr['strike']:.0f}{tr['side']} x{qty} @ Rs{px:.2f} "
                                f"({px / e:.1f}x the Rs{e:.2f} buy) - {why}")
        if tr["qty_open"] <= 0:
            self._close(why)
        else:
            self.save()

    def _manage(self, snap, out, t):
        tr = self.trade
        q = snap.chain.get(tr["strike"], {}).get(tr["side"])
        if q is None or q.ltp <= 0:
            return
        self._mark(q, out, t)
        e, peak = tr["entry"]["price"], tr["peak"]["price"]
        if not tr["half"] and self.lots >= 2 and q.ltp >= 3 * e:
            tr["half"] = True
            self._sell((self.lots // 2) * self.lot, "book half at 3x", q, out, t)
        if tr["qty_open"] <= 0:
            return
        s = out["sides"][tr["side"]]
        br = s["broken"]
        if peak >= 2 * e and q.ltp <= 0.5 * peak:
            self._sell(tr["qty_open"], f"trail exit - fell to half its peak Rs{peak:.2f}", q, out, t)
        elif br and s["r_side"] < 0.5 and (out["spot"] - br[0]) * (1 if tr["side"] == "CE" else -1) < 0:
            self._sell(tr["qty_open"], f"move failing - back inside the wall {br[0]:.0f}", q, out, t)
        elif t >= _hm(self.exit_at):
            self._sell(tr["qty_open"], f"time exit {self.exit_at}", q, out, t)

    def _close(self, why):
        tr = self.trade
        e, qty = tr["entry"]["price"], tr["qty"]
        buy = e * qty
        sold = sum(x["price"] * x["qty"] for x in tr["exits"])
        charges = leg_cost(e, qty, "BUY", "OPT", self.cm) + sum(leg_cost(x["price"], x["qty"], "SELL", "OPT", self.cm)
                                                                for x in tr["exits"])
        net = sold - buy - charges
        self.result = {"gross": round(sold - buy, 2), "charges": round(charges, 2), "net": round(net, 2),
                       "net_pct": round(100 * net / buy, 2) if buy else 0.0, "invested": round(buy, 2),
                       "multiple": round(sold / buy, 3) if buy else 0.0,
                       "peak_multiple": round(tr["peak"]["price"] / e, 3) if e else 0.0,
                       "exit_reason": why, "closed_at": tr["exits"][-1]["at"] if tr["exits"] else None}
        self.status = "closed"
        self.save()

    def finalize(self):
        """The day is over (15:30): an open trade marked out at its last price, or why there was no trade."""
        if self.final:
            return
        self.final = True
        tr = self.trade
        if tr is not None and self.status == "open":
            n = tr["now"] or {}
            q = SimpleNamespace(ltp=n.get("ltp") or tr["entry"]["price"], bid=n.get("bid") or 0.0)
            out = {"spot": n.get("spot") or tr["entry"]["spot"]}
            self._sell(tr["qty_open"], f"day ended - no look after {n.get('t', tr['entry']['t'])[:5]}: marked at "
                                       f"the last price", q, out, _hm(self.exit_at))
            return
        if tr is None:
            st = self.stats
            if not self.on:
                self.no_trade = "paper trading off (zero_hero_paper)"
            elif not st["window_looks"]:
                self.no_trade = f"no look at the chain from {self.frm} to {self.until} (the desk was not reading)"
            else:
                wb = st["window_best"]
                self.no_trade = (f"no HERO setup from {self.frm} to {self.until} - it did not look right (best "
                                 f"score CE {wb['CE']}, PE {wb['PE']}; {Z.TH['hero']}+ with T1, T6 and T2 or T4 "
                                 f"needed)")
            self.status = "no_trade"
        self.save()

    def doc(self):
        heroes = sum(1 for a in self.alerts.rows if a["level"] == "HERO ALERT")
        watches = sum(1 for a in self.alerts.rows if a["level"] == "WATCH")
        return {"_id": self.id, "index": self.index, "date": self.day.isoformat(), "expiry": self.expiry,
                "lot": self.lot, "strategy": STRATEGY, "rules": self.rules(), "status": self.status,
                "trade": self.trade, "result": self.result, "no_trade": self.no_trade,
                "day": dict(self.stats, heroes=heroes, watches=watches),
                "updated_at": now_ist().isoformat(timespec="seconds")}

    def save(self):
        self._save(self.doc())


class ZeroHeroDesk:
    def __init__(self, api, master_fn, cfg=lambda k, d=None: d, log=print, notify=None, now=now_ist,
                 record_dir=DIR, store=None, cost_model=None, feed=None):
        """api: the desk's Angel calls (btst/session.Api); master_fn() -> the scrip master's rows;
        store: services.mongo.MongoStore (the paper trades' days, zero_hero_days)."""
        self.api, self.master_fn, self.c, self.log, self.notify, self.now = api, master_fn, cfg, log, notify, now
        self.dir, self.store, self.cm, self.feed = record_dir, store, cost_model, feed
        self.lock = threading.Lock()
        self.day, self.planned, self.runs, self.next = None, False, {}, []
        self.phase, self.note, self.error = "starting", "", None
        self.history, self.history_loaded = {}, False

    # -- the paper trades' days (MongoDB zero_hero_days)
    def _col(self):
        c = getattr(self.store, "zero_hero", None)
        return c if c is not None else self.store.db[COLLECTION]

    def _load_history(self):
        self.history_loaded = True
        if self.store is None:
            return
        try:
            docs = list(self._col().find({}))
        except Exception as e:
            self.log(fmt("WARN", "zerohero", f"the paper trades' history not read from MongoDB: {e!r}"))
            return
        with self.lock:
            for d in docs:
                self.history.setdefault(d["_id"], d)
        self.log(fmt("INFO", "zerohero", f"{len(docs)} paper-trade day(s) in MongoDB {COLLECTION}"))

    def _save_day(self, doc):
        with self.lock:
            self.history[doc["_id"]] = doc
        if self.store is None:
            return
        try:
            self._col().update_one({"_id": doc["_id"]}, {"$set": {k: v for k, v in doc.items() if k != "_id"}},
                                   upsert=True)
        except Exception as e:
            self.log(fmt("WARN", "zerohero", f"{doc['_id']}: not saved in MongoDB ({e!r}) - kept on the page"))

    # -- the day
    def _plan(self, now):
        rows = self.master_fn()
        runs, nxt = {}, []
        for idx in self.c("zero_hero_indices", ["NIFTY", "SENSEX"]) or []:
            if idx not in Z.ANGEL_INDEX:
                continue
            contracts = Z.angel_contracts(rows, idx)
            try:
                exp = Z.pick_expiry(list(contracts))
            except RuntimeError:
                continue
            d = Z.parse_date(exp)
            nxt.append({"index": idx, "expiry": exp, "date": d.isoformat(), "today": d == now.date(),
                        "lot": contracts[exp]["lot"]})
            if d == now.date():
                runs[idx] = self._new_run(idx, exp, rows, now)
        with self.lock:
            self.runs, self.next, self.planned = runs, nxt, True
        self.log(fmt("INFO", "zerohero", "the day's expiries: " + ", ".join(
            f"{x['index']} {x['expiry']}{' (TODAY - scanned 09:15-15:30)' if x['today'] else ''}" for x in nxt)))

    def _new_run(self, idx, exp, rows, now):
        src = Z.AngelSource(idx, expiry=exp, band=float(self.c("zero_hero_band_pct", 3)) / 100.0,
                            session=SimpleNamespace(api=self.api, login=lambda: None), master=rows,
                            log=lambda m: self.log(fmt("INFO", "zerohero", m)), websocket=False,
                            quotes_fn=(lambda toks, i=idx: self.feed.quotes(i, toks)) if self.feed else None)
        Z.INDEX_CONFIG[idx]["lot"] = src.lot             # the lot from Angel's scrip master
        alerts = _Alerts(self.log, self.notify if self.c("zero_hero_telegram", False) else None)
        engine = Z.Engine(idx, alerts)
        record = os.path.join(self.dir, f"{idx}_{now.date().isoformat()}.jsonl") \
            if self.c("zero_hero_record", True) else None
        paper = Paper(idx, exp, src.lot, now.date(), self.c, alerts, self._save_day, self.cm,
                      greeks_fn=(lambda k, side, i=idx: self.feed.greek(i, k, side)) if self.feed else None)
        run = _Run(idx, src, engine, alerts, record, paper)
        if record and os.path.exists(record):            # a restart in the day: the looks so far played back
            alerts.live = False
            try:
                with open(record, encoding="utf-8") as fh:
                    for line in fh:
                        if line.strip():
                            run.score(Z.Snapshot.from_json(line))
                            run.replayed += 1
            except Exception as e:
                self.log(fmt("WARN", "zerohero", f"{idx}: the day's recording not played back fully: {e!r}"))
            alerts.live = True
            self.log(fmt("INFO", "zerohero", f"{idx}: {run.replayed} look(s) of today played back from {record}"))
        return run

    def _look(self, run, now):
        try:
            snap = run.src.fetch()
        except Exception as e:
            run.errors += 1
            run.last_error = f"{now.strftime('%H:%M:%S')} {str(e)[:200]}"
            if run.error_said_at is None or time.time() - run.error_said_at > 600:   # in the log once in 10 min
                run.error_said_at = time.time()
                self.log(fmt("WARN", "zerohero", f"{run.index}: no look at the chain: {e!r}"))
            return
        if snap is None:
            return
        run.looks += 1
        run.last_at = snap.ts.isoformat(timespec="seconds")
        if run.record:
            try:
                if run.fh is None:
                    os.makedirs(os.path.dirname(run.record), exist_ok=True)
                    run.fh = open(run.record, "a", encoding="utf-8")
                run.fh.write(snap.to_json() + "\n")
                run.fh.flush()
            except OSError as e:
                self.log(fmt("WARN", "zerohero", f"{run.index}: {run.record} not written ({e!r}) - not recorded"))
                run.record = None
        run.score(snap)

    def _close_files(self):
        for run in self.runs.values():
            if run.fh is not None:
                run.fh.close()
                run.fh = None

    def step(self):
        """One turn of the loop; the seconds to wait before the next."""
        now = self.now()
        t = _mins(now)
        if not self.history_loaded:
            self._load_history()
        if not self.c("zero_hero", True):
            self.phase, self.note = "off", "turned off in config/btst.json (zero_hero)"
            return 60.0
        if self.day != now.date():
            self._close_files()
            with self.lock:
                self.day, self.planned, self.runs, self.next, self.error = now.date(), False, {}, [], None
        if not self.planned:
            if t < PLAN_AT:
                self.phase, self.note = "waiting", "the day's expiries are read at 09:00"
                return 30.0
            try:
                self._plan(now)
                self.error = None
            except Exception as e:
                self.phase, self.error = "error", f"{now.strftime('%H:%M:%S')} the day's expiries not read: {e!r}"
                self.note = "the scrip master could not be read - tried again in a minute"
                self.log(fmt("WARN", "zerohero", self.error))
                return 60.0
        if not self.runs:
            self.phase, self.note = "no_expiry", "no index expires today"
            return 60.0
        names = " and ".join(self.runs)
        if t < START:
            self.phase, self.note = "waiting", f"{names} expires today - the scan starts at 09:15"
            return max(1.0, min(30.0, (START - t) * 60))
        if t >= END:
            self._close_files()
            for run in self.runs.values():
                run.paper.finalize()
            self.phase, self.note = "done", "15:30 - the expiring contracts have stopped trading"
            return 60.0
        t0 = time.time()
        for run in list(self.runs.values()):
            self._look(run, now)
        every = float(self.c("zero_hero_interval_sec", 20))
        self.phase, self.note = "scanning", f"{names} expiry - a look at the chain every {every:g} s"
        return max(1.0, every - (time.time() - t0))

    def run(self, stop):
        while not stop.is_set():
            try:
                wait = self.step()
            except Exception as e:                          # never let the desk's thread die of the scanner
                self.phase, self.error = "error", f"{self.now().strftime('%H:%M:%S')} {e!r}"[:300]
                self.log(fmt("ERROR", "zerohero", f"loop error: {e!r}"))
                wait = 60.0
            stop.wait(wait)
        self._close_files()

    # -- the page
    def _run_view(self, run):
        e, out, src = run.engine, run.last, run.src
        ks = sorted({k for k, _, _ in src.legs})
        d = Z.parse_date(src.expiry)
        v = {"index": run.index, "expiry": src.expiry, "date": d.isoformat() if d else None, "lot": src.lot,
             "looks": run.looks, "replayed": run.replayed, "src": src.last_src,
             "last_at": run.last_at, "errors": run.errors, "last_error": run.last_error, "legs": len(src.legs),
             "strikes": [ks[0], ks[-1]] if ks else None, "status": run.alerts.status_line,
             "record": os.path.relpath(run.record, ROOT) if run.record else None,
             "anchors": {Z.hhmm(at): {"spot": a.spot, "at": Z.hhmm(a.t)} for at, a in sorted(e.anchors.items())},
             "position": dict(e.position) if e.position else None,
             "alerts": list(reversed(run.alerts.rows[-60:]))}
        p = run.paper
        if p is not None:
            v["paper"] = {"status": p.status, "rules": p.rules(), "trade": p.trade, "result": p.result,
                          "no_trade": p.no_trade, "day": dict(p.stats)}
        if out:
            v["now"] = {"t": Z.hhmm(out["t"]), "spot": out["spot"], "straddle": out["straddle"],
                        "r_anchor": out["r_anchor"], "r30": out["r30"], "iv_ratio": out["iv_ratio"],
                        "rv_ratio": out["rv_ratio"]}
            v["sides"] = {side: {"score": s["score"], "trig": s["trig"], "wall": s["wall"], "r_side": s["r_side"],
                                 "broken": [s["broken"][0], Z.hhmm(s["broken"][1])] if s["broken"] else None,
                                 "hero_setup": hero_setup(s),
                                 "cands": [dict(c, intrinsic=intrinsic(side, c["strike"], out["spot"]),
                                                time_value=c["ltp"] - intrinsic(side, c["strike"], out["spot"]),
                                                greeks=self._greek(run.index, c["strike"], side))
                                           for c in s["cands"]]} for side, s in out["sides"].items()}
        return v

    def _greek(self, index, k, side):
        if self.feed is None:
            return None
        try:
            return self.feed.greek(index, k, side)
        except Exception:
            return None

    def state(self):
        with self.lock:
            runs = list(self.runs.values())
            nxt = list(self.next)
        th = Z.TH
        with self.lock:
            hist = sorted(self.history.values(), key=lambda d: (d.get("date") or "", d.get("index") or ""),
                          reverse=True)
        return {"now": self.now().isoformat(timespec="seconds"), "phase": self.phase, "note": self.note,
                "history": hist[:200], "history_summary": history_summary(hist),
                "error": self.error, "interval": float(self.c("zero_hero_interval_sec", 20)),
                "band_pct": float(self.c("zero_hero_band_pct", 3)), "telegram": bool(self.c("zero_hero_telegram", False)),
                "next": nxt, "runs": [self._run_view(r) for r in runs],
                "rules": {"watch": th["watch"], "hero": th["hero"], "hero_after": th["hero_after"],
                          "hero_until": th["hero_until"], "max_score": 8}}

    def summary(self):
        """The few words the desk page's Zero Hero button shows."""
        with self.lock:
            runs = list(self.runs.values())
        out = {"phase": self.phase, "note": self.note, "heroes": 0, "watches": 0, "scores": {}}
        for r in runs:
            out["heroes"] += sum(1 for a in r.alerts.rows if a["level"] == "HERO ALERT")
            out["watches"] += sum(1 for a in r.alerts.rows if a["level"] == "WATCH")
            if r.last:
                out["scores"][r.index] = {s: v["score"] for s, v in r.last["sides"].items()}
            if r.paper is not None and r.paper.status in ("open", "closed"):
                out.setdefault("paper", {})[r.index] = r.paper.status
        return out


def history_summary(docs):
    """The paper trades' record: days, trades, wins, net after charges, the multiples."""
    trades = [d for d in docs if d.get("result")]
    nets = [d["result"]["net"] for d in trades]
    mult = [d["result"]["multiple"] for d in trades]
    return {"days": len(docs), "trades": len(trades), "no_trade": sum(1 for d in docs if d.get("status") == "no_trade"),
            "wins": sum(1 for x in nets if x > 0), "losses": sum(1 for x in nets if x <= 0),
            "net": round(sum(nets), 2), "invested": round(sum(d["result"].get("invested") or 0 for d in trades), 2),
            "best_multiple": max(mult) if mult else None, "avg_multiple": round(sum(mult) / len(mult), 3) if mult else None,
            "best_peak": max((d["result"].get("peak_multiple") or 0 for d in trades), default=None)}


def start(desk, stop):
    t = threading.Thread(target=desk.run, args=(stop,), daemon=True, name="zero-hero")
    t.start()
    return t
