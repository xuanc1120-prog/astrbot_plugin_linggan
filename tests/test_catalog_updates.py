"""Offline regression tests for the four update sources and existing installs."""

import asyncio
import importlib
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT.parent))
storage = importlib.import_module(f"{ROOT.name}.storage")
releases = importlib.import_module(f"{ROOT.name}.releases")
semantic = importlib.import_module(f"{ROOT.name}.semantic")
taxonomy = importlib.import_module(f"{ROOT.name}.taxonomy")


class CatalogUpdates(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.raw = (ROOT / "bundled_catalog.json").read_bytes()
        cls.entries = json.loads((ROOT / "semantic.json").read_bytes())["entries"]
        cls.version = taxonomy.BUNDLED_VERSION
        year, month, revision = cls.version.split(".")
        cls.next_version = f"{year}.{month}.{int(revision) + 1}"
        cls.body, cls.manifest = releases.build_package(
            json.loads(cls.raw), cls.entries, cls.next_version
        )

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.base = Path(directory.name)
        blocked = patch(
            "socket.getaddrinfo", side_effect=AssertionError("Unexpected DNS")
        )
        blocked.start()
        self.addCleanup(blocked.stop)

    def store(self, mode="local", url="", **extra):
        return storage.LibraryStore(
            self.base,
            {"catalog_updates": {"source": mode, "manifest_url": url}, **extra},
        )

    def test_configuration(self):
        schema = json.loads((ROOT / "_conf_schema.json").read_bytes())
        self.assertNotIn("posewear_sync", schema)
        src = schema["catalog_updates"]["items"]["source"]
        self.assertEqual(src["options"], ["local", "managed", "mirror", "file"])
        self.assertEqual(src["options"], list(storage.CHANNELS))
        self.assertEqual(src["default"], "local")
        self.assertFalse(schema["auto_update"]["default"])
        self.assertEqual(self.store("legacy", posewear_sync=True).mode, "local")

    def test_default_is_offline_even_with_retired_flag(self):
        store = self.store(posewear_sync=True, auto_update=True)
        self.assertEqual(store.active, storage.BUILTIN)
        self.assertFalse(asyncio.run(store.refresh()))
        self.assertEqual(store.data.catalog_version, self.version)
        self.assertEqual(
            sum(store.data.coverage.values()), sum(map(len, self.entries.values()))
        )

    def test_flat_cache_custom_precedence_and_rollback(self):
        legacy = self.base / "posewear-text.json"
        # The original on-disk cache also contained derived lists.
        raw = dict(json.loads(self.raw), poses=["outdated data"], mature=[])
        original = semantic.canonical(raw)
        legacy.write_bytes(original)
        store = self.store()
        self.assertEqual(store.label, "旧版素材缓存")
        self.assertGreater(len(store.data["poses"]), 1)
        self.assertTrue(store.data["mature"])
        custom = self.base / "custom.json"
        custom.write_bytes((ROOT / "starter.json").read_bytes())
        self.assertTrue(asyncio.run(store.refresh()))
        self.assertEqual(store.label, "自定义")
        self.assertTrue(store.rollback())
        self.assertEqual(self.store().label, "旧版素材缓存")
        self.assertTrue(asyncio.run(store.refresh()))
        self.assertEqual(store.label, "自定义")
        self.assertEqual(legacy.read_bytes(), original)
        self.assertEqual(custom.read_bytes(), (ROOT / "starter.json").read_bytes())

    def test_snapshot_cache_read_only(self):
        old = self.base / "libraries" / "legacy"
        old.mkdir(parents=True)
        token = semantic.checksum(self.raw)
        (old / (token + ".json")).write_bytes(self.raw)
        pointer = old / "state.json"
        pointer.write_bytes(
            semantic.canonical({"active": token, "previous": "builtin"})
        )
        (self.base / "posewear-text.json").write_bytes(b"outdated")
        before = {p: p.read_bytes() for p in old.iterdir()}
        store = self.store(posewear_sync=True)
        self.assertEqual(store.active, token)
        self.assertFalse(asyncio.run(store.refresh()))
        self.assertEqual({p: p.read_bytes() for p in old.iterdir()}, before)
        self.assertEqual(self.store("managed").active, "builtin")

    def test_bad_local_input_keeps_last_good_cache(self):
        custom = self.base / "custom.json"
        custom.write_bytes((ROOT / "starter.json").read_bytes())
        store = self.store()
        token = store.active
        custom.write_bytes(b"{}invalid")
        with self.assertRaises(ValueError):
            asyncio.run(store.refresh())
        self.assertEqual(self.store().active, token)

    def test_published_manifest_matches_file_and_labels(self):
        folder = ROOT / "catalog"
        manifest = releases.parse_json((folder / "manifest.json").read_bytes())
        releases.check_manifest(manifest)
        package = releases.verify_payload(
            (folder / manifest["file"]).read_bytes(), manifest
        )
        data = releases.read_package(package)
        self.assertGreaterEqual(
            releases.version(data.catalog_version), releases.version(self.version)
        )
        if manifest["version"] == self.version:
            self.assertEqual(package["catalog"], json.loads(self.raw))
            self.assertEqual(package["entries"], self.entries)

    def test_offline_install_rollback_and_recovery(self):
        file = self.base / "incoming.json"
        file.write_bytes(self.body)
        store = self.store("file")
        self.assertTrue(asyncio.run(store.refresh()))
        self.assertEqual(self.store("file").data.catalog_version, self.next_version)
        self.assertFalse(asyncio.run(store.refresh()))
        self.assertTrue(store.rollback())
        self.assertEqual(self.store("file").data.catalog_version, self.version)
        self.assertTrue(asyncio.run(store.refresh()))
        (store.root / (store.active + ".json")).write_bytes(b"corrupt")
        self.assertEqual(self.store("file").data.catalog_version, self.version)
        self.assertEqual(file.read_bytes(), self.body)

    def test_reject_relabelled_and_invalid_packages(self):
        store = self.store("file")
        changed = json.loads(self.body)
        changed["version"] = self.version
        changed["entries"]["poses"].clear()
        changed.pop("sha256")
        changed["sha256"] = semantic.checksum(semantic.canonical(changed))
        store.path.write_bytes(semantic.canonical(changed))
        with self.assertRaises(ValueError):
            asyncio.run(store.refresh())
        self.assertEqual(store.active, storage.BUILTIN)

    def test_online_sources_manifest_first_and_no_repeat_download(self):
        for mode, url in (
            ("managed", releases.DEFAULT_MANIFEST),
            ("mirror", "https://mirror.example.org/data/manifest.json"),
        ):
            with self.subTest(mode=mode):
                store = self.store(mode, url if mode == "mirror" else "")
                calls = []

                def serve(request):
                    self.assertEqual(request.method, "GET")
                    self.assertFalse(request.content)
                    self.assertEqual(request.headers["Accept-Encoding"], "identity")
                    calls.append(str(request.url))
                    if str(request.url) == url:
                        return httpx.Response(200, json=self.manifest)
                    self.assertEqual(
                        str(request.url),
                        url.rsplit("/", 1)[0] + "/" + self.manifest["file"],
                    )
                    return httpx.Response(200, content=self.body)

                transport = httpx.MockTransport(serve)
                with patch.object(
                    httpx.AsyncHTTPTransport,
                    "handle_async_request",
                    side_effect=transport.handle_async_request,
                ):
                    self.assertTrue(asyncio.run(store.refresh()))
                    self.assertFalse(asyncio.run(store.refresh()))
                self.assertEqual(len(calls), 3)
                self.assertEqual(
                    self.store(mode, url).data.catalog_version, self.next_version
                )
                with patch.object(
                    httpx.AsyncHTTPTransport,
                    "handle_async_request",
                    side_effect=httpx.ConnectError("offline"),
                ):
                    with self.assertRaises(httpx.ConnectError):
                        asyncio.run(store.refresh())
                self.assertEqual(
                    self.store(mode, url).data.catalog_version, self.next_version
                )
        self.assertEqual(
            self.store("mirror", "https://other.example.org/manifest.json").active,
            storage.BUILTIN,
        )

    def test_tampered_payload_does_not_change_active_snapshot(self):
        store = self.store("managed")
        responses = [
            httpx.Response(200, json=self.manifest),
            httpx.Response(200, content=b"!" + self.body[1:]),
        ]
        with patch.object(
            httpx.AsyncHTTPTransport, "handle_async_request", side_effect=responses
        ):
            with self.assertRaises(ValueError):
                asyncio.run(store.refresh())
        self.assertEqual(store.active, storage.BUILTIN)
        self.assertFalse(store.pointer.exists())


if __name__ == "__main__":
    unittest.main()
