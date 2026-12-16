"""RPFM 服务管理与 MCP 客户端。"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

from . import config as cfgmod
from .util import now_iso


class RpfmError(RuntimeError):
    pass


class RpfmExternalStop(RpfmError):
    """需要用户确认后才能停止外部启动的 RPFM 服务。"""


def _post(base: str, payload: dict, session_id: str | None = None, timeout: int = 120):
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(base, data=data, method="POST")
    req.add_header("Content-Type", "application/json")
    req.add_header("Accept", "application/json, text/event-stream")
    if session_id:
        req.add_header("Mcp-Session-Id", session_id)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        sid = resp.headers.get("mcp-session-id")
        body = resp.read().decode("utf-8", "ignore")
    return sid, body


def _sse_json(body: str):
    out = []
    for block in body.split("\n\n"):
        for line in block.splitlines():
            if line.startswith("data:"):
                raw = line[5:].strip()
                if not raw:
                    continue
                try:
                    out.append(json.loads(raw))
                except json.JSONDecodeError:
                    pass
    return out


class McpSession:
    """RPFM 本地 MCP 会话。工具返回以 (成功, 解析结果) 的形式给出。"""

    PROTO = "2025-06-18"

    def __init__(self, port: int = 45127):
        self.base = "http://127.0.0.1:%d/mcp" % int(port)
        self.sid = None
        self._init()

    def _init(self):
        sid, body = _post(self.base, {
            "jsonrpc": "2.0", "id": 1, "method": "initialize",
            "params": {
                "protocolVersion": self.PROTO,
                "capabilities": {},
                "clientInfo": {"name": "attila-workbench", "version": "0.2"},
            },
        }, timeout=30)
        self.sid = sid
        res = _sse_json(body)
        if not res or "result" not in res[0]:
            raise RpfmError("RPFM MCP initialize 失败：%s" % body[:500])
        try:
            _post(self.base, {"jsonrpc": "2.0", "method": "notifications/initialized"}, self.sid, timeout=30)
        except Exception:
            pass

    def rpc(self, method: str, params=None, timeout: int = 300):
        payload = {"jsonrpc": "2.0", "id": 2, "method": method}
        if params is not None:
            payload["params"] = params
        sid, body = _post(self.base, payload, self.sid, timeout=timeout)
        msgs = _sse_json(body)
        if not msgs:
            return {"raw": body}
        return msgs[-1]

    def call_tool(self, name: str, arguments=None, timeout: int = 300):
        msg = self.rpc("tools/call", {"name": name, "arguments": arguments or {}}, timeout=timeout)
        if "error" in msg:
            return False, msg["error"]
        res = msg.get("result", {})
        content = res.get("content") or []
        out = []
        for item in content:
            if item.get("type") == "text":
                out.append(item.get("text"))
            else:
                out.append(json.dumps(item, ensure_ascii=False))
        text = "\n".join(x for x in out if x)
        try:
            parsed = json.loads(text)
        except Exception:
            parsed = text
        return (not res.get("isError", False)), parsed


def _port_open(port: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.8):
            return True
    except OSError:
        return False


def _version_info(port: int):
    try:
        with urllib.request.urlopen("http://127.0.0.1:%d/version" % port, timeout=2) as resp:
            raw = resp.read().decode("utf-8", "replace")
        try:
            return json.loads(raw)
        except Exception:
            return {"version": raw.strip()}
    except Exception:
        return None


def _process_name(pid: int) -> str | None:
    try:
        cp = subprocess.run(
            ["tasklist", "/FI", "PID eq %d" % int(pid), "/FO", "CSV", "/NH"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=10,
        )
        for line in cp.stdout.splitlines():
            if str(pid) in line:
                first = line.split(",")[0].strip().strip('"')
                if first:
                    return first
    except Exception:
        pass
    return None


class RpfmManager:
    def __init__(self):
        self._lock = threading.RLock()
        self.op_lock = threading.RLock()
        self._proc = None
        self._starting = False
        self._last_error = None
        self._started_at = None
        self._started_pid = None

    @staticmethod
    def _cfg():
        return cfgmod.load_config()

    def _port(self) -> int:
        return int(self._cfg().get("rpfm_port", 45127))

    def log_path(self) -> Path:
        cfgmod.ensure_dirs()
        return cfgmod.LOG_DIR / "rpfm_server.log"

    def log_tail(self, size: int = 4000) -> str:
        path = self.log_path()
        try:
            with path.open("rb") as f:
                f.seek(0, os.SEEK_END)
                length = f.tell()
                f.seek(max(0, length - size))
                return f.read().decode("utf-8", "replace")
        except OSError:
            return ""

    def status(self) -> dict:
        with self._lock:
            cfg = self._cfg()
            port = int(cfg.get("rpfm_port", 45127))
            exe = Path(str(cfg.get("rpfm_server_exe", "")))
            port_open = _port_open(port)
            info = _version_info(port) if port_open else None
            pid = info.get("pid") if isinstance(info, dict) else None
            version = info.get("version") if isinstance(info, dict) else None
            ownership = None
            running = False
            state = "stopped"
            error = None
            if port_open and info:
                running = True
                state = "running"
                if self._proc is not None and self._proc.poll() is None and pid == self._proc.pid:
                    ownership = "tool"
                else:
                    ownership = "external"
            elif port_open:
                state = "error"
                error = "端口 %d 已被占用，但 /version 返回的不是可用的 RPFM 信息" % port
            elif self._starting:
                state = "starting"
            else:
                if self._proc is not None and self._proc.poll() is not None:
                    error = "RPFM 服务进程已退出（exit code %s）" % self._proc.returncode
                elif self._last_error:
                    error = self._last_error
            return {
                "state": state,
                "running": running,
                "port": port,
                "port_open": port_open,
                "pid": pid,
                "version": version,
                "ownership": ownership,
                "exe": str(exe),
                "exe_exists": exe.is_file(),
                "auto_start": bool(cfg.get("auto_start_rpfm", True)),
                "error": error,
                "log_path": str(self.log_path()),
                "log_tail": self.log_tail(2500) if (state == "error") else "",
                "started_at": self._started_at,
                "checked_at": now_iso(),
            }

    def start(self, timeout: int = 60) -> dict:
        with self._lock:
            st = self.status()
            if st["running"]:
                return st
            if st.get("port_open"):
                raise RpfmError(st.get("error") or "RPFM 端口已被占用")
            exe = Path(st["exe"])
            if not exe.is_file():
                raise RpfmError("找不到 RPFM 服务程序：%s" % exe)
            cfgmod.ensure_dirs()
            log_path = self.log_path()
            self._starting = True
            self._last_error = None
            proc = None
            try:
                with log_path.open("ab") as logf:
                    logf.write(("\n[%s] starting %s\n" % (now_iso(), exe)).encode("utf-8"))
                    logf.flush()
                    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
                    proc = subprocess.Popen(
                        [str(exe)], cwd=str(exe.parent),
                        stdout=logf, stderr=logf,
                        creationflags=creationflags,
                    )
                self._proc = proc
                self._started_pid = proc.pid
                self._started_at = now_iso()
                deadline = time.time() + timeout
                while time.time() < deadline:
                    if _port_open(self._port()):
                        info = _version_info(self._port())
                        if info:
                            self._last_error = None
                            return self.status()
                    if proc.poll() is not None:
                        self._last_error = "RPFM 服务启动失败（exit code %s）：\n%s" % (proc.returncode, self.log_tail(2000))
                        self._proc = None
                        raise RpfmError(self._last_error)
                    time.sleep(0.25)
                self._last_error = "启动 RPFM 服务超时：\n%s" % self.log_tail(2000)
                raise RpfmError(self._last_error)
            except Exception:
                raise
            finally:
                self._starting = False

    def _kill_pid(self, pid: int) -> None:
        try:
            if self._proc is not None and self._proc.pid == pid:
                self._proc.terminate()
                try:
                    self._proc.wait(timeout=5)
                    return
                except Exception:
                    pass
            if os.name == "nt":
                subprocess.run(["taskkill", "/PID", str(int(pid)), "/T", "/F"],
                               capture_output=True, timeout=15)
            else:
                os.kill(int(pid), 15)
        except Exception as e:
            raise RpfmError("停止 RPFM 服务失败：%s" % e)

    def stop(self, allow_external: bool = False) -> dict:
        with self._lock:
            st = self.status()
            if not st.get("port_open"):
                if self._proc is not None and self._proc.poll() is None:
                    self._kill_pid(self._proc.pid)
                self._proc = None
                self._started_pid = None
                self._last_error = None
                return self.status()
            pid = st.get("pid")
            if not pid:
                raise RpfmError("RPFM 服务在运行，但无法取得进程 PID")
            name = _process_name(int(pid))
            if name and "rpfm_server" not in name.lower():
                raise RpfmError("端口 %s 上的进程不是 rpfm_server.exe（%s），拒绝停止" % (self._port(), name))
            if st.get("ownership") != "tool" and not allow_external:
                raise RpfmExternalStop(
                    "RPFM 服务由外部启动（可能是 RPFM UI 拉起的），停止会影响正在使用的 RPFM。确认后才能停止。"
                )
            self._kill_pid(int(pid))
            deadline = time.time() + 10
            while time.time() < deadline and _port_open(self._port()):
                time.sleep(0.2)
            if _port_open(self._port()):
                self._last_error = "已发送停止指令，但端口 %s 仍被占用" % self._port()
                raise RpfmError(self._last_error)
            self._proc = None
            self._started_pid = None
            self._started_at = None
            self._last_error = None
            return self.status()

    def ensure_running(self, auto_start: bool | None = None) -> dict:
        st = self.status()
        if st["running"]:
            return st
        if auto_start is None:
            auto_start = bool(self._cfg().get("auto_start_rpfm", True))
        if not auto_start:
            raise RpfmError("RPFM 服务未运行。请先在设置页手动启动，或开启“需要时自动启动”。")
        if st.get("port_open"):
            raise RpfmError(st.get("error") or "RPFM 端口已被占用")
        return self.start()

    def session(self) -> McpSession:
        return McpSession(self._port())


_MANAGER = RpfmManager()


def get_manager() -> RpfmManager:
    return _MANAGER
