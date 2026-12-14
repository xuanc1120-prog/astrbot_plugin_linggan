import asyncio
from collections import OrderedDict
import hashlib
import json
import time
from astrbot.api.event import AstrMessageEvent, filter
from astrbot.api.star import Context, Star, StarTools
from astrbot.core.agent.message import TextPart

from . import catalog, optimizer
from .bridge import SCHEDULER, ScheduleBridge, recent_outfits
from .timetable import business_date, cutoff
from .integration import (
    GUIDE,
    FIELD,
    can_enrich,
    extend,
    parse,
    protect,
    protected_media,
    state,
)
from .selection import summaries
from .planner import Rotation, describe, outfits, plans

NAME = "astrbot_plugin_linggan"
PENDING = NAME + "_shot"
MOMENT = NAME + "_moment"


def scope(event):
    # No raw user IDs, chat text, prompts or reference images in the history.
    ident = [event.get_self_id(), event.unified_msg_origin, event.get_sender_id()]
    return hashlib.sha256(json.dumps(ident, default=str).encode()).hexdigest()


def status_of(result):
    if not result or getattr(result, "isError", False):
        return None
    for part in getattr(result, "content", []):
        text = getattr(part, "text", "") or ""
        text = text.split("Store this task summary for follow-ups: ", 1)[-1].lstrip()
        try:
            info, _ = json.JSONDecoder().raw_decode(text)
        except ValueError:
            continue
        if isinstance(info, dict) and info.get("status") in ("accepted", "completed"):
            return info
    return None


