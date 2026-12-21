"""Validated snapshots and last-known-good rollback, independently per source."""

import asyncio
import os
import tempfile
from pathlib import Path

from . import catalog, releases, semantic
from .taxonomy import BUNDLED_VERSION

CHANNELS = {
    "local": "本地素材库",
    "managed": "GitHub 维护版",
    "mirror": "自定义更新源",
    "file": "离线素材包",
}
BUILTIN = "builtin"
MAX_RAW = 6_000_000


def atomic(path, blob):
    path.parent.mkdir(exist_ok=True, parents=True)
    with tempfile.NamedTemporaryFile(mode="wb", dir=path.parent, delete=False) as tmp:
        name = Path(tmp.name)
        try:
            tmp.write(blob)
            tmp.flush()
            os.fsync(tmp.fileno())
        except BaseException:
            tmp.close()
            name.unlink(missing_ok=True)
            raise
    try:
        os.replace(name, path)
    finally:
        name.unlink(missing_ok=True)


def read(path, maximum):
    with path.open("rb") as fp:
        data = fp.read(maximum + 1)
    if len(data) > maximum:
        raise ValueError("文件超过大小限制")
    return data


def _options(config):
    options = config.get("catalog_updates")
    return options if isinstance(options, dict) else {}


def _token(value):
    return isinstance(value, str) and (
        value == BUILTIN or releases.DIGEST.fullmatch(value)
    )


def _old_cache(folder):
    """Read an existing snapshot without running the retired sync client."""
    # The snapshot index is newer than the flat cache. Respect an explicit
    # rollback to the built-in library even if the old flat file still exists.
    root = folder / "libraries" / "legacy"
    pointer = root / "state.json"
    flat = folder / "posewear-text.json"
    if pointer.is_file():
        try:
            state = releases.parse_json(read(pointer, 4096), 4096)
            if isinstance(state, dict):
                for name in ("active", "previous"):
                    token = state.get(name)
                    if token == BUILTIN:
                        return None
                    if not _token(token):
                        continue
                    try:
                        blob = read(root / (token + ".json"), MAX_RAW)
                    except (OSError, ValueError):
                        continue
                    if semantic.checksum(blob) == token:
                        return blob
        except (OSError, ValueError):
            pass
        if not flat.is_file():
            raise ValueError("旧版素材缓存无效")
    return read(flat, MAX_RAW) if flat.is_file() else None


