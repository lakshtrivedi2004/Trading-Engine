#!/usr/bin/env python3
"""The expiry service (owner, 8 Dec 2026): Zero Hero and the expiry-day recorder, apart from the BTST desk.

"Make sure nothing will disturb the current BTST strategy": none of this runs in the desk's process.
  - Angel: no login of its own - it rides on the desk's session (btst/sharedsession.py: the desk writes it
    after each login), so the desk's session is never replaced; ONE websocket, only on an expiry day 09:15 -
    15:30, shared by Zero Hero and the recorder; the greeks call on its own thread.
  - Memory: the scrip master is read object by object (btst/master_stream.py: index options only), GCS in a
    child process after 15:50 (after the desk's 15:15-15:45 BTST window); the systemd unit caps its memory,
    lowers its CPU / IO weight and makes it the first the kernel stops if the VM runs short (the desk is not).
  - Its own log (expiry.log), its own config (config/expiry.json), its own port on 127.0.0.1:9100 - the
    desk's page (port 9000) passes /zerohero and /expiry here.

    venv/bin/python run_expiry.py            (systemd: deployment/trading-expiry.service)
"""
import json
import os
import signal
import sys
import threading
import urllib.parse
import urllib.request

ROOT = os.path.dirname(os.path.abspath(__file__))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from arb.config import CostModel, Credentials                      # noqa: E402
from btst import expiry_web, expiryrec, zerohero                     # noqa: E402
from btst.logbook import Logbook, fmt                                # noqa: E402
from btst.master_stream import DailyOptions                          # noqa: E402
from btst.sharedsession import SharedSession                         # noqa: E402

CONFIG = os.path.join(ROOT, "config", "expiry.json")
BOOK = Logbook(path=os.path.join(ROOT, "expiry.log"))


def log(msg, level="INFO", area="service"):
    BOOK.log(fmt(level, area, msg))


def telegram_bot(token, chat):
    """HERO / EXIT / PAPER messages by the Telegram bot in .angel.env (zero_hero_telegram)."""
    def send(text):
        body = urllib.parse.urlencode({"chat_id": chat, "text": text, "parse_mode": "HTML"}).encode()
        urllib.request.urlopen(f"https://api.telegram.org/bot{token}/sendMessage", body, timeout=5)
    return send


def main():
    with open(CONFIG) as fh:
        cfg = json.load(fh)
    c = lambda k, d=None: cfg.get(k, d)
    log(f"starting (pid {os.getpid()}); config {CONFIG}: " + ", ".join(f"{k}={v}" for k, v in cfg.items()), area="start")
    creds = Credentials.load()
    store = None
    try:
        from services.mongo import MongoStore
        store = MongoStore(db_name=c("mongo_db", "trading_btst"))
        store.ping()
        try:
            from pymongo import DESCENDING
            store.db["expiry_days"].create_index([("date", DESCENDING)])
            store.db["zero_hero_days"].create_index([("date", DESCENDING)])
        except Exception:
            pass
        log(f"MongoDB ok (db {c('mongo_db', 'trading_btst')})", area="mongo")
    except Exception as e:
        log(f"MongoDB not reachable ({e!r}) - the days kept on the VM only", "WARN", "mongo")
        store = None
    shared = SharedSession(creds, log=lambda m: log(m, area="angel"))
    if not shared.ready():
        log("no Angel session from the BTST desk yet (.angel_session.json) - waiting for it; nothing logs in here",
            "WARN", "angel")
    master = DailyOptions(log=lambda m: log(m, area="master"))
    holder = {}

    def zh_scores(index):
        z = holder.get("zh")
        return ((z.summary().get("scores") or {}).get(index)) if z else None
    rec = expiryrec.ExpiryRecorder(shared, master, cfg=c, log=BOOK.log, store=store,
                                   zh_scores=zh_scores) if c("expiry_record", True) else None
    zh = None
    if c("zero_hero", True):
        notify = None
        if c("zero_hero_telegram", False) and creds.telegram_bot_token and creds.telegram_chat_id:
            notify = telegram_bot(creds.telegram_bot_token, creds.telegram_chat_id)
        zh = holder["zh"] = zerohero.ZeroHeroDesk(shared.api, master, cfg=c, log=BOOK.log, notify=notify,
                                                  store=store, cost_model=CostModel.load(), feed=rec)
    stop = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    port = int(c("port", 9100))
    expiry_web.serve(zh, rec, host="127.0.0.1", port=port, book=BOOK)
    if rec is not None:
        expiryrec.start(rec, stop)
    if zh is not None:
        zerohero.start(zh, stop)
    log(f"expiry service up: page 127.0.0.1:{port} (/zerohero, /expiry - through the desk's page on 9000); "
        f"Zero Hero {'on' if zh else 'off'} ({', '.join(c('zero_hero_indices', []))}), recorder "
        f"{'on' if rec else 'off'} ({', '.join(c('expiry_indices', []))}: ATM +-{c('expiry_strikes_each_side', 20)} "
        f"strikes, greeks every {c('expiry_greeks_sec', 1)} s), GCS "
        f"{('gs://' + c('expiry_gcs_bucket')) if c('expiry_gcs_bucket') else 'not set (kept on the VM)'}", area="start")
    while not stop.is_set():
        stop.wait(5)
    log("expiry service stopping (signal)", area="start")


if __name__ == "__main__":
    main()
