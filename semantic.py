"""Content-bound semantic labels. No classifier or network access at runtime."""

import hashlib
import json
from pathlib import Path

from .taxonomy import BUNDLED_VERSION, FIELDS, REQUIRED, SINGLE, TAG_VALUES, TAXONOMY

BUILTIN = Path(__file__).with_name("semantic.json")


def canonical(obj):
    return json.dumps(
        obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode()


def checksum(data):
    return hashlib.sha256(data).hexdigest()


def records(data):
    """The original line and depth records together identify a solo pose."""
    src = data["source"]
    for code, *_ in data["poses"]:
        yield (
            "poses",
            code,
            {k: src[k][code] for k in ("poses", "depths") if code in src[k]},
        )
    for kind in ("costumes", "expressions", "lights"):
        for key, row in src[kind].items():
            yield kind, key, row


def entry_hash(kind, key, row):
    return checksum(canonical([kind, key, row]))


def validate_tags(kind, tags):
    if not isinstance(tags, dict) or not REQUIRED[kind].issubset(tags):
        raise ValueError(f"{kind} 缺少必要的分类字段")
    for field, labels in tags.items():
        if field not in FIELDS[kind] or not isinstance(labels, list) or not labels:
            raise ValueError(f"{kind} 分类字段无效")
        if len(labels) > len(TAG_VALUES[field]) or (
            field in SINGLE and len(labels) != 1
        ):
            raise ValueError(f"{field} 标签数量不合法")
        if any(
            not isinstance(v, str) or v not in TAG_VALUES[field] for v in labels
        ) or len(set(labels)) != len(labels):
            raise ValueError(f"{field} 标签不在字典中或重复")
    if kind == "lights" and "通用" in tags["period"] and len(tags["period"]) != 1:
        raise ValueError("通用时段不能和具体时段混用")


def validate_entries(data, entries):
    if not isinstance(entries, dict) or set(entries) != set(FIELDS):
        raise ValueError("素材分类分组不完整")
    expected = {k: set() for k in FIELDS}
    for kind, key, row in records(data):
        expected[kind].add(key)
        table = entries[kind]
        entry = table.get(key) if isinstance(table, dict) else None
        if (
            not isinstance(entry, dict)
            or set(entry) != {"hash", "tags"}
            or entry["hash"] != entry_hash(kind, key, row)
        ):
            raise ValueError(f"{kind}/{key} 分类与原文不匹配")
        validate_tags(kind, entry["tags"])
    if any(set(entries[k]) != keys for k, keys in expected.items()):
        raise ValueError("分类文件含多余的素材编号")


def fallback(kind, row, features):
    """Conservative, partial hints for new user data, never called reviewed."""
    if kind == "poses":
        base = features["base"][0]
        tags = {
            "support": [
                {"坐": "座面", "卧": "宽平面", "跪": "宽平面", "手势": "空地"}.get(
                    base, "空地"
                )
            ]
        }
        shape = [v for v in features.get("shape", []) if v in TAG_VALUES["posture"]]
        if shape:
            tags["posture"] = shape
        if "床上" in next(iter(row.values()))["zh"]:
            tags["support"] = ["床"]
        return tags
    if kind == "costumes":
        return {"structure": features["shape"]}
    if kind == "lights":
        labels = [
            x
            for x in features.get("quality", []) + features.get("direction", [])
            if x in TAG_VALUES["lighting"]
        ]
        return {"lighting": labels} if labels else {}
    return {}


def apply(data, entries, version, *, strict):
    if strict:
        validate_entries(data, entries)
    tagged = {name: {} for name in FIELDS}
    lengths = {name: 0 for name in FIELDS}
    for kind, key, row in records(data):
        info = entries.get(kind, {}).get(key)
        matched = isinstance(info, dict) and (
            strict or info.get("hash") == entry_hash(kind, key, row)
        )
        if matched and not strict:
            try:
                validate_tags(kind, info.get("tags"))
            except (TypeError, ValueError):
                matched = False
        if matched:
            tagged[kind][key] = info["tags"]
            lengths[kind] += 1
        else:
            tagged[kind][key] = fallback(kind, row, data.features.tags[kind][key])
    data.semantic = tagged
    data.coverage = lengths
    data.catalog_version = version
    data.taxonomy = TAXONOMY


def attach(data):
    # Built-in labels can also be reused by older local caches when their source
    # text is byte-for-byte equivalent after normalisation. Unmatched IDs stay
    # available through ordinary feature extraction, without manufactured labels.
    entries = {}
    try:
        packed = json.loads(BUILTIN.read_bytes())
        if packed["taxonomy"] == TAXONOMY and packed["version"] == BUNDLED_VERSION:
            entries = packed["entries"]
        apply(data, entries, "本地索引", strict=False)
    except (OSError, TypeError, KeyError, ValueError, AttributeError):
        apply(data, {}, "本地索引", strict=False)
