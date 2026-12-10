"""Strict timestamp handling. All bank clocks are Dhaka time (UTC+06:00, no DST)."""
import datetime as dt
import re

DHAKA = dt.timezone(dt.timedelta(hours=6))
_TS_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})([+-])(\d{2}):(\d{2})$")
_DATE_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")


def parse_ts(value):
    """Return epoch seconds (int) or None if the value is not a valid timestamp."""
    if type(value) is not str:
        return None
    m = _TS_RE.match(value)
    if not m:
        return None
    y, mo, d, h, mi, s, sign, oh, om = m.groups()
    try:
        off = dt.timedelta(hours=int(oh), minutes=int(om))
        if sign == "-":
            off = -off
        when = dt.datetime(int(y), int(mo), int(d), int(h), int(mi), int(s), tzinfo=dt.timezone(off))
    except ValueError:
        return None
    return int(when.timestamp())


def parse_date(value):
    if type(value) is not str:
        return None
    m = _DATE_RE.match(value)
    if not m:
        return None
    try:
        return dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        return None


def dhaka(epoch):
    return dt.datetime.fromtimestamp(epoch, DHAKA)


def dhaka_hour(epoch):
    return dhaka(epoch).hour


def dhaka_date(epoch):
    return dhaka(epoch).date()


def hour_bucket(epoch):
    d = dhaka(epoch)
    return (d.year, d.month, d.day, d.hour)
