"""Optional, text-only catalog adapter. No images or chat data."""

import asyncio
import hashlib
import re
import json
from .features import Indexed

SITE = "https://posewear.pages.dev"
SOURCES = ("costumes", "poses", "depths", "expressions", "lights")
# Keep the publisher's prompt fields verbatim, independently of ranking labels.
FORMAT = 6
TEXT_FIELDS = (
    "ti",
    "zh",
    "en",
    "ja",
    "kw",
    "setting",
    "cat",
    "catEn",
    "catJa",
    "line",
    "lineEn",
    "lineJa",
    "emo",
    "emoEn",
    "int",
    "intEn",
    "a",
)
SOFT = {
    f"{prefix}_P{n:03d}"
    for prefix, numbers in (
        (
            "full_sexy",
            (
                1,
                2,
                3,
                4,
                5,
                6,
                7,
                9,
                11,
                13,
                15,
                16,
                17,
                23,
                25,
                26,
                28,
                30,
                31,
                34,
                35,
                39,
                44,
                46,
                47,
                48,
                50,
                52,
                56,
                57,
                59,
                62,
                63,
                64,
                65,
            ),
        ),
        (
            "upper80v2",
            (
                27,
                35,
                36,
                38,
                40,
                43,
                46,
                48,
                54,
                56,
                57,
                58,
                63,
                67,
                69,
                71,
                73,
                74,
                75,
            ),
        ),
    )
    for n in numbers
}


def source_text(row):
    item = {k: row[k] for k in TEXT_FIELDS if k in row}
    if row.get("angles"):
        item["angles"] = [
            {k: a[k] for k in ("zh", "en", "ja") if k in a} for a in row["angles"]
        ]
    return item


def normalize(raw):
    source = {k: {} for k in SOURCES}
    for kind in SOURCES:
        records = raw[kind]
        for row in records["items"] if isinstance(records, dict) else records:
            key = row["id"]
            if not re.fullmatch(r"[\w-]{1,80}", key) or key in source[kind]:
                raise ValueError("素材编号异常")
            source[kind][key] = source_text(row)
    result = dict(
        format=FORMAT,
        source=source,
        clothes=[],
        poses=[],
        faces=[],
        lights=[],
        mature=[],
    )
    for key, row in source["costumes"].items():
        result["clothes"].append([key, row["cat"], row["zh"]])
    for key in dict.fromkeys([*source["poses"], *source["depths"]]):
        # Pair poses are archived but never sampled by the solo selfie tool.
        if not re.fullmatch(r"(?:full_single|full_sexy|upper80v2)_P\d+", key):
            continue
        versions = [source[k][key] for k in ("poses", "depths") if key in source[k]]
        title, cat = versions[0]["zh"], versions[0]["cat"]
        if key.startswith("full_sexy_") or any(
            v.get("a") or v["cat"] in ("性感·大胆", "挤胸·乳沟") for v in versions
        ):
            result["mature"].append(key)
        group = next((g for g in "卧 坐 跪 蹲 站".split() if g in title + cat), "手势")
        if "跪" in title or "四肢着地" in title:
            group = "跪"
        elif group == "手势" and re.search("桥式|下腰桥|倒立|反向桌式", title):
            group = "卧"
        result["poses"].append([key, group, title])
    for key, row in source["expressions"].items():
        result["faces"].append([row["cat"], row["ti"], key])
    for key, row in source["lights"].items():
        result["lights"].append([row["zh"].split("（")[0], key])
    validate(result)
    return result


def validate(data):
    if not isinstance(data, dict) or data.get("format") != FORMAT:
        raise ValueError("旧版索引没有完整提示词")
    for kind in SOURCES:
        rows = data["source"][kind]
        if not rows or any(
            not all(
                isinstance(row.get(k), str) and row[k].strip() for k in ("zh", "en")
            )
            for row in rows.values()
        ):
            raise ValueError("素材提示词不完整")
    for key, minimum in {
        "poses": 60,
        "clothes": 350,
        "faces": 10,
        "lights": 10,
        "mature": 1,
    }.items():
        if not isinstance(data.get(key), list) or len(data[key]) < minimum:
            raise ValueError("素材索引不完整")
    src = data["source"]
    if not {"性感", "内衣"} <= {cat for _, cat, _ in data["clothes"]}:
        raise ValueError("穿搭分类不完整")
    for key, _, text in data["clothes"]:
        if text != src["costumes"][key]["zh"] or not src["costumes"][key].get("kw"):
            raise ValueError("穿搭数据不完整")
    for key, _, text in data["poses"]:
        if text != (src["poses"].get(key) or src["depths"][key])["zh"]:
            raise ValueError("姿势数据不完整")
    for _, title, key in data["faces"]:
        if src["expressions"][key]["ti"] != title:
            raise ValueError("表情数据不完整")
    for _, key in data["lights"]:
        if "setting" not in src["lights"][key]:
            raise ValueError("光影数据不完整")


def from_local(data):
    # Rebuild categories from the original sources, never trust derived filters.
    if data.get("format") != FORMAT:
        raise ValueError("素材索引版本不匹配")
    src = data["source"]
    return index(
        normalize(
            {
                kind: [dict(row, id=key) for key, row in src[kind].items()]
                for kind in SOURCES
            }
        )
    )


def index(data):
    result = Indexed(data)
    result["soft"] = SOFT.intersection(data["mature"])
    return result


async def update(cache):
    import httpx

    async with httpx.AsyncClient(
        base_url=SITE, timeout=12, follow_redirects=False
    ) as client:

        async def read(path):
            buf = bytearray()
            async with client.stream("GET", path) as response:
                response.raise_for_status()
                async for part in response.aiter_bytes():
                    buf.extend(part)
                    if len(buf) > 6_000_000:
                        raise ValueError("资源过大")
            return bytes(buf)

        home = (await read("/")).decode()
        app = re.search(r"/assets/app\.[0-9a-f]+\.js", home)
        if not app:
            raise ValueError("官网目录格式有变化")
        script = (await read(app[0])).decode()
        raw = {}
        for name in SOURCES:
            path = re.search(r"/assets/" + name + r"\.([0-9a-f]{8,64})\.json", script)
            if not path:
                raise ValueError("索引路径缺失")
            content = await read(path[0])
            if not hashlib.sha256(content).hexdigest().startswith(path[1]):
                raise ValueError("素材索引校验失败")
            raw[name] = json.loads(content)
    data = await asyncio.to_thread(normalize, raw)
    snapshot = await asyncio.to_thread(index, data)
    encoded = json.dumps(data, ensure_ascii=False).encode("utf8")
    if len(encoded) > 6000000:
        raise ValueError("索引过大")
    temp = cache.with_suffix(".tmp")
    temp.write_bytes(encoded)
    temp.replace(cache)
    return snapshot
