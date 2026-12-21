"""Physical constraints and variation for a single photograph."""

import random

from .catalog import ANGLES
from .taxonomy import MIRRORS, OUTDOORS, SCENES, VALUES

SPACES = {
    "outdoor": ("站", "蹲", "手势"),
    "seat": ("坐", "手势"),
    "lounge": ("坐", "卧", "跪", "手势"),
    "room": ("站", "坐", "蹲", "手势"),
    "open": ("站", "坐", "卧", "跪", "蹲", "手势"),
}
FRAMES = {"close": "近景", "half": "半身", "knee": "膝上中景", "full": "全身带环境"}
LAYOUTS = {
    "close": ("居中", "三分法", "局部特写", "留白"),
    "half": ("居中", "三分法", "对角线", "框景", "留白"),
    "knee": ("居中", "三分法", "对角线", "框景", "留白"),
    "full": ("居中", "三分法", "对角线", "环境人像", "框景", "留白"),
}
FOCUS = {
    "近景": ("眼神", "表情"),
    "半身": ("神态", "上身动作"),
    "膝上中景": ("人物轮廓", "姿态线条"),
    "全身带环境": ("环境纵深", "整体姿态", "人物轮廓"),
}


# Do not constrain a subject to the camera's angle merely because the reference
# supports it. A composable facing is a direction to try, never a source label.
def facing_options(req, tags):
    rule = req.rule("facing")
    source = tags.get("facing", [])
    if source:
        if not rule.allows(source):
            return ()
        return tuple(source)
    if rule.mandatory or rule.prefer:
        # No invented turn / look over shoulder. An unlabelled subject can be
        # staged facing the camera, sideways or away from it.
        items = tuple(x for x in ("正面", "侧面", "背面") if rule.allows((x,)))
        return items if rule.mandatory else ("",) + items
    return ("",)


def locations(req, group, tags):
    if req.scene_locked:
        yield "open", ""
        return
    rule = req.rule("scene")
    suggestions = tuple(s for s in SCENES if rule.allows((s,)))
    if not rule.mandatory:
        # When no specific scene is requested the original setting remains
        # available. Prefer scene hints only if useful to the current request.
        suggestions = ("",) + tuple(
            s
            for s in suggestions
            if rule.prefer or rule.exclude or "space" in req.missing
        )
    supports = set(tags.get("support", []))
    for space in req.choices["space"]:
        if group and group not in SPACES[space]:
            continue
        if "床" in supports and space not in ("open", "lounge"):
            continue
        if space == "seat" and group == "坐" and supports and "座面" not in supports:
            continue
        if space == "seat" and "墙面" in supports:
            continue
        for name in suggestions:
            if name:
                spaces, available = SCENES[name]
                if space != "open" and space not in spaces.split():
                    continue
                if (
                    space == "open"
                    and group
                    and not any(group in SPACES[s] for s in spaces.split())
                ):
                    continue
                # Upper-body poses marked 空地 are surface-independent.
                if (
                    supports
                    and not (group == "手势" and supports == {"空地"})
                    and not supports.intersection(available.split())
                ):
                    continue
            if "床" in supports and not name and rule.exclude.intersection({"卧室"}):
                continue
            yield space, name


def location_type(space, name):
    if name:
        return "户外" if name in OUTDOORS else "室内"
    return {"room": "室内", "lounge": "室内", "outdoor": "户外"}.get(space, "通用")


def _filter(req, dimension, options):
    rule = req.rule(dimension)
    return tuple(x for x in options if rule.allows((x,)))


def camera_menu(req, data, key, traits, tags):
    """Feasible combinations; trim before sampling, not after scoring."""
    if req.filters["frame"] == "keep":
        return {"keep": (("",), {"": ("",)})}
    row = data["source"]["poses"].get(key) or data["source"]["depths"].get(key, {})
    supported = {a.get("en") for a in row.get("angles", [])}
    views = [k for k, v in ANGLES.items() if not supported or v in supported]
    if "俯拍" in row.get("zh", ""):
        views = [v for v in views if "俯拍" in v]
    views = _filter(req, "view", views)
    standard = _filter(req, "method", VALUES["method"])
    framing = traits.get("framing", [""])[0]
    menu = {}
    for f in req.choices["frame"]:
        if f == "close" and key and framing != "近景可用":
            continue
        if framing == "全身" and f != "full":
            continue
        layouts = _filter(req, "layout", LAYOUTS[f])
        if not layouts:
            continue
        methods = {}
        for m in standard:
            angles = views
            if m in ("手持自拍", "镜子自拍"):
                if tags.get("hands_used", ["2"])[0] == "2":
                    continue
                if m == "手持自拍" and f not in ("half", "close"):
                    continue
                angles = tuple(v for v in views if v != "侧面平视")
            if angles:
                methods[m] = angles
        if methods:
            menu[f] = (layouts, methods)
    return menu


def can_shoot(menu, space, scene):
    if not menu:
        return False
    if (scene and scene not in MIRRORS) or space == "outdoor":
        return any(set(methods) - {"镜子自拍"} for _, methods in menu.values())
    return True


def choose_camera(req, menu, space, scene, history, batch):
    if "keep" in menu:
        return dict(view="", frame="", composition="", method="", layout="")

    # Compact history penalties keep selection cheap even on a large catalog.
    def penalty(field, value):
        return 1.7 * sum(r.get(field) == value for r in batch) + 0.28 * sum(
            r.get(field) == value for r in history
        )

    candidates = []
    for code, (_layouts, methods) in menu.items():
        frame = FRAMES[code]
        fp = penalty("frame", frame)
        for m, angles in methods.items():
            if m == "镜子自拍" and (
                space == "outdoor" or (scene and scene not in MIRRORS)
            ):
                continue
            mp = 0.55 * penalty("method", m) - req.rule("method").bonus((m,))
            for view in angles:
                vp = penalty("view", view) - req.rule("view").bonus((view,))
                repeated = sum(
                    r.get("view") == view and r.get("frame") == frame for r in batch
                )
                last = sum(
                    r.get("view") == view and r.get("frame") == frame for r in history
                )
                score = fp + mp + vp + 4 * repeated + 1.1 * last + random.random()
                candidates.append((score, code, view, m))
    _, code, view, method = min(candidates)
    frame = FRAMES[code]
    layouts = menu[code][0]
    layout = min(
        layouts,
        key=lambda x: (
            penalty("layout", x) - req.rule("layout").bonus((x,)) + random.random()
        ),
    )
    visual = {
        "居中": "主体居中",
        "三分法": random.choice(("左侧三分", "右侧三分")),
        "对角线": "对角线引导",
        "局部特写": "局部特写",
        "环境人像": "人物与环境呼应",
        "框景": "利用前景框景",
        "留白": "视线方向留白",
    }
    return dict(
        view=view,
        frame=frame,
        layout=layout,
        method=method,
        composition=visual[layout] + "，" + random.choice(FOCUS[frame]),
    )
