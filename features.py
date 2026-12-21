"""Offline features, independent of the original multilingual source strings."""

import hashlib
import json
import re
from pathlib import Path

# Each numeric weight counts that many bits in the corresponding feature group.
WEIGHTS = {
    "poses": dict(
        base=6,
        shape=11,
        torso=6,
        legs=6,
        hands=5,
        support=4,
        turn=4,
        gaze=2,
        arms=3,
        feet=3,
        detail=3,
        framing=1,
    ),
    "costumes": dict(
        core=10,
        lower=7,
        upper=6,
        layer=4,
        shape=6,
        length=5,
        cut=4,
        material=3,
        color=2,
        pattern=3,
        legwear=2,
        shoe=1,
        accessory=1,
        category=1,
    ),
    "expressions": dict(mood=6, strength=4, eyes=3, mouth=3, brow=2, head=2, detail=2),
    "lights": dict(
        source=5, kind=4, direction=4, quality=4, tone=3, contrast=3, effect=3
    ),
}


def fingerprint(row):
    return hashlib.sha256(
        json.dumps(row, sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()[:24]


def tags(text, rules):
    return [name for name, pattern in rules.items() if re.search(pattern, text, re.I)]


def compact(**fields):
    return {k: v if isinstance(v, list) else [v] for k, v in fields.items() if v}


def pose(row, group):
    title = row["zh"]
    base = group
    if group == "手势" and row.get("lineEn", "").startswith("full body"):
        base = "坐" if "劈叉" in title else "站"
    form = tags(
        title,
        {
            "鸭子坐": "鸭子坐",
            "侧坐": "侧坐",
            "抱膝": "抱膝|抱单膝|抱双膝",
            "侧卧": "侧卧",
            "俯卧": "俯卧",
            "仰卧": "仰卧",
            "跪坐": "跪坐",
            "跪立": "跪立",
            "单膝跪": "单膝跪",
            "四点支撑": "四肢着地|猫式",
            "桥式": "桥式|下腰桥|桌式",
            "劈叉": "劈叉|一字马",
            "倒立": "倒立",
            "折叠": "折叠",
            "半躺": "半躺",
            "跨坐": "跨坐",
            "单膝抬起": "单膝立起",
            "侧撑": "侧撑",
            "折腿坐": "鸭子坐|跪坐",
            "比心": "比心|指尖心",
            "剪刀手": "剪刀手",
            "托腮": "托腮|托下巴|下巴搁",
            "兽耳爪": "兔耳|爪",
            "挡脸": "掩嘴|捂嘴|遮一眼|掩口|指缝",
            "抱臂": "交叉|抱臂|环抱|自抱",
        },
    )
    torso = tags(
        title,
        {
            "前倾": "前倾|前屈|胸贴地",
            "后仰": "后仰|半躺",
            "侧倾": "侧倾|倾斜",
            "扭转": "扭身|扭转|扭腰",
            "弧线": "S形|弧形|弧线|曲线|拱背",
            "挺胸": "挺胸|前挺",
            "移胯": "顶胯|侧顶|摆腰",
            "沉腰": "沉腰|塌腰",
            "抬腰": "抬腰|顶腰|翘臀|高抬臀",
            "侧躺": "侧卧",
            "仰躺": "仰卧",
            "趴卧": "俯卧",
            "直立": "直立|跪立$",
            "折叠": "折叠",
        },
    )
    legs = tags(
        title,
        {
            "单膝弯曲": "单膝|屈一腿|一腿侧屈",
            "屈膝": "抱膝|屈膝|双膝|屈双膝|鸭子坐",
            "伸腿": "前伸|斜伸|伸腿|腿伸直|腿伸过",
            "分腿": "开腿|开膝|膝打开|打开|微张|外展|大开|劈叉|一字马",
            "抬腿": "抬起|上翘|后抬|悬空|高抬一腿|一腿.*抬|垂直向上|抬腿|腿抬|腿指向",
            "斜腿": "双腿斜|倒向|斜伸",
            "并膝": "并膝|内扣",
            "腿折叠": "折叠",
            "单腿跪": "单膝跪",
        },
    )
    hands = tags(
        title,
        {
            "腰胯": "叉腰|掐腰|环腰",
            "头发": "撩发|抚发|头发|发别",
            "头颈": "抱头|后脑|颈间|后颈|抚颈",
            "下巴": "托腮|下巴",
            "脸颊": "贴脸|脸颊|捧脸",
            "嘴边": "抵唇|嘴边|捂嘴|掩嘴|掩口|飞吻",
            "眼周": "遮一眼|指缝",
            "膝部": "手(?:放|扶).{0,2}膝|抱膝|抱单膝",
            "腿部": "手(?:放|触|扶|贴|抚).{0,4}腿|抱腿|抱大腿|手放颈间与大腿",
            "脚部": "踝|脚跟",
            "胸前": "夹胸|胸前|胸口|抱胸|托胸|挤胸|揉胸|遮挡|胸部|胸下|捂胸|手胸罩|乳沟|锁骨",
            "腹部": "小腹",
            "背后": "背后|背手",
            "衣物": "肩带|衣扣",
            "比心": "比心|指尖心",
            "手势V": "剪刀手",
            "合十": "合十",
            "手指框": "取景框",
            "指向": "指向",
            "爪形": "猫爪|怪兽爪|兔耳",
            "敬礼": "敬礼",
        },
    )
    support = tags(
        title,
        {
            "手撑": "手.*撑|手.*触地|前撑|后撑|单手支撑|手脚撑地",
            "肘撑": "肘支撑|撑肘|肘撑",
            "后撑": "后撑",
            "前撑": "前撑",
            "侧撑": "侧撑",
            "墙面": "墙",
            "桌面": "桌上",
            "枕臂": "枕臂",
            "膝撑": "肘撑膝",
            "四点": "四肢着地",
        },
    )
    arms = tags(
        title,
        {
            "上举": "举过|上举|上伸|举臂|举一臂|双臂V|头顶双臂|伸懒腰",
            "展臂": "展臂|双臂V",
            "环抱": "抱胸|环抱|交叉|自抱|抱膝|抱腿",
            "下垂": "下垂",
            "向后": "后撑|背手|手背后",
            "交叠": "交叠|十指相扣",
            "竖臂": "前臂竖起",
            "握拳": "握拳",
            "指尖": "食指|指尖|手指",
        },
    )
    gaze = tags(
        title,
        {
            "回头": "回眸|回头",
            "向上": "仰视|上目线",
            "向下": "俯视",
            "向前": "目视前方|镜头",
            "歪头": "歪头",
        },
    )
    turn = tags(
        title,
        {
            "背向": "背身|越肩",
            "侧向": "侧面|侧卧|侧坐",
            "正向": "正面",
            "转体": "扭身|扭腰|回眸|回头",
        },
    )
    detail = tags(
        title,
        {
            "单手": "单手|一手|一臂|单臂",
            "双手": "双手|双臂|双肘",
            "肩颈": "肩下沉|耸肩|锁骨",
            "发丝": "飘扬",
            "对立式": "对立式",
            "伸展": "伸展|伸懒腰",
            "眨眼": "眨眼",
            "头部": "歪头|抱头|后脑",
        },
    )
    feet = tags(
        title, {"踮脚": "踮脚", "抬脚": "上翘|一脚.*抬", "着地": "触地|撑地|着地"}
    )
    near = bool(
        re.search(
            "脸|下巴|托腮|戳脸|嘘|抵唇|飞吻|兔耳|掩嘴|指缝|歪头|取景框|敬礼|嘴边|别到耳后|剪刀手|猫爪|怪兽爪|合十|眨眼",
            title,
        )
    )
    framing = (
        "全身"
        if base == "蹲"
        or legs
        or re.search(
            "腿|脚|膝|劈叉|触地|撑地|倒立|桌式|踝|四肢着地|猫式|跨坐|桥式|鸭子坐|跪坐|高抬臀|挺腰|塌腰",
            title,
        )
        else "近景可用"
        if base == "手势" and near
        else "半身以上"
    )
    return compact(
        base=base,
        shape=form,
        torso=torso,
        legs=legs,
        hands=hands,
        support=support,
        turn=turn,
        gaze=gaze,
        arms=arms,
        feet=feet,
        detail=detail,
        framing=framing,
    )


def costume(row):
    text = row["zh"]
    # Separate clothing from bag, footwear and jewelry before reading colors or fabrics.
    parts = re.split("[，。；]", text)
    core = " ".join(
        part
        for part in parts
        if re.search(
            "衣|裙|裤|夹克|开衫|衬衫|毛衫|卫衣|文胸|睡袍|吊带|针织衫|马甲|外套|胸衣|背心|围裙|束身|束腰|上装|上身|上衣|下装|下身",
            part,
        )
        and not re.search("裤袜|袜裤", part)
    )
    upper = tags(
        core,
        {
            "吊带": "吊带(?!裙|连衣)",
            "衬衫": "衬衣|衬衫",
            "针织上衣": "针织衫|毛衣",
            "卫衣": "卫衣",
            "文胸": "文胸",
            "束身衣": "束身|胸衣|束腰",
            "背心": "背心",
            "马甲": "马甲",
            "上衣": "上衣(?!选|是|穿)",
        },
    )
    lower = tags(
        core,
        {
            "半裙": "(?<!衣)(?<!围)裙(?!装|裤)",
            "裙裤": "裙裤",
            "长裤": "长裤|牛仔裤",
            "短裤": "短裤",
            "内裤": "内裤",
        },
    )
    layer = tags(
        core,
        {
            "开衫": "开衫",
            "外套": "外套|夹克",
            "大衣": "大衣",
            "马甲": "马甲",
            "罩袍": "睡袍",
            "围裙": "围裙",
        },
    )
    body = tags(core, {"连衣裙": "连衣裙", "泳衣": "泳衣|泳装", "睡袍": "睡袍"})
    main = lower if lower and body == ["睡袍"] else body or lower or upper or layer
    shape = (
        "连体"
        if body and main == body
        else "上下装"
        if (upper or layer) and lower
        else "仅下装"
        if lower
        else "仅上装"
        if upper
        else "外搭"
        if layer
        else "配件"
    )
    length = tags(
        core,
        {
            "短": "短裙|短裤|短款|迷你",
            "中": "中长|及膝",
            "长": "(?<!中)长裙|长裤|长款|及踝",
        },
    )
    cut = tags(
        core,
        {
            "百褶": "百褶",
            "高领": "高领",
            "吊带": "吊带",
            "修身": "紧身|束身|修身",
            "宽松": "宽松",
            "荷叶边": "荷叶边",
            "叠穿": "叠穿|内搭|外搭|外穿|外面套",
        },
    )
    material = tags(
        core,
        {
            "针织": "针织|毛衣",
            "羊毛": "羊毛",
            "毛绒": "毛绒",
            "皮质": "皮质|皮夹克|皮革",
            "蕾丝": "蕾丝",
            "丝绒": "丝绒",
            "薄纱": "薄纱|网纱",
            "牛仔": "牛仔",
            "雪纺": "雪纺",
            "缎面": "缎面",
            "麂皮": "麂皮",
            "灯芯绒": "灯芯绒",
        },
    )
    color = tags(
        core,
        {
            "黑": "黑",
            "白": "白|奶油",
            "灰": "灰",
            "蓝": "蓝|藏青",
            "绿": "绿",
            "紫": "紫",
            "红": "红",
            "粉": "粉",
            "棕": "棕|褐",
            "米": "米色|卡其",
            "黄": "黄",
            "橙": "橙|橘",
            "银": "银",
            "金": "金",
        },
    )
    pattern = tags(
        core,
        {
            "碎花": "碎花|花卉",
            "拼色": "拼",
            "波点": "波点",
            "格纹": "格纹|格子",
            "蝴蝶结": "蝴蝶结",
            "印花": "印花",
        },
    )
    kw = set(row.get("kw", "").split())
    return compact(
        category=row["cat"],
        core=main,
        lower=lower,
        upper=upper,
        layer=layer,
        shape=shape,
        length=length,
        cut=cut,
        material=material,
        color=color,
        pattern=pattern,
        legwear=sorted(kw & {"stockings", "socks", "tights"}),
        shoe=sorted(kw & {"loafers", "heels", "sneakers", "boots", "sandals", "pumps"}),
        accessory=sorted(
            kw
            & set(
                "belt choker scarf bag hat necklace gloves sunglasses tote beret muffler beanie headband".split()
            )
        ),
    )


def expression(row):
    text = row["ti"] + " " + row["zh"]
    return compact(
        mood=row["cat"],
        strength=row.get("int"),
        eyes=tags(
            text,
            {
                "眯眼": "眯|眼睛挤紧|眼睛弯|眼笑",
                "闭眼": "闭眼|闭目|眼睛.*闭",
                "睁大": "眼.*睁|瞪|惊恐",
                "斜视": "斜视|翻白眼|别脸",
                "凝视": "凝视|目光集中|盯|怒视",
                "泪光": "泪|哭泣",
                "眨眼": "眨眼",
                "向上": "仰视|仰望|上看",
                "垂眼": "垂下|向下|低垂|眼皮沉重",
                "对眼": "斗鸡眼",
                "移开": "看向别处",
            },
        ),
        mouth=tags(
            text,
            {
                "微笑": "浅笑|微笑|轻笑|暖笑|含笑|笑意",
                "大笑": "大笑|开怀",
                "露齿": "露齿|牙齿|露出牙|龇牙",
                "闭口": "闭嘴|抿|紧闭|闭合",
                "张开": "张嘴|微张|张开|嘴.*张|下巴掉|惊叫|怒吼|尖叫|哈欠",
                "噘嘴": "嘟|噘|鱼嘴|鸭子嘴|飞吻",
                "咬唇": "咬唇|咬住",
                "偏嘴": "嘴推向一侧|嘴唇卷起|一侧嘴角|歪嘴|坏笑",
                "下撇": "嘴角.*下",
            },
        ),
        brow=tags(
            text,
            {"抬眉": "挑眉|眉.*抬|扬眉|眉.*扬", "压眉": "压低|紧锁|皱眉|眉.*皱|眉.*压"},
        ),
        head=tags(
            text,
            {
                "歪头": "歪头|头.*歪|头.*倾",
                "仰头": "仰头|下巴.*抬",
                "低头": "低头|下巴.*收",
                "转头": "转头|回眸|侧脸|别脸|头转开",
            },
        ),
        detail=tags(
            text,
            {
                "鼓腮": "鼓腮|鼓起",
                "红晕": "红|泛红",
                "上提": "脸颊.*抬|脸颊.*顶|脸颊.*挤",
                "紧绷": "紧绷|咬牙",
                "放松": "放松|安详",
            },
        ),
    )


def light(row):
    name = row["zh"].split("（")[0]
    en = row.get("en", "")
    return compact(
        source=row.get("line"),
        kind=row.get("cat"),
        direction=tags(
            name,
            {
                "背光": "逆光|剪影",
                "侧光": "侧光|斜光|暴雨前|暗室门口|霓虹灯|三点布光|伦勃朗|窗格投影|树叶投影|低调",
                "正面": "正面|环形光|蝴蝶光|蚌壳光|屏幕光",
                "顶光": "顶光|路灯|追光",
                "环境": "阴天|蓝调|漫射|雪地|高调",
                "下方": "水面|篝火",
            },
        ),
        quality=tags(
            en,
            {
                "硬光": r"\bhard\b|sharp shadows|direct sunlight",
                "柔光": r"\bsoft\b|diffus|shadowless|overcast",
                "均匀": r"evenly|flat even",
                "聚光": r"spotlight|narrow|beams",
            },
        ),
        tone=tags(
            en,
            {
                "暖": r"warm|orange|amber|golden|2700|candle",
                "冷": r"cool|blue|9000",
                "白": r"\bwhite\b",
                "彩色": r"magenta|neon|violet|colou?red|gelled|greenish",
            },
        ),
        contrast=tags(
            en,
            {
                "低反差": r"low contrast|shadowless|no shadows",
                "中反差": "moderate contrast",
                "强反差": r"high contrast|deep shadow|silhouette|dark sky|pitch black",
            },
        ),
        effect=tags(
            name,
            {
                "投影": "投影|斑|条纹|树荫|点光",
                "边缘": "剪影|逆光",
                "光束": "光束|雾",
                "反射": "反光",
                "双色": "双色|渐变|混合",
                "点状": "串灯|烛光|点光",
                "漫射": "柔光|漫射|蓝调",
            },
        ),
    )


def extract(data):
    src = data["source"]
    for key, group, _ in data["poses"]:
        row = src["poses"].get(key) or src["depths"][key]
        yield "poses", key, row, pose, group
    for kind, func in [
        ("costumes", costume),
        ("expressions", expression),
        ("lights", light),
    ]:
        for key, row in src[kind].items():
            yield kind, key, row, func, None


def build(data, cache=None):
    result = {name: {} for name in WEIGHTS}
    regenerated = 0
    for kind, key, row, func, arg in extract(data):
        stamp = fingerprint([arg, row])
        entry = (cache or {}).get(kind, {}).get(key)
        if (
            not isinstance(entry, dict)
            or entry.get("hash") != stamp
            or not entry.get("tags")
            or any(field not in WEIGHTS[kind] for field in entry["tags"])
        ):
            values = func(row, arg) if arg else func(row)
            entry = {"hash": stamp, "tags": values}
            regenerated += 1
        result[kind][key] = entry
    return result, regenerated


class Features:
    def __init__(self, data):
        try:
            packed = json.loads(Path(__file__).with_name("features.json").read_bytes())
            profiles, self.rebuilt = build(data, packed)
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            profiles, self.rebuilt = build(data)
        vocab = {}
        self.words = {}
        for key, row in data["source"]["costumes"].items():
            words = set(row.get("kw", "").split())
            self.words[key] = sum(1 << vocab.setdefault(t, len(vocab)) for t in words)
        self.tags = {}
        self.masks = {}
        for kind, table in profiles.items():
            masks = self.masks[kind] = {}
            tags_by_id = self.tags[kind] = {}
            vocab = {}
            offset = 0
            for key, entry in table.items():
                tags_by_id[key] = entry["tags"]
                mask = 0
                for name, labels in entry["tags"].items():
                    width = WEIGHTS[kind][name]
                    for label in labels:
                        token = (name, label)
                        if token not in vocab:
                            vocab[token] = ((1 << width) - 1) << offset
                            offset += width
                        mask |= vocab[token]
                masks[key] = mask


class Indexed(dict):
    """Only source data is serialized. Feature masks live with this snapshot."""

    def __init__(self, data):
        super().__init__(data)
        self.features = Features(data)
        from .semantic import attach

        attach(self)


def library(data):
    return getattr(data, "features", None) or Features(data)


def similarity(a, b):
    # Weighted Dice. Missing labels provide no positive evidence.
    return 2 * (a & b).bit_count() / (a.bit_count() + b.bit_count()) if a and b else 0.0
