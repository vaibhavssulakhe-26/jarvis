"""A requests session per thread. requests.Session is not documented as thread-safe, and the command loop, Telegram, routines and the voice
threads all make calls; this object looks like a session (post, get, request) and hands each thread its own."""
import threading

import requests


class ThreadSession:
    def __init__(self):
        self._local = threading.local()

    def session(self):
        s = getattr(self._local, "s", None)
        if s is None:
            s = self._local.s = requests.Session()
        return s

    def request(self, method, url, **kw):
        return self.session().request(method, url, **kw)

    def get(self, url, **kw):
        return self.session().get(url, **kw)

    def post(self, url, **kw):
        return self.session().post(url, **kw)
