"""Portable data-only releases shared with the offline review utility."""

import hashlib
import ipaddress
import json
import re
from urllib.parse import urljoin, urlsplit

from . import semantic, text_source
from .taxonomy import TAXONOMY

DEFAULT_MANIFEST = (
    "https://raw.githubusercontent.com/xuanc1120-prog/"
    "astrbot_plugin_linggan/main/catalog/manifest.json"
)
MAX_PACKAGE = 10_000_000
MAX_MANIFEST = 8_192
DIGEST = re.compile(r"[0-9a-f]{64}")
PACKAGE_TYPE = "linggan-library"
MANIFEST_TYPE = "linggan-manifest"


def parse_json(blob, limit=MAX_PACKAGE):
    if not 0 < len(blob) <= limit:
        raise ValueError("文件为空或超过大小限制")

    def unique(pairs):
        result = dict(pairs)
        if len(result) != len(pairs):
            raise ValueError("JSON 出现重复字段")
        return result

    def invalid(_):
        raise ValueError("数值异常")

    try:
        return json.loads(
            blob.decode("utf-8-sig"), object_pairs_hook=unique, parse_constant=invalid
        )
    except (UnicodeError, RecursionError, json.JSONDecodeError) as exc:
        raise ValueError("需要 UTF-8 JSON") from exc


def version(value):
    if not isinstance(value, str) or not re.fullmatch(
        r"20[0-9]{2}\.(?:0[1-9]|1[0-2])\.[1-9][0-9]{0,5}", value
    ):
        raise ValueError("素材版本应为 YYYY.MM.修订号")
    return tuple(map(int, value.split(".")))


def _header(obj, kind, fields):
    if (
        not isinstance(obj, dict)
        or set(obj) != {"kind", "version", "taxonomy", "sha256", *fields}
        or obj["kind"] != kind
    ):
        raise ValueError("素材文件类型或字段不符")
    if type(obj["taxonomy"]) is not int or obj["taxonomy"] != TAXONOMY:
        raise ValueError("分类规范不兼容，请先更新插件")
    version(obj["version"])
    if not isinstance(obj["sha256"], str) or not DIGEST.fullmatch(obj["sha256"]):
        raise ValueError("缺少完整校验码")


def validate_source(obj):
    if (
        not isinstance(obj, dict)
        or set(obj) != {"format", "source"}
        or type(obj["format"]) is not int
        or obj["format"] != text_source.FORMAT
    ):
        raise ValueError("需要格式 6 的文字库")
    src = obj["source"]
    if not isinstance(src, dict) or set(src) != set(text_source.SOURCES):
        raise ValueError("素材来源分组不匹配")
    for kind, records in src.items():
        if not isinstance(records, dict) or not 1 <= len(records) <= 6000:
            raise ValueError("素材分组大小异常")
        for key, row in records.items():
            if (
                not isinstance(key, str)
                or not re.fullmatch(r"[\w-]{1,80}", key)
                or not isinstance(row, dict)
            ):
                raise ValueError("素材编号或条目无效")
            for field, value in row.items():
                if field == "a":
                    if type(value) is not int or value not in (0, 1):
                        raise ValueError("等级标记异常")
                elif field == "angles":
                    if not isinstance(value, list) or not 1 <= len(value) <= 12:
                        raise ValueError("素材视角数量异常")
                    for point in value:
                        if (
                            not isinstance(point, dict)
                            or not point
                            or set(point) - {"zh", "en", "ja"}
                            or any(
                                not isinstance(v, str) or len(v) > 512 or "\x00" in v
                                for v in point.values()
                            )
                        ):
                            raise ValueError("素材视角异常")
                elif (
                    field not in text_source.TEXT_FIELDS
                    or not isinstance(value, str)
                    or len(value) > 2000
                    or "\x00" in value
                ):
                    raise ValueError("素材原文类型或长度异常")
            required = {"zh", "en", "cat"}
            required.update(
                {
                    "expressions": {"ti"},
                    "lights": {"line", "setting"},
                    "costumes": {"kw"},
                }.get(kind, set())
            )
            if any(not row.get(k, "").strip() for k in required):
                raise ValueError("缺少必要原文")
    data = text_source.from_local(obj)
    if data["source"] != src:
        raise ValueError("原文未经标准化")
    return data