class Linggan(Star):
    def __init__(self, context: Context, config):
        super().__init__(context)
        self.config = config
        self.folder = StarTools.get_data_dir(NAME)
        self.cache = self.folder / "custom.json"
        self.online = config.get("posewear_sync", False) is True
        if self.online:
            self.cache = self.folder / "posewear-text.json"
        self.last_attempt = self.folder / (
            "last_sync_month.txt" if self.online else "last_auto_month.txt"
        )
        self.history_file = self.folder / "history.json"
        try:
            self.data = catalog.load(self.cache)
            self.material = self.material_label()
        except Exception:
            self.logger.warning("素材文件读取失败，使用内置库")
            self.data = catalog.read_file(catalog.BUNDLE)
            self.material = "内置完整库（素材文件无效）"
        self.history = {}
        self._rotations = OrderedDict()
        if self.history_file.exists():
            try:
                saved = json.loads(self.history_file.read_text(encoding="utf-8"))
                if isinstance(saved, dict):
                    self.history = saved
            except (OSError, ValueError):
                self.logger.warning("历史文件读取失败，本轮从空记录开始")
        self.bridge = ScheduleBridge(self)
        self._outfit_cache = None
        self.refreshing = asyncio.Lock()
        self.worker = None

    def connect(self):
        meta = self.context.get_registered_star(SCHEDULER)
        self.bridge.attach(meta)

    async def initialize(self):
        self.connect()
        if self.config.get("auto_update", False):
            self.worker = asyncio.create_task(self.periodic_update())

    @filter.on_plugin_loaded()
    async def loaded(self, metadata):
        if metadata.name == SCHEDULER:
            self.bridge.attach(metadata)

    @filter.on_plugin_unloaded()
    async def unloaded(self, metadata):
        if metadata.name == SCHEDULER:
            self.bridge.detach()

    async def terminate(self):
        self.bridge.detach()
        if self.worker:
            self.worker.cancel()
            await asyncio.gather(self.worker, return_exceptions=True)

    def material_label(self):
        if self.online:
            return "PoseWear 本地缓存" if self.cache.is_file() else "内置完整库（可选同步）"
        return "自定义" if self.cache.is_file() else "内置完整库"

    async def refresh(self, *, automatic=False):
        async with self.refreshing:
            month = time.strftime("%Y-%m")
            if automatic:
                if not self.config.get("auto_update", False):
                    return
                if (
                    self.last_attempt.exists()
                    and self.last_attempt.read_text(encoding="utf8").strip() >= month
                ):
                    return
                self.last_attempt.write_text(month, encoding="utf8")
            if self.online:
                from .text_source import update

                new = await asyncio.wait_for(update(self.cache), timeout=90)
            else:
                new = await asyncio.to_thread(catalog.load, self.cache)
            self.data = new
            self.material = self.material_label()
            self._rotations.clear()
            if not automatic:
                try:
                    self.last_attempt.write_text(month, encoding="utf8")
                except OSError:
                    self.logger.warning("本月更新标记写入失败")

    async def periodic_update(self):
        while True:
            try:
                await self.refresh(automatic=True)
            except Exception as exc:
                self.logger.warning(
                    "本月自动更新未完成，继续使用已有索引，可用 /灵感更新 手动重试 (%s)",
                    type(exc).__name__,
                )
            await asyncio.sleep(86400)

    def recent(self, event):
        n = min(100, max(1, int(self.config.get("history_size", 30))))
        return self.history.get(scope(event), [])[-n:]

    def wardrobe(self, moment):
        scheduler = self.bridge.scheduler
        if not scheduler:
            return []
        day = business_date(moment.now, cutoff(scheduler.config.get("schedule_time")))
        cache = self._outfit_cache
        if not cache or cache[0] is not scheduler or cache[1] != day:
            cache = (scheduler, day, recent_outfits(scheduler, day))
            self._outfit_cache = cache
        return cache[2]

    @filter.on_llm_request(priority=-25)
    async def inspire(self, event: AstrMessageEvent, req):
        if not self.config.get("photo", True):
            return
        try:
            tools = extend(getattr(req, "func_tool", None))
            if tools is None:
                return
            moment = self.bridge.moment()
            part = TextPart(text=state(moment)).mark_as_temp()
            req.extra_user_content_parts.append(part)
            req.system_prompt = (req.system_prompt or "") + "\n" + GUIDE
            event.set_extra(MOMENT, moment)
            req.func_tool = tools
        except Exception:
            self.logger.exception("灵感字段接入失败，保留原生图流程")

    def limit(self, opts):
        cap = max(1, min(4, int(self.config.get("max_level", 2))))
        opts["level"] = min(cap, opts["level"])
        if opts["level"] < 2 and opts["emotion"] == "flirty":
            opts["emotion"] = "keep"

    def options(self, event, moment, opt, *, preview=False):
        key = (scope(event), preview)
        shown = self._rotations.get(key) or Rotation()
        history = self.recent(event)
        mood = getattr(moment.day, "mood_color", "") or ""
        style = getattr(moment.day, "outfit_style", "") or ""
        shots = plans(self.data, opt, mood, history, moment.now.hour, shown=shown)
        wardrobe = self.wardrobe(moment) if opt["outfit"] != "keep" else []
        clothes = outfits(
            self.data, opt, moment.now.month, wardrobe, history, style, shown=shown
        )
        shown.remember(shots, clothes)
        self._rotations[key] = shown
        self._rotations.move_to_end(key)
        if len(self._rotations) > 512:
            self._rotations.popitem(last=False)
        return shots, clothes

    @filter.on_using_llm_tool(priority=100)
    async def before_image(self, event: AstrMessageEvent, tool, tool_args):
        if tool.name != "aiimg_generate" or not isinstance(tool_args, dict):
            return
        moment = event.get_extra(MOMENT)
        if moment is None:
            return
        raw = tool_args.pop(FIELD, None)
        event.set_extra(PENDING, None)
        if not self.config.get("photo", True):
            return
        try:
            if raw is None or event.get_extra(optimizer.USED):
                return
            opt = parse(raw)
            if not opt:
                return
            has_image = protected_media(event.get_messages())
            if not can_enrich(tool_args, has_image=has_image):
                return
            self.limit(opt)
            opt = protect(tool_args, opt, has_image)
            shots, clothes = self.options(event, moment, opt)
            self.logger.info(
                "灵感优化开始 level=%s 候选拍法=%s 备选穿搭=%s",
                opt["level"],
                len(shots),
                len(clothes),
            )
            scheduled = ""
            if opt["outfit"] == "keep" and not (
                has_image
                or any(str(x).strip() for x in tool_args.get("character_outfits") or [])
                or set(tool_args.get("reference_roles") or []) & {"clothing", "outfit"}
                or (
                    tool_args.get("reference_image_ids")
                    and not tool_args.get("reference_roles")
                )
            ):
                scheduled = getattr(moment.day, "outfit", "") or ""
            history_notes = summaries(self.recent(event), self.data.features, opt)
            result = await optimizer.optimize(
                self.context,
                event,
                tool_args,
                opt,
                shots,
                clothes,
                self.logger,
                self.data,
                scheduled,
                recent=history_notes,
            )
            if result is None:
                return
            i, j, prompt, look = result
            changes = {"prompt": prompt}
            if j and tool_args.get("character_ids") == ["self"]:
                changes["character_outfits"] = [look]
            shot = (
                shots[i - 1].copy()
                if i
                else dict(
                    id="",
                    scene=opt["space"],
                    level=opt["level"],
                    pose="",
                    action="",
                    group="",
                    frame="",
                    view="",
                    face="",
                    light="",
                    mature=False,
                )
            )
            shot["outfit_id"] = clothes[j - 1][0] if j else ""
            if i or j:
                event.set_extra(PENDING, shot)
            tool_args.update(changes)
            self.logger.info("灵感优化完成 主方案=%d 穿搭=%d", i, j)
        except Exception as exc:
            self.logger.warning("灵感处理失败 (%s)，保留原参数", type(exc).__name__)

    @filter.on_llm_tool_respond()
    async def after_image(self, event: AstrMessageEvent, tool, tool_args, tool_result):
        if tool.name != "aiimg_generate":
            return
        shot = event.get_extra(PENDING)
        event.set_extra(PENDING, None)
        result = status_of(tool_result)
        if not shot or not result or result.get("mode") not in ("edit", "selfie_ref"):
            return
        if result.get("mode") == "edit" and (tool_args or {}).get("character_ids") != [
            "self"
        ]:
            return
        key = scope(event)
        task_id = str(result.get("task_id") or result.get("result_image_id") or "")
        rows = self.history.get(key, [])
        if task_id and any(r.get("task") == task_id for r in rows):
            return
        now = time.time()
        shot.update(time=now, task=task_id)
        self.history[key] = (rows + [shot])[-100:]
        self.history = {
            k: v
            for k, v in self.history.items()
            if v and v[-1]["time"] > now - 90 * 86400
        }
        temp = self.history_file.with_suffix(".tmp")
        temp.write_text(json.dumps(self.history, ensure_ascii=False), encoding="utf-8")
        temp.replace(self.history_file)
        self.logger.info(
            "已记录自拍方案 %s，工具状态 %s", shot["id"] or "自主构思", result["status"]
        )

    @filter.permission_type(filter.PermissionType.ADMIN)
    @filter.command("灵感状态")
    async def status(self, event: AstrMessageEvent):
        """检查图库、日程连接和本会话历史。"""
        self.connect()
        data = self.data
        moment = self.bridge.moment()
        day = moment.day
        recent = self.recent(event)
        label = "已接入" if self.bridge.daily else "未接入"
        policy = (
            "每个自然月一次"
            if self.worker
            and not self.worker.done()
            and self.config.get("auto_update", False)
            else "关闭"
        )
        last = describe(recent[-1]) if recent else "暂无"
        yield event.plain_result(
            f"灵感库 v1.0.0rc3 · 姿势 {len(data['poses'])} / 穿搭 {len(data['clothes'])} / 表情 {len(data['faces'])} / 光线 {len(data['lights'])}\n"
            f"其中成人向姿势 {len(data['mature'])} / 穿搭 {sum(c in ('内衣', '性感') for _, c, _ in data['clothes'])}\n"
            f"多维特征 {sum(len(t) for t in data.features.tags.values())} 条（本地补算 {data.features.rebuilt}） · MMR 多样性筛选\n"
            f"素材来源 {self.material} · 自动更新 {policy}\n"
            f"六种拍法 · LLM 优化一次 · {'开启' if self.config.get('photo', True) else '关闭'}\n"
            f"每日穿搭 {label} · 日程读取 {self.bridge.read_status}\n"
            f"本地时间 {moment.now:%m-%d %H:%M} · {moment.active or moment.reason}\n"
            f"当前日程 {getattr(day, 'outfit_style', '') or '未缓存或未连接'}\n"
            f"本会话近期已提交 {len(recent)} 次 · 上次 {last}"
        )

    @filter.permission_type(filter.PermissionType.ADMIN)
    @filter.command("灵感试拍")
    async def preview(self, event: AstrMessageEvent):
        """本地预演一次灵感筛选。可附 JSON，示例 /灵感试拍 {"level":"2","space":"seat","pose":"auto"}"""
        text = event.message_str.partition("灵感试拍")[2].strip()
        opts = parse(
            text
            or {
                "level": "1",
                "space": "room",
                "pose": "auto",
                "frame": "auto",
                "light": "auto",
                "emotion": "auto",
            }
        )
        if not opts:
            yield event.plain_result(
                '请填 JSON，例如 /灵感试拍 {"level":"2","space":"seat","pose":"auto"}'
            )
            return
        moment = self.bridge.moment()
        self.limit(opts)
        shots, clothes = self.options(event, moment, opts, preview=True)
        lines = [
            "灵感库 v1.0.0rc3 · 本地候选预览（不调用模型、不出图、不计入实拍历史）",
            f"本次选材等级 {opts['level']}",
            state(moment),
        ]
        lines.extend(f"{i}. {describe(row)}" for i, row in enumerate(shots, 1))
        if clothes:
            lines.append("自由穿搭")
            lines.extend(f"{i}. {desc}" for i, (_, desc) in enumerate(clothes, 1))
        else:
            lines.append("保持原穿搭")
        yield event.plain_result("\n".join(lines))

    @filter.permission_type(filter.PermissionType.ADMIN)
    @filter.command("灵感更新")
    async def update_catalog(self, event: AstrMessageEvent):
        """更新当前素材源，联网同步需预先开启。"""
        if self.refreshing.locked():
            yield event.plain_result("正在更新图库，请稍后查看灵感状态。")
            return
        try:
            await self.refresh()
        except Exception as exc:
            yield event.plain_result(
                f"更新未完成（{type(exc).__name__}），当前索引仍可使用。"
            )
            return
        yield event.plain_result(
            f"已更新，共 {len(self.data['poses'])} 个动作、{len(self.data['clothes'])} 套搭配、{len(self.data['faces'])} 种表情、{len(self.data['lights'])} 种光影。"
        )
