"""The expiry-day recorder (owner, 8 Dec 2026) - in the expiry service (run_expiry.py), never in the BTST desk.

On the day NIFTY, BANKNIFTY or SENSEX expires - only that index (its nearest expiry in the scrip master is
today) - it keeps the day's market, for the page /expiry and for later study:

  09:15        the strikes: the ATM (nearest the index's first price at or after 09:15) and the 20 strikes
               above and the 20 below it, CE and PE (82 options) - kept for the whole day in
               data/expiry/<INDEX>_<date>/meta.json (a restart keeps the same strikes). Zero Hero's own
               strikes (+-3% of the index) ride on the same socket.
  09:15-15:30  ONE websocket (SNAP_QUOTE) for the index and those options, on the BTST desk's Angel session
               (btst/sharedsession.py - no login of its own):
                 ticks.csv       every tick: time, price, last qty, average, volume, buy / sell qty, OI, best
                                 bid / ask and their quantities
                 chain_1s.csv    every second, each option: price, book, volume, OI, Angel's greeks (IV,
                                 delta, gamma, theta, vega - optionGreek, read every expiry_greeks_sec (1) s
                                 on its own thread) and the model's (Black-Scholes from the price: IV, delta,
                                 gamma - when Angel gives none, e.g. an index it does not cover)
                 derived_1s.csv  every second, what gamma_blast and Zero Hero use: the index, the synthetic
                                 future, ATM straddle and its range, PCR (all, near, volume), CE / PE OI and
                                 volume, the call / put walls, max pain, ATM IV (model and Angel's), the skew,
                                 net GEX and the gamma flip, Zero Hero's CE / PE scores
                 minutes.jsonl   a line a minute (the index, each option's OHLC / volume / OI / IV / delta,
                                 the derived figures) - what the page draws
               The socket quiet (down, refused): the index and the options by REST every expiry_rest_sec (5) s.
  15:50        (after the desk's 15:15-15:45 BTST window) each file gzipped and uploaded to GCS
               (gs://<expiry_gcs_bucket>/expiry/<INDEX>/<date>/...), the day kept in MongoDB expiry_days.
"""
import gzip
import json
import math
import os
import shutil
import subprocess
import sys
import threading
import time

import numpy as np

import zero_hero_scanner as Z
from arb.book import PAISE, normalise_best5
from arb.feed import MarketFeed
from arb.instruments import now_ist
from btst.logbook import fmt

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DIR = os.path.join(ROOT, "data", "expiry")
PLAN = 9 * 3600                 # the day's expiries read from 09:00
OPEN = 9 * 3600 + 15 * 60       # the strikes picked, the socket opened
CLOSE = 15 * 3600 + 30 * 60     # the expiring options stop trading
INDICES = ("NIFTY", "BANKNIFTY", "SENSEX")
TICK_COLS = "recv_ms,exch_ms,token,ltp,ltq,atp,volume,tbq,tsq,oi,bid,bid_qty,ask,ask_qty"
CHAIN_COLS = ("ts,strike,side,ltp,bid,ask,bid_qty,ask_qty,volume,oi,iv,delta,gamma,theta,vega,m_iv,m_delta,"
              "m_gamma,age_s")
DERIVED = ("spot", "fut", "atm", "straddle", "ce_atm", "pe_atm", "range_lo", "range_hi", "pcr_oi", "pcr_near",
           "pcr_vol", "ce_oi", "pe_oi", "ce_vol", "pe_vol", "call_wall", "call_wall_oi", "put_wall", "put_wall_oi",
           "max_pain", "atm_iv", "atm_iv_angel", "iv_skew", "net_gex", "gamma_flip", "zh_ce", "zh_pe")
DERIVED_COLS = "ts,src," + ",".join(DERIVED) + ",ticks,greeks_age"
FILES = (("ticks", "ticks.csv", TICK_COLS), ("chain", "chain_1s.csv", CHAIN_COLS),
         ("derived", "derived_1s.csv", DERIVED_COLS), ("minutes", "minutes.jsonl", None))
GEX_SCALE = 1e7
SQ2PI = math.sqrt(2 * math.pi)


def _sec(ts):
    return ts.hour * 3600 + ts.minute * 60 + ts.second


def _hms(text):
    p = [int(x) for x in str(text).split(":")]
    return p[0] * 3600 + p[1] * 60 + (p[2] if len(p) > 2 else 0)


# ----------------------------------------------------------------------------- the model's greeks
def _ncdf(x):
    return 0.5 * (1 + math.erf(x / math.sqrt(2)))


def years_left(now):
    """Trading time to 15:30 today, in years (375 minutes a day, 252 days) - gamma_blast's convention."""
    return max((CLOSE - _sec(now)) / 60.0, 0.05) / (375.0 * 252.0)


def bs_price(S, K, T, sig, call):
    if T <= 0 or sig <= 0 or S <= 0:
        return max(0.0, (S - K) if call else (K - S))
    sT = sig * math.sqrt(T)
    d1 = (math.log(S / K) + 0.5 * sig * sig * T) / sT
    d2 = d1 - sT
    return S * _ncdf(d1) - K * _ncdf(d2) if call else K * _ncdf(-d2) - S * _ncdf(-d1)


def implied_vol(price, S, K, T, call):
    intrinsic = max(0.0, (S - K) if call else (K - S))
    if T <= 0 or price <= intrinsic + 0.05 or S <= 0:
        return float("nan")
    lo, hi = 0.005, 5.0
    if bs_price(S, K, T, hi, call) < price:
        return float("nan")
    for _ in range(50):
        mid = (lo + hi) / 2
        if bs_price(S, K, T, mid, call) > price:
            hi = mid
        else:
            lo = mid
    return (lo + hi) / 2


def bs_delta_gamma(S, K, T, sig, call):
    if T <= 0 or sig <= 0 or not (sig == sig):
        return float("nan"), float("nan")
    sT = sig * math.sqrt(T)
    d1 = (math.log(S / K) + 0.5 * sig * sig * T) / sT
    return (_ncdf(d1) if call else _ncdf(d1) - 1.0), math.exp(-0.5 * d1 * d1) / (SQ2PI * S * sT)


