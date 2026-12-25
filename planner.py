"""Pure, local suggestions. The chat model remains free to adapt the details."""

import random
import re
from collections import Counter, deque
from functools import lru_cache

from .accessories import compatible
from .camera import (
    camera_menu,
    can_shoot,
    choose_camera,
    facing_options,
    location_type,
    locations,
)
from .features import library
from .preferences import Request, prepare
from .selection import accent, diverse
from .taxonomy import VALUES

STYLE_TAGS = {
    "学院": "衬衫 衬衣 百褶 乐福 马甲",
    "街头": "夹克 休闲 牛仔 运动鞋 卫衣",
    "淑女": "裙 荷叶边 雪纺 蝴蝶结",
    "中性": "皮夹克 长裤 西装 灰色 靴子",
    "居家": "开衫 背心 毛衣 宽松 短裤",
    "约会": "丝绒 缎面 连衣裙 项链 高跟鞋",
    "运动": "运动鞋 卫衣 短裤 牛仔裤",
    "森女": "开衫 棕色 长裙 灯芯绒 绿色",
    "法式": "丝巾 长裙 波点 衬衫 贝雷帽",
    "韩系": "粉色 短裙 蝴蝶结 开衫",
    "甜酷": "皮质 短裙 夹克 靴子 银色",
    "民族": "流苏 长裙 印花 碎花 披肩",
    "暗黑": "黑色 蕾丝 皮质 靴子",
    "校园": "百褶 衬衣 领结 乐福 短裙",
    "大胆": "皮质 吊带 短款 缎面 靴子",
    "复古": "麂皮 贝雷帽 格纹 丝绒 灯芯绒",
    "极简": "灰色 白色 黑色 衬衫 长裤",
}
GARMENTS = "针织 开衫 连衣裙 牛仔 长裤 短裤 百褶 夹克 卫衣 短裙 长裙 丝绒 灯芯绒 毛衣 大衣 衬衫 皮质 贝雷帽 丝巾 运动鞋 蕾丝 吊带".split()
ACTION_PATTERNS = {
    "回眸": r"回眸|回头|over (?:her |the )?shoulder|looking back",
    "托腮": r"托腮|托下巴|下巴搁|chin.{0,20}(hand|palm)|prop.{0,10}chin",
    "伸展": r"伸懒腰|上伸|举过头|stretch|arms? above|arms? overhead",
    "理发": r"撩发|抚发|抚头发|别到耳后|tuck.{0,15}hair|hair behind|through.{0,8}hair",
    "比心": r"比心|指尖心|finger heart|heart.{0,8}hands",
    "抱膝": r"抱膝|抱腿|抱单膝|hug.{0,12}knee",
    "叉腰": r"叉腰|hands? on.{0,6}hips?",
    "撑身": r"手撑|后撑|撑地|支撑|leaning back|propped up",
    "捧脸": r"捧脸|贴脸|贴脸颊|cupping.{0,8}(cheek|face)",
    "扭身": r"扭身|扭腰|扭转|twist",
    "扶头": r"手抱头|放后脑|放后颈|behind.{0,6}head",
}


def match_tag(text, patterns):
    return next((k for k, p in patterns.items() if re.search(p, text, re.I)), "")


class Rotation:
    """Last five candidate batches, separate from accepted image history."""

    def __init__(self):
        self.batches = deque(maxlen=5)
        self.last_details = []

    def remember(self, shots, looks):
        poses = {s["id"] for s in shots if s["id"]}
        clothes = {code for code, _ in looks}
        self.last_details = [
            {
                k: s.get(k, "")
                for k in (
                    "view",
                    "frame",
                    "composition",
                    "face_id",
                    "light_id",
                    "method",
                    "layout",
                    "place",
                    "facing",
                    "level",
                    "atmosphere",
                )
            }
            for s in shots
        ]
        if poses or clothes:
            self.batches.append((poses, clothes))

    def recency(self, column):
        # 0 = unseen. For a small pool, reuse the oldest batch first.
        return {
            code: i for i, batch in enumerate(self.batches, 1) for code in batch[column]
        }


