"""Diversity ranking and recent visual summaries. Run only on prefiltered candidates."""

import random

from .features import similarity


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

        def rank(item, full_count=full_count, n=n):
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


def accent(rows, masks, recent, current, weights=None):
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
            random.random() * 1.25
            + (weights or {}).get(key, 0)
            - max((similarity(token, m) for m in used), default=0.0)
            - 0.6 * max((similarity(token, m) for m in refs), default=0.0),
        )

    return max(rows, key=score)


def summaries(history, lib, opt):
    """Compact approved selection labels only. No old messages, prompts or references."""
    rows = []
    for h in history[-3:]:
        if h.get("level", 1) > opt["level"]:
            continue
        cols = []
        for field, keys in [
            ("pose", ("pose", "facing")),
            ("frame", ("view", "frame", "composition", "layout", "method")),
            ("emotion", ("face", "gaze")),
            ("light", ("light",)),
        ]:
            if opt[field] != "keep":
                cols.extend(h[k] for k in keys if h.get(k) and isinstance(h[k], str))
        if opt["outfit"] != "keep":
            look = lib.tags["costumes"].get(h.get("outfit_id"), {})
            cols.extend(
                look[k][0] for k in ("color", "material", "core") if look.get(k)
            )
        if cols:
            rows.append(" · ".join(cols)[:110])
    return rows