def _f(x, nd=2):
    """A CSV number: empty for missing / nan."""
    if x is None or (isinstance(x, float) and x != x):
        return ""
    return f"{x:.{nd}f}" if isinstance(x, float) else str(x)


# ----------------------------------------------------------------------------- one index's day
class DayRec:
    def __init__(self, index, date, expiry, lot, legs, dirpath, log, cfg, clock=time.time):
        self.index, self.date, self.expiry, self.lot, self.clock = index, date, expiry, lot, clock
        self.icfg = Z.ANGEL_INDEX[index]
        self.all_legs = legs                        # every (strike, side, token) of the expiry
        self.dir, self.log, self.c = dirpath, log, cfg
        self.meta = None
        self.legs, self.core = [], []               # recorded options; the ATM +-n strikes (sorted)
        self.files = {}
        self.minute = None
        self.counts = {"ticks": 0, "seconds": 0, "rest_seconds": 0, "minutes": 0}
        self.greeks, self.greeks_ts, self.greeks_calls, self.greeks_fails = {}, 0.0, 0, 0
        self.greeks_note, self.greeks_every = None, float(cfg("expiry_greeks_sec", 1))
        self.model = {}                             # (strike, side) -> (iv, delta, gamma) this second
        self.last, self.last_src, self.finalized, self.finalizing = None, None, False, False
        self.ticks_this_sec = 0
        path = os.path.join(dirpath, "meta.json")
        if os.path.exists(path):
            with open(path) as fh:
                self.meta = json.load(fh)
            self._use(self.meta)
            self.finalized = bool(self.meta.get("finalized"))
            if os.path.exists(os.path.join(dirpath, "minutes.jsonl")):
                with open(os.path.join(dirpath, "minutes.jsonl")) as fh:
                    self.counts["minutes"] = sum(1 for _ in fh)

    @property
    def id(self):
        return f"{self.index}-{self.date}"

    def _use(self, meta):
        keep = set(meta["strikes"]) | set(meta.get("extra_strikes") or [])
        self.core = sorted(meta["strikes"])
        self.legs = sorted([(k, s, t) for k, s, t in self.all_legs if k in keep], key=lambda x: (x[0], x[1]))
        self.by_key = {(k, s): t for k, s, t in self.legs}

    def select(self, spot, at, n=20, extra_band=0.0, late=False):
        strikes = sorted({k for k, _, _ in self.all_legs})
        atm = min(strikes, key=lambda k: abs(k - spot))
        i = strikes.index(atm)
        core = strikes[max(0, i - n): i + n + 1]
        extra = sorted(k for k in strikes if extra_band and abs(k / spot - 1) <= extra_band and k not in core)
        steps = np.diff(core) if len(core) > 1 else [0]
        self.meta = {"index": self.index, "date": self.date, "expiry": self.expiry, "lot": self.lot,
                     "spot": spot, "atm": atm, "picked_at": at, "late": late, "each_side": n,
                     "step": float(np.median(steps)) if len(core) > 1 else 0.0, "strikes": core,
                     "extra_strikes": extra, "spot_token": self.icfg["spot_token"]}
        self._use(self.meta)
        self.meta["options"] = [[k, s, t] for k, s, t in self.legs]
        self.save_meta()
        self.log(fmt("INFO", "expiry", f"{self.index} {self.expiry}: the index {spot:,.2f} at {at} - ATM {atm:g}, "
                                       f"{len(core)} strikes {core[0]:g}-{core[-1]:g} (+-{n}), CE and PE: "
                                       f"{len(self.legs)} options recorded"
                                       + (f" (+{len(extra)} strikes for Zero Hero)" if extra else "")
                                       + (" - picked LATE: the 09:15 price was not seen" if late else "")))

    def add_strikes(self, strikes):
        new = sorted(set(strikes) - set(self.meta["strikes"]) - set(self.meta.get("extra_strikes") or []))
        if new:
            self.meta["extra_strikes"] = sorted(set(self.meta.get("extra_strikes") or []) | set(new))
            self._use(self.meta)
            self.meta["options"] = [[k, s, t] for k, s, t in self.legs]
            self.save_meta()
        return new

    def save_meta(self):
        os.makedirs(self.dir, exist_ok=True)
        tmp = os.path.join(self.dir, "meta.json.tmp")
        with open(tmp, "w") as fh:
            json.dump(self.meta, fh, indent=1, default=str)
        os.replace(tmp, os.path.join(self.dir, "meta.json"))

    def fh(self, key):
        f = self.files.get(key)
        if f is None:
            name, cols = next((n, c) for k, n, c in FILES if k == key)
            path = os.path.join(self.dir, name)
            new = not os.path.exists(path)
            os.makedirs(self.dir, exist_ok=True)
            f = self.files[key] = open(path, "a", encoding="utf-8", buffering=1 << 16)
            if new and cols:
                f.write(cols + "\n")
        return f

    def close_files(self):
        self._flush_minute()
        for f in self.files.values():
            try:
                f.close()
            except Exception:
                pass
        self.files = {}

    # -- Angel's greeks (its own thread)
    def read_greeks(self, api):
        exp = Z.parse_date(self.expiry)
        r = api.optionGreek({"name": self.index, "expirydate": exp.strftime("%d%b%Y").upper()})
        self.greeks_calls += 1
        data = (r or {}).get("data") if isinstance(r, dict) else None
        if isinstance(r, dict) and r.get("status") and isinstance(data, list) and data:
            g = {}
            for row in data:
                try:
                    k, side = float(row["strikePrice"]), str(row["optionType"]).upper()
                    g[(k, side)] = (float(row.get("impliedVolatility") or 0), float(row.get("delta") or 0),
                                    float(row.get("gamma") or 0), float(row.get("theta") or 0),
                                    float(row.get("vega") or 0))
                except (KeyError, TypeError, ValueError):
                    continue
            self.greeks, self.greeks_ts, self.greeks_fails = g, self.clock(), 0
            self.greeks_every, self.greeks_note = float(self.c("expiry_greeks_sec", 1)), None
            return True
        self.greeks_fails += 1
        msg = str((r or {}).get("message") or (r or {}).get("errorcode") or r)[:160] if isinstance(r, dict) else str(r)[:160]
        if "rate" in msg.lower() or "exceed" in msg.lower():
            self.greeks_every = min(30.0, self.greeks_every * 2)
        elif self.greeks_fails >= 20:
            self.greeks_every = 60.0                   # Angel gives none for this index / expiry: once a minute
        if self.greeks_note != msg:
            self.log(fmt("WARN", "expiry", f"{self.index}: Angel's option greeks not read ({msg}) - the model's "
                                           f"kept; next try in {self.greeks_every:g} s"))
        self.greeks_note = msg
        return False

    # -- every second
    def second(self, now, latest, src, zh=None):
        ts = now.strftime("%H:%M:%S")
        sp = latest.get(self.icfg["spot_token"])
        spot = sp[0] if sp else 0.0
        if spot <= 0 or not self.legs:
            return None
        T = years_left(now)
        nowt = self.clock()
        chain, model = self.fh("chain"), {}
        gage = nowt - self.greeks_ts if self.greeks_ts else None
        fresh_g = self.greeks if gage is not None and gage < 120 else {}
        for k, side, tok in self.legs:
            q = latest.get(tok)
            if q is None:
                continue
            ltp, bid, bq, ask, aq, vol, oi, at = q
            call = side == "CE"
            miv = implied_vol(ltp, spot, k, T, call) if ltp > 0 else float("nan")
            md, mg = bs_delta_gamma(spot, k, T, miv, call)
            model[(k, side)] = (miv, md, mg)
            g = fresh_g.get((k, side))
            chain.write(f"{ts},{k:.0f},{side},{ltp:.2f},{bid:.2f},{ask:.2f},{bq:.0f},{aq:.0f},{vol:.0f},{oi:.0f},"
                        + (f"{g[0]:g},{g[1]:g},{g[2]:g},{g[3]:g},{g[4]:g}," if g else ",,,,,")
                        + f"{_f(miv, 4)},{_f(md, 4)},{_f(mg, 6)},{nowt - at:.1f}\n")
        self.model = model
        d = self.derive(spot, T, latest, model, fresh_g, zh)
        self.fh("derived").write(f"{ts},{src}," + ",".join(_f(d.get(k), 4) for k in DERIVED)
                                 + f",{self.ticks_this_sec},{_f(gage, 1)}\n")
        self.ticks_this_sec = 0
        self.counts["seconds"] += 1
        if src != "ws":
            self.counts["rest_seconds"] += 1
        self.last, self.last_src = dict(d, ts=ts), src
        self._minute(now, spot, latest, model, fresh_g, d)
        return d

    def derive(self, S, T, latest, model, greeks, zh=None):
        K = np.array(self.core, dtype=float)
        n = len(K)
        get = lambda side, i: latest.get(self.by_key.get((K[i], side)))
        cl, pl, co, po, cv, pv = (np.zeros(n) for _ in range(6))
        civ, piv = np.full(n, np.nan), np.full(n, np.nan)
        for i in range(n):
            for side, l_, o_, v_, iv_ in (("CE", cl, co, cv, civ), ("PE", pl, po, pv, piv)):
                q = get(side, i)
                if q:
                    l_[i], o_[i], v_[i] = q[0], q[6], q[5]
                m = model.get((K[i], side))
                if m:
                    iv_[i] = m[0]
        a = int(np.argmin(np.abs(K - S)))
        out = {"spot": S, "atm": float(K[a]), "ce_atm": float(cl[a]), "pe_atm": float(pl[a])}
        st = float(cl[a] + pl[a])
        out.update(straddle=st, fut=float(K[a] + cl[a] - pl[a]), range_lo=S - st, range_hi=S + st)
        out["ce_oi"], out["pe_oi"], out["ce_vol"], out["pe_vol"] = float(co.sum()), float(po.sum()), float(cv.sum()), float(pv.sum())
        out["pcr_oi"] = float(po.sum() / max(co.sum(), 1.0))
        out["pcr_vol"] = float(pv.sum() / max(cv.sum(), 1.0))
        near = np.abs(K / S - 1) <= 0.015
        out["pcr_near"] = float(po[near].sum() / max(co[near].sum(), 1.0))
        up, dn = K >= S, K <= S
        if up.any():
            j = int(np.argmax(np.where(up, co, -1)))
            out["call_wall"], out["call_wall_oi"] = float(K[j]), float(co[j])
        if dn.any():
            j = int(np.argmax(np.where(dn, po, -1)))
            out["put_wall"], out["put_wall_oi"] = float(K[j]), float(po[j])
        pain = [(co * np.maximum(0.0, x - K)).sum() + (po * np.maximum(0.0, K - x)).sum() for x in K]
        out["max_pain"] = float(K[int(np.argmin(pain))])
        both = np.concatenate([civ[max(0, a - 1): a + 2], piv[max(0, a - 1): a + 2]])
        atm_sig = float(np.nanmedian(both)) if np.isfinite(both).any() else float("nan")
        out["atm_iv"] = 100 * atm_sig if atm_sig == atm_sig else None
        ga = [greeks.get((K[a], s)) for s in ("CE", "PE")]
        ga = [g[0] for g in ga if g and g[0] > 0]
        out["atm_iv_angel"] = sum(ga) / len(ga) if ga else None
        lo, hi = slice(max(0, a - 6), max(0, a - 2)), slice(a + 3, a + 7)
        if np.isfinite(piv[lo]).any() and np.isfinite(civ[hi]).any():
            out["iv_skew"] = 100 * float(np.nanmean(piv[lo]) - np.nanmean(civ[hi]))
        if atm_sig == atm_sig and T > 0:
            cs = np.clip(np.where(np.isfinite(civ), civ, atm_sig), 0.03, None)
            ps = np.clip(np.where(np.isfinite(piv), piv, atm_sig), 0.03, None)
            sq = math.sqrt(T)

            def net_gex(x):
                x = np.atleast_1d(np.asarray(x, dtype=float))[:, None]
                d1c = (np.log(x / K) + 0.5 * cs ** 2 * T) / (cs * sq)
                d1p = (np.log(x / K) + 0.5 * ps ** 2 * T) / (ps * sq)
                gc = np.exp(-0.5 * d1c ** 2) / (SQ2PI * x * cs * sq)
                gp = np.exp(-0.5 * d1p ** 2) / (SQ2PI * x * ps * sq)
                return ((co * gc - po * gp).sum(axis=1)) * x[:, 0] ** 2 * 0.01 / GEX_SCALE
            out["net_gex"] = float(net_gex(S)[0])
            step = float(np.median(np.diff(K))) if n > 1 else 50.0
            span = max(15 * step, 0.02 * S)
            xs = np.arange(S - span, S + span + step / 4, step / 4)
            ys = net_gex(xs)
            flips = [xs[i - 1] + (xs[i] - xs[i - 1]) * (0 - ys[i - 1]) / ((ys[i] - ys[i - 1]) or 1e-9)
                     for i in range(1, len(xs)) if np.sign(ys[i - 1]) != np.sign(ys[i])]
            out["gamma_flip"] = float(min(flips, key=lambda f: abs(f - S))) if flips else None
        if zh:
            out["zh_ce"], out["zh_pe"] = zh.get("CE"), zh.get("PE")
        return out

    def _minute(self, now, spot, latest, model, greeks, d):
        t = now.strftime("%H:%M")
        m = self.minute
        if m is not None and m["t"] != t:
            self._flush_minute()
            m = None
        if m is None:
            m = self.minute = {"t": t, "spot": [spot, spot, spot, spot], "o": {}, "d": {}}
        s = m["spot"]
        s[1], s[2], s[3] = max(s[1], spot), min(s[2], spot), spot
        for k, side, tok in self.legs:
            q = latest.get(tok)
            if q is None or q[0] <= 0:
                continue
            key = f"{k:g}{side}"
            g = greeks.get((k, side))
            md = model.get((k, side)) or (float("nan"),) * 3
            iv = g[0] if g and g[0] > 0 else (100 * md[0] if md[0] == md[0] else None)
            delta = g[1] if g else (md[1] if md[1] == md[1] else None)
            r = m["o"].get(key)
            if r is None:
                m["o"][key] = [q[0], q[0], q[0], q[0], q[5], q[6], iv, delta]
            else:
                r[1], r[2], r[3], r[4], r[5] = max(r[1], q[0]), min(r[2], q[0]), q[0], q[5], q[6]
                r[6], r[7] = iv if iv is not None else r[6], delta if delta is not None else r[7]
        m["d"] = {k: (round(v, 4) if isinstance(v, float) else v) for k, v in d.items() if v is not None}

    def _flush_minute(self):
        m = self.minute
        if not m:
            return
        self.minute = None
        r = lambda x: round(x, 4) if isinstance(x, float) else x
        line = {"t": m["t"], "spot": [round(x, 2) for x in m["spot"]], "d": m["d"],
                "o": {k: [r(x) for x in v] for k, v in m["o"].items()}}
        self.fh("minutes").write(json.dumps(line, separators=(",", ":")) + "\n")
        self.files["minutes"].flush()
        self.counts["minutes"] += 1


