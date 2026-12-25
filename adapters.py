"""Known portrait tools. Never dispatch a second tool or inspect reference files."""

import re
from collections import Counter
from dataclasses import dataclass
from types import SimpleNamespace

from astrbot.core.star import star_map

from .review import normalized


@dataclass(frozen=True)
class Adapter:
    label: str
    tool: str
    field: str
    required_properties: tuple[str, ...] = ()

    @property
    def gitee(self):
        return self.tool == "aiimg_generate"

    def draft(self, args):
        value = args.get(self.field, "")
        if not isinstance(value, str):
            return ""
        if self.tool == "shoubanhua_persona_photo":
            # Scene matching remains the job of the original plugin.
            scene = args.get("scene_hint", "")
            if not isinstance(scene, str):
                return ""
            return "\n".join(x.strip() for x in (scene, value) if x.strip())
        if self.gitee and not value.strip() and isinstance(args.get("reason"), str):
            # Gitee 5.7.11 also accepts reason when prompt was omitted.
            return args["reason"].strip()
        return value.strip()

    def new_text(self, args, body):
        """Remove verbatim echoes before measuring or joining a supplement."""
        if self.gitee:
            return body
        parts = [self.draft(args), args.get(self.field, "")]
        if self == FIGURE:
            parts.append(args.get("scene_hint", ""))
        separators = " \n\r\t，。；：？！,.;:!?"
        for part in dict.fromkeys(parts):
            part = part.strip()
            stem = part.rstrip(separators)
            if not stem:
                continue
            if normalized(body).rstrip(separators) == normalized(stem):
                return ""
            # Strip a whole repeated instruction, not a word appearing inside
            # another phrase. This also handles a two-character action such
            # as "自拍" followed by a comma and an actual camera detail.
            while body.startswith(stem):
                tail = body[len(stem) :]
                if tail and tail[0] not in separators:
                    break
                body = tail.lstrip(separators)
            if len(stem) >= 4 and normalized(stem) in normalized(body):
                # A copy buried in a sentence is ambiguous. Keep the native
                # instruction rather than cutting potentially negated text.
                return ""
        return body.strip()

    def changes(self, args, prompt, look):
        if self.gitee:
            result = {"prompt": prompt}
            if (
                look
                and args.get("character_ids") == ["self"]
                and not any(x.strip() for x in args.get("character_outfits") or [])
            ):
                result["character_outfits"] = [look]
            return result
        # Selfie Image routes on the original action. Never drop its mode words,
        # camera instructions, style IDs or negative constraints.
        original = args.get(self.field, "")
        extra = self.new_text(args, prompt)
        if not extra:
            return {}
        prompt = original + "\n" + extra if original else extra
        if len(prompt) > 4000:
            return {}
        return {self.field: prompt}

    def confirmed(self, result):
        """Require an explicit success signal. An empty task result proves nothing."""
        if not result or getattr(result, "isError", False):
            return False
        for part in getattr(result, "content", None) or []:
            text = getattr(part, "text", "")
            if not isinstance(text, str):
                continue
            text = text.strip()
            if self in (OMNI, OMNI_X):
                if re.fullmatch(
                    r"系统提示：已成功生成并下发了\s*[1-9]\d*\s*张图。", text
                ):
                    return True
            elif self in (SELFIE_IMAGE, FIGURE):
                if text.startswith("[TOOL_SUCCESS] 照片已经发给用户"):
                    return True
                if self == SELFIE_IMAGE and text.startswith(
                    "[TOOL_SUCCESS] 图片已发送。"
                ):
                    return True
            elif self == PURE and text.startswith(
                "Selfie generated and sent successfully."
            ):
                return True
        return False


GITEE = Adapter(
    "Gitee AI Image",
    "aiimg_generate",
    "prompt",
    ("mode", "character_ids", "reference_image_ids"),
)
OMNI = Adapter(
    "万象画卷", "generate_selfie", "action", ("count", "refs", "return_result")
)
OMNI_X = Adapter(
    "万象绘卷 X", "generate_selfie", "action", ("count", "refs", "return_result")
)
SELFIE_IMAGE = Adapter(
    "Selfie Image", "generate_selfie", "action", ("count", "ack_message")
)
FIGURE = Adapter(
    "手办化", "shoubanhua_persona_photo", "extra_request", ("count", "scene_hint")
)
FREE = Adapter("Free Image", "send_selfie", "action", ("count", "style_id"))
PURE = Adapter("Pure Selfie", "generate_selfie", "prompt")

BY_PLUGIN = {
    "astrbot_plugin_gitee_aiimg": GITEE,
    "astrbot_plugin_omnidraw": OMNI,
    "astrbot_plugin_omnidraw_x": OMNI_X,
    "astrbot_plugin_selfie_image": SELFIE_IMAGE,
    "astrbot_plugin_shoubanhua": FIGURE,
    "astrbot_plugin_shoubanhua_x": FIGURE,
    "astrbot_plugin_free_image": FREE,
    "astrbot_plugin_pure_selfie": PURE,
}
TOOL_NAMES = {adapter.tool for adapter in BY_PLUGIN.values()}


def identify(tool):
    """Match AstrBot's original plugin binding, including its permission proxy."""
    if not getattr(tool, "active", True) or getattr(tool, "name", "") not in TOOL_NAMES:
        return None
    path = getattr(tool, "handler_module_path", None)
    if not path:
        return None
    metadata = star_map.get(path)
    if metadata is None or not getattr(metadata, "activated", True):
        return None
    adapter = BY_PLUGIN.get(getattr(metadata, "name", ""))
    if adapter is None or adapter.tool != tool.name:
        return None
    params = getattr(tool, "parameters", None)
    props = params.get("properties") if isinstance(params, dict) else None
    if not isinstance(props, dict) or not all(
        key in props for key in (adapter.field, *adapter.required_properties)
    ):
        return None
    descriptor = props[adapter.field]
    if not isinstance(descriptor, dict) or descriptor.get("type") != "string":
        return None
    return adapter


def duplicates(tools):
    names = Counter(tool.name for tool in tools if getattr(tool, "active", True))
    return {name for name in TOOL_NAMES if names[name] > 1}


async def permitted(tool, event):
    """Preflight only. The original executor still owns the actual permission check."""
    if getattr(tool, "handler", None) is not None:
        return True
    ctx = SimpleNamespace(context=SimpleNamespace(event=event))
    check = getattr(tool, "check_permission", None)
    if callable(check):
        return await check(ctx) is None
    # 4.28.2 only exposes this operation on the permission proxy's manager.
    check = getattr(getattr(tool, "_mgr", None), "_check_tool_permission", None)
    return callable(check) and await check(tool.name, ctx) is None


def single_request(args):
    """Only single, static requests. Never parse a provider-specific passthrough."""
    for key in ("count", "n", "num_images", "batch_size"):
        value = args.get(key, 1)
        if type(value) not in (int, float, str) or (value != 1 and value != "1"):
            return False
    for key in ("use_gif", "return_result", "is_video"):
        flag = args.get(key, False)
        if flag is not False and flag not in ("false", "False", "0"):
            return False
    return not any(
        args.get(k)
        for k in ("extra_params", "refs", "images", "references", "video", "mask")
    )


def mentions_other(parts, event):
    for part in parts:
        if type(part).__name__ in ("At", "AtAll"):
            if str(getattr(part, "qq", "")) != str(event.get_self_id()):
                return True
    return False
