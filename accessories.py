"""Read Life Scheduler's structured outfit policy, independently of its generated prose."""

from collections.abc import Mapping
from dataclasses import dataclass
from functools import lru_cache
import inspect
import json
from pathlib import Path
import re


@dataclass(frozen=True)
class Rule:
    items: tuple = ()
    status: str = "未找到强制配饰配置"


def split_items(value):
    if isinstance(value, str):
        value = re.split(r"[,，、;\n；]", value)
    if not isinstance(value, (list, tuple)):
        return ()
    return tuple(
        dict.fromkeys(x.strip() for x in value if isinstance(x, str) and x.strip())
    )


@lru_cache(maxsize=8)
def schema_keys(cls):
    # Resolve internal names using the field labels displayed by the custom 2.4.2 dashboard.
    try:
        base = Path(inspect.getfile(cls)).resolve().parent
        schema = json.loads(
            (base / "_conf_schema.json").read_text(encoding="utf-8-sig")
        )
    except (OSError, TypeError, ValueError):
        return None

    def search(node, path):
        if not isinstance(node, dict):
            return None
        labels = {
            k: str(v.get("description", ""))
            for k, v in node.items()
            if isinstance(v, dict)
        }

        def find(name):
            return next((k for k, v in labels.items() if name in v), None)

        keys = (
            find("匹配模式") or ("mode" if "mode" in labels else None),
            find("强制配饰内容"),
            find("风格列表"),
        )
        if all(keys):
            return path, keys
        for k in labels:
            res = search(node[k].get("items"), path + (k,))
            if res:
                return res
        return None

    return search(schema, ())


def read_fields(scheduler):
    config = scheduler.config
    resolved = schema_keys(type(scheduler))
    if resolved:
        path, keys = resolved
        node = config
        for name in path:
            node = node.get(name, {}) if isinstance(node, Mapping) else {}
        if isinstance(node, Mapping) and all(k in node for k in keys):
            return tuple(node[k] for k in keys)

    def search(node, depth=0):
        if depth > 4 or not isinstance(node, Mapping):
            return None
        if "mode" in node:
            a = next(
                (
                    k
                    for k in (
                        "items",
                        "accessories",
                        "forced_accessories",
                        "accessory_items",
                        "content",
                        "accessory_list",
                    )
                    if k in node
                ),
                None,
            )
            b = next(
                (
                    k
                    for k in (
                        "styles",
                        "style_list",
                        "outfit_styles",
                        "style_names",
                        "filter_styles",
                    )
                    if k in node
                ),
                None,
            )
            if a and b:
                return node["mode"], node[a], node[b]
        for name, v in node.items():
            if isinstance(v, Mapping) and (
                "accessor" in name or "配饰" in name or depth == 0
            ):
                res = search(v, depth + 1)
                if res:
                    return res
        return None

    return search(config)


def resolve(scheduler, style):
    if scheduler is None:
        return Rule(status="日程未连接")
    try:
        fields = read_fields(scheduler)
        if fields is None:
            return Rule()
        mode, items, styles = fields
        style = str(style or "").strip()
        if not style:
            return Rule(status="当日风格未确定，未追加")
        if mode not in ("whitelist", "blacklist") or not isinstance(
            styles, (list, tuple, str)
        ):
            return Rule(status="无法识别配饰规则")
        active = (style in split_items(styles)) == (mode == "whitelist")
        if not active:
            return Rule(status=f"{mode} · 当前风格免强制")
        required = split_items(items)
        return Rule(required, mode + " · " + ("、".join(required) or "配饰为空"))
    except (AttributeError, TypeError, ValueError, KeyError):
        return Rule(status="配饰配置解析失败")


def compatible(description, required):
    if "细高跟凉鞋" not in required:
        return True
    # Filter the candidate, never substitute footwear in an original caption.
    return not re.search(
        r"靴|赤脚|光脚|赤足|裸足|平底|厚底|粗跟|坡跟|拖鞋|鞋",
        re.sub("高跟鞋|凉鞋", "", description),
    )
