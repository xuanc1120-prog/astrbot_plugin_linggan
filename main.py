import asyncio
import hashlib
import json
import re
import time
from collections import OrderedDict
from dataclasses import dataclass

from astrbot.api.event import AstrMessageEvent, MessageChain, filter
from astrbot.api.star import Context, Star, StarTools
from astrbot.core.agent.message import TextPart

from . import optimizer
from .adapters import (
    FREE,
    SELFIE_IMAGE,
    TOOL_NAMES,
    identify,
    mentions_other,
    permitted,
    single_request,
)
from .bridge import SCHEDULER, ScheduleBridge, recent_outfits
from .integration import (
    FIELD,
    can_enrich,
    extend,
    guide,
    protect,
    protected_media,
    state,
)
from .planner import Rotation, clothing_level, describe, outfits, plans
from .preferences import (
    LABELS,
    STRENGTHS,
    admin_confirmation,
    decode_options,
    level_cap,
    prepare,
    strength,
    unique,
)
from .review import ConstraintError, assess, history_row, normalized
from .selection import summaries
from .storage import LibraryStore, atomic
from .taxonomy import BUNDLED_VERSION, VERSION
from .timetable import business_date, cutoff

NAME = "astrbot_plugin_linggan"
PENDING = NAME + "_shot"
MOMENT = NAME + "_moment"
ROUTES = NAME + "_routes"


def scope(event):
    # No raw user IDs, chat text, prompts or reference images in the history.
    ident = [event.get_self_id(), event.unified_msg_origin, event.get_sender_id()]
    return hashlib.sha256(json.dumps(ident, default=str).encode()).hexdigest()


@dataclass(frozen=True)
class Pending:
    adapter: object
    scope_key: str
    fingerprints: frozenset
    row: dict | None
    decision: str
    note: str


def fingerprint(tool, args):
    """Handler hooks can see either the original args or filtered, edited args."""
    props = tool.parameters["properties"]
    fields = {k: v for k, v in args.items() if k != FIELD and k in props}
    return hashlib.sha256(
        json.dumps(fields, sort_keys=True, default=str).encode()
    ).digest()


def stopped(event):
    return bool(
        event.get_extra("agent_stop_requested")
        or event.get_extra("agent_user_aborted")
        or getattr(event, "is_stopped", lambda: False)()
    )


def status_of(result):
    if not result or getattr(result, "isError", False):
        return None
    for part in getattr(result, "content", None) or []:
        text = getattr(part, "text", None)
        if not isinstance(text, str):
            continue
        text = text.lstrip()
        if not text.startswith("{"):
            _, marker, text = text.partition("Store this task summary for follow-ups: ")
            if not marker:
                continue
        try:
            info, _ = json.JSONDecoder(object_pairs_hook=unique).raw_decode(
                text.lstrip()
            )
        except (ValueError, RecursionError):
            continue
        if (
            isinstance(info, dict)
            and info.get("status") in ("accepted", "completed")
            and info.get("mode") in ("edit", "selfie_ref")
            and info.get("task_kind", "single") == "single"
        ):
            token = info.get("task_id") or info.get("result_image_id")
            if type(token) in (int, str) and str(token).strip():
                return info
    return None


def receipt(adapter, args, result):
    if not adapter.gitee:
        return {"status": "completed"} if adapter.confirmed(result) else None
    info = status_of(result)
    if info and info["mode"] == "edit" and args.get("character_ids") != ["self"]:
        return None
    return info


def submission(adapter, args, draft, props, opt, shots, clothes, result):
    """Build a proposed update in isolation. No event, tool or history writes."""
    i, j = result.shot, result.outfit
    body = adapter.new_text(args, result.prompt)
    native_look = (
        result.garment
        if j
        and "character_outfits" in props
        and adapter.gitee
        and args.get("character_ids") == ["self"]
        else ""
    )
    review = assess(
        draft,
        body or draft,
        opt,
        shots,
        i,
        result.sources,
        supplementary=not adapter.gitee,
        garment=result.garment,
        outfit_changed=bool(native_look),
    )
    outfit_id = (
        clothes[j - 1][0] if j and (native_look or result.garment not in draft) else ""
    )
    detail = review.describe(
        i, j, supplementary=not adapter.gitee, outfit_adopted=bool(outfit_id)
    )
    if review.unchanged:
        return {}, None, detail
    changes = adapter.changes(args, body, native_look)
    if not changes:
        return {}, None, "合并后无新增内容或超长，保留原稿"
    if j and result.garment not in changes[adapter.field]:
        raise ConstraintError("outfit removed while merging")
    if normalized(body) == normalized(draft):
        changes.pop(adapter.field, None)
    level = shots[i - 1]["level"] if i else opt["level"]
    row = history_row(shots, review.linked, outfit_id, level)
    return changes, row, detail