class LibraryStore:
    """The pointer file is the only commit point. Never overwrite custom.json."""

    def __init__(self, folder, config):
        settings = _options(config)
        mode = settings.get("source", "local")
        if not isinstance(mode, str) or mode not in CHANNELS:
            mode = "local"
        url = (
            settings.get("manifest_url", "")
            if mode == "mirror"
            else releases.DEFAULT_MANIFEST
        )
        self.url = url.strip() if isinstance(url, str) else ""
        slot = (
            mode + "-" + semantic.checksum(self.url.encode())[:16]
            if mode == "mirror"
            else mode
        )
        self.mode = mode
        self.root = folder / "libraries" / slot
        self.pointer = self.root / "state.json"
        self.path = folder / ("incoming.json" if mode == "file" else "custom.json")
        self.month_file = (
            folder / "last_auto_month.txt"
            if mode == "local"
            else self.root / "month.txt"
        )
        self.channel = CHANNELS[mode]
        self.old_cache_token = None
        self.warning = ""
        self.active = BUILTIN
        self.previous = None
        self.seen = ""
        self.data = None
        self._load()

    @property
    def label(self):
        if self.active == BUILTIN:
            title = "内置完整库"
        elif self.mode == "local":
            title = "旧版素材缓存" if self.active == self.old_cache_token else "自定义"
        else:
            title = self.channel + "缓存"
        return title + ("（" + self.warning + "）" if self.warning else "")

    def _decode(self, blob):
        obj = releases.parse_json(blob)
        if self.mode in ("file", "managed", "mirror"):
            return releases.read_package(obj)
        if not isinstance(obj, dict) or len(blob) > MAX_RAW:
            raise ValueError("本地素材格式或大小不符合要求")
        if "source" in obj:
            raw = {"format": obj.get("format"), "source": obj["source"]}
            data = releases.validate_source(raw)
        else:
            data = catalog.compile_catalog(obj)
        data.catalog_version = "本地-" + semantic.checksum(blob)[:10]
        return data

    def _read_snapshot(self, token):
        if token == BUILTIN:
            return catalog.read_file(catalog.BUNDLE)
        if not _token(token):
            raise ValueError("素材缓存编号异常")
        blob = read(self.root / (token + ".json"), releases.MAX_PACKAGE)
        if semantic.checksum(blob) != token:
            raise ValueError("素材缓存校验失败")
        return self._decode(blob)

    def _load(self):
        # Starting/reloading a plugin never initiates network I/O.
        if self.pointer.is_file():
            try:
                state = releases.parse_json(read(self.pointer, 4096), 4096)
                if not isinstance(state, dict) or not _token(state.get("active")):
                    raise ValueError("无效的素材指针")
                current = state["active"]
                previous = state.get("previous")
                if previous is not None and not _token(previous):
                    raise ValueError("无效的备份指针")
                self.seen = (
                    state.get("seen", "") if isinstance(state.get("seen"), str) else ""
                )
                if self.mode == "local" and _token(state.get("old_cache")):
                    self.old_cache_token = state["old_cache"]
                try:
                    self.data = self._read_snapshot(current)
                    self.active, self.previous = current, previous
                except Exception:
                    if not previous:
                        raise
                    self.data = self._read_snapshot(previous)
                    self.active = previous
                    self.warning = "当前缓存损坏，已回退"
                if (
                    self.mode in ("managed", "mirror", "file")
                    and self.active != BUILTIN
                    and state.get("bundle") != BUNDLED_VERSION
                    and releases.version(self.data.catalog_version)
                    < releases.version(BUNDLED_VERSION)
                ):
                    self._commit(BUILTIN, self._read_snapshot(BUILTIN))
            except Exception:
                self.warning = "缓存不可用，沿用可读库"
        if self.data is None:
            self.data = self._read_snapshot(BUILTIN)
        if self.mode == "local":
            try:
                self._local(force=False)
            except Exception:
                self.warning = "本地文件无效，沿用可读库"

    def _commit(self, token, data, *, blob=None, seen=None):
        if not _token(token):
            raise ValueError("素材编号异常")
        changed = token != self.active
        previous = self.active if changed else self.previous
        marker = self.seen if seen is None else seen
        state = {
            "active": token,
            "previous": previous,
            "seen": marker,
            "bundle": BUNDLED_VERSION,
        }
        if (
            self.mode == "local"
            and self.old_cache_token in (token, previous)
            and self.old_cache_token
        ):
            state["old_cache"] = self.old_cache_token
        if blob is not None:
            if semantic.checksum(blob) != token:
                raise ValueError("缓存与校验码不符")
            atomic(self.root / (token + ".json"), blob)
        atomic(self.pointer, semantic.canonical(state))
        # Only after the pointer rename succeeds may any reader see the new data.
        old_previous = self.previous
        self.active, self.previous, self.data, self.seen = token, previous, data, marker
        self.warning = ""
        if old_previous and old_previous not in (BUILTIN, token, previous):
            try:
                (self.root / (old_previous + ".json")).unlink(missing_ok=True)
            except OSError:
                pass
        return changed

    def _local(self, force):
        custom = self.path.is_file()
        blob = read(self.path, MAX_RAW) if custom else _old_cache(self.path.parent)
        if blob is None:
            if self.active == BUILTIN or (not force and self.seen == BUILTIN):
                return False
            return self._commit(BUILTIN, self._read_snapshot(BUILTIN), seen=BUILTIN)
        token = semantic.checksum(blob)
        if not custom:
            self.old_cache_token = token
        elif self.old_cache_token == token:
            self.old_cache_token = None
        if not force and token == self.seen:
            return False
        if token == self.active:
            if self.seen != token or self.warning:
                self._commit(token, self.data, seen=token)
            return False
        data = self._decode(blob)
        return self._commit(token, data, blob=blob, seen=token)

    def _install(self, blob):
        token = semantic.checksum(blob)
        if token == self.active:
            return False
        data = self._decode(blob)
        newest = releases.version(data.catalog_version)
        current = releases.version(self.data.catalog_version)
        if newest < current:
            raise ValueError("不接受旧版素材，请使用回滚")
        if newest == current:
            if (
                data["source"] != self.data["source"]
                or data.semantic != self.data.semantic
            ):
                raise ValueError("版本相同但内容不同")
            return False
        return self._commit(token, data, blob=blob)

    async def refresh(self):
        if self.mode == "local":
            return await asyncio.to_thread(self._local, True)
        if self.mode == "file":
            blob = await asyncio.to_thread(read, self.path, releases.MAX_PACKAGE)
        else:
            pack = await asyncio.wait_for(
                releases.download(self.url, self.data.catalog_version), timeout=65
            )
            if pack is None:
                return False
            blob = semantic.canonical(pack)
        return await asyncio.to_thread(self._install, blob)

    def rollback(self):
        if self.previous is None:
            return False
        last = self.previous
        return self._commit(last, self._read_snapshot(last))
