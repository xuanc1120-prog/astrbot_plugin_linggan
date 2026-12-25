"""Validate each field independently and resolve model choices and local limits."""

import json
from dataclasses import dataclass, field

from .taxonomy import DIMENSIONS, PARENT, VALUES

STRENGTHS = {
    "light": ("轻度润色", "150～250", "沿用原叙述和拍法，补足一处影响画面成立的细节。"),
    "deep": ("深度优化", "280～420", "重排画面重心，串联动作落点、机位与光线的作用。"),
    "creative": (
        "创意重构",
        "400～600",
        "从不同于近期照片的瞬间重新构思，优先尝试新的镜头位置、姿态轮廓和用光关系。",
    ),
}
DEFAULT_STRENGTH = "creative"


def strength(config):
    value = config.get("creative_strength")
    return value if isinstance(value, str) and value in STRENGTHS else DEFAULT_STRENGTH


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

LABELS = {
    "level": ("拍摄等级", ("1 · 日常", "2 · 甜蜜", "3 · 轻性感", "4 · 大胆")),
    "space": ("拍摄空间", ("室内", "座椅", "可卧区域", "户外", "不限空间")),
    "pose": ("基本姿势", ("站", "坐", "卧", "跪", "蹲", "手势")),
    "frame": ("景别", ("近景特写", "半身", "膝上中景", "全身带环境")),
    "emotion": (
        "表情",
        (
            "开心",
            "害羞",
            "高冷",
            "俏皮",
            "困倦",
            "撩人",
            "生气",
            "悲伤",
            "困惑",
            "害怕",
            "厌恶",
            "惊讶",
        ),
    ),
    "light": ("光影时段", ("依当前时段", "日间", "夜间")),
    "outfit": ("备选穿搭", ("保留原穿搭", "自由搭配", "四季日常", "派对礼服", "泳装")),
}
BASIC = {
    k: tuple(
        v
        for v in vs
        if v not in {"auto", "keep"}
        or (k, v) in {("light", "auto"), ("outfit", "keep")}
    )
    for k, vs in OPTIONS.items()
}
DISPLAY = {
    k: dict(zip(BASIC[k], labels, strict=True)) for k, (_, labels) in LABELS.items()
}


def unique(pairs):
    """Reject ambiguous JSON, including repeated adult flags."""
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate keys")
    return obj


def _block(raw):
    if raw is None:
        # An entirely omitted linggan block is normal in automatic mode.
        raw = {}
    if isinstance(raw, str) and len(raw) <= 4096:
        try:
            raw = json.loads(raw, object_pairs_hook=unique)
        except (ValueError, RecursionError):
            return False
    return raw if isinstance(raw, dict) else False


def decode_options(raw):
    """The second result is None only for an omitted confirmation."""
    raw = _block(raw)
    if not isinstance(raw, dict):
        return {}, False, {}
    known = {}
    for key, values in OPTIONS.items():
        x = raw.get(key)
        if key == "level" and type(x) is int:
            x = str(x)
        if isinstance(x, str) and x.strip().lower() in values:
            known[key] = x.strip().lower()
    detail = raw.get("detail")
    specified = {}
    if isinstance(detail, dict):
        for k, vs in VALUES.items():
            x = detail.get(k)
            if isinstance(x, str) and x.strip() in vs:
                specified[k] = x.strip()
    # False, null, numbers and strings cannot be replaced by a local default.
    adult = (raw["adult"] is True) if "adult" in raw else None
    return known, adult, specified


@dataclass
class Rule:
    prefer: set = field(default_factory=set)
    require: set = field(default_factory=set)
    exclude: set = field(default_factory=set)
    exact: str = ""

    def allows(self, labels):
        return (
            not self.exclude.intersection(labels)
            and (not self.require or bool(self.require.intersection(labels)))
            and (not self.exact or self.exact in labels)
        )

    @property
    def mandatory(self):
        return bool(self.exact or self.require)

    def bonus(self, labels):
        return 2.6 if self.prefer.intersection(labels) else 0.0


EMPTY = Rule()


def _excerpt(value, size):
    return (
        isinstance(value, str)
        and 1 <= len(value) <= size
        and bool(value.strip())
        and not any(mark in value for mark in ("\x00", "{{", "}}", "[[LG"))
    )


