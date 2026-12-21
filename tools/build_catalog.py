"""Build or check a reviewed data release locally. No network or Git writes."""

import argparse
import importlib
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT.parent))
releases = importlib.import_module(f"{ROOT.name}.releases")
semantic = importlib.import_module(f"{ROOT.name}.semantic")
atomic = importlib.import_module(f"{ROOT.name}.storage").atomic
OUTPUT = ROOT / "catalog"
INDEX = OUTPUT / "manifest.json"


def verify():
    manifest = releases.parse_json(INDEX.read_bytes(), releases.MAX_MANIFEST)
    releases.check_manifest(manifest)
    payload = (OUTPUT / manifest["file"]).read_bytes()
    pack = releases.verify_payload(payload, manifest)
    data = releases.read_package(pack)
    print(
        f"{data.catalog_version} | {sum(data.coverage.values())} entries | {manifest['sha256']}"
    )
    return manifest


def build(source):
    raw = releases.parse_json((source / "bundled_catalog.json").read_bytes())
    labels = releases.parse_json((source / "semantic.json").read_bytes())
    if labels.get("taxonomy") != releases.TAXONOMY:
        raise ValueError("分类规范与当前插件不一致")
    payload, manifest = releases.build_package(
        raw, labels["entries"], labels["version"]
    )
    releases.verify_payload(payload, manifest)
    if INDEX.exists():
        current = verify()
        if current == manifest:
            print("素材与当前发布版本一致。")
            return
        if releases.version(manifest["version"]) <= releases.version(
            current["version"]
        ):
            raise ValueError("发布内容变化后须使用更高的素材版本号")
    target = OUTPUT / manifest["file"]
    if target.exists() and target.read_bytes() != payload:
        raise ValueError("同名素材包已存在，不能覆盖不同内容")
    atomic(target, payload)
    atomic(INDEX, semantic.canonical(manifest) + b"\n")
    verify()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="只校验现有清单和素材包")
    mode.add_argument(
        "--source", type=Path, default=ROOT, help="已审核的原文与分类所在目录"
    )
    args = parser.parse_args()
    if args.check:
        verify()
    else:
        build(args.source)
