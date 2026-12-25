"""Shared, versioned vocabulary for configuration, offline review and selection."""

VERSION = "1.3.1"
BUNDLED_VERSION = "2026.12.1"
TAXONOMY = 1

# Chinese labels double as stable values in the local knowledge base. Basic tool
# parameters keep their existing English enum values, independent of the dashboard.
DIMENSIONS = {
    "scene": (
        "具体场景",
        "卧室 客厅 书房 浴室 阳台 咖啡馆 餐厅 街道 公园 海滩 车内 办公室 运动场 摄影棚",
    ),
    "posture": (
        "身体姿态",
        "直立 重心偏移 伸展 踮脚 前倾 后仰 侧倾 扭身 端坐 侧坐 抱膝 屈膝坐 伸腿坐 鸭子坐 跨坐 半躺 侧卧 仰卧 俯卧 跪坐 跪立 单膝跪 四点支撑 蹲姿 桥式 劈叉 倒立 上身手势",
    ),
    "facing": ("身体朝向", "正面 侧面 背面 转体 回眸"),
    "hand": (
        "手部动作",
        "托腮 撩发 叉腰 触碰头颈 贴脸 捧脸 比心 剪刀手 掩面 抵唇 飞吻 抱膝 扶腿 抱臂 背手 支撑 举臂 伸展 合十 指向 取景框 敬礼 爪形 整理衣物 胸前动作",
    ),
    "view": ("拍摄视角", "正面平视 侧面平视 斜侧方平视 略高机位俯拍 略低机位仰拍"),
    "method": ("拍摄方式", "手持自拍 镜子自拍 定时拍摄 他拍 第一人称视角"),
    "layout": ("构图方式", "居中 三分法 对角线 局部特写 环境人像 框景 留白"),
    "gaze": ("视线", "直视镜头 侧视 闭眼 垂眸 抬眼 回眸 眨眼 半闭眼 凝视 移开视线"),
    "lighting": (
        "光影偏好",
        "自然光 窗光 柔光 硬光 暖光 冷光 逆光 顶光 侧光 正面光 霓虹 彩色光 投影 反射光 轮廓光 棚拍光 高反差 低反差 光束 点光源",
    ),
    "style": (
        "穿搭风格",
        "甜美 优雅 韩系 日系 学院 居家 运动 复古 街头 极简 通勤 休闲 甜酷 度假 法式 森系 中性 华丽 轻熟 浪漫 个性",
    ),
    "structure": (
        "服装结构",
        "连衣裙 上下装 外套叠穿 半身裙 短裙 长裙 长裤 短裤 裙裤 连体 泳装 仅上装 仅下装 外搭 配件",
    ),
    "atmosphere": (
        "整体氛围",
        "温柔 清冷 慵懒 浪漫 活泼 神秘 自然 自信 俏皮 沉静 戏剧感 甜蜜 性感",
    ),
}
VALUES = {name: tuple(spec.split()) for name, (_, spec) in DIMENSIONS.items()}
# A keep constraint on a parent also locks these dependent details.
PARENT = {
    "scene": "space",
    "posture": "pose",
    "facing": "pose",
    "hand": "pose",
    "view": "frame",
    "method": "frame",
    "layout": "frame",
    "gaze": "emotion",
    "lighting": "light",
    "style": "outfit",
    "structure": "outfit",
    "atmosphere": "level",
}

# Private classification fields describe physical requirements and fit. Never
# infer contact surfaces, gaze or the number of free hands from a missing label.
EXTRA_VALUES = {
    "support": ("空地", "座面", "宽平面", "软垫", "桌面", "墙面", "床"),
    "hands_used": ("0", "1", "2"),
    "season": ("春", "夏", "秋", "冬"),
    "occasion": ("休闲", "日常", "正式", "居家", "运动", "度假", "派对"),
    "period": ("白天", "夜晚", "通用"),
    "fit": ("室内", "户外", "通用"),
}
TAG_VALUES = {**VALUES, **EXTRA_VALUES}
FIELDS = {
    "poses": (
        "posture",
        "facing",
        "hand",
        "gaze",
        "support",
        "hands_used",
        "atmosphere",
    ),
    "costumes": ("style", "structure", "season", "occasion", "scene", "atmosphere"),
    "expressions": ("gaze", "atmosphere"),
    "lights": ("lighting", "period", "fit", "atmosphere"),
}
REQUIRED = {
    "poses": {"posture", "support"},
    "costumes": {"structure"},
    "expressions": {"atmosphere"},
    "lights": {"lighting", "period", "fit"},
}
SINGLE = {"hands_used", "fit"}

# A scene may offer different supports. Seated poses with outstretched legs
# need more room than a cafe chair. An upper-body gesture needs no surface.
SCENES = {
    "卧室": ("room lounge seat", "空地 座面 宽平面 软垫 床 墙面"),
    "客厅": ("room lounge seat", "空地 座面 宽平面 软垫 墙面 桌面"),
    "书房": ("room seat", "空地 座面 墙面 桌面"),
    "浴室": ("room", "空地 墙面"),
    "阳台": ("room outdoor seat", "空地 座面 墙面"),
    "咖啡馆": ("room seat", "空地 座面 桌面 墙面"),
    "餐厅": ("room seat", "空地 座面 桌面 墙面"),
    "街道": ("outdoor", "空地 墙面"),
    "公园": ("outdoor seat", "空地 座面 宽平面"),
    "海滩": ("outdoor lounge", "空地 宽平面 软垫"),
    "车内": ("seat", "座面"),
    "办公室": ("room seat", "空地 座面 桌面 墙面"),
    "运动场": ("outdoor", "空地 宽平面"),
    "摄影棚": ("room lounge seat", "空地 座面 宽平面 软垫 墙面 桌面"),
}
MIRRORS = {"卧室", "客厅", "浴室", "摄影棚"}
OUTDOORS = {"阳台", "街道", "公园", "海滩", "运动场"}