@dataclass
class Request:
    filters: dict
    choices: dict
    rules: dict
    source: str
    missing: tuple
    offer_only: bool
    notes: list = field(default_factory=list)
    scene_locked: bool = False
    adult_confirmed: bool = False
    preserve: tuple = ()
    edit_span: str = ""
    invalid_constraints: bool = False

    def read_constraints(self, block):
        """Optional verbatim excerpts only. An invalid lock must never become auto."""
        if not isinstance(block, dict):
            return
        fixed = block.get("preserve", [])
        span = block.get("edit_span", "")
        if (
            not isinstance(fixed, list)
            or len(fixed) > 6
            or not all(_excerpt(x, 100) for x in fixed)
            or ("edit_span" in block and not _excerpt(span, 160))
        ):
            self.invalid_constraints = True
            self.note("保留片段或局部范围无效，保留原稿")
            return
        self.preserve = tuple(dict.fromkeys(fixed))
        self.edit_span = span
        if self.source.startswith("自动随机") and (fixed or span):
            self.source = self.source.replace("自动随机", "按项补齐", 1)

    def accepts_draft(self, draft):
        if self.invalid_constraints or any(s not in draft for s in self.preserve):
            return False
        return not self.edit_span or draft.count(self.edit_span) == 1

    def rule(self, key):
        return self.rules.get(key, EMPTY)

    def note(self, message):
        if message not in self.notes:
            self.notes.append(message)

    def lock(self, values):
        """Native image / clothing constraints are stronger than any preference."""
        for k, value in values.items():
            if value == "keep":
                self.choices[k] = ("keep",)
                if k == "outfit":
                    self.offer_only = False
                for name, parent in PARENT.items():
                    if parent == k:
                        self.rules.pop(name, None)
        self.filters = values

    def lock_scene(self):
        self.scene_locked = True
        self.rules.pop("scene", None)
        self.choices["space"] = ("open",)
        self.filters["space"] = "open"

    @property
    def close_only(self):
        return self.choices["frame"] == ("close",)

    @property
    def blocked(self):
        return self.invalid_constraints or not all(self.choices.values())

    def packet(self):
        """Only short, resolved conditions; never include the full taxonomy."""
        details = {k: r.exact for k, r in self.rules.items() if r.exact}
        return {
            **self.filters,
            "allowed_levels": [int(n) for n in self.choices["level"]],
            **(
                {"adult": True}
                if self.adult_confirmed and self.filters["level"] >= 3
                else {}
            ),
            "suggest_only": self.offer_only,
            "filled_locally": list(self.missing),
            "source": self.source.split(" · ", 1)[0],
            "open_dimensions": [
                k
                for k in ("pose", "frame", "emotion", "light")
                if self.filters[k] != "keep"
            ],
            **({"preserve": list(self.preserve)} if self.preserve else {}),
            **({"edit_span": self.edit_span} if self.edit_span else {}),
            **({"keep_background": True} if self.scene_locked else {}),
            **({"detail": details} if details else {}),
        }


def _allowed(section, key):
    raw = section.get(key)
    if not isinstance(raw, (tuple, list)):
        return ()
    valid = BASIC[key]
    names = DISPLAY[key]
    return tuple(
        x
        for x in valid
        if x in raw
        or names[x] in raw
        or (key == "level" and any(type(n) is int and str(n) == x for n in raw))
    )


def _advanced(raw, detail, given, always, notes):
    rules = {}
    for item in raw if isinstance(raw, list) else []:
        if not isinstance(item, dict):
            continue
        k = item.get("__template_key") or item.get("template")
        if not isinstance(k, str) or k not in VALUES or (not always and k in detail):
            continue
        if given.get(PARENT[k]) == "keep":
            continue
        rule = rules.setdefault(k, Rule())
        for fieldname in ("prefer", "require", "exclude"):
            values = item.get(fieldname)
            if isinstance(values, list):
                getattr(rule, fieldname).update(
                    x for x in values if isinstance(x, str) and x in VALUES[k]
                )
    for key, value in detail.items():
        if given.get(PARENT[key]) != "keep":
            rules.setdefault(key, Rule()).exact = value
    for k, r in rules.items():
        if (r.require | r.prefer).intersection(r.exclude) or r.exact in r.exclude:
            notes.append(DIMENSIONS[k][0] + "条件有冲突，排除优先")
    return rules


