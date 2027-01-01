"""The BTST desk's Angel session, shared with the expiry service (owner, 8 Dec 2026).

The expiry service (run_expiry.py: Zero Hero and the expiry-day recorder) must not disturb the desk. A
second Angel login can (other sessions have been seen to get "invalid token" after one), so it never logs
in: after each of its logins the desk (btst/session.py, on_login) writes the session here - root only, 0600,
never in git - and the service rides on it: REST calls and its one websocket. A new file (the desk's 09:14
refresh, a re-login) is picked up on the next call; a call refused for its token waits for the desk's next
session instead of logging in.
"""
import json
import os
import threading
import time
from types import SimpleNamespace

from btst import angelhttp

angelhttp.patch()                       # SmartApi's GETs with a timeout (1 Jan 2027)

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PATH = os.path.join(ROOT, ".angel_session.json")


def write(angel, path=PATH):
    """The desk side, after a login: the tokens to a 0600 file, replaced atomically."""
    d = {"access_token": getattr(angel.api, "access_token", None), "jwt": angel.jwt, "refresh": angel.refresh,
         "feed_token": angel.feed_token, "client_id": angel.creds.client_id, "at": time.time()}
    tmp = path + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as fh:
        json.dump(d, fh)
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


class SharedSession:
    """The service side: session() -> an object MarketFeed takes (jwt, feed_token, creds, api, login), and
    .api - the current SmartConnect on the desk's tokens (btst.session.Api-like: a token refusal re-reads
    the file and is sent once more if the desk has a newer session)."""

    def __init__(self, creds, path=PATH, smart_cls=None, log=print):
        self.creds, self.path, self.log = creds, path, log
        self.smart_cls = smart_cls
        self.lock = threading.RLock()
        self.mtime, self.angel, self.loaded_at, self.reloads = None, None, None, 0

    def _smart(self, d):
        cls = self.smart_cls
        if cls is None:
            from SmartApi import SmartConnect
            cls = SmartConnect
        return cls(api_key=self.creds.api_key, access_token=d.get("access_token"), refresh_token=d.get("refresh"),
                   feed_token=d.get("feed_token"), userId=d.get("client_id"))

    def _load(self, force=False):
        with self.lock:
            try:
                mt = os.path.getmtime(self.path)
            except OSError:
                return self.angel
            if not force and mt == self.mtime and self.angel is not None:
                return self.angel
            with open(self.path) as fh:
                d = json.load(fh)
            api = self._smart(d)
            if self.angel is None:
                self.angel = SimpleNamespace(api=api, jwt=d.get("jwt"), refresh=d.get("refresh"),
                                             feed_token=d.get("feed_token"), creds=self.creds, login=self._relogin,
                                             at=d.get("at"))
            else:                                   # the same object: a websocket holding it sees the new tokens
                self.angel.api, self.angel.jwt, self.angel.refresh = api, d.get("jwt"), d.get("refresh")
                self.angel.feed_token, self.angel.at = d.get("feed_token"), d.get("at")
            if self.mtime is not None:
                self.reloads += 1
                self.log(f"the desk's new Angel session picked up (written {time.strftime('%H:%M:%S', time.localtime(d.get('at') or mt))})")
            self.mtime, self.loaded_at = mt, time.time()
            return self.angel

    def _relogin(self):
        """MarketFeed's watchdog asks for a login: never - the desk's latest session instead."""
        self._load(force=True)
        return self.angel

    def session(self):
        a = self._load()
        if a is None or not a.jwt:
            raise RuntimeError(f"no Angel session from the BTST desk yet ({os.path.basename(self.path)})")
        return a

    def ready(self):
        try:
            return self.session() is not None
        except Exception:
            return False

    def state(self):
        a = self.angel
        return {"file": os.path.basename(self.path), "session_at": a.at if a else None, "reloads": self.reloads}

    @property
    def api(self):
        return _Api(self)


class _Api:
    def __init__(self, shared):
        self._s = shared

    def __getattr__(self, name):
        from btst.session import auth_failed
        s = self._s

        def call(*a, **k):
            before = s.mtime
            fn = getattr(s.session().api, name)
            try:
                r = fn(*a, **k)
            except Exception as e:
                if not auth_failed(exc=e):
                    raise
                r = None
                err = e
            else:
                err = None
                if not auth_failed(answer=r):
                    return r
            s._load()                                 # the desk logged in again since: send it once more
            if s.mtime != before:
                return getattr(s.session().api, name)(*a, **k)
            if err is not None:
                raise err
            return r
        return call
