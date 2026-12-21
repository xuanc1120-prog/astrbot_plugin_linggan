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
        "<linggan>只在已经决定拍一张 Bot 单人新照时，在同一次自拍工具调用中填写 linggan。"
        f"按各工具原规则选择其中一个。照片草稿写入 {targets}。"
        "草稿写全场景、时间、活动、取景、续拍要保留的细节、指定项与禁忌。"
        "有日程时默认沿用当前时段及穿搭，用户指定只覆盖本张。没有日程按对话构思。"
        "按人设和气氛选择等级及空间，已固定或受参考约束的项目填 keep，留白项可填 auto。"
        "明确授权换装才选新服装，特写只写入镜部分。"
        + gitee
        + "已有照片修图、合照、多张、动图、视频与纯聊天不填写。不要为灵感额外调用工具。</linggan>"
    )


SCHEMA = {
    "type": "object",
    "description": "单人新照构思和提示词优化。level 1日常/2甜蜜/3轻性感/4大胆。adult仅明确成年且着装填true。space按可用空间。省略项可由本地提供候选，不表示允许换装。keep严格保留。auto可选材。outfit仅授权时选free或指定衣类。已写入prompt的细节勿再选。",
    "properties": {k: {"type": "string", "enum": list(v)} for k, v in OPTIONS.items()}
    | {
        "adult": {
            "type": "boolean",
            "description": "仅在角色明确成年且着装时填 true。明确未成年或未着装时填 false。",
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
    if (
        args.get("reference_character_ids")
        or len(args.get("character_outfits") or []) > 1
    ):
        return False
    if ids and ids != ["self"]:
        return False
    if mode not in ("selfie_ref", "ref", "selfie", "auto", "edit"):
        return False
    if not ids and mode in ("auto", "edit"):
        return False
    roles = args.get("reference_roles") or []
    refs = args.get("reference_image_ids") or []
    if refs and roles and len(refs) != len(roles):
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
    roles = set(r for r in args.get("reference_roles") or [] if isinstance(r, str))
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