def level_cap(config):
    try:
        return max(1, min(4, int(config.get("max_level", 2))))
    except (ValueError, TypeError, OverflowError):
        return 2


def admin_confirmation(config):
    return config.get("confirm_adult_clothed") is True


def prepare(raw, config, *, preview=False):
    block = _block(raw)
    given, adult, detail = decode_options(block)
    auto = config.get("force_selfie") is True or preview
    if not auto and not {"level", "space"} <= given.keys():
        return None
    section = config.get("random_preferences", {})
    section = section if isinstance(section, dict) else {}
    always = section.get("scope") == "always"
    notes = []
    from_admin = adult is None and admin_confirmation(config)
    confirmed = adult is True or from_admin
    if adult is False and admin_confirmation(config):
        notes.append("本次确认被否定或参数无效，未使用管理员确认，最高 2 级")
    cap = min(level_cap(config), 4 if confirmed else 2)
    if "level" in given and int(given["level"]) > cap:
        given["level"] = str(cap)
        notes.append("已按成年条件和管理员上限限制等级")
    missing = tuple(k for k in OPTIONS if k not in given)
    choices = {}
    for k in OPTIONS:
        value = given.get(k)
        fixed = value is not None and value != "auto"
        values = _allowed(section, k)
        if k == "space" and "open" in values:
            # In the dashboard, "不限空间" is the union of all valid spaces.
            values = ()
        if value == "keep":
            choices[k] = ("keep",)
        elif k == "space" and value == "open" and always and values:
            choices[k] = values
        elif fixed:
            if always and values and value not in values:
                choices[k] = ()
                notes.append(LABELS[k][0] + "与固定范围冲突，保留原要求")
            else:
                choices[k] = (value,)
        elif values:
            choices[k] = values
        elif k == "light":
            choices[k] = ("auto",)
        elif k == "outfit":
            # The optimiser may see outfit suggestions even when the model
            # forgot this field. Routine looks get a season bonus. Category
            # preferences and explicit keep take precedence over this pool.
            choices[k] = ("daily", "party", "swim") if auto else ("keep",)
        else:
            choices[k] = BASIC[k]
    choices["level"] = tuple(n for n in choices["level"] if int(n) <= cap)
    if not choices["level"]:
        notes.append("没有符合等级上限和成年条件的候选")
    high = max(map(int, choices["level"]), default=1)
    if high < 2:
        choices["emotion"] = tuple(v for v in choices["emotion"] if v != "flirty")
        if not choices["emotion"] and given.get("emotion") == "flirty":
            choices["emotion"] = ("keep",)
            notes.append("日常等级不选撩人表情，保留原表情")
        elif not choices["emotion"]:
            notes.append("表情范围与等级冲突")
    filters = {k: given.get(k, "auto") for k in OPTIONS}
    filters.update(level=high, space=given.get("space", "open"))
    if choices["emotion"] == ("keep",):
        filters["emotion"] = "keep"
    # An omitted request can make new outfits available to the optimiser; it
    # never counts as permission to replace today's look.
    offer_only = "outfit" not in given
    if choices["outfit"] == ("keep",):
        filters["outfit"] = "keep"
        offer_only = False
    rules = _advanced(config.get("advanced_preferences"), detail, given, always, notes)
    source = (
        "自动随机"
        if not given and not detail
        else "按项补齐"
        if missing
        else "模型传参"
    )
    if from_admin:
        source += " · 管理员确认成年且着装"
    req = Request(
        filters,
        choices,
        rules,
        source,
        missing,
        offer_only,
        notes,
        adult_confirmed=confirmed,
    )
    req.read_constraints(block)
    if req.edit_span or (
        req.offer_only
        and (
            req.close_only
            or all(filters[k] == "keep" for k in ("pose", "frame", "emotion", "light"))
        )
    ):
        filters["outfit"] = "keep"
    if req.close_only:
        req.note("特写只写入镜部分，跳过全身穿搭模板")
    req.lock(filters)
    return req
