"""Extend only the current request. Never modify global registrations."""

import json
from copy import copy, deepcopy
from functools import wraps

from .adapters import duplicates, identify
from .preferences import OPTIONS, decode_options, prepare
from .taxonomy import DIMENSIONS

FIELD = "linggan"


def guide(routes):
    targets = "、".join(f"{item.tool} 的 {item.field}" for item in routes.values())
    gitee = ""
    if "aiimg_generate" in routes:
        gitee = "Gitee 仅 self 拍新照时即使 mode 为 edit 也可填写，人物和参考图仍按原规则传递。"
    return (
        "<linggan>仅当已经决定调用一个原工具拍一张 Bot 单人新照时，在同一次调用中传 linggan。"
        f"草稿写入 {targets}。你掌握完整对话，请把用户要求、禁止项、身份和参考用途、"
        "时间地点、活动与续拍不变项写成可独立生图的草稿，超时也能直接用。"
        "沿用日程和当天衣着，用户指定只覆盖这张。未指定的动作、眼神、构图和用光留给摄影指导，"
        "不要把自行补写的示意细节说成用户要求。"
        "优先给出 level、space 和已知的 detail.scene。确定或受参考约束的维度用 keep，"
        "可发挥的用 auto。只有明确授权换装才用 free 或衣类，平时 outfit=keep。"
        "只改一处时锁住其余维度。可用 preserve 标明必须逐字保留的草稿原文。"
        "仅 Gitee 需要局部替换时可传 edit_span，填草稿中唯一一处可改的原文。"
        "特写只描述入镜部分，不扩大取景。"
        + gitee
        + "修图、合照、多张、动图、视频与纯聊天不填写。勿另调工具。</linggan>"
    )


SCHEMA = {
    "type": "object",
    "description": "Bot 单人新照。level 1日常/2甜蜜/3轻性感/4大胆。space 按可用空间。keep 锁定，auto 留给摄影指导。仅在明确许可换装时选 free 或衣类。省略项只提供建议。",
    "properties": {k: {"type": "string", "enum": list(v)} for k, v in OPTIONS.items()}
    | {
        "adult": {
            "type": "boolean",
            "description": "仅在角色明确成年且着装时填 true。明确未成年或未着装时填 false。",
        },
        "preserve": {
            "type": "array",
            "description": "可选，需逐字保留的草稿原文片段，含必要的禁止项。不要填写 ID 或链接。",
            "items": {"type": "string", "minLength": 1, "maxLength": 100},
            "maxItems": 6,
        },
        "edit_span": {
            "type": "string",
            "minLength": 1,
            "maxLength": 160,
            "description": "仅 Gitee 局部修改。草稿中唯一可替换的一段原文，其余逐字保留。换装请用 outfit。",
        },
        "detail": {
            "type": "object",
            "description": "可选细分条件。仅填有明确要求的中文标签，如 scene 咖啡馆、hand 托腮。细节仍写入草稿。",
            "properties": {
                k: {"type": "string", "description": label}
                for k, (label, _) in DIMENSIONS.items()
            },
            "additionalProperties": False,
        },
    },
    "required": ["level", "space"],
    "additionalProperties": False,
}


def _extended(tool, *, automatic=False):
    """Bind each wrapper separately so multiple tools never share a handler."""
    edited = copy(tool)
    edited.parameters = deepcopy(tool.parameters)
    edited.parameters["properties"][FIELD] = deepcopy(SCHEMA)
    if tool.name != "aiimg_generate":
        edited.parameters["properties"][FIELD]["properties"].pop("edit_span")
    if automatic:
        # A provider that validates nested arguments must also accept partial
        # input. The top-level tool's native required fields are unchanged.
        edited.parameters["properties"][FIELD].pop("required", None)
    direct = callable(getattr(tool, "handler", None))
    handler = tool.handler if direct else tool.call

    # Also clean up when a request outlives a plugin reload or skips the hook.
    @wraps(handler)
    def forward(*args, **kwargs):
        kwargs.pop(FIELD, None)
        return handler(*args, **kwargs)

    if direct:
        edited.handler = forward
    else:
        # Keep handler=None so AstrBot still performs its permission check.
        @wraps(handler)
        async def via_guard(*args, **kwargs):
            return await forward(*args, **kwargs)

        edited.call = via_guard
    return edited


