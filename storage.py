"""LaunchDeck configuration and rotating snapshots."""

import json
import logging
import os
import re
import time
from contextlib import contextmanager
from pathlib import Path
from threading import RLock
from uuid import uuid4


def validate(raw):
    items = json.loads(raw.decode("utf-8-sig"))
    if not isinstance(items, list):
        raise ValueError("入口配置必须是 JSON 数组")
    seen = set()
    for i, item in enumerate(items, 1):
        if (not isinstance(item, dict)
                or not all(isinstance(item.get(k), str) and item[k].strip()
                           for k in ("id", "name", "category", "target"))
                or item.get("type") not in ("script", "folder", "site")
                or not isinstance(item.get("description", ""), str)
                or type(item.get("order", 100)) is not int
                or not all(isinstance(item.get(k, False), bool) for k in ("pin", "confirm"))
                or item["id"] in seen):
            raise ValueError(f"第 {i} 个入口格式不正确或 ID 重复")
        seen.add(item["id"])
    return items


def atomic_write(path, raw):
    tmp = path.with_name(f".entries-{uuid4().hex}.tmp")
    try:
        with tmp.open("xb") as f:
            f.write(raw)
            f.flush()
            os.fsync(f.fileno())
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


class EntryStore:
    def __init__(self, root, directory=None):
        default = (root / "data").resolve()
        self.directory = default if directory is None else Path(directory).expanduser().resolve()
        if self.directory in (root.resolve(), (root / "config").resolve()):
            raise ValueError("请使用 data 或独立数据目录，不能将项目根目录或 config 用作数据目录")
        self.path = self.directory / "entries.json"
        self.backups = self.directory / "backups"
        self.lock = RLock()
        self.directory.mkdir(parents=True, exist_ok=True)
        self.backups.mkdir(exist_ok=True)
        with self.writer():
            legacy = root / "entries.json"
            migrate = self.directory == default and legacy.is_file()
            if self.path.exists():
                self.read()
                if migrate:
                    # A legacy file can differ from the active configuration.
                    # Keep it separate from the rotating restore points.
                    archive = self.backups / f"legacy-{time.strftime('%Y%m%d-%H%M%S')}-{uuid4().hex[:8]}.json"
                    legacy.rename(archive)
                    logging.warning("已保留当前配置，旧版文件已归档至 %s", archive)
                return
            if self.snapshots():
                raise ValueError(f"{self.path} 缺失，请先从 {self.backups} 恢复")
            source = legacy if migrate else root / "config" / "entries.example.json"
            raw = source.read_bytes()
            try:
                validate(raw)
            except ValueError as error:
                raise ValueError(f"{source} 无效：{error}") from error
            if migrate:
                self.snapshot(raw)
            atomic_write(self.path, raw)
            if migrate:
                if self.path.read_bytes() != raw or legacy.read_bytes() != raw:
                    raise ValueError("迁移时文件发生变化，已保留原件，请核对两份配置")
                legacy.unlink()

    @contextmanager
    def writer(self):
        # Serialize read-modify-write even across two servers using the same directory.
        with self.lock, (self.directory / ".launchdeck.lock").open("a+b") as file:
            if os.name == "nt":
                import msvcrt
                file.seek(0)
                msvcrt.locking(file.fileno(), msvcrt.LK_LOCK, 1)
            else:
                import fcntl
                fcntl.flock(file, fcntl.LOCK_EX)
            yield  # Closing the file releases the OS lock.

    def read(self):
        with self.lock:
            try:
                return validate(self.path.read_bytes())
            except ValueError as error:
                raise ValueError(f"{self.path} 损坏，请检查配置或从 backups 恢复：{error}") from error

    def snapshots(self):
        return sorted(p for p in self.backups.iterdir()
                      if re.fullmatch(r"entries-\d{8}-\d{6}-\d{9}\.json", p.name) and p.is_file())

    def snapshot(self, raw):
        now = time.time_ns()
        stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(now // 10**9))
        path = self.backups / f"entries-{stamp}-{now % 10**9:09d}.json"
        if path.exists():
            raise FileExistsError("备份文件已存在，请重试")
        atomic_write(path, raw)

    def update(self, mutate):
        with self.writer():
            raw = self.path.read_bytes()
            items = validate(raw)
            mutate(items)
            encoded = (json.dumps(items, ensure_ascii=False, indent=2) + "\n").encode()
            validate(encoded)
            self.snapshot(raw)
            atomic_write(self.path, encoded)
            try:
                for expired in self.snapshots()[:-20]:
                    expired.unlink()
            except OSError:
                logging.exception("配置已保存，但无法清理旧备份")
            return items
