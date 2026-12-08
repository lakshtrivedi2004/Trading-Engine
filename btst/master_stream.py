"""The scrip master's index options, read one object at a time (owner, 8 Dec 2026).

Angel's scrip master is a ~46 MB JSON array; json.load() of it costs a few hundred MB, which the VM (1 GB,
the BTST desk on it) cannot spare for a second process. The expiry service keeps only the index options
(OPTIDX of NIFTY / BANKNIFTY / SENSEX), decoding the file object by object. It reads the desk's daily cache
(.cache/scrip_master.json) when it is fresh, else downloads its own copy (.cache/scrip_master_expiry.json,
streamed to disk - the desk's file is never written).
"""
import json
import os
import time
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DESK_CACHE = os.path.join(ROOT, ".cache", "scrip_master.json")
OWN_CACHE = os.path.join(ROOT, ".cache", "scrip_master_expiry.json")
URL = "https://margincalculator.angelbroking.com/OpenAPI_File/files/OpenAPIScripMaster.json"
NAMES = ("NIFTY", "BANKNIFTY", "SENSEX")
KEEP = ("token", "symbol", "name", "expiry", "strike", "lotsize", "instrumenttype", "exch_seg", "tick_size")


def option_rows(path, names=NAMES, chunk=1 << 20):
    """The OPTIDX rows of `names` in the JSON array at `path`, only their KEEP fields."""
    dec = json.JSONDecoder()
    out = []
    want = set(names)
    with open(path, encoding="utf-8") as fh:
        buf = fh.read(chunk)
        i = buf.index("[") + 1
        eof = False
        while True:
            n = len(buf)
            while i < n and buf[i] in " \t\r\n,":
                i += 1
            if i < n and buf[i] == "]":
                break
            if n - i < 65536 and not eof:              # keep a whole object in the buffer
                more = fh.read(chunk)
                eof = not more
                buf, i = buf[i:] + more, 0
                continue
            if i >= n:
                break
            try:
                obj, j = dec.raw_decode(buf, i)
            except json.JSONDecodeError:
                if eof:
                    raise
                more = fh.read(chunk)
                eof = not more
                buf, i = buf[i:] + more, 0
                continue
            if obj.get("instrumenttype") == "OPTIDX" and obj.get("name") in want:
                out.append({k: obj.get(k) for k in KEEP})
            i = j
    return out


def _download(path, url=URL, timeout=120):
    tmp = path + ".part"
    os.makedirs(os.path.dirname(path), exist_ok=True)
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=timeout) as r, open(tmp, "wb") as fh:
        while True:
            b = r.read(1 << 20)
            if not b:
                break
            fh.write(b)
    os.replace(tmp, path)


class DailyOptions:
    """master() -> today's index option rows, read once a day (the desk's cache if under max_age_h old)."""

    def __init__(self, log=print, today=None, desk_cache=DESK_CACHE, own_cache=OWN_CACHE, max_age_h=20.0,
                 download=_download):
        from arb.instruments import now_ist
        self.log, self.today = log, today or (lambda: now_ist().date())
        self.desk_cache, self.own_cache, self.max_age_h, self.download = desk_cache, own_cache, max_age_h, download
        self.day, self.rows, self.source = None, None, None
        import threading
        self.lock = threading.Lock()          # Zero Hero and the recorder ask at once: one read, not two

    def _fresh(self, path):
        return os.path.exists(path) and (time.time() - os.path.getmtime(path)) / 3600.0 < self.max_age_h

    def __call__(self):
        with self.lock:
            return self._load()

    def _load(self):
        d = self.today()
        if self.day == d and self.rows:
            return self.rows
        t0 = time.time()
        if self._fresh(self.desk_cache):
            path, how = self.desk_cache, "the desk's cache"
        elif self._fresh(self.own_cache):
            path, how = self.own_cache, "own cache"
        else:
            try:
                self.download(self.own_cache)
                path, how = self.own_cache, "downloaded"
            except Exception as e:
                path = self.desk_cache if os.path.exists(self.desk_cache) else self.own_cache
                if not os.path.exists(path):
                    raise
                how = f"STALE ({e!r:.80} - download failed)"
        rows = option_rows(path)
        if not rows:
            raise ValueError(f"no index options in {path}")
        self.day, self.rows, self.source = d, rows, how
        self.log(f"scrip master: {len(rows):,} index options from {how} in {time.time() - t0:.1f}s")
        return rows
