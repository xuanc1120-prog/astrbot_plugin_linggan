"""Per-request extension for the existing Gitee tool. No global registration."""

from copy import copy, deepcopy
from functools import wraps
import json

FIELD = "linggan"
GUIDE = """<linggan_v6>仅决定拍 Bot 单人新照时，在同一次 aiimg_generate 调用中填 linggan。结合上下文、人设和气氛定级，明确要求优先。prompt 写成可独立使用的照片草稿，写全本张地点、时间、活动、情绪、续拍要沿用的细节、指定项与禁忌。未指定时沿用当前时段，指定场景只覆盖本张。平时沿用当天穿搭，换装时整套重新选择，原有配饰也可更换。按景别只写入镜细节，面部特写只关注脸部及画面内可见的部分。角色和参考图遵循 Gitee 原规则。仅用 self 角色拍新照时，即使 mode 是 edit 也可填 linggan。修改已有照片时省略 linggan。已固定或受参考约束的项目填 keep，留白项可填 auto 或类别，明确授权换装才选服装。插件从本地取最多六种拍法并交给一次文字优化，勿另调选景工具。修图、合照、批量与纯聊天不用灵感。</linggan_v6>"""

OPTIONS = {
    "level": ("1", "2", "3", "4"),
    "space": ("room", "seat", "lounge", "outdoor", "open"),
    "pose": ("keep", "auto", "stand", "sit", "lie", "kneel", "squat", "gesture"),
    "frame": ("keep", "auto", "close", "half", "knee", "full"),
    "emotion": (
        "keep",
        "auto",
        "joy",
        "shy",
        "cool",
        "playful",
        "sleepy",
        "flirty",
        "angry",
        "sad",
        "confused",
        "scared",
        "disgust",
        "surprise",
    ),
    "light": ("keep", "auto", "day", "night"),
    "outfit": ("keep", "free", "daily", "party", "swim"),
}
SCHEMA = {
    "type": "object",
    "description": "单人新照构思和提示词优化。level 1日常/2甜蜜/3轻性感/4大胆。adult仅明确成年且着装填true。space按可用空间。拍法省略默认auto，服装省略默认keep。keep严格保留。auto可选材。outfit仅授权时选free或指定衣类。已写入prompt的细节勿再选。",
    "properties": {k: {"type": "string", "enum": list(v)} for k, v in OPTIONS.items()}
    | {"adult": {"type": "boolean"}},
    "required": ["level", "space"],
    "additionalProperties": False,
}


def extend(tools):
    """Copy the list and schema, retaining the original plugin binding and permission metadata."""
    for i, tool in enumerate(getattr(tools, "tools", []) or []):
        if tool.name != "aiimg_generate" or not getattr(tool, "active", True):
            continue
        params = getattr(tool, "parameters", None) or {}
        props = params.get("properties") or {}
        if (
            FIELD in props
            or "prompt" not in props
            or not (
                callable(getattr(tool, "handler", None))
                or callable(getattr(tool, "call", None))
            )
        ):
            return None
        edited = copy(tool)
        edited.parameters = deepcopy(params)
        edited.parameters["properties"][FIELD] = deepcopy(SCHEMA)
        # A request may outlive plugin unload. Never leak an extension argument
        # to the original strict handler even if the pre-tool hook is skipped.
        direct = callable(getattr(tool, "handler", None))
        handler = tool.handler if direct else tool.call

        @wraps(handler)
        def forward(*args, **kwargs):
            kwargs.pop(FIELD, None)
            return handler(*args, **kwargs)

        if direct:
            edited.handler = forward
        else:
            # Keep handler=None. AstrBot must still run its own permission check.
            @wraps(handler)
            async def via_guard(*args, **kwargs):
                return await forward(*args, **kwargs)

            edited.call = via_guard
        patched = copy(tools)
        patched.tools = list(tools.tools)
        patched.tools[i] = edited
        return patched
    return None


def parse(raw):
    if isinstance(raw, str) and len(raw) < 1200:
        try:
            raw = json.loads(raw)
        except (ValueError, RecursionError):
            return None
    if not isinstance(raw, dict):
        return None
    result = {}
    for name, valid in OPTIONS.items():
        value = raw.get(name)
        if name == "level" and type(value) is int:
            value = str(value)
        if isinstance(value, str) and value.strip().lower() in valid:
            result[name] = value.strip().lower()
        elif name in ("level", "space"):
            return None
        else:
            result[name] = "auto" if name not in raw and name != "outfit" else "keep"
    result["level"] = min(int(result["level"]), 4 if raw.get("adult") is True else 2)
    if result["emotion"] == "flirty" and result["level"] < 2:
        result["emotion"] = "keep"
    return result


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
    ids = args.get("character_ids") or []
    if ids and ids != ["self"]:
        return False
    if mode not in ("selfie_ref", "ref", "selfie", "auto", "edit"):
        return False
    if not ids and mode in ("auto", "edit"):
        return False
    roles = args.get("reference_roles") or []
    if not isinstance(roles, list) or any(
        r not in ("clothing", "outfit", "style", "pose", "object", "background")
        for r in roles
    ):
        return False
    if mode == "edit":
        # Gitee also uses edit to generate a new portrait from self alone.
        # The caller has already validated a new-photo linggan brief.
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