def read_package(pack):
    _header(pack, PACKAGE_TYPE, ("catalog", "entries"))
    body = {k: v for k, v in pack.items() if k != "sha256"}
    if semantic.checksum(semantic.canonical(body)) != pack["sha256"]:
        raise ValueError("素材包内容校验失败")
    data = validate_source(pack["catalog"])
    semantic.apply(data, pack["entries"], pack["version"], strict=True)
    return data


def build_package(raw, entries, number):
    version(number)
    pack = {
        "kind": PACKAGE_TYPE,
        "version": number,
        "taxonomy": TAXONOMY,
        "catalog": raw,
        "entries": entries,
    }
    pack["sha256"] = semantic.checksum(semantic.canonical(pack))
    read_package(pack)
    payload = semantic.canonical(pack)
    manifest = {
        "kind": MANIFEST_TYPE,
        "taxonomy": TAXONOMY,
        "version": number,
        "file": f"linggan-{number}.json",
        "bytes": len(payload),
        "sha256": semantic.checksum(payload),
    }
    check_manifest(manifest)
    return payload, manifest


def check_manifest(manifest):
    _header(manifest, MANIFEST_TYPE, ("file", "bytes"))
    if (
        manifest["file"] != f"linggan-{manifest['version']}.json"
        or type(manifest["bytes"]) is not int
        or not 0 < manifest["bytes"] <= MAX_PACKAGE
    ):
        raise ValueError("文件名或声明大小异常")


def verify_payload(blob, manifest):
    check_manifest(manifest)
    if (
        len(blob) != manifest["bytes"]
        or hashlib.sha256(blob).hexdigest() != manifest["sha256"]
    ):
        raise ValueError("下载文件校验失败")
    pack = parse_json(blob)
    if not isinstance(pack, dict) or pack.get("version") != manifest["version"]:
        raise ValueError("清单与素材包版本不符")
    return pack


def validate_url(address):
    if (
        not isinstance(address, str)
        or len(address) > 2048
        or re.search(r"[\s\\\x00-\x1f]", address)
    ):
        raise ValueError("请设置可信的 HTTPS 清单地址")
    url = urlsplit(address)
    host = (url.hostname or "").rstrip(".").lower()
    if (
        url.scheme != "https"
        or not host
        or url.username is not None
        or url.password is not None
        or url.query
        or url.fragment
        or not url.path.endswith("/manifest.json")
        or url.port not in (None, 443)
        or host == "localhost"
        or host.endswith((".localhost", ".local"))
    ):
        raise ValueError("仅支持不含凭据的 HTTPS manifest.json 地址")
    try:
        addr = ipaddress.ip_address(host)
    except ValueError:
        if not re.fullmatch(r"(?:[a-z0-9-]+\.)+[a-z][a-z0-9-]*", host):
            raise ValueError("请使用可信的公网域名") from None
    else:
        if not addr.is_global:
            raise ValueError("请使用可信的公网地址")


async def download(address, installed):
    """Pull a small manifest first. Older/same releases never replace a snapshot."""
    import httpx

    validate_url(address)
    async with httpx.AsyncClient(timeout=15, follow_redirects=False) as client:

        async def read(url, limit):
            buf = bytearray()
            async with client.stream(
                "GET",
                url,
                headers={"Accept": "application/json", "Accept-Encoding": "identity"},
            ) as response:
                response.raise_for_status()
                if (
                    response.status_code != 200
                    or response.headers.get("Content-Encoding", "identity")
                    != "identity"
                ):
                    raise ValueError("需要未经压缩的完整 JSON 响应")
                if int(response.headers.get("Content-Length", 0)) > limit:
                    raise ValueError("资源过大")
                async for part in response.aiter_bytes(chunk_size=65536):
                    if len(buf) + len(part) > limit:
                        raise ValueError("资源过大")
                    buf.extend(part)
            return bytes(buf)

        manifest = parse_json(await read(address, MAX_MANIFEST), MAX_MANIFEST)
        check_manifest(manifest)
        if version(manifest["version"]) <= version(installed):
            return None
        url = urljoin(address, manifest["file"])
        payload = await read(url, manifest["bytes"])
        return verify_payload(payload, manifest)
