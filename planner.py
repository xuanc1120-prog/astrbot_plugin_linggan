"""Pure, local suggestions. The chat model remains free to adapt the details."""

from .accessories import compatible
from .features import library
from .selection import diverse, camera, accent
import random
import re
from dataclasses import dataclass
from collections import Counter, deque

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
                for k in ("view", "frame", "composition", "face_id", "light_id")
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


# The model supplies the brief. Labels are only used for local ranking.
@dataclass(frozen=True)
class Brief:
    level: int
    space: str
    pose: str
    frame: str
    emotion: str


SPACES = {
    "outdoor": "站蹲手势",
    "seat": "坐手势",
    "lounge": "坐卧跪手势",
    "room": "站坐蹲手势",
    "open": "站坐卧跪蹲手势",
}
POSES = {
    "stand": "站",
    "sit": "坐",
    "lie": "卧",
    "kneel": "跪",
    "squat": "蹲",
    "gesture": "手势",
}
SHOTS = {"close": "近景", "half": "半身", "knee": "膝上中景", "full": "全身带环境"}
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


# Catalog families describe lighting, not user intent. Special settings need
# an unconstrained location, or the matching outdoor / indoor context.
PORTABLE = {"主光位", "组合布光", "影调"}
OUTSIDE = {"日出日落", "白天", "夜间", "户外空间", "城市夜光"}
INSIDE = {"窗光", "室内灯"}


def light_candidates(data, space, hour):
    src = data["source"]["lights"]
    for name, key in data["lights"]:
        if not allowed_light(name, hour):
            continue
        family = src[key].get("line")
        if space == "open":
            yield name, key
        elif name in {"剪影", "舞台追光", "彩色舞厅点光"}:
            continue
        elif family in PORTABLE:
            yield name, key
        elif space == "outdoor":
            if family in OUTSIDE or name in {
                "篝火",
                "树叶投影",
                "雾中逆光",
            }:
                yield name, key
        elif family in INSIDE or name in {
            "月光",
            "烛光",
            "窗格投影",
            "丁达尔光束",
            "青橙双色",
            "紫蓝渐变",
        }:
            if name != "办公室荧光灯" or space != "lounge":
                yield name, key


def model_brief(opt):
    return Brief(
        opt["level"],
        opt["space"],
        POSES.get(opt["pose"], ""),
        SHOTS.get(opt["frame"], ""),
        EMOTIONS.get(opt["emotion"], ""),
    )


