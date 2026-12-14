"""Run with python -m unittest test_storage. No production data is modified."""
import json
import shutil
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

import app
from storage import EntryStore


class StorageTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        shutil.copytree(app.ROOT / "config", self.root / "config")
        self.legacy = self.root / "entries.json"
        self.private = dict(id="private", name="test", category="test", description="",
                            type="script", target="demo.py", order=0, pin=True, confirm=True)
        self.legacy.write_text(json.dumps([self.private]), encoding="utf-8-sig")
        self.original = self.legacy.read_bytes()

    def test_migration_and_restart(self):
        store = EntryStore(self.root)
        self.assertFalse(self.legacy.exists())
        self.assertEqual(store.path.read_bytes(), self.original)
        self.assertEqual(store.snapshots()[0].read_bytes(), self.original)
        self.assertEqual(store.read(), [self.private])
        store.update(lambda items: items.clear())
        self.assertEqual(EntryStore(self.root).read(), [])
        self.assertEqual(len(store.snapshots()), 2)

    def test_archive_conflicting_legacy(self):
        store = EntryStore(self.root)
        self.legacy.write_bytes(b"[]")
        EntryStore(self.root)
        self.assertEqual(store.path.read_bytes(), self.original)
        self.assertFalse(self.legacy.exists())
        archive, = store.backups.glob("legacy-*.json")
        self.assertEqual(archive.read_bytes(), b"[]")
        self.assertEqual(len(store.snapshots()), 1)

    def test_migration_failure_keeps_original(self):
        with patch("storage.atomic_write", side_effect=PermissionError):
            with self.assertRaises(PermissionError):
                EntryStore(self.root)
        self.assertEqual(self.legacy.read_bytes(), self.original)

    def test_reserved_directories(self):
        for directory in (self.root, self.root / "config"):
            with self.assertRaises(ValueError):
                EntryStore(self.root, directory)

    def test_fresh_and_custom(self):
        other = EntryStore(self.root, self.root / "独立 空间")
        self.assertEqual(len(other.read()), 4)
        self.assertFalse(other.snapshots())
        other.update(lambda items: items.clear())
        self.legacy.unlink()
        self.assertEqual(len(EntryStore(self.root).read()), 4)
        self.assertEqual(other.read(), [])

    def test_rotation_and_restore(self):
        store = EntryStore(self.root)
        marker = store.backups / "manual.json"
        marker.write_bytes(b"[]")
        history = []
        for i in range(25):
            history.append(store.path.read_bytes())
            store.update(lambda items: items[0].update(order=i+1))
        self.assertEqual([f.read_bytes() for f in store.snapshots()], history[-20:])
        self.assertTrue(marker.exists())
        shutil.copyfile(store.snapshots()[-1], store.path)
        self.assertEqual(EntryStore(self.root).read()[0]["order"], 24)

    def test_invalid_and_missing(self):
        store = EntryStore(self.root)
        for raw in (b"{", b"{}", b"[{}]"):
            store.path.write_bytes(raw)
            with self.assertRaises(ValueError):
                EntryStore(self.root)
            self.assertEqual(store.path.read_bytes(), raw)
        store.path.unlink()
        with self.assertRaises(ValueError):
            EntryStore(self.root)
        self.assertFalse(store.path.exists())

    def test_write_failure(self):
        store = EntryStore(self.root)
        with patch.object(store, "snapshot", side_effect=PermissionError):
            with self.assertRaises(PermissionError):
                store.update(lambda items: items.clear())
        self.assertEqual(store.path.read_bytes(), self.original)

    def test_api_mutations(self):
        store = EntryStore(self.root)
        for op in ("create", "edit", "pin", "pin", "delete"):
            before = store.path.read_bytes()
            last = store.read()[-1]
            change = dict(last, op=op, original=last, name=op)
            store.update(lambda items: app.change_entry(items, change))
            self.assertEqual(store.snapshots()[-1].read_bytes(), before)
        self.assertEqual(store.read(), [self.private])
        with self.assertRaises(ValueError):
            store.update(lambda items: app.change_entry(items, change | {"id":"private"}))
        self.assertEqual(len(store.snapshots()), 6)

    def test_shared_directory(self):
        first = EntryStore(self.root)
        second = EntryStore(self.root)
        def increment(i):
            store = first if i % 2 else second
            store.update(lambda items: items[0].update(order=items[0]["order"]+1))
        with ThreadPoolExecutor(max_workers=2) as pool:
            list(pool.map(increment, range(8)))
        self.assertEqual(first.read()[0]["order"], 8)