def photo_outfits(data, ranked, shown, recent, count):
    lib = library(data)
    tags = lib.tags["costumes"]
    ages = shown.recency(1)
    ages.update({k: 6 for k in recent if k})
    source = data["source"]["costumes"]
    # Treat identical prompts under two different IDs as the same look.
    text_age = {}
    for k, age in ages.items():
        if k in source:
            desc = source[k]["zh"]
            text_age[desc] = max(text_age.get(desc, 0), age)
    pool, partial = [], []
    for score, code, desc, _ in ranked:
        ages[code] = max(ages.get(code, 0), text_age.get(desc, 0))
        shape = tags[code]["shape"][0]
        if shape in ("上下装", "连体"):
            pool.append((score, code, desc))
        elif shape in ("仅下装", "仅上装", "外搭"):
            partial.append((score, code, desc))
    # Do not displace a complete look with a fragment, even on a high MMR score.
    unique = {row[-1] for row in pool}
    if len(unique) < count:
        for row in sorted(partial, key=lambda x: (ages[x[1]], -x[0])):
            if row[-1] not in unique:
                pool.append(row)
                unique.add(row[-1])
                if len(unique) >= count:
                    break
    prev = sorted(shown.batches[-1][1]) if shown.batches else []
    chosen = diverse(
        pool,
        lib.masks["costumes"],
        count,
        ages,
        prev,
        list(recent)[-4:],
        words=lib.words,
    )
    return [(k, t) for _, k, t in chosen]


