"""The expiry hedge's choices (owner, 26 Nov 2026) - pure, so they are tested alone.

A BTST bought on day D whose option expires on the next session (D+1) can
lose almost everything on that expiry day while the other side's cheap strike
multiplies. So right after the BTST buy, one option of the OTHER side (a CE
trade buys a PE, a PE trade a CE) - same index, same expiry:

    the price band     SENSEX and BANKNIFTY Rs 4 - 12, every other index
                       Rs 2.5 - 10 (config/btst.json "hedge_price_range");
                       none inside: the top raised by hedge_range_extend (5)
                       - Rs 4 - 17 / Rs 2.5 - 15 - and looked at again
    the strike         the cheapest inside the band (equal prices: the one
                       nearer the money)
    the size           the most lots whose cost is within hedge_amount_pct
                       (10%) + hedge_amount_extra_pct (2.5%) of what the
                       BTST buy cost (Rs 10,000 -> up to Rs 1,250); none if
                       one lot costs more - then no hedge
The strategy (btst/strategy.py) buys it, places the 20 x target and sells it.
"""
import math

from arb.instruments import parse_expiry


def other_side(side):
    return "PE" if str(side).upper() == "CE" else "CE"


def price_band(bands, index):
    """(lo, hi) in rupees for `index` from hedge_price_range ({"SENSEX": [4, 12], ..., "default": [2.5, 10]})."""
    b = bands or {}
    lo, hi = b.get(str(index).upper(), b.get("default", [2.5, 10.0]))
    return float(lo), float(hi)


def chain(master, index, side, expiry_date):
    """Every `side` option of `index` expiring on expiry_date (ISO), lowest strike first -
    contracts shaped like btst/contracts.py find_option's, marked role "hedge"."""
    index, side = str(index).upper(), str(side).upper()
    out = []
    for x in master:
        if x.get("name") != index or x.get("instrumenttype") != "OPTIDX":
            continue
        sym = str(x.get("symbol", ""))
        if not sym.endswith(side):
            continue
        try:
            exp = parse_expiry(x["expiry"]).date()
            k = float(x.get("strike") or 0) / 100.0
        except (TypeError, ValueError, KeyError):
            continue
        if exp.isoformat() != expiry_date:
            continue
        tick = float(x.get("tick_size") or 5) / 100.0
        out.append({"token": str(x["token"]), "symbol": sym, "exchange": str(x["exch_seg"]),
                    "expiry": str(x["expiry"]), "expiry_date": exp.isoformat(),
                    "lot_size": int(float(x["lotsize"])), "tick": tick if tick > 0 else 0.05,
                    "strike": k, "side": side, "index": index, "role": "hedge"})
    return sorted(out, key=lambda c: c["strike"])


def pick(contracts, ltps, lo, hi, extend):
    """The cheapest contract priced within [lo, hi]; none there, within [lo, hi + extend].
    -> (contract or None, its price, (lo, top) looked at last, extended?)."""
    priced = []
    for c in contracts:
        p = ltps.get(str(c["token"]))
        if p is not None and float(p) > 0:
            priced.append((float(p), c))
    tops = [(hi, False)] + ([(hi + extend, True)] if extend > 0 else [])
    for top, ext in tops:
        inside = [(p, c) for p, c in priced if lo - 1e-9 <= p <= top + 1e-9]
        if inside:
            # equal prices: the strike nearer the money (a CE's lower, a PE's higher)
            p, c = min(inside, key=lambda pc: (pc[0], pc[1]["strike"] if pc[1]["side"] == "CE" else -pc[1]["strike"]))
            return c, p, (lo, top), ext
    return None, None, (lo, tops[-1][0]), len(tops) > 1


def size(invested, ltp, lot, pct, extra_pct):
    """(lots, amount, cap, per_lot): the most lots whose cost is within cap =
    (pct + extra_pct)% of `invested` - 0 if one lot costs more."""
    amount = float(invested) * float(pct) / 100.0
    cap = float(invested) * (float(pct) + float(extra_pct)) / 100.0
    per_lot = float(ltp) * int(lot)
    n = int(math.floor(cap / per_lot + 1e-9)) if per_lot > 0 else 0
    return max(0, n), amount, cap, per_lot
