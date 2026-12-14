"""Diversity ranking and camera choices. Run only on prefiltered candidates."""

import random
from .features import similarity
from .catalog import ANGLES


def diverse(ranked, masks, count, ages, previous, recent, *, words=None, full_only=()):
    """Rank by age tier, relevance minus similarity to recent and selected items.
    Rows start with (score, id, ...) and end with their deduplication key.
    """

    def compare(key, other):
        rated = similarity(masks.get(key), masks.get(other))
        if words is None:
            return rated
        a, b = words.get(key, 0), words.get(other, 0)
        kw = (a & b).bit_count() / max(1, (a | b).bit_count())
        return 0.7 * rated + 0.8 * kw

    refs = [k for k in dict.fromkeys([*recent, *previous]) if k in masks]
    pool = []
    for row in ranked:
        key = row[1]
        overlap = max((compare(key, m) for m in refs), default=0)
        pool.append([row, key, -ages.get(key, 0), row[0] - 5.6 * overlap, 0.0, 0.0])
    picked = []
    full_count = 0
    while pool and len(picked) < count:
        n = max(len(picked), 1)

        def rank(item):
            _, key, tier, relevance, peak, total = item
            # Reserve some flexible framing choices when the scene permits.
            cost = min(4.0, max(0, full_count - 1) * 2.35) if key in full_only else 0
            return tier, relevance - 5 * peak - 2 * total / n - cost

        best = max(pool, key=rank)
        full_count += int(best[1] in full_only)
        picked.append(best[0])
        another = []
        for item in pool:
            if item[0][-1] == best[0][-1]:
                continue
            penalty = compare(item[1], best[1])
            item[4] = max(item[4], penalty)
            item[5] += penalty
            another.append(item)
        pool = another
    return picked


def accent(rows, masks, recent, current):
    """Vary expressions and lights within the requested emotion and time window."""
    if not rows:
        return "", ""
    refs = [masks.get(k) for k in recent if k]
    used = [masks.get(k) for k in current if k]

    def score(pair):
        key = pair[1]
        token = masks.get(key)
        return (
            key not in current,
            key not in recent,
            random.random() * 0.65
            - max((similarity(token, m) for m in used), default=0.0)
            - 0.6 * max((similarity(token, m) for m in refs), default=0.0),
        )

    return max(rows, key=score)


POSITIONS = ("居中", "左侧三分", "右侧三分")
FOCUS = {
    "近景": ("眼神", "表情"),
    "半身": ("神态", "上身动作"),
    "膝上中景": ("人物轮廓", "姿态线条"),
    "全身带环境": ("环境纵深", "整体姿态", "人物轮廓"),
}


def camera(data, key, traits, frame, history, batch):
    if frame == "keep":
        return "", "", ""
    src = data["source"]
    row = src["poses"].get(key) or src["depths"].get(key, {})
    supported = {v["en"] for v in row.get("angles", []) if "en" in v}
    views = [label for label, en in ANGLES.items() if en in supported] or list(ANGLES)
    if "俯拍" in row.get("zh", "") and "略高机位俯拍" in views:
        views = ["略高机位俯拍"]
    min_size = traits.get("framing", [""])[0]
    if frame:
        frames = [frame]
    elif min_size == "全身":
        frames = ["全身带环境"]
    elif traits.get("base") == ["手势"]:
        frames = ["半身", "膝上中景"]
        if min_size == "近景可用":
            frames.append("近景")
    elif key:
        frames = ["全身带环境", "膝上中景", "半身"]
    else:
        frames = list(FOCUS)

    # Compare whole compositions as well as individual features, including old v0.6 history.
    def penalty(v, f, p, t, h):
        hv, hf = h.get("view"), h.get("frame")
        hp, _, tail = h.get("composition", "").partition("，")
        ht = tail.partition("，")[0]
        return (
            (v == hv) * 1.5
            + (f == hf) * 0.8
            + (p == hp) * 0.7
            + (t == ht) * 0.55
            + (v == hv and f == hf) * 4
            + (p == hp and f == hf) * 1.2
        )

    def score(item):
        a = [penalty(*item, h) for h in batch]
        b = [penalty(*item, h) for h in history]
        return (
            max(a, default=0)
            + sum(a) * 0.6
            + max(b, default=0) * 1.0
            + sum(b) * 0.14
            + random.random() * 0.85
        )

    v, f, p, t = min(
        (
            (v, f, p, t)
            for f in frames
            for v in views
            for p in POSITIONS
            for t in FOCUS[f]
        ),
        key=score,
    )
    # Only suggest photographic treatment, never require a prop or second subject.
    choices = {
        "近景": ("眼平线靠上", "紧凑裁切", "视线方向留白"),
        "半身": ("柔化前景", "适度留白", "轻微斜构图"),
        "膝上中景": ("保持地平线水平", "对角线引导", "突出前后层次"),
        "全身带环境": ("环境框景", "对角线引导", "保留上下空间", "突出前后层次"),
    }
    used = [h.get("composition", "").split("，")[-1] for h in history + batch]
    layout = min(choices[f], key=lambda label: used.count(label) + random.random())
    return v, f, "，".join((p, t, layout))


def summaries(history, lib, opt):
    """Compact approved selection labels only. No old messages, prompts or references."""
    rows = []
    for h in history[-3:]:
        if h.get("level", 1) > opt["level"]:
            continue
        cols = []
        for field, keys in [
            ("pose", ("pose",)),
            ("frame", ("view", "frame", "composition")),
            ("emotion", ("face",)),
            ("light", ("light",)),
        ]:
            if opt[field] != "keep":
                cols.extend(h[k] for k in keys if h.get(k))
        if opt["outfit"] != "keep":
            look = lib.tags["costumes"].get(h.get("outfit_id"), {})
            cols.extend(
                look[k][0] for k in ("color", "material", "core") if look.get(k)
            )
        if cols:
            rows.append(" · ".join(cols)[:110])
    return rows
