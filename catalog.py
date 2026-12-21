"""Offline catalog, with optional user-supplied UTF-8 JSON."""

import json
from pathlib import Path

from .features import Indexed

BUNDLE = Path(__file__).with_name("bundled_catalog.json")
ANGLES = {
    "正面平视": "front view",
    "侧面平视": "side view",
    "斜侧方平视": "three-quarter view",
    "略高机位俯拍": "high angle, from above",
    "略低机位仰拍": "low angle, from below",
}


def selected_text(data, shots, clothes):
    """Expand only sampled IDs, including the matching angle when available."""
    src = data["source"]

    def expand(item, view=""):
        out = {
            k: item[k]
            for k in (
                "zh",
                "en",
                "ja",
                "kw",
                "setting",
                "ti",
                "line",
                "lineEn",
                "int",
                "intEn",
            )
            if k in item
        }
        angle = next(
            (a for a in item.get("angles", []) if a.get("en") == ANGLES.get(view)), None
        )
        if view and angle:
            out["angle"] = angle
        return out

    full = []
    for shot in shots:
        view = shot["view"]
        row = {
            k: shot[k]
            for k in (
                "level",
                "scene",
                "place",
                "facing",
                "method",
                "view",
                "frame",
                "composition",
                "layout",
                "gaze",
                "atmosphere",
            )
            if shot.get(k)
        }
        key = shot["id"]
        if key:
            row["pose"] = expand(src["poses"].get(key) or src["depths"][key], view)
            if key in src["depths"]:
                depth = expand(src["depths"][key], view)
                if any(depth.get(k) != row["pose"].get(k) for k in ("zh", "en", "ja")):
                    row["depth"] = depth
        if shot["face_id"]:
            row["face"] = expand(src["expressions"][shot["face_id"]], view)
        if shot["light_id"]:
            row["light"] = expand(src["lights"][shot["light_id"]], view)
        full.append(row)
    looks = []
    for key, _ in clothes:
        item = expand(src["costumes"][key])
        tags = data.semantic["costumes"][key]
        for field in ("style", "structure"):
            if tags.get(field):
                item[field] = tags[field]
        looks.append(item)
    return full, looks


def compile_catalog(raw):
    if not isinstance(raw, dict):
        raise ValueError("需要四组素材")
    src = {"depths": {}}
    data = dict(
        source=src, poses=[], clothes=[], faces=[], lights=[], mature=[], soft=set()
    )
    for kind in ("poses", "costumes", "expressions", "lights"):
        rows = raw.get(kind)
        if not isinstance(rows, list) or not 1 <= len(rows) <= 3000:
            raise ValueError(f"{kind} 需要 1 至 3000 条")
        src[kind] = {}
        for row in rows:
            if not isinstance(row, dict) or not all(
                isinstance(v, str) and len(v) <= 1500 for v in row.values()
            ):
                raise ValueError(f"{kind} 条目只能填写短文本")
            key = row["id"]
            if (
                not key.strip()
                or len(key) > 80
                or key in src[kind]
                or not row["zh"].strip()
                or not row["cat"].strip()
            ):
                raise ValueError(f"{kind} 编号或文本无效")
            item = {
                k: row[k]
                for k in ("zh", "cat", "en", "ja", "kw", "setting", "line", "ti")
                if row.get(k)
            }
            cat = item["cat"]
            if kind == "poses":
                if cat not in ("站", "坐", "卧", "蹲", "跪", "手势"):
                    raise ValueError("姿势分类无效")
                item["angles"] = [{"en": a} for a in ANGLES.values()]
                data["poses"].append([key, cat, item["zh"]])
                if row.get("level", "1") not in ("1", "3", "4"):
                    raise ValueError("姿势等级无效")
                if row.get("level") in ("3", "4"):
                    data["mature"].append(key)
                if row.get("level") == "3":
                    data["soft"].add(key)
            elif kind == "costumes":
                data["clothes"].append([key, cat, item["zh"]])
            elif kind == "expressions":
                item.setdefault("ti", item["zh"])
                data["faces"].append([cat, item["ti"], key])
            else:
                if not item.get("line"):
                    raise ValueError("光影需要 line")
                data["lights"].append([item["zh"].split("（")[0], key])
            src[kind][key] = item
    return Indexed(data)


def read_file(path):
    if path.stat().st_size > 6000000:
        raise ValueError("素材文件过大")
    raw = json.loads(path.read_text(encoding="utf-8-sig"))
    if isinstance(raw, dict) and "source" in raw:
        from .text_source import from_local

        data = from_local(raw)
        if path == BUNDLE:
            from .taxonomy import BUNDLED_VERSION

            data.catalog_version = BUNDLED_VERSION
        return data
    return compile_catalog(raw)


def load(cache):
    return read_file(cache if cache.is_file() else BUNDLE)
