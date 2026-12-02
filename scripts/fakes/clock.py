"""A clock for the checks. `freeze(modules, when)` makes `datetime.now()`, `datetime.today()` and `date.today()` return `when` inside the named modules (each
is patched where it is imported, as `datetime` and `date`), so a check never depends on the hour or the day it happens to run. `shift(when)` instead moves
the whole process: `time.time()`, `datetime.now()` and `date.today()` start at `when` and keep running, which is how scripts/clock_check.py proves it."""
import time
from datetime import date, datetime
from unittest import mock

WHEN = datetime(2026, 3, 11, 9, 30, 0)        # a Wednesday, mid-morning, far from midnight and from a month end


def frozen_classes(when):
    class FrozenDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return when if tz is None else when.astimezone(tz)

        @classmethod
        def today(cls):
            return when

    class FrozenDate(date):
        @classmethod
        def today(cls):
            return when.date()
    return FrozenDatetime, FrozenDate


def freeze(modules, when=WHEN):
    """Start patches for each module that has `datetime` or `date`; returns the list so the caller can stop them."""
    fd, fdate = frozen_classes(when)
    patchers = []
    for module in modules:
        for name, cls in (("datetime", fd), ("date", fdate)):
            if hasattr(module, name):
                p = mock.patch.object(module, name, cls)
                p.start()
                patchers.append(p)
    return patchers


def shift(when):
    """Move the real clock of this process to `when` (a naive local datetime); it keeps running from there. Call before anything imports datetime names."""
    import datetime as dt
    offset = when.timestamp() - time.time()
    real_time, real_dt, real_date = time.time, dt.datetime, dt.date

    class ShiftedDatetime(real_dt):
        @classmethod
        def now(cls, tz=None):
            return real_dt.fromtimestamp(real_time() + offset, tz)

        @classmethod
        def today(cls):
            return cls.now()

    class ShiftedDate(real_date):
        @classmethod
        def today(cls):
            return real_dt.fromtimestamp(real_time() + offset).date()

    time.time = lambda: real_time() + offset
    dt.datetime, dt.date = ShiftedDatetime, ShiftedDate
    return offset