class Linggan(Star):
    def __init__(self, context: Context, config):
        super().__init__(context)
        self.config = config
        self.folder = StarTools.get_data_dir(NAME)
        self.store = LibraryStore(self.folder, config)
        self.last_attempt = self.store.month_file
        self.history_file = self.folder / "history.json"
        self.data = self.store.data
        if self.store.warning:
            self.logger.warning("灵感库 %s", self.store.warning)
        self.history = {}
        self._rotations = OrderedDict()
        self._decisions = OrderedDict()
        self._available = OrderedDict()
        if self.history_file.exists():
            try:
                saved = json.loads(self.history_file.read_text(encoding="utf-8"))
                if isinstance(saved, dict):
                    for key, rows in saved.items():
                        if not isinstance(rows, list):
                            continue
                        valid = [
                            row
                            for row in rows
                            if isinstance(row, dict)
                            and isinstance(row.get("time"), (float, int))
                            and type(row.get("level", 1)) is int
                        ]
                        if valid:
                            self.history[key] = valid[-100:]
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
        if self.config.get("auto_update") is True:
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

    def mark_month(self, month):
        atomic(self.last_attempt, month.encode("ascii"))

    async def notify_success(self, summary):
        options = self.config.get("catalog_updates", {})
        if not isinstance(options, dict) or options.get("notify") is not True:
            return
        try:
            target = options.get("session", "").strip()
            user = re.fullmatch(r"[^:\s]+:FriendMessage:([^:\s]+)", target)
            admins = self.context.get_config().get("admins_id", [])
            if not user or user[1] not in {str(v) for v in admins}:
                self.logger.warning("未设置有效的管理员私聊会话，跳过素材更新通知")
                return
            await self.context.send_message(target, MessageChain().message(summary))
        except Exception as exc:
            self.logger.warning("素材已经更新，通知未发送 (%s)", type(exc).__name__)

    def counts(self):
        data = self.data
        return (
            f"姿势 {len(data['poses'])} / 穿搭 {len(data['clothes'])} / "
            f"表情 {len(data['faces'])} / 光影 {len(data['lights'])}"
        )

    async def refresh(self, *, automatic=False, rollback=False):
        async with self.refreshing:
            month = time.strftime("%Y-%m")
            if automatic:
                if self.config.get("auto_update") is not True:
                    return None
                if (
                    self.last_attempt.is_file()
                    and self.last_attempt.read_text(encoding="utf8").strip() >= month
                ):
                    return None
                self.mark_month(month)
            if rollback:
                changed = await asyncio.to_thread(self.store.rollback)
                if not changed:
                    return "没有可用的上一版素材。"
            else:
                changed = await self.store.refresh()
            if not automatic:
                try:
                    self.mark_month(month)
                except OSError:
                    self.logger.warning("本月更新标记写入失败")
            old = self.data.catalog_version
            self.data = self.store.data
            if changed:
                self._rotations.clear()
                action = "已回滚" if rollback else "已更新"
                message = f"灵感素材{action} · {old} → {self.data.catalog_version} · {self.counts()}"
            else:
                message = (
                    f"当前来源没有更新 · {self.data.catalog_version} · {self.counts()}"
                )
        if automatic and changed:
            await self.notify_success(message)
        return message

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

    def trigger_label(self):
        if not self.config.get("photo", True):
            return "关闭"
        return (
            "自拍时自动提供灵感"
            if self.config.get("force_selfie") is True
            else "仅响应有效传参"
        )

    def note(self, event, label, message):
        key = scope(event)
        self._decisions[key] = f"{time.strftime('%m-%d %H:%M')} · {label} · {message}"
        self._decisions.move_to_end(key)
        if len(self._decisions) > 512:
            self._decisions.popitem(last=False)

    @filter.on_llm_request(priority=-25)
    async def inspire(self, event: AstrMessageEvent, req):
        if not self.config.get("photo", True):
            return
        try:
            tools, routes, blocked = extend(
                getattr(req, "func_tool", None),
                automatic=self.config.get("force_selfie") is True,
            )
            if getattr(req, "func_tool", None) is not None:
                key = scope(event)
                self._available[key] = (
                    "、".join(item.label for item in routes.values())
                    or "未找到可用的自拍工具"
                )
                self._available.move_to_end(key)
                if len(self._available) > 512:
                    self._available.popitem(last=False)
            if blocked:
                self.note(event, "同名工具", "已跳过 " + "、".join(sorted(blocked)))
            if tools is None:
                return
            moment = self.bridge.moment()
            part = TextPart(text=state(moment)).mark_as_temp()
            req.extra_user_content_parts.append(part)
            req.system_prompt = (req.system_prompt or "") + "\n" + guide(routes)
            event.set_extra(MOMENT, moment)
            event.set_extra(ROUTES, routes)
            req.func_tool = tools
        except Exception:
            self.logger.exception("灵感字段接入失败，保留原生图流程")

    def options(self, event, moment, opt, *, preview=False):
        if opt.invalid_constraints:
            return [], []
        key = (scope(event), preview)
        shown = self._rotations.get(key) or Rotation()
        history = self.recent(event)
        mood = getattr(moment.day, "mood_color", "") or ""
        style = getattr(moment.day, "outfit_style", "") or ""
        shots = plans(self.data, opt, mood, history, moment.now.hour, shown=shown)
        if not shots and not all(
            opt.filters[k] == "keep" for k in ("pose", "frame", "emotion", "light")
        ):
            return [], []
        if opt.close_only:
            clothes = []
        else:
            wardrobe = self.wardrobe(moment) if opt.filters["outfit"] != "keep" else []
            clothes = outfits(
                self.data,
                opt,
                moment.now.month,
                wardrobe,
                history,
                style,
                shown=shown,
                shots=shots,
            )
            if not clothes and any(
                opt.rule(k).mandatory for k in ("style", "structure")
            ):
                return [], []
        shown.remember(shots, clothes)
        self._rotations[key] = shown
        self._rotations.move_to_end(key)
        if len(self._rotations) > 512:
            self._rotations.popitem(last=False)
        return shots, clothes

    @filter.on_using_llm_tool(priority=100)
    async def before_image(self, event: AstrMessageEvent, tool, tool_args):
        if tool.name not in TOOL_NAMES or not isinstance(tool_args, dict):
            return
        adapter = (event.get_extra(ROUTES) or {}).get(tool.name)
        if not adapter or identify(tool) != adapter:
            return
        # Only consume our own request-local field; never touch a native parameter.
        raw = tool_args.pop(FIELD, None)
        if not self.config.get("photo", True):
            return
        moment = event.get_extra(MOMENT)
        if moment is None or event.get_extra(optimizer.USED):
            return

        def skip(reason):
            self.note(event, adapter.label, reason)
            self.logger.info("灵感跳过 %s · %s", adapter.label, reason)

        try:
            request = prepare(raw, self.config)
            if request is None:
                skip("未填写灵感参数" if raw is None else "灵感参数无效")
                return
            if not single_request(tool_args):
                skip("多张、动图、返回文件或带有透传参数")
                return
            parts = event.get_messages() or []
            has_image = protected_media(parts)
            draft = adapter.draft(tool_args)
            if not draft:
                if not isinstance(tool_args.get(adapter.field, ""), str):
                    skip("草稿格式不匹配")
                    return
                if not (adapter.gitee or adapter.field in ("prompt", "extra_request")):
                    skip("缺少自拍动作描述")
                    return
                draft = "根据本轮要求为 Bot 拍摄一张单人新照。"
            if not request.accepts_draft(draft) or (
                request.edit_span and not adapter.gitee
            ):
                skip("保留片段或局部范围无效，保留原稿")
                return
            if adapter.gitee:
                if not can_enrich(dict(tool_args, prompt=draft), has_image=has_image):
                    skip("非 Bot 单人新照、修图或人物参考不明确")
                    return
            elif has_image or mentions_other(parts, event):
                # These tools merge quoted images and avatars internally without
                # declaring their roles. Do not infer an identity or edit intent.
                skip("含未标注用途的图片、引用或其他人物")
                return
            if not await permitted(tool, event):
                skip("工具权限未通过，未请求优化")
                return
            if event.get_extra(optimizer.USED) or not self.config.get("photo", True):
                return
            if stopped(event):
                skip("本轮已经停止")
                return
            mode = strength(self.config)
            label = f"{request.source} · {STRENGTHS[mode][0]}"
            protected = protect(tool_args, request.filters, has_image)
            request.lock(protected)
            if "background" in (tool_args.get("reference_roles") or []):
                request.lock_scene()
            opt = request.packet()
            data = self.data
            shots, clothes = self.options(event, moment, request)
            if not shots and not clothes:
                skip(
                    label + " · " + ("；".join(request.notes) or "全部保留，无待优化项")
                )
                return
            scheduled = ""
            if (
                adapter != SELFIE_IMAGE
                and (opt["outfit"] == "keep" or request.offer_only)
                and not (
                    has_image
                    or any(
                        str(x).strip() for x in tool_args.get("character_outfits") or []
                    )
                    or set(tool_args.get("reference_roles") or [])
                    & {"clothing", "outfit"}
                    or (
                        tool_args.get("reference_image_ids")
                        and not tool_args.get("reference_roles")
                    )
                )
            ):
                scheduled = getattr(moment.day, "outfit", "") or ""
            history_notes = summaries(self.recent(event), self.data.features, opt)
            result = await optimizer.optimize(
                self.context,
                event,
                dict(tool_args, prompt=draft),
                opt,
                shots,
                clothes,
                self.logger,
                data,
                scheduled,
                moment=moment,
                recent=history_notes,
                supplementary=not adapter.gitee,
                strength=mode,
                settings=optimizer.Settings.read(self.config),
                label=f"{adapter.label} · {label}",
            )
            timing = event.get_extra(optimizer.TIMING)
            if timing:
                label = f"{label} · {timing}"
            if result is None:
                skip(
                    label
                    + " · "
                    + (event.get_extra(optimizer.REASON) or "优化未采用，保留原稿")
                )
                return
            if not self.config.get("photo", True) or stopped(event):
                skip(f"{label} · 已停止或关闭，保留原稿")
                return
            merge = (
                adapter,
                tool_args.copy(),
                draft,
                tool.parameters["properties"],
                opt,
                shots,
                clothes,
                result,
            )
            try:
                if max(len(draft), len(result.prompt)) > 800:
                    changes, row, detail = await asyncio.to_thread(submission, *merge)
                else:
                    changes, row, detail = submission(*merge)
            except ConstraintError:
                skip(f"{label} · 约束回退，保留原稿")
                return
            if not self.config.get("photo", True) or stopped(event):
                skip(f"{label} · 已停止或关闭，保留原稿")
                return
            decision = f"{label} · {detail}"
            if not changes:
                self.note(event, adapter.label, decision)
                self.logger.info("灵感处理 %s · %s", adapter.label, decision)
                return

            # AstrBot 4.28–4.30 reports the original provider arguments for
            # direct handlers and may report edited arguments for proxies.
            keys = frozenset(
                (
                    fingerprint(tool, tool_args),
                    fingerprint(tool, {**tool_args, **changes}),
                )
            )
            if adapter == FREE:
                decision += " · 后台结果未确认"
            self.note(event, adapter.label, decision)
            if adapter != FREE:
                key = scope(event)
                event.set_extra(
                    PENDING,
                    Pending(
                        adapter,
                        key,
                        keys,
                        row,
                        decision,
                        self._decisions[key],
                    ),
                )
            tool_args.update(changes)
            self.logger.info("灵感处理 %s · %s", adapter.label, decision)
        except Exception as exc:
            self.note(event, adapter.label, "处理异常，保留原稿")
            self.logger.warning("灵感处理失败 (%s)，保留原参数", type(exc).__name__)

    def remember(self, key, row, result):
        raw = result.get("task_id") or result.get("result_image_id") or ""
        task_id = str(raw)
        if task_id and (
            not re.fullmatch(r"[\w.:-]{1,160}", task_id)
            or optimizer.SENSITIVE.search(task_id)
        ):
            task_id = hashlib.sha256(task_id.encode()).hexdigest()
        rows = self.history.get(key, [])
        if task_id and any(r.get("task") == task_id for r in rows):
            return "重复任务，未重复记录"
        now = time.time()
        shot = dict(row, time=now, task=task_id)
        updated = {
            k: v
            for k, v in self.history.items()
            if v and v[-1].get("time", 0) > now - 90 * 86400
        }
        updated[key] = (rows + [shot])[-100:]
        atomic(self.history_file, json.dumps(updated, ensure_ascii=False).encode())
        self.history = updated
        return "已记入避重历史"

    @filter.on_llm_tool_respond()
    async def after_image(self, event: AstrMessageEvent, tool, tool_args, tool_result):
        pending = event.get_extra(PENDING)
        if (
            not isinstance(pending, Pending)
            or not isinstance(tool_args, dict)
            or scope(event) != pending.scope_key
            or identify(tool) != pending.adapter
            or fingerprint(tool, tool_args) not in pending.fingerprints
        ):
            return
        event.set_extra(PENDING, None)
        if stopped(event) or not self.config.get("photo", True):
            status = "已停止或关闭，未记录"
        else:
            result = receipt(pending.adapter, tool_args, tool_result)
            if not result:
                status = "工具未确认，未记录"
            else:
                status = (
                    "工具已受理" if result["status"] == "accepted" else "工具已完成"
                )
                if pending.row is not None:
                    try:
                        status += " · " + self.remember(
                            pending.scope_key, pending.row, result
                        )
                    except (ValueError, OSError, TypeError):
                        status += " · 历史保存失败"
                else:
                    status += " · 无可核对候选，未记录"
        if self._decisions.get(pending.scope_key) == pending.note:
            self.note(event, pending.adapter.label, f"{pending.decision} · {status}")
        self.logger.info("灵感回执 %s · %s", pending.adapter.label, status)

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
        available = self._available.get(scope(event), "等待聊天请求")
        if not self.config.get("photo", True):
            available = "聊天自拍灵感已关闭"
        total = sum(len(t) for t in data.semantic.values())
        active = sum(data.coverage.values())
        section = self.config.get("random_preferences")
        scope_mode = (
            "始终限制候选"
            if isinstance(section, dict) and section.get("scope") == "always"
            else "仅补缺项"
        )
        rollback = "有" if self.store.previous else "无"
        confirmation = "开（仅补漏填）" if admin_confirmation(self.config) else "关"
        yield event.plain_result(
            f"灵感库 v{VERSION} · {self.counts()}\n"
            f"素材版本 {data.catalog_version} · 内置 {BUNDLED_VERSION} · 分类规范 v{data.taxonomy}\n"
            f"语义索引 {active}/{total} · 其余 {total - active} 条按基础特征匹配 · 偏好范围 {scope_mode}\n"
            f"需成年确认的姿势 {len(data['mature'])} / 穿搭 {sum(clothing_level(data, k) > 1 for k, _, _ in data['clothes'])}\n"
            f"自拍候选最高等级 {level_cap(self.config)} · 管理员确认成年且着装 {confirmation}\n"
            f"多维特征 {sum(len(t) for t in data.features.tags.values())} 条（本地补算 {data.features.rebuilt}） · MMR 多样性筛选\n"
            f"使用 {self.store.label} · 更新来源 {self.store.channel} · 自动更新 {policy} · 备份 {rollback}\n"
            f"聊天自拍 {self.trigger_label()} · 创作强度 {STRENGTHS[strength(self.config)][0]} · 每条消息最多优化一次\n"
            f"{optimizer.Settings.read(self.config).describe()}\n"
            f"最近聊天可用工具 {available}\n"
            f"最近一次处理 {self._decisions.get(scope(event), '暂无记录（仅本次加载后）')}\n"
            f"每日穿搭 {label} · 日程读取 {self.bridge.read_status}\n"
            f"本地时间 {moment.now:%m-%d %H:%M} · {moment.reason}\n"
            f"当前日程 {'有穿搭缓存' if getattr(day, 'outfit', '') else '未缓存或未连接'}\n"
            f"本会话近期避重记录 {len(recent)} 条 · 上次 {last}"
        )

    @filter.permission_type(filter.PermissionType.ADMIN)
    @filter.command("灵感试拍")
    async def preview(self, event: AstrMessageEvent):
        """本地预演一次灵感筛选。可附 JSON，示例 /灵感试拍 {"level":"2","space":"seat","pose":"auto"}"""
        text = event.message_str.partition("灵感试拍")[2].strip()
        try:
            if len(text) > 4096:
                raise ValueError()
            raw = json.loads(text, object_pairs_hook=unique) if text else {}
            if not isinstance(raw, dict):
                raise ValueError()
        except (ValueError, RecursionError):
            yield event.plain_result(
                '请填 JSON 对象，例如 /灵感试拍 {"pose":"sit","outfit":"daily"}'
            )
            return
        request = prepare(raw, self.config, preview=True)
        valid, _, details = decode_options(raw)
        ignored = (set(raw) - set(valid)) - {"adult", "detail", "preserve", "edit_span"}
        if "detail" in raw and (
            not isinstance(raw["detail"], dict) or len(details) != len(raw["detail"])
        ):
            ignored.add("detail")
        if "adult" in raw and type(raw["adult"]) is not bool:
            ignored.add("adult")
        if ignored:
            request.note(
                "未识别或无效的字段已忽略 · " + "、".join(sorted(ignored))[:100]
            )
        moment = self.bridge.moment()
        shots, clothes = self.options(event, moment, request, preview=True)
        level = "、".join(request.choices["level"]) or "无"
        missing = "、".join(LABELS[k][0] for k in request.missing) or "无"
        lines = [
            f"灵感库 v{VERSION} · 本地试拍 · {request.source} · {STRENGTHS[strength(self.config)][0]}",
            "不调用模型、不出图、不计入实拍历史",
            f"可用等级 {level} · 缺省项 {missing}",
            state(moment),
            *request.notes,
            f"候选拍法 {len(shots)} 组",
        ]
        lines.extend(
            f"{i}. [{row['level']}级] {describe(row)}" for i, row in enumerate(shots, 1)
        )
        if clothes:
            lines.append(
                f"备选穿搭 {len(clothes)} 套"
                + ("（未授权换装时沿用原穿搭）" if request.offer_only else "")
            )
            lines.extend(f"{i}. {desc}" for i, (_, desc) in enumerate(clothes, 1))
        elif not request.close_only:
            lines.append("保留原穿搭")
        if not shots and not clothes:
            lines.append("实拍时将沿用原稿，不请求优化。")
        yield event.plain_result("\n".join(lines))

    @filter.permission_type(filter.PermissionType.ADMIN)
    @filter.command("灵感更新")
    async def update_catalog(self, event: AstrMessageEvent):
        """按所选来源重读本地文件、导入离线包或检查在线素材版本。"""
        yield event.plain_result(await self.change_catalog())

    @filter.permission_type(filter.PermissionType.ADMIN)
    @filter.command("灵感回滚")
    async def revert_catalog(self, event: AstrMessageEvent):
        """恢复当前来源上一套通过校验的素材。"""
        yield event.plain_result(await self.change_catalog(rollback=True))

    async def change_catalog(self, *, rollback=False):
        if self.refreshing.locked():
            return "素材库正忙，请稍后查看 /灵感状态。"
        try:
            return await self.refresh(rollback=rollback)
        except Exception as exc:
            self.logger.warning("素材变更失败 (%s)，继续使用原索引", type(exc).__name__)
            if (
                isinstance(exc, FileNotFoundError)
                and self.store.mode == "file"
                and not rollback
            ):
                return "未找到 incoming.json，请在插件数据目录放入离线素材包。当前索引仍可使用。"
            action = "回滚" if rollback else "更新"
            prompt = (
                "校验失败，请检查来源、版本和分类"
                if isinstance(exc, ValueError)
                else type(exc).__name__
            )
            return f"{action}未完成（{prompt}），当前索引仍可使用。"