def choose_outfits(
    data,
    style,
    month,
    history,
    count=4,
    *,
    mature=False,
    lingerie=True,
    recent=(),
    category_only=None,
    required=(),
    shown=None,
):
    season = "冬春夏秋"[month % 12 // 3] + "季"
    tags = [
        tag
        for name, words in STYLE_TAGS.items()
        if name in style
        for tag in words.split()
    ]
    used = Counter(k for s in history for k in GARMENTS if k in s)
    other = (
        "泳装"
        if "泳" in style
        else "派对礼服"
        if re.search("晚宴|礼服", style)
        else None
    )
    ranked = []
    for code, category, desc in data["clothes"]:
        if category_only and category != category_only:
            continue
        if clothing_level(data, code) > (
            4 if mature and lingerie else 3 if mature else 1
        ):
            continue
        if category == "内衣" and not lingerie:
            continue
        if category in {"内衣", "性感"}:
            if not mature or (other is not None and "内衣" not in style):
                continue
            if "内衣" in style and category != "内衣":
                continue
        elif mature and "内衣" in style:
            continue
        if category in {"泳装", "派对礼服"} and category != other:
            continue
        if not compatible(desc, required):
            continue
        elements = {k for k in GARMENTS if k in desc}
        if shown is not None:
            # Photo suggestions have their own ranking. Daily schedule stays unchanged.
            score = random.random() * 2.3 + (category == season) * 1.3
            score += min(3, sum(t in desc for t in tags)) * 0.65
            if category in {"内衣", "性感"}:
                score += 9
            score -= min(2, sum(used[t] for t in elements) * 0.25)
            ranked.append((score, code, desc, elements))
            continue
        score = (
            random.random() * 3 + (category == season) * 2.5 + (category == other) * 6
        )
        score += min(3, sum(t in desc for t in tags)) * 1.6
        if category in {"内衣", "性感"}:
            score += 9
        score -= sum(min(used[t], 4) for t in elements) * 0.85
        score -= 20 * (code in recent)
        ranked.append((score, code, desc, elements))
    if shown is not None:
        return photo_outfits(data, ranked, shown, recent, count)
    chosen, seen = [], set()
    for _, code, desc, elements in sorted(ranked, reverse=True):
        if elements and elements <= seen or any(desc == s for _, s in chosen):
            continue
        chosen.append((code, desc))
        seen.update(elements)
        if len(chosen) == count:
            break
    for _, code, desc, _ in sorted(ranked, reverse=True):
        if len(chosen) >= count:
            break
        if all(d != desc for _, d in chosen):
            chosen.append((code, desc))
    return chosen


POSES = {
    "stand": "站",
    "sit": "坐",
    "lie": "卧",
    "kneel": "跪",
    "squat": "蹲",
    "gesture": "手势",
}
EMOTIONS = {
    "joy": "开心 大笑",
    "shy": "害羞",
    "playful": "搞怪 得意",
    "sleepy": "疲惫",
    "cool": "严肃 得意",
    "flirty": "撩人 害羞",
    "angry": "愤怒",
    "sad": "悲伤",
    "confused": "困惑",
    "scared": "恐惧",
    "disgust": "厌恶",
    "surprise": "惊讶",
}
WINDOWS = {
    (4, 7): "黎明前蓝调 日出侧光",
    (6, 12): "上午斜光",
    (11, 14): "正午顶光",
    (13, 18): "午后侧光",
    (16, 19): "黄金时刻逆光 日落余晖",
    (17, 20): "蓝调时刻 室内外混合光",
    (19, 5): "月光",
    (
        6,
        19,
    ): "暗室门口光 阴天漫射 暴雨前 北窗柔光 窗口直射光斑 百叶窗条纹光 纱帘柔光 天窗顶光 建筑阴影下 树荫斑驳光 雪地反光 水面反光 隧道口逆光 逆光 丁达尔光束 雾中逆光 窗格投影 树叶投影",
    (17, 6): "台灯暖光 烛光 篝火 霓虹灯 路灯 串灯 车灯 舞台追光 彩色舞厅点光",
}
HOURS = {light: span for span, words in WINDOWS.items() for light in words.split()}


def allowed_light(name, hour):
    start, end = HOURS.get(name, (0, 24))
    return start <= hour < end if start < end else (hour >= start or hour < end)


def _request(opt):
    if isinstance(opt, Request):
        return opt
    return prepare(opt, {"max_level": 4}, preview=True)


def _prefer_one(items, rule, batch, field):
    return max(
        items,
        key=lambda x: (
            5 * (x == rule.exact)
            + 4 * (x in rule.require)
            + rule.bonus((x,))
            + random.random()
            - 0.65 * sum(row.get(field) == x for row in batch)
        ),
        default="",
    )


def _faces(data, req, level, mood, gaze):
    if req.filters["emotion"] == "keep":
        return [("", "")], {}
    gaze_rule = req.rule("gaze")
    atmosphere = req.rule("atmosphere")
    allowed = {
        cat
        for key in req.choices["emotion"]
        if key != "flirty" or level >= 2
        for cat in EMOTIONS[key].split()
    }
    if re.search("慵懒|困|刚醒", mood):
        common = ("疲惫", "害羞", "开心")
    elif re.search("冷艳|高级|酷|神秘", mood):
        common = ("严肃", "得意")
    elif level >= 3:
        common = ("撩人", "害羞", "得意")
    else:
        common = ("开心", "大笑", "害羞", "得意", "搞怪")
    rows, weights = [], {}
    for cat, label, key in data["faces"]:
        if cat not in allowed or (level < 2 and cat == "撩人"):
            continue
        tags = data.semantic["expressions"][key]
        look = tags.get("gaze", ())
        # Source gaze is part of the pose, not a free camera direction.
        if gaze and look and not set(gaze).intersection(look):
            continue
        if not gaze_rule.allows((*gaze, *look)) or atmosphere.exclude.intersection(
            tags.get("atmosphere", ())
        ):
            continue
        rows.append((label, key))
        weights[key] = gaze_rule.bonus(look) + atmosphere.bonus(
            tags.get("atmosphere", ())
        )
        if req.filters["emotion"] == "auto" and len(allowed) > 4:
            weights[key] += 1.5 * (cat in common)
    return rows, weights


def _lights(data, req, hour, place):
    if req.filters["light"] == "keep":
        return [("", "")], {}
    lighting = req.rule("lighting")
    atmosphere = req.rule("atmosphere")
    choices = req.choices["light"]
    rows, weights = [], {}
    for name, key in data["lights"]:
        tags = data.semantic["lights"][key]
        if not lighting.allows(
            tags.get("lighting", ())
        ) or atmosphere.exclude.intersection(tags.get("atmosphere", ())):
            continue
        fit = tags.get("fit", ("通用",))
        if place != "通用" and place not in fit and "通用" not in fit:
            continue
        period = tags.get("period", ())

        def fits(value, name=name, period=period):
            if value == "auto":
                return allowed_light(name, hour) and (
                    not period
                    or "通用" in period
                    or ("白天" if 5 <= hour < 19 else "夜晚") in period
                )
            if period:
                return (
                    "通用" in period or ("白天" if value == "day" else "夜晚") in period
                )
            return allowed_light(name, 13 if value == "day" else 21)

        if not any(map(fits, choices)):
            continue
        rows.append((name, key))
        weights[key] = lighting.bonus(tags.get("lighting", ())) + atmosphere.bonus(
            tags.get("atmosphere", ())
        )
        if "通用" not in fit:
            weights[key] += 0.45
    return rows, weights


def _tones(data, kind, rows):
    return {
        tone
        for _, key in rows[0]
        for tone in data.semantic[kind].get(key, {}).get("atmosphere", ())
    }


def plans(data, opt, mood, history, hour, count=6, *, shown=None):
    """Filter each physical component before MMR. Never relax a hard constraint."""
    req = _request(opt)
    if req.blocked:
        return []
    shown = shown or Rotation()
    lib = library(data)
    visual = history[-6:] + shown.last_details
    ages = shown.recency(0)
    recent_ids = {s["id"] for s in history if s.get("id")}
    repeats = {s["pose"] for s in history if s.get("pose")}
    previous = sorted(shown.batches[-1][0]) if shown.batches else []
    levels = tuple(map(int, req.choices["level"]))
    mature = set(data["mature"])
    keep = req.filters["pose"] == "keep"
    groups = {POSES[k] for k in req.choices["pose"] if k in POSES}
    atmosphere = req.rule("atmosphere")
    hand = req.rule("hand")
    posture = req.rule("posture")
    facing = req.rule("facing")
    scene = req.rule("scene")
    ranked, full_only, choices = [], set(), {}

    @lru_cache(None)
    def expressions(level, gaze):
        items = _faces(data, req, level, mood, gaze)
        return items, _tones(data, "expressions", items)

    @lru_cache(None)
    def lights(where):
        items = _lights(data, req, hour, where)
        return items, _tones(data, "lights", items)

    @lru_cache(None)
    def settings(group, support):
        return tuple(locations(req, group, {"support": support}))

    @lru_cache(None)
    def tones(source, level, gaze, where):
        possible = set(source) | expressions(level, gaze)[1] | lights(where)[1]
        if level < 3:
            possible.discard("性感")
        return tuple(
            x for x in VALUES["atmosphere"] if x in possible and atmosphere.allows((x,))
        )

    rows = [("", "", "")] if keep else data["poses"]
    for key, _, label in rows:
        traits = lib.tags["poses"].get(key, {})
        group = traits.get("base", [""])[0]
        if not keep and group not in groups:
            continue
        minimum = 1 if key not in mature else 3 if key in data["soft"] else 4
        if minimum > max(levels):
            continue
        tags = data.semantic["poses"].get(key, {})
        shape = tags.get("posture", ())
        hands = tags.get("hand", ())
        tone = tuple(tags.get("atmosphere", ()))
        gaze = tuple(tags.get("gaze", ()))
        # Some movement descriptions themselves demand an eye direction or
        # a wink. Keeping the face must also keep these out of a new draft.
        if req.filters["emotion"] == "keep" and gaze:
            continue
        if (
            not posture.allows(shape)
            or not hand.allows(hands)
            or atmosphere.exclude.intersection(tone)
        ):
            continue
        directions = facing_options(req, tags)
        if not directions or req.rule("gaze").exclude.intersection(gaze):
            continue
        menu = camera_menu(req, data, key, traits, tags)
        if not menu:
            continue
        sites = [
            (s, n, location_type(s, n))
            for s, n in settings(group, tuple(tags.get("support", ())))
            if can_shoot(menu, s, n)
        ]
        feasible = {}
        for level in levels:
            if level < minimum or not expressions(level, gaze)[0][0]:
                continue
            viable = [
                (s, n, wh)
                for s, n, wh in sites
                if lights(wh)[0][0]
                and (not atmosphere.mandatory or tones(tone, level, gaze, wh))
            ]
            if viable:
                feasible[level] = viable
        if not feasible:
            continue
        choices[key] = (feasible, directions, menu, gaze, tone)
        if traits.get("framing") == ["全身"] and len(req.choices["frame"]) > 1:
            full_only.add(key)
        if key in recent_ids or label in repeats:
            ages[key] = 6
        score = random.random() * 2.2 + hand.bonus(hands) + posture.bonus(shape)
        score += facing.bonus(directions) + atmosphere.bonus(tone)
        score += max((scene.bonus((n,)) for _, n, _ in sites), default=0)
        if min(levels) >= 3 and key in mature:
            score += 6 + 0.9 * (minimum == 4)
        if re.search("活力|俏皮|运动", mood) and set(tone).intersection(
            ("活泼", "俏皮")
        ):
            score += 1.0
        ranked.append((score, key, group, match_tag(label, ACTION_PATTERNS), label))
    if keep:
        chosen = ranked * count
    else:
        chosen = diverse(
            ranked,
            lib.masks["poses"],
            count,
            ages,
            previous,
            [h["id"] for h in history[-5:] if h.get("id")],
            full_only=full_only,
        )
    selected = []
    signatures = set()
    for _, key, group, action, label in chosen:
        feasible, directions, menu, gaze, pose_tones = choices[key]
        level = min(
            feasible,
            key=lambda value: (
                sum(s["level"] == value for s in selected) + random.random()
            ),
        )

        def site_score(item):
            space, name, _where = item
            value = random.random() + scene.bonus((name,))
            if name:
                value -= 1.1 * sum(s["place"] == name for s in selected)
                value -= 0.16 * sum(s.get("place") == name for s in visual)
            else:
                value -= 0.25
            return value - 0.65 * sum(s["scene"] == space for s in selected)

        space, place, where = max(feasible[level], key=site_score)
        direction = _prefer_one(directions, facing, selected, "facing")
        framing = choose_camera(req, menu, space, place, visual, selected)
        faces = expressions(level, gaze)[0]
        light_options = lights(where)[0]
        # Bind any required scene mood to at least one selected source record.
        target = (
            _prefer_one(
                tones(pose_tones, level, gaze, where),
                atmosphere,
                selected,
                "atmosphere",
            )
            if atmosphere.mandatory or atmosphere.prefer
            else ""
        )

        def pick(items, kind, field, match=False, target=target):
            pool, weights = items
            if match:
                pool = [
                    (t, k)
                    for t, k in pool
                    if target in data.semantic[kind].get(k, {}).get("atmosphere", ())
                ]
            return accent(
                pool,
                lib.masks[kind],
                [h.get(field) for h in visual],
                [h.get(field) for h in selected],
                weights,
            )

        need = bool(target and target not in pose_tones)
        by_face = need and target in expressions(level, gaze)[1]
        face, face_id = pick(faces, "expressions", "face_id", by_face)
        light, light_id = pick(
            light_options, "lights", "light_id", need and not by_face
        )
        face_tags = data.semantic["expressions"].get(face_id, {})
        light_tags = data.semantic["lights"].get(light_id, {})
        look = _prefer_one(
            tuple(dict.fromkeys((*gaze, *face_tags.get("gaze", ())))),
            req.rule("gaze"),
            selected,
            "gaze",
        )
        if not target:
            matches = Counter(
                [
                    *pose_tones,
                    *face_tags.get("atmosphere", ()),
                    *light_tags.get("atmosphere", ()),
                ]
            )
            target = max(
                (
                    x
                    for x in matches
                    if (x != "性感" or level >= 3) and atmosphere.allows((x,))
                ),
                key=lambda x: matches[x] + random.random(),
                default="",
            )
        signature = (label, *framing.values(), face, light)
        if not any(signature) or signature in signatures:
            continue
        signatures.add(signature)
        selected.append(
            dict(
                id=key,
                group=group,
                pose=label,
                action=action,
                scene=space,
                place=place,
                level=level,
                outfit_id="",
                mature=key in mature,
                facing=direction,
                gaze=look,
                atmosphere=target,
                face=face,
                face_id=face_id,
                light_id=light_id,
                light=light,
                **framing,
            )
        )
    if not selected and not all(
        req.filters[field] == "keep" for field in ("pose", "frame", "emotion", "light")
    ):
        req.note("没有同时符合空间、动作、镜头、表情和光线条件的拍法，未放宽限制")
    return selected


def describe(plan):
    parts = [
        plan[k]
        for k in (
            "place",
            "pose",
            "facing",
            "method",
            "view",
            "frame",
            "composition",
            "face",
            "gaze",
            "light",
            "atmosphere",
        )
        if plan.get(k)
    ]
    if plan.get("layout") and not plan.get("composition"):
        parts.append(plan["layout"])
    if plan.get("outfit_id"):
        parts.append("已选穿搭")
    return " · ".join(parts) or "自主构思"


def clothing_level(data, code):
    row = data["source"]["costumes"][code]
    if row["cat"] == "内衣" or "文胸" in row["zh"] or "胸罩" in row["zh"]:
        return 4
    return 3 if row.get("a") or row["cat"] == "性感" else 1


def outfits(data, opt, month, wardrobe, recent, style, *, shown=None, shots=()):
    req = _request(opt)
    if req.blocked or req.filters["outfit"] == "keep":
        return []
    categories = set(req.choices["outfit"])
    season = "冬春夏秋"[month % 12 // 3] + "季"
    style_hints = {k for k in VALUES["style"] if k in style}
    recent_ids = [s["outfit_id"] for s in recent if s.get("outfit_id")]
    used = Counter(k for s in wardrobe for k in GARMENTS if k in s)
    scenes = {s["place"] for s in shots if s.get("place")}
    tones = {s["atmosphere"] for s in shots if s.get("atmosphere")}
    max_level = max(map(int, req.choices["level"]))
    look = req.rule("style")
    shape = req.rule("structure")
    ranked = []
    for code, category, desc in data["clothes"]:
        level = clothing_level(data, code)
        if level > max_level:
            continue
        if category == "泳装":
            allowed = "swim" in categories
        elif category == "派对礼服":
            allowed = "party" in categories
        elif level > 1:
            allowed = "free" in categories and not req.offer_only
        else:
            allowed = bool(categories & {"free", "daily"})
        if not allowed:
            continue
        tags = data.semantic["costumes"][code]
        styles = tags.get("style", ())
        structure = tags.get("structure", ())
        if not look.allows(styles) or not shape.allows(structure):
            continue
        score = random.random() * 2.3 + 1.3 * (category == season)
        score += look.bonus(styles) + shape.bonus(structure)
        score += 0.9 * bool(style_hints.intersection(styles))
        score += 0.5 * bool(scenes.intersection(tags.get("scene", ())))
        score += 0.4 * bool(tones.intersection(tags.get("atmosphere", ())))
        if level > 1 and min(map(int, req.choices["level"])) >= 3:
            score += 3
        score -= min(2, sum(n for t, n in used.items() if t in desc) * 0.25)
        ranked.append((score, code, desc, ()))
    choices = photo_outfits(data, ranked, shown or Rotation(), recent_ids, 4)
    if not choices:
        req.note("没有符合穿搭范围和结构的可用衣物，保留原穿搭")
    return choices