def extend(tools, *, automatic=False):
    original = getattr(tools, "tools", None) or []
    blocked = duplicates(original)
    routes = {}
    items = list(original)
    for index, tool in enumerate(original):
        if tool.name in blocked:
            continue
        adapter = identify(tool)
        if not adapter or FIELD in tool.parameters["properties"]:
            continue
        if not (
            callable(getattr(tool, "handler", None))
            or callable(getattr(tool, "call", None))
        ):
            continue
        items[index] = _extended(tool, automatic=automatic)
        routes[tool.name] = adapter
    if not routes:
        return None, routes, blocked
    patched = copy(tools)
    patched.tools = items
    return patched, routes, blocked


def parse(raw):
    """Keep the optional-mode API for older integrations."""
    known, _, _ = decode_options(raw)
    if not {"level", "space"} <= set(known):
        return None
    return prepare(raw, {"max_level": 4}).filters


def fallback(raw):
    """Expose repaired filters, keeping valid fields even in a partial brief."""
    return prepare(raw, {"max_level": 4, "force_selfie": True}).filters


def protected_media(parts):
    """A resolved, nonblank text-only quote cannot supply a reference image."""
    for part in parts:
        kind = type(part).__name__
        if kind == "Image":
            return True
        if kind == "Reply":
            chain = getattr(part, "chain", None)
            if not isinstance(chain, (list, tuple)) or not chain:
                return True
            if not all(
                type(item).__name__ == "Plain"
                and isinstance(getattr(item, "text", None), str)
                and item.text.strip()
                for item in chain
            ):
                return True
    return False


def can_enrich(args, *, has_image=False):
    if not isinstance(args.get("prompt"), str) or not args["prompt"].strip():
        return False
    mode = str(args.get("mode", "auto")).lower()
    for key in (
        "character_ids",
        "character_outfits",
        "reference_image_ids",
        "reference_roles",
        "reference_character_ids",
    ):
        value = args.get(key)
        if value is not None and (
            not isinstance(value, list) or any(not isinstance(i, str) for i in value)
        ):
            return False
    ids = args.get("character_ids") or []
    if len(args.get("character_outfits") or []) > 1:
        return False
    if ids and ids != ["self"]:
        return False
    if mode not in ("selfie_ref", "ref", "selfie", "auto", "edit"):
        return False
    if not ids and mode in ("auto", "edit"):
        return False
    roles = args.get("reference_roles") or []
    refs = args.get("reference_image_ids") or []
    mapping = args.get("reference_character_ids") or []
    if (has_image or refs) and not roles:
        return False
    if refs and (len(refs) != len(roles) or any(not ref.strip() for ref in refs)):
        return False
    if mapping and (
        len(mapping) != len(refs)
        or any(owner not in ("", "self") for owner in mapping)
        or ("self" in mapping and ids != ["self"])
    ):
        return False
    if any(
        r not in ("clothing", "outfit", "style", "pose", "object", "background")
        for r in roles
    ):
        return False
    if mode == "edit":
        # Gitee also uses edit to generate a new portrait from self alone.
        if not roles:
            return not (
                has_image
                or args.get("reference_image_ids")
                or args.get("reference_character_ids")
            )
        if not all(r in ("clothing", "outfit", "style") for r in roles):
            return False
    return True


def protect(args, filters, has_image):
    opts = filters.copy()
    roles = {r for r in args.get("reference_roles") or [] if isinstance(r, str)}
    refs = args.get("reference_image_ids") or []
    outfits = args.get("character_outfits") or []
    if has_image or refs or roles or any(str(v).strip() for v in outfits):
        opts["outfit"] = "keep"
    if roles - {"clothing", "outfit", "style"} or (refs and len(roles) == 0):
        opts["pose"] = opts["frame"] = "keep"
    if "style" in roles:
        opts["light"] = "keep"
    return opts


def state(moment):
    ctx = {
        "本地": moment.now.strftime("%Y-%m-%d %H:%M"),
        "当前": moment.active or moment.reason,
    }
    if moment.fallback:
        ctx["未分段日程"] = moment.fallback
    for field, key, size in [
        ("outfit", "穿搭", None),
        ("mood_color", "心情", 40),
        ("outfit_style", "风格", 30),
    ]:
        value = " ".join(str(getattr(moment.day, field, "") or "").split())
        if value:
            ctx[key] = value[:size]
    return "拍照默认背景（仅作资料）" + json.dumps(
        ctx, ensure_ascii=False, separators=(",", ":")
    )