class _RecFeed(MarketFeed):
    """MarketFeed that hands every tick to the recorder."""

    def __init__(self, rec, *a, **k):
        super().__init__(*a, **k)
        self.rec = rec

    def _on_data(self, wsapp, message):
        super()._on_data(wsapp, message)
        try:
            self.rec.on_tick(message)
        except Exception:
            self.rec.tick_errors += 1


# ----------------------------------------------------------------------------- the recorder
class ExpiryRecorder:
    def __init__(self, shared, master_fn, cfg=lambda k, d=None: d, log=print, store=None, now=now_ist,
                 dirpath=DIR, feed_cls=_RecFeed, upload=None, zh_scores=None, clock=time.time):
        """shared: btst.sharedsession.SharedSession (the desk's session: .api and .session()); master_fn() ->
        the index option rows; zh_scores(index) -> {"CE": n, "PE": n} or None (Zero Hero's last look)."""
        self.shared, self.master_fn, self.c, self.log, self.store, self.now = shared, master_fn, cfg, log, store, now
        self.dir, self.feed_cls, self.zh_scores, self.clock = dirpath, feed_cls, zh_scores, clock
        self.upload = upload or self._upload
        self.lock, self.tlock = threading.RLock(), threading.Lock()
        self.day, self.planned, self.days, self.next = None, False, {}, []
        self.latest, self.tok_day, self.tickbuf = {}, {}, []
        self.feed, self.feed_at, self.feed_tokens, self.feed_failed_at, self.feed_starts = None, None, frozenset(), 0.0, 0
        self.last_tick, self.ticks, self.dropped, self.tick_errors, self.rest_at, self.rest_calls = 0.0, 0, 0, 0, 0.0, 0
        self.phase, self.note, self.error = "starting", "", None
        self.swept = None
        self.cache = {}

    # -- websocket thread
    def on_tick(self, m):
        tok = str(m.get("token"))
        day = self.tok_day.get(tok)
        if day is None:
            return
        ltp = float(m.get("last_traded_price") or 0) * PAISE
        bid, bq, ask, aq = normalise_best5(m.get("best_5_buy_data"), m.get("best_5_sell_data"))
        vol, oi = float(m.get("volume_trade_for_the_day") or 0), float(m.get("open_interest") or 0)
        now = self.clock()
        self.latest[tok] = (ltp, bid, bq, ask, aq, vol, oi, now)
        row = (int(now * 1000), int(m.get("exchange_timestamp") or 0), tok, ltp, int(m.get("last_traded_quantity") or 0),
               float(m.get("average_traded_price") or 0) * PAISE, int(vol), int(m.get("total_buy_quantity") or 0),
               int(m.get("total_sell_quantity") or 0), int(oi), bid, int(bq), ask, int(aq))
        with self.tlock:
            if len(self.tickbuf) < 300000:
                self.tickbuf.append(row)
            else:
                self.dropped += 1
        self.last_tick = now
        self.ticks += 1

    # -- Zero Hero (btst/zerohero.py) on the same socket
    def quotes(self, index, tokens):
        """(spot, {token: Quote}) for these tokens if the socket has them now, else None (Zero Hero: REST)."""
        day = self.days.get(index)
        if day is None or day.meta is None or self.clock() - self.last_tick > 15:
            return None
        self.want(index, tokens)
        sp = self.latest.get(day.icfg["spot_token"])
        if not sp or sp[0] <= 0:
            return None
        out = {}
        for t in tokens:
            q = self.latest.get(t)
            if q is not None:
                out[t] = Z.Quote(ltp=q[0], oi=q[6], volume=q[5], bid=q[1], ask=q[3], bid_qty=q[2], ask_qty=q[4])
        return (sp[0], out) if len(out) >= 0.8 * max(1, len(tokens)) else None

    def want(self, index, tokens):
        day = self.days.get(index)
        if day is None or day.meta is None:
            return
        have = {t for _, _, t in day.legs}
        missing = [t for t in tokens if t not in have]
        if missing:
            ks = {k for k, _, t in day.all_legs if t in set(missing)}
            new = day.add_strikes(ks)
            if new:
                self.log(fmt("INFO", "expiry", f"{index}: {len(new)} strike(s) more on the socket for Zero Hero "
                                               f"({min(new):g}-{max(new):g})"))
                self._map_tokens()

    def greek(self, index, strike, side):
        day = self.days.get(index)
        if day is None:
            return None
        g = day.greeks.get((float(strike), side)) if day.greeks_ts and self.clock() - day.greeks_ts < 120 else None
        if g and g[0] > 0:
            return {"iv": g[0], "delta": g[1], "gamma": g[2], "theta": g[3], "vega": g[4], "src": "Angel"}
        m = day.model.get((float(strike), side))
        if m and m[0] == m[0]:
            return {"iv": 100 * m[0], "delta": m[1], "gamma": m[2], "src": "model"}
        return None

    # -- the day
    def _plan(self, now):
        rows = self.master_fn()
        days, nxt = {}, []
        for idx in self.c("expiry_indices", list(INDICES)) or []:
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
                dp = os.path.join(self.dir, f"{idx}_{d.isoformat()}")
                days[idx] = DayRec(idx, d.isoformat(), exp, contracts[exp]["lot"], contracts[exp]["legs"], dp,
                                   self.log, self.c, clock=self.clock)
        with self.lock:
            self.days, self.next, self.planned = days, nxt, True
        self._map_tokens()
        self.log(fmt("INFO", "expiry", "the day's expiries: " + ", ".join(
            f"{x['index']} {x['expiry']}{' (TODAY - recorded)' if x['today'] else ''}" for x in nxt)))

    def _map_tokens(self):
        m = {}
        for d in self.days.values():
            if d.meta is not None:
                m[d.icfg["spot_token"]] = d
                for _, _, t in d.legs:
                    m[t] = d
        self.tok_day = m

    def _select(self, now, sec):
        need = [d for d in self.days.values() if d.meta is None]
        if not need:
            return
        q = self._rest({d.icfg["spot_exch"]: [d.icfg["spot_token"]] for d in need})
        zh = set(self.c("zero_hero_indices", ["NIFTY", "SENSEX"]) or [])
        band = float(self.c("zero_hero_band_pct", 3)) / 100.0
        for d in need:
            r = q.get(d.icfg["spot_token"]) or {}
            spot = Z.num(r.get("ltp"))
            if spot > 0:
                d.select(spot, now.strftime("%H:%M:%S"), int(self.c("expiry_strikes_each_side", 20)),
                         band if d.index in zh else 0.0, late=sec > OPEN + 120)
        self._map_tokens()

    def _rest(self, exch_tokens):
        api, out = self.shared.api, {}
        flat = [(ex, t) for ex, toks in exch_tokens.items() for t in toks]
        for i in range(0, len(flat), 50):
            part = {}
            for ex, t in flat[i:i + 50]:
                part.setdefault(ex, []).append(t)
            if i:
                time.sleep(0.15)
            r = api.getMarketData("FULL", part)
            self.rest_calls += 1
            if not (isinstance(r, dict) and r.get("status") and r.get("data")):
                msg = (r.get("message") or r.get("errorcode")) if isinstance(r, dict) else r
                raise RuntimeError(f"Angel market data refused: {str(msg)[:160]}")
            for row in r["data"].get("fetched") or []:
                out[str(row.get("symbolToken"))] = row
        return out

    def _rest_quotes(self):
        ex = {}
        for d in self.days.values():
            if d.meta is None:
                continue
            ex.setdefault(d.icfg["spot_exch"], []).append(d.icfg["spot_token"])
            ex.setdefault(d.icfg["segment"], []).extend(t for _, _, t in d.legs)
        q = self._rest(ex)
        now = self.clock()
        for tok, row in q.items():
            z = Z.angel_quote(row)
            self.latest[tok] = (z.ltp, z.bid, z.bid_qty, z.ask, z.ask_qty, z.volume, z.oi, now)
        self.rest_at = now

    def _tokens(self):
        out = {}
        for d in self.days.values():
            if d.meta is None:
                continue
            out[d.icfg["spot_token"]] = d.icfg["ws_spot"]
            for _, _, t in d.legs:
                out[t] = d.icfg["ws_opt"]
        return out

    def _ensure_feed(self, sec):
        tokens = self._tokens()
        if not tokens or not self.c("expiry_websocket", True):
            return
        try:
            sess = self.shared.session()
        except Exception as e:
            self.note = f"waiting for the desk's Angel session ({e})"
            return
        if self.feed is not None and self.feed_at == getattr(sess, "at", None) and self.feed_tokens == frozenset(tokens):
            return
        if self.feed is None and self.clock() - self.feed_failed_at < 60:
            return
        if self.feed is not None:
            self.log(fmt("INFO", "expiry", "the desk's new Angel session - the websocket again"
                         if self.feed_at != getattr(sess, "at", None) else
                         f"{len(tokens)} tokens now - the websocket again"))
            self._stop_feed()
        try:
            f = self.feed_cls(self, sess, len(tokens) + 4, correlation_id="expiryrec01", log=self._feed_log,
                              stale_sec=30.0, market_open=lambda: OPEN <= _sec(self.now()) < CLOSE)
            for tok, et in tokens.items():
                f.register(tok, et)
            f.start()
            self.feed, self.feed_at, self.feed_tokens = f, getattr(sess, "at", None), frozenset(tokens)
            self.feed_starts += 1
            self.log(fmt("INFO", "expiry", f"websocket on: {len(tokens)} tokens ("
                                           + ", ".join(f"{d.index} + {len(d.legs)} options" for d in self.days.values()
                                                       if d.meta) + ") - every tick recorded"))
        except Exception as e:
            self.feed, self.feed_failed_at = None, self.clock()
            self.log(fmt("WARN", "expiry", f"websocket not started ({e!r}) - REST every "
                                           f"{self.c('expiry_rest_sec', 5)} s; tried again in 60 s"))

    def _feed_log(self, text):
        self.log(fmt("WARN" if any(w in str(text).lower() for w in ("error", "failed", "dead", "no ticks")) else "INFO",
                     "expiry", str(text)))

    def _stop_feed(self):
        if self.feed is not None:
            try:
                self.feed.stop()
            except Exception:
                pass
        self.feed, self.feed_tokens = None, frozenset()

    def _flush_ticks(self):
        with self.tlock:
            buf, self.tickbuf = self.tickbuf, []
        for r in buf:
            d = self.tok_day.get(r[2])
            if d is None:
                continue
            d.fh("ticks").write(f"{r[0]},{r[1]},{r[2]},{r[3]:.2f},{r[4]},{r[5]:.2f},{r[6]},{r[7]},{r[8]},{r[9]},"
                                f"{r[10]:.2f},{r[11]},{r[12]:.2f},{r[13]}\n")
            d.counts["ticks"] += 1
            d.ticks_this_sec += 1

    def _greeks_loop(self, stop):
        """Angel's option greeks, on their own thread: a slow answer never holds the second's rows."""
        while not stop.is_set():
            wait = 1.0
            sec = _sec(self.now())
            if OPEN <= sec < CLOSE + 30 and self.c("expiry_greeks", True):
                for d in list(self.days.values()):
                    if d.meta is None or self.clock() - d.greeks_ts < d.greeks_every - 0.05:
                        continue
                    try:
                        d.read_greeks(self.shared.api)
                    except Exception as e:
                        d.greeks_fails += 1
                        d.greeks_note = repr(e)[:160]
                    wait = min(wait, d.greeks_every)
            stop.wait(max(0.2, wait))

    def _sweep(self, today, sec):
        """Days recorded and not yet gzipped / uploaded / kept (a restart after the close, the next morning)."""
        if not os.path.isdir(self.dir):
            return
        at = _hms(self.c("expiry_finalize_at", "15:50"))
        for name in sorted(os.listdir(self.dir)):
            p = os.path.join(self.dir, name, "meta.json")
            if not os.path.exists(p):
                continue
            try:
                with open(p) as fh:
                    meta = json.load(fh)
            except Exception:
                continue
            fin = meta.get("finalized") or {}
            if fin.get("done") and not (fin.get("gcs_pending") and self.c("expiry_gcs_bucket", "")):
                continue
            if meta["date"] < today.isoformat() or (meta["date"] == today.isoformat() and sec >= at):
                d = self.days.get(meta["index"]) if meta["date"] == today.isoformat() else None
                if d is None:
                    d = DayRec(meta["index"], meta["date"], meta["expiry"], meta["lot"],
                               [tuple(x) for x in meta.get("options") or []], os.path.join(self.dir, name),
                               self.log, self.c, clock=self.clock)
                self._finalize_async(d)

    def step(self):
        now = self.now()
        sec = _sec(now)
        if not self.c("expiry_record", True):
            self.phase, self.note = "off", "turned off (expiry_record)"
            return 60.0
        if self.day != now.date():
            self._end_day()
            with self.lock:
                self.day, self.planned, self.days, self.next, self.error = now.date(), False, {}, [], None
            self.swept = None
        if self.swept != (now.date(), sec >= _hms(self.c("expiry_finalize_at", "15:50"))):
            self.swept = (now.date(), sec >= _hms(self.c("expiry_finalize_at", "15:50")))
            try:
                self._sweep(now.date(), sec)
            except Exception as e:
                self.log(fmt("WARN", "expiry", f"sweep: {e!r}"))
        if not self.planned:
            if sec < PLAN:
                self.phase, self.note = "waiting", "the day's expiries are read at 09:00"
                return 30.0
            try:
                self._plan(now)
            except Exception as e:
                self.phase, self.error = "error", f"{now.strftime('%H:%M:%S')} the day's expiries not read: {e!r}"
                self.log(fmt("WARN", "expiry", self.error))
                return 60.0
        if not self.days:
            self.phase, self.note = "no_expiry", "no index expires today - nothing recorded"
            return 60.0
        names = " and ".join(self.days)
        if sec < OPEN:
            self.phase, self.note = "waiting", f"{names} expires today - recording from 09:15"
            return max(0.2, min(30.0, OPEN - sec))
        if sec < CLOSE + 60:
            t0 = self.clock()
            try:
                self._select(now, sec)
            except Exception as e:
                self.error = f"{now.strftime('%H:%M:%S')} strikes not picked: {e!r}"
                self.log(fmt("WARN", "expiry", self.error))
                return 5.0
            self._ensure_feed(sec)
            quiet = self.clock() - self.last_tick > float(self.c("expiry_rest_after_sec", 10))
            src = "ws"
            if quiet:
                src = "rest"
                if self.clock() - self.rest_at >= float(self.c("expiry_rest_sec", 5)):
                    try:
                        self._rest_quotes()
                    except Exception as e:
                        self.error = f"{now.strftime('%H:%M:%S')} REST: {e!r}"[:300]
            self._flush_ticks()
            for d in self.days.values():
                if d.meta is None or d.finalized:
                    continue
                try:
                    d.second(now, self.latest, src, self.zh_scores(d.index) if self.zh_scores else None)
                except Exception as e:
                    self.error = f"{now.strftime('%H:%M:%S')} {d.index}: {e!r}"[:300]
            self.phase = "recording"
            self.note = (f"{names} expiry - recording: {'websocket' if src == 'ws' else 'REST (the websocket is quiet)'}"
                         f", greeks every {min(d.greeks_every for d in self.days.values()):g} s")
            return max(0.05, 1.0 - (self.clock() % 1.0)) if self.clock() - t0 < 0.95 else 0.05
        self._stop_feed()
        self._flush_ticks()
        for d in self.days.values():
            d.close_files()
        self.phase, self.note = "done", "15:30 - recorded; gzipped and uploaded at " + self.c("expiry_finalize_at", "15:50")
        return 30.0

    def _end_day(self):
        self._stop_feed()
        self._flush_ticks()
        for d in self.days.values():
            d.close_files()
        self.latest, self.tok_day = {}, {}

    def run(self, stop):
        threading.Thread(target=self._greeks_loop, args=(stop,), daemon=True, name="expiry-greeks").start()
        while not stop.is_set():
            try:
                wait = self.step()
            except Exception as e:
                self.phase, self.error = "error", f"{self.now().strftime('%H:%M:%S')} {e!r}"[:300]
                self.log(fmt("ERROR", "expiry", f"loop error: {e!r}"))
                wait = 30.0
            stop.wait(wait)
        self._end_day()

    # -- after the close: gzip, GCS, MongoDB
    def _finalize_async(self, d):
        if d.finalizing:
            return
        d.finalizing = True
        threading.Thread(target=self.finalize, args=(d,), daemon=True, name=f"expiry-final-{d.index}").start()

    def finalize(self, d):
        try:
            d.close_files()
            files = {}
            for key, name, _ in FILES:
                raw, gz = os.path.join(d.dir, name), os.path.join(d.dir, name + ".gz")
                if os.path.exists(raw):
                    rows = 0
                    with open(raw, "rb") as src, gzip.open(gz + ".part", "wb", compresslevel=6) as dst:
                        for line in src:
                            dst.write(line)
                            rows += 1
                    os.replace(gz + ".part", gz)
                    files[name + ".gz"] = {"bytes": os.path.getsize(raw), "gz_bytes": os.path.getsize(gz),
                                           "rows": rows - (1 if key != "minutes" else 0)}
                    os.remove(raw)
                elif os.path.exists(gz):
                    files[name + ".gz"] = dict((d.meta.get("finalized") or {}).get("files", {}).get(name + ".gz") or {},
                                               gz_bytes=os.path.getsize(gz))
            meta = d.meta or {}
            fin = dict(meta.get("finalized") or {}, files=files, gzipped_at=now_ist().isoformat(timespec="seconds"))
            bucket = str(self.c("expiry_gcs_bucket", "") or "")
            if bucket and not fin.get("gcs"):
                paths = [os.path.join(d.dir, n) for n in files] + [os.path.join(d.dir, "meta.json")]
                fin["gcs"] = self.upload(bucket, f"expiry/{d.index}/{d.date}", paths)
                self.log(fmt("INFO", "expiry", f"{d.id}: {len(fin['gcs'])} file(s) in gs://{bucket}/expiry/{d.index}/{d.date}/"))
            elif not bucket:
                fin["gcs_note"] = "no expiry_gcs_bucket set - kept on the VM; sent when one is set"
            fin["gcs_pending"] = not fin.get("gcs")
            minutes_gz = None
            mp = os.path.join(d.dir, "minutes.jsonl.gz")
            if os.path.exists(mp):
                with open(mp, "rb") as fh:
                    minutes_gz = fh.read()
            if self.store is not None:
                col = getattr(self.store, "expiry_days", None) or self.store.db["expiry_days"]
                doc = {k: v for k, v in meta.items() if k not in ("options", "finalized")}
                doc.update(files=files, gcs=fin.get("gcs"), ticks=files.get("ticks.csv.gz", {}).get("rows"),
                           seconds=files.get("derived_1s.csv.gz", {}).get("rows"), minutes_gz=minutes_gz,
                           saved_at=now_ist().isoformat(timespec="seconds"))
                col.update_one({"_id": d.id}, {"$set": doc}, upsert=True)
                fin["mongo"] = True
            fin["done"] = bool(fin.get("gcs") or not bucket) and (self.store is None or fin.get("mongo"))
            meta["finalized"] = fin
            d.meta, d.finalized = meta, True
            d.save_meta()
            self.log(fmt("INFO", "expiry", f"{d.id}: kept - " + ", ".join(
                f"{n} {v.get('gz_bytes', 0) / 1e6:.1f} MB" for n, v in files.items())))
            self._cleanup()
        except Exception as e:
            self.log(fmt("ERROR", "expiry", f"{d.id}: not finished after the close ({e!r}) - tried again later"))
        finally:
            d.finalizing = False

    def _upload(self, bucket, prefix, paths):
        """GCS in a child process (btst/gcsupload.py): google-cloud-storage never loaded in this one."""
        key = str(self.c("expiry_gcs_key", "") or "")
        cmd = [sys.executable, "-m", "btst.gcsupload", "--bucket", bucket, "--prefix", prefix] + \
              (["--key", key if os.path.isabs(key) else os.path.join(ROOT, key)] if key else []) + paths
        r = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, timeout=3600)
        if r.returncode != 0:
            raise RuntimeError(f"GCS upload failed: {(r.stderr or r.stdout)[-300:]}")
        return json.loads(r.stdout.strip().splitlines()[-1])

    def _cleanup(self):
        """The big gz files of days uploaded more than expiry_keep_local_days (14) ago leave the VM."""
        keep = float(self.c("expiry_keep_local_days", 14))
        if keep <= 0 or not os.path.isdir(self.dir):
            return
        today = now_ist().date()
        for name in os.listdir(self.dir):
            p = os.path.join(self.dir, name, "meta.json")
            try:
                with open(p) as fh:
                    meta = json.load(fh)
                fin = meta.get("finalized") or {}
                if not fin.get("gcs") or (today - Z.parse_date(meta["date"])).days <= keep:
                    continue
                for n in ("ticks.csv.gz", "chain_1s.csv.gz", "derived_1s.csv.gz"):
                    f = os.path.join(self.dir, name, n)
                    if os.path.exists(f):
                        os.remove(f)
            except Exception:
                continue

    # -- the page
    def state(self):
        with self.lock:
            days, nxt = list(self.days.values()), list(self.next)
        f = self.feed
        out = {"now": self.now().isoformat(timespec="seconds"), "phase": self.phase, "note": self.note,
               "error": self.error, "next": nxt, "session": self.shared.state() if hasattr(self.shared, "state") else None,
               "feed": {"on": f is not None, "connected": bool(f is not None and f.connected.is_set()),
                        "tokens": len(self.feed_tokens), "starts": self.feed_starts, "ticks": self.ticks,
                        "dropped": self.dropped, "last_tick_age": round(self.clock() - self.last_tick, 1) if self.last_tick else None,
                        "rest_calls": self.rest_calls},
               "bucket": self.c("expiry_gcs_bucket", "") or None, "days": []}
        for d in days:
            out["days"].append({"index": d.index, "date": d.date, "expiry": d.expiry, "lot": d.lot,
                                "meta": {k: v for k, v in (d.meta or {}).items() if k != "options"} or None,
                                "options": len(d.legs), "counts": dict(d.counts), "last": d.last, "src": d.last_src,
                                "greeks": {"every": d.greeks_every, "calls": d.greeks_calls, "fails": d.greeks_fails,
                                           "age": round(self.clock() - d.greeks_ts, 1) if d.greeks_ts else None,
                                           "note": d.greeks_note, "n": len(d.greeks)},
                                "finalized": d.finalized})
        return out

    def recorded_days(self):
        """Every day kept: MongoDB expiry_days (without the minute data), plus today's live ones."""
        out = {}
        if self.store is not None:
            try:
                col = getattr(self.store, "expiry_days", None) or self.store.db["expiry_days"]
                for doc in col.find({}, {"minutes_gz": 0}):
                    doc.pop("minutes_gz", None)
                    out[doc["_id"]] = doc
            except Exception as e:
                self.log(fmt("WARN", "expiry", f"recorded days not read from MongoDB: {e!r}"))
        if os.path.isdir(self.dir):
            for name in os.listdir(self.dir):
                p = os.path.join(self.dir, name, "meta.json")
                if os.path.exists(p) and name.replace("_", "-", 1) not in out:
                    try:
                        with open(p) as fh:
                            m = json.load(fh)
                        out[f"{m['index']}-{m['date']}"] = {k: v for k, v in m.items() if k != "options"}
                    except Exception:
                        pass
        for d in self.days.values():
            if d.meta:
                out.setdefault(d.id, {k: v for k, v in d.meta.items() if k != "options"})["live"] = not d.finalized
        return sorted(out.values(), key=lambda x: (x.get("date") or "", x.get("index") or ""), reverse=True)

    def _minutes(self, index, date):
        """The day's minute lines (raw JSON text): the live file, its gzip, or MongoDB."""
        dp = os.path.join(self.dir, f"{index}_{date}")
        raw, gz = os.path.join(dp, "minutes.jsonl"), os.path.join(dp, "minutes.jsonl.gz")
        key = (index, date)
        for path, opener in ((raw, open), (gz, gzip.open)):
            if os.path.exists(path):
                mt = os.path.getmtime(path)
                c = self.cache.get(key)
                if c and c[0] == (path, mt):
                    lines = c[1]
                else:
                    with opener(path, "rt", encoding="utf-8") as fh:
                        lines = [ln for ln in fh.read().splitlines() if ln.strip()]
                    self.cache = {key: ((path, mt), lines)}
                break
        else:
            c = self.cache.get(key)
            if c:
                lines = c[1]
            else:
                lines = []
                if self.store is not None:
                    col = getattr(self.store, "expiry_days", None) or self.store.db["expiry_days"]
                    doc = col.find_one({"_id": f"{index}-{date}"}) or {}
                    if doc.get("minutes_gz"):
                        lines = [ln for ln in gzip.decompress(bytes(doc["minutes_gz"])).decode().splitlines() if ln.strip()]
                self.cache = {key: (None, lines)}
        d = self.days.get(index)
        if d is not None and d.date == date and d.minute:              # the minute running now
            m = d.minute
            lines = lines + [json.dumps({"t": m["t"], "spot": m["spot"], "d": m["d"], "o": m["o"]}, separators=(",", ":"))]
        return lines

    def _meta(self, index, date):
        p = os.path.join(self.dir, f"{index}_{date}", "meta.json")
        if os.path.exists(p):
            with open(p) as fh:
                return json.load(fh)
        if self.store is not None:
            col = getattr(self.store, "expiry_days", None) or self.store.db["expiry_days"]
            doc = col.find_one({"_id": f"{index}-{date}"})
            if doc:
                doc.pop("minutes_gz", None)
                return doc
        return None

    def day_view(self, index, date):
        meta = self._meta(index, date)
        if meta is None:
            return {"error": f"nothing recorded for {index} on {date}"}
        mins = []
        for ln in self._minutes(index, date):
            m = json.loads(ln)
            mins.append({"t": m["t"], "spot": m["spot"], "d": m.get("d") or {}})
        d = self.days.get(index)
        live = d is not None and d.date == date and not d.finalized
        return {"meta": {k: v for k, v in meta.items() if k not in ("options", "minutes_gz")}, "minutes": mins,
                "live": live, "last": d.last if live else None,
                "strikes": sorted(set(meta.get("strikes") or []) | set(meta.get("extra_strikes") or []))}

    def chain_view(self, index, date, t=None):
        lines = self._minutes(index, date)
        if not lines:
            return {"error": "no minute recorded"}
        pick = lines[-1]
        if t:
            for ln in lines:
                if ln[6:11] == t:
                    pick = ln
                    break
        m = json.loads(pick)
        rows = {}
        for key, v in (m.get("o") or {}).items():
            side, k = key[-2:], float(key[:-2])
            rows.setdefault(k, {"strike": k})[side] = {"o": v[0], "h": v[1], "l": v[2], "c": v[3], "vol": v[4],
                                                       "oi": v[5], "iv": v[6], "delta": v[7]}
        return {"t": m["t"], "spot": m["spot"], "d": m.get("d") or {}, "rows": [rows[k] for k in sorted(rows)],
                "times": [ln[6:11] for ln in lines]}

    def option_view(self, index, date, strike, side):
        key = f"{float(strike):g}{side}"
        out = []
        for ln in self._minutes(index, date):
            m = json.loads(ln)
            v = (m.get("o") or {}).get(key)
            if v:
                out.append([m["t"]] + v + [m["spot"][3]])
        return {"strike": float(strike), "side": side, "cols": ["t", "o", "h", "l", "c", "vol", "oi", "iv", "delta",
                                                                "spot"], "rows": out}


def start(rec, stop):
    t = threading.Thread(target=rec.run, args=(stop,), daemon=True, name="expiry-recorder")
    t.start()
    return t
