"""Select a line on the scheduler's local clock. Never guess places from words."""

import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timedelta

DIGITS = "零〇一二三四五六七八九十两"
NUM = rf"(?:\d{{1,2}}|[{DIGITS}]{{1,3}})"
PERIOD = "凌晨|清晨|早上|上午|中午|下午|傍晚|晚上|夜里|深夜"
CLOCK = rf"(?:(?:{PERIOD})\s*)?{NUM}\s*(?::\s*\d{{1,2}}|[点时](?:半|{NUM}分?)?)"
PART = re.compile(
    rf"(?P<period>{PERIOD})?\s*(?P<hour>{NUM})\s*(?::\s*(?P<minute>\d{{1,2}})|[点时](?P<cn>半|{NUM}分?)?)"
)
STAMP = re.compile(
    rf"(?<![\d:])(?P<start>{CLOCK})(?!\d)"
    rf"(?:\s*(?:[-–—−~～→至到]+)\s*(?P<next>次日|次晨|翌日)?\s*(?P<end>{CLOCK})(?!\d))?"
)
DAY = 1440


def number(value):
    if not value:
        return 0
    if value.isdecimal():
        return int(value)
    value = value.replace("两", "二").replace("〇", "零")
    if "十" in value:
        high, low = value.split("十", 1)
        return (number(high) if high else 1) * 10 + number(low)
    return int("".join(str(DIGITS.index(ch) - 1 if ch != "零" else 0) for ch in value))


def minute(value, inherit=""):
    m = PART.fullmatch(value)
    if not m:
        raise ValueError
    hour = number(m["hour"])
    cn = m["cn"] or ""
    mins = 30 if cn == "半" else number(m["minute"] or cn.rstrip("分"))
    period = m["period"] or inherit
    if not 0 <= hour <= 24 or not 0 <= mins < 60 or (hour == 24 and mins):
        raise ValueError
    if period in ("下午", "傍晚", "晚上", "夜里", "深夜") and 0 < hour < 12:
        hour += 12
    elif period == "中午" and 0 < hour <= 5:
        hour += 12
    elif period in ("凌晨", "晚上", "深夜", "夜里") and hour == 12:
        hour = 0
    return hour * 60 + mins, period


def cutoff(value):
    try:
        hour, mins = map(int, str(value).split(":"))
        if 0 <= hour < 24 and 0 <= mins < 60:
            return 60 * hour + mins
    except (ValueError, TypeError):
        pass
    return 0


def business_date(now, boundary):
    return (now - timedelta(minutes=boundary)).date()


def hm(total):
    return f"{total % DAY // 60:02}:{total % 60:02}"


@dataclass(frozen=True)
class Moment:
    now: datetime
    day: object = None
    active: str = ""
    fallback: str = ""
    reason: str = "无日程缓存"


def snapshot(now, day, boundary):
    if day is None:
        return Moment(now)
    raw = str(getattr(day, "schedule", "") or "").strip()
    text = unicodedata.normalize("NFKC", raw).replace("**", "").replace("\r", "\n")
    # A bare “一点” inside “看一点小说” isn't a timestamp. Bare Chinese
    # hours need a line/list boundary or a period such as 下午.
    spans = []
    for stamp in STAMP.finditer(text):
        if stamp["start"][0] in DIGITS and not stamp["end"]:
            prefix = text[max(0, stamp.start() - 16) : stamp.start()].rstrip(" \t")
            if prefix and prefix[-1] not in "\n,;。:【[(*•|-、":
                continue
        spans.append(stamp)
    slots = []
    for i, m in enumerate(spans):
        try:
            start, period = minute(m["start"])
            if start >= DAY:
                continue
            # Map times after midnight to the same business day as the evening.
            left = (start - boundary) % DAY
            right = None
            if m["end"]:
                end, _ = minute(m["end"], period if not m["next"] else "")
                duration = end - start
                if duration < 0 or m["next"]:
                    duration += DAY
                if not 0 < duration <= DAY:
                    continue
                right = left + duration
        except (ValueError, IndexError):
            continue
        tail = text[m.end() : spans[i + 1].start() if i + 1 < len(spans) else None]
        tail = re.sub(r"(?m)\n[ \t]*([*•-]|\d+[.)、])?[ \t]*[\[【]?[ \t]*$", "", tail)
        label = " ".join(tail.strip(" \t\n,;、:|~-–—【】[]()·*•").split())
        if label:
            slots.append((left, right, label[:128]))
    if not slots:
        return Moment(
            now, day, fallback=" ".join(raw.split())[:220], reason="无可解析时段"
        )
    clock = (now.hour * 60 + now.minute - boundary) % DAY
    slots.sort(key=lambda row: row[0])
    active = []
    for i, (start, end, label) in enumerate(slots):
        if end is None:
            end = slots[i + 1][0] if i + 1 < len(slots) else DAY
        if start <= clock < end or start <= clock + DAY < end:
            active.append(
                (start, f"{hm(start + boundary)}–{hm(end + boundary)} {label}")
            )
    if not active:
        return Moment(now, day, reason="当前为日程空档")
    return Moment(now, day, active=active[-1][1], reason="已匹配")
