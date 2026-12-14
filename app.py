import argparse
import json
import errno
import os
import subprocess
import tempfile
import time
from threading import RLock
from urllib.parse import urlsplit
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from uuid import uuid4

from storage import EntryStore

ROOT = Path(__file__).resolve().parent
JOBS = {}
WORKERS = ThreadPoolExecutor(max_workers=2)
SCRIPT_TYPES = {".py", ".ps1", ".bat"}
LOCK = RLock()


def change_entry(items, data):
    op = data["op"]
    if op in ("edit", "delete", "pin"):
        index = next(i for i, item in enumerate(items) if item["id"] == data["id"])
        if items[index] != data["original"]:
            raise ValueError("入口已更改，请刷新页面后重试")
    if op == "pin":
        items[index]["pin"] = not items[index].get("pin", False)
    elif op == "delete":
        items.pop(index)
    elif op in ("create", "edit"):
        fields = {key: data[key].strip() for key in
                  ("name", "category", "description", "type", "target")}
        kind, target = fields["type"], fields["target"]
        if not fields["name"] or not fields["category"] or not target or chr(0) in target:
            raise ValueError("请填写名称、分类和有效目标")
        if fields["category"] == "全部":
            raise ValueError("“全部”是保留分类，请换一个名称")
        if kind == "site":
            url = urlsplit(target)
            try:
                url.port
            except ValueError:
                raise ValueError("网址端口无效") from None
            if url.scheme not in ("http", "https") or not url.hostname or any(c.isspace() for c in url.netloc):
                raise ValueError("请输入完整的 HTTP 或 HTTPS 网址")
        elif kind == "script":
            if Path(target).suffix.lower() not in SCRIPT_TYPES:
                raise ValueError("脚本必须是 .py、.ps1 或 .bat 文件")
        elif kind != "folder":
            raise ValueError("无效类型")
        if op == "create":
            items.append({"id": uuid4().hex})
            index = -1
        order = data.get("order", items[index].get("order", 100))
        if type(order) is not int or not 0 <= order <= 999999:
            raise ValueError("排序请输入 0 到 999999 的整数")
        items[index].update(fields, order=order)
        if "pin" in data:
            items[index]["pin"] = data["pin"] is True
        if data.get("confirm") is True:
            items[index]["confirm"] = True
        else:
            items[index].pop("confirm", None)
    else:
        raise ValueError("未知操作")


def run_script(path, job):
    if not path.is_file() or path.suffix.lower() not in SCRIPT_TYPES:
        return {"status": "失败", "output": "脚本不存在，或扩展名不是 .py / .ps1 / .bat"}
    env = None
    import sys
    command = [sys.executable, "-u", "-X", "utf8", str(path)]
    if path.suffix.lower() == ".ps1":
        command = ["powershell.exe", "-NoProfile", "-NonInteractive", "-File", str(path)]
    elif path.suffix.lower() == ".bat":
        # Expand the quoted path once, even when the filename contains % or &.
        env = dict(os.environ, DIRECTION_BATCH=str(path.absolute()))
        cmd = Path(os.environ["SystemRoot"]) / "System32" / "cmd.exe"
        command = f'"{cmd}" /d /v:off /s /c ""%DIRECTION_BATCH%""'
    # Separate file handles let us finish even if a child inherits stdout.
    def open_shared(name, flags):
        return os.open(name, flags | getattr(os, "O_TEMPORARY", 0))

    with tempfile.NamedTemporaryFile() as writer:
        with open(writer.name, "rb", opener=open_shared) as reader:
            proc = subprocess.Popen(command, cwd=path.parent, env=env, stdin=subprocess.DEVNULL,
                                    stdout=writer, stderr=subprocess.STDOUT)
            deadline = time.monotonic() + 120
            raw = b""
            timed_out = False
            while True:
                code = proc.poll()
                size = os.fstat(reader.fileno()).st_size
                if size > reader.tell():
                    if size - reader.tell() > 64000:
                        reader.seek(size - 64000)
                    raw = (raw + reader.read(64000))[-64000:]
                    try:
                        output = raw.decode("utf-8")
                    except UnicodeDecodeError:
                        output = raw.decode("oem" if env else "utf-8", errors="replace")
                    job["output"] = ("…仅显示最近的日志…\n" if len(output)>16000 or size>64000 else "") + output[-16000:]
                if code is not None:
                    return {"status": "成功" if code == 0 and not timed_out else "失败",
                            "detail": "运行超时（120 秒）" if timed_out else f"退出码 {code}"}
                if time.monotonic() >= deadline:
                    timed_out = True
                    proc.kill()
                time.sleep(.15)


def execute(path, job):
    job["status"] = "运行中"
    try:
        job.update(run_script(path, job))
    except Exception as error:
        job.update(status="失败", detail=str(error))