def plans(data, opt, mood, history, hour, count=6, *, shown=None):
    """Select varied poses with shot sizes that keep the relevant limbs in frame."""
    ages = shown.recency(0) if shown is not None else {}
    recent_ids = {h.get("id") for h in history if h.get("id")}
    recent_labels = {h.get("pose") for h in history if h.get("pose")}
    lib = library(data)
    details = shown.last_details if shown else []
    visual_history = history[-6:] + details
    prev_ids = shown.batches[-1][0] if shown and shown.batches else ()
    recent_ids_ordered = [h["id"] for h in history[-5:] if h.get("id")]
    brief = model_brief(opt)
    bold = brief.level >= 3
    mature_ids = set(data["mature"])
    intimate = brief.level >= 2
    sofa = brief.space == "lounge"
    groups = SPACES[brief.space]
    if brief.pose:
        groups = brief.pose if brief.pose in groups else ""
    if brief.frame == "近景":
        groups = "手势" if "手势" in groups else ""
    if opt["pose"] == "keep":
        groups = ""
    if brief.emotion:
        emotions = brief.emotion
    elif intimate:
        emotions = "撩人 害羞 得意"
    elif re.search("慵懒|困|刚醒", mood):
        emotions = "疲惫 害羞 开心"
    elif re.search("冷艳|高级|酷|神秘", mood):
        emotions = "严肃 得意"
    else:
        emotions = "开心 大笑 害羞 得意"
    faces = [
        (label, key)
        for cat, label, key in data["faces"]
        if cat in emotions
        and (
            brief.emotion
            or label not in ("尴尬", "局促", "无聊", "精疲力尽", "笑哭", "严厉")
        )
    ]
    local_hour = {"day": 13, "night": 21}.get(opt["light"], hour)
    options = (
        list(light_candidates(data, brief.space, local_hour))
        if opt["light"] != "keep"
        else []
    )
    # Keep some ambient choices in the brief even with a large studio catalog.
    ambient = [
        (name, key)
        for name, key in options
        if data["source"]["lights"][key].get("line") not in PORTABLE | {"色彩"}
    ]
    ranked = []
    full_only = set()
    for key, group, label in data["poses"]:
        if key in mature_ids and (
            not bold or (brief.level == 3 and key not in data["soft"])
        ):
            continue
        traits = lib.tags["poses"][key]
        group = traits["base"][0]
        if group not in groups or ("床上" in label and not sofa):
            continue
        if brief.frame == "近景" and traits["framing"] != ["近景可用"]:
            continue
        if brief.frame in ("半身", "膝上中景") and traits["framing"] == ["全身"]:
            continue
        if opt["frame"] == "auto" and traits["framing"] == ["全身"]:
            full_only.add(key)
        action = match_tag(label, ACTION_PATTERNS)
        if key in recent_ids or label in recent_labels:
            ages[key] = 6
        score = random.random() * 2.2
        if bold and key in mature_ids:
            score += 6
            if brief.level == 4 and key not in data["soft"]:
                score += 0.9
        if key in recent_ids:
            score -= max(
                0,
                6
                - next(
                    i for i, h in enumerate(reversed(history)) if h.get("id", "") == key
                ),
            )

        if intimate and re.search(
            "侧坐|撩发|回眸|侧卧|抚发|后仰|扭身|耳后|抵唇|肩|枕臂", label
        ):
            score += 0.65
        if re.search("活力|俏皮|运动", mood) and re.search("踮脚|举|指|比心|伸", label):
            score += 1.2
        ranked.append((score, key, group, action, label))
    chosen = diverse(
        ranked,
        lib.masks["poses"],
        count,
        ages,
        prev_ids,
        recent_ids_ordered,
        full_only=full_only,
    )
    if not chosen:
        chosen = [(0, "", "", "", "")] * count
    selected = []
    for _, key, group, action, label in chosen:
        traits = lib.tags["poses"].get(key, {})
        view, frame, composition = camera(
            data,
            key,
            traits,
            "keep" if opt["frame"] == "keep" else brief.frame,
            visual_history,
            selected,
        )

        def pick(items, kind, field):
            return accent(
                items,
                lib.masks[kind],
                [h.get(field) for h in visual_history],
                [h.get(field) for h in selected],
            )

        face, face_id = (
            pick(faces, "expressions", "face_id")
            if opt["emotion"] != "keep"
            else ("", "")
        )
        light, light_id = (
            pick(
                ambient if len(selected) < min(2, len(ambient)) else options,
                "lights",
                "light_id",
            )
            if opt["light"] != "keep"
            else ("", "")
        )
        signature = (label, view, frame, composition, face, light)
        if not any(signature) or any(
            tuple(
                s[k] for k in ("pose", "view", "frame", "composition", "face", "light")
            )
            == signature
            for s in selected
        ):
            continue
        selected.append(
            dict(
                id=key,
                scene=brief.space,
                outfit_id="",
                level=brief.level,
                mature=key in mature_ids,
                group=group,
                pose=label,
                action=action,
                view=view,
                frame=frame,
                composition=composition,
                face=face,
                face_id=face_id,
                light_id=light_id,
                light=light,
            )
        )
    return selected


def describe(plan):
    return (
        " · ".join(
            plan[k]
            for k in ("pose", "view", "frame", "composition", "face", "light")
            if plan.get(k)
        )
        or "自主构思"
    )


def outfits(data, opt, month, wardrobe, recent, style, *, shown=None):
    kind = opt["outfit"]
    if kind == "keep":
        return []
    special = {"party": "派对礼服", "swim": "泳装"}.get(kind)
    # Explicit category wins over the scheduled style for this photograph.
    use_adult = kind == "free" and opt["level"] >= 3
    style = special or " ".join(k for k in STYLE_TAGS if k in style)
    return choose_outfits(
        data,
        style,
        month,
        wardrobe,
        4,
        mature=use_adult,
        lingerie=opt["level"] == 4,
        recent=[s["outfit_id"] for s in recent if s.get("outfit_id")],
        category_only=special,
        shown=shown if shown is not None else Rotation(),
    )
