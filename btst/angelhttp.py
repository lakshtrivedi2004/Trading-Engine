"""Angel's SmartApi sends its GET calls (individual_order_details - the desk's
order_state - and the rest) with no timeout: a connection Angel never answers
holds the caller for ever. On 1 Jan 2027 the desk's main loop sat 4.5 hours in one
SSL handshake from 11:24 - no management, no signal window, no 15:30 exit.

patch() gives those GETs the timeout SmartApi's own POSTs use (SmartConnect.timeout,
7 s): a call that does not answer in time raises, individual_order_details returns
None, and the desk reads the order as unreadable and asks again on the next pass.
Only the desk's processes call it (btst/session.py, btst/sharedsession.py) - arb/
and the engine are not changed."""
import json
import logging

import requests

log = logging.getLogger(__name__)
DEFAULT_TIMEOUT = 7.0


def patch(cls=None):
    """SmartConnect.make_authenticated_get_request with a timeout. Once; True if patched now."""
    if cls is None:
        try:
            from SmartApi.smartConnect import SmartConnect as cls
        except Exception:                   # no SmartApi (tests, paper): nothing to patch
            return False
    if getattr(cls, "_btst_get_timeout", False):
        return False

    def make_authenticated_get_request(self, url, access_token):
        headers = self.requestHeaders()
        if access_token:
            headers["Authorization"] = "Bearer " + access_token
        response = requests.get(url, headers=headers, timeout=float(getattr(self, "timeout", None) or DEFAULT_TIMEOUT),
                                proxies=getattr(self, "proxies", None) or None,
                                verify=not getattr(self, "disable_ssl", False))
        if response.status_code == 200:
            return json.loads(response.text)
        log.error(f"Error in make_authenticated_get_request: {response.status_code}")
        return None

    cls.make_authenticated_get_request = make_authenticated_get_request
    cls._btst_get_timeout = True
    return True
