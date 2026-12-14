"""Instance-local adapters for the custom Life Scheduler 2.4.2."""

import inspect
from datetime import datetime, timedelta
from functools import wraps

from .planner import choose_outfits
from .accessories import resolve, split_items, Rule
from .timetable import snapshot, cutoff, business_date

SCHEDULER = "astrbot_plugin_life_scheduler"


def recent_outfits(scheduler, today):
    history = []
    for day in range(1, 8):
        item = scheduler.data_mgr.get(today - timedelta(days=day))
        if item and item.status == "ok":
            history.append(item.outfit)
    return history


class ScheduleBridge:
    def __init__(self, plugin):
        self.plugin = plugin
        self.scheduler = None
        self.overrides = []
        self.read_status = "未连接"
        self.daily = False

    def replace(self, obj, key, wrapper):
        previous = vars(obj).get(key)
        setattr(obj, key, wrapper)
        self.overrides.append((obj, key, wrapper, previous))

    def detach(self):
        for obj, key, wrapper, previous in reversed(self.overrides):
            if vars(obj).get(key) is wrapper:
                if previous is None:
                    delattr(obj, key)
                else:
                    setattr(obj, key, previous)
        self.overrides.clear()
        self.scheduler = None
        self.daily = False
        self.read_status = "未连接"

    def attach(self, metadata):
        scheduler = (
            getattr(metadata, "star_cls", None)
            if getattr(metadata, "activated", False)
            else None
        )
        if self.scheduler is scheduler:
            return
        self.detach()
        if scheduler is None or not hasattr(scheduler, "data_mgr"):
            return
        getter = getattr(scheduler, "get_life_context", None)
        if not callable(getter):
            return
        supports_read = "allow_generate" in inspect.signature(getter).parameters
        self.read_status = "原生只读" if supports_read else "旧版接口"
        self.scheduler = scheduler
        if not supports_read and self.plugin.config.get("read_bridge", True):

            async def compatible_context(*, allow_generate=True):
                if allow_generate:
                    return await getter()
                moment = self.moment()
                data = moment.day
                if not data or data.status != "ok":
                    return {}
                return {
                    "outfit": data.outfit,
                    "schedule": moment.active
                    or (moment.fallback if moment.fallback else ""),
                    "current_activity": moment.active,
                    "current_time": moment.now.strftime("%H:%M"),
                    "meta": {"style": data.outfit_style},
                    "timeline": [],
                }

            self.replace(scheduler, "get_life_context", compatible_context)
            self.read_status = "只读兼容已接入"
        generator = getattr(scheduler, "generator", None)
        builder = getattr(generator, "_build_prompt", None)
        if not self.plugin.config.get("daily", True) or not callable(builder):
            return
        if inspect.iscoroutinefunction(builder) or list(
            inspect.signature(builder).parameters
        ) != ["ctx", "extra"]:
            return
        if "outfit_styles" not in scheduler.config.get("pool", {}):
            return

        @wraps(builder)
        def with_outfits(ctx, extra=None):
            original = builder(ctx, extra)
            if (
                (extra or "").strip()
                or getattr(ctx, "image_description", "")
                or getattr(ctx, "outfit_plan", "")
            ):
                return original
            try:
                day = datetime.strptime(ctx.date_str, "%Y年%m月%d日").date()
                rule = resolve(scheduler, ctx.outfit_style)
                if (
                    hasattr(ctx, "forced_accessories")
                    and isinstance(ctx.forced_accessories, (str, list, tuple))
                    and rule.status == "未找到强制配饰配置"
                ):
                    rule = Rule(split_items(ctx.forced_accessories))
                options = choose_outfits(
                    self.plugin.data,
                    ctx.outfit_style,
                    day.month,
                    recent_outfits(scheduler, day),
                    required=rule.items,
                )
                if not options:
                    return original
                ideas = "\n".join("- " + desc for _, desc in options)
                return original + (
                    "\n\n【今日衣料与单品灵感，仅作备选】\n"
                    + ideas
                    + (
                        "\n强制配饰优先于以上所有候选，须写入今日 outfit："
                        + "、".join(rule.items)
                        if rule.items
                        else ""
                    )
                    + "\n请延续上文指定的穿搭风格、发型、配饰和输出格式。按天气、主题和心情选取或重组其中少见的单品；"
                    "如有冲突，优先满足原要求。勿在结果中列出候选或解释选衣过程。"
                )
            except Exception:
                self.plugin.logger.exception("跳过本次穿搭建议，继续原日程")
                return original

        self.replace(generator, "_build_prompt", with_outfits)
        self.daily = True

    def moment(self, now=None):
        # Same local wall clock as Life Scheduler. Only the cache key rolls back.
        now = now or datetime.now()
        scheduler = self.scheduler
        if scheduler is None:
            return snapshot(now, None, 0)
        boundary = cutoff(scheduler.config.get("schedule_time"))
        day = scheduler.data_mgr.get(business_date(now, boundary))
        if not day or getattr(day, "status", None) != "ok":
            day = None
        return snapshot(now, day, boundary)