class Handler(BaseHTTPRequestHandler):
    def log_request(self, code="-", size="-"):
        if not self.path.startswith("/api/jobs/"):
            super().log_request(code, size)

    def send_data(self, status, body, content_type):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-LaunchDeck-Features", "pin,data-dir")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.end_headers()
        self.wfile.write(body)

    def reply(self, body, status=200):
        self.send_data(status, json.dumps(body, ensure_ascii=False).encode(), "application/json")

    def valid_host(self):
        if self.headers.get("Host") == f"127.0.0.1:{self.server.server_port}":
            return True
        self.reply({"error": "请使用启动窗口显示的地址访问"}, 403)
        return False

    def do_GET(self):
        if not self.valid_host():
            return
        if self.path == "/":
            self.send_data(200, (ROOT / "index.html").read_bytes(), "text/html; charset=utf-8")
        elif self.path == "/api/entries":
            try:
                self.reply(self.server.store.read())
            except (OSError, ValueError):
                self.reply({"error": "无法读取 entries.json，请检查数据目录中的配置或从 backups 恢复"}, 500)
        elif self.path.startswith("/api/jobs/") and (job := JOBS.get(self.path.rsplit("/", 1)[-1])):
            self.reply(job.copy())
        else:
            self.reply({"error": "找不到入口"}, 404)

    def do_POST(self):
        if not self.valid_host():
            return
        if self.headers.get("Origin") != f"http://127.0.0.1:{self.server.server_port}":
            return self.reply({"error": "来源无效"}, 403)
        if self.path not in ("/api/actions", "/api/entries"):
            return self.reply({"error": "找不到入口"}, 404)
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 65536:
                return self.reply({"error": "请求长度无效"}, 400)
            data = json.loads(self.rfile.read(size))
            if self.path == "/api/entries":
                try:
                    return self.reply(self.server.store.update(lambda items: change_entry(items, data)))
                except (ValueError, AttributeError) as error:
                    return self.reply({"error": str(error)}, 400)
                except StopIteration:
                    return self.reply({"error": "入口已删除，请刷新页面"}, 409)
            entry_id = data["id"]
            entry = next(item for item in self.server.store.read() if item["id"] == entry_id)
            if data.get("original", entry) != entry:
                return self.reply({"error": "入口已更改，请刷新页面"}, 409)
            path = ROOT / entry["target"]
            if entry["type"] == "folder":
                if not path.is_dir():
                    return self.reply({"error": "文件夹不存在"}, 404)
                os.startfile(path)
                return self.reply({"status": "已打开"})
            if entry["type"] == "script":
                job_id = uuid4().hex
                with LOCK:
                    if len(JOBS) >= 100:
                        oldest = next((key for key, item in JOBS.items()
                                       if item["status"] in ("成功", "失败")), None)
                        if oldest:
                            del JOBS[oldest]
                    JOBS[job_id] = {"status": "排队中", "output": ""}
                    WORKERS.submit(execute, path, JOBS[job_id])
                return self.reply({"job": job_id}, 202)
        except (ValueError, KeyError, TypeError, StopIteration):
            return self.reply({"error": "入口无效，请检查 entries.json"}, 400)
        except OSError as error:
            return self.reply({"error": str(error)}, 500)
        self.reply({"error": "该入口不能执行本地操作"}, 400)


class DirectoryServer(ThreadingHTTPServer):
    allow_reuse_address = False


def start_server(requested_port=None):
    if requested_port is not None:
        return DirectoryServer(("127.0.0.1", requested_port), Handler)
    for port in (8765, 8766, 0):
        try:
            return DirectoryServer(("127.0.0.1", port), Handler)
        except OSError as error:
            if not port or error.errno != errno.EADDRINUSE:
                raise


def main():
    parser = argparse.ArgumentParser(description="启航 LaunchDeck")
    parser.add_argument("-p", "--port", type=int, help="固定监听端口（1–65535），省略时自动选择")
    parser.add_argument("-d", "--data-dir", type=Path, help="个人数据目录，默认为项目下的 data")
    args = parser.parse_args()
    port = args.port
    if port is not None and not 1 <= port <= 65535:
        parser.error("端口必须是 1 到 65535 之间的整数")
    try:
        server = start_server(port)
    except OSError as error:
        if port and error.errno == errno.EADDRINUSE:
            parser.error(f"端口 {port} 已被占用，请停止占用该端口的服务或指定其他端口")
        parser.error(f"启动失败：{error}")
    with server:
        try:
            server.store = EntryStore(ROOT, args.data_dir)
        except (OSError, ValueError) as error:
            parser.error(f"数据目录初始化失败：{error}")
        print(f"数据目录：{server.store.directory}", flush=True)
        print(f"http://127.0.0.1:{server.server_port}/", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
