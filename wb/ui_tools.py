"""twuiplug UI 布局转换的配置、可用性检查与调用。"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from . import config as cfgmod
from .resources import is_ui_layout


class UiToolError(RuntimeError):
    pass


def _resolve_java(cfg: dict) -> str:
    configured = str(cfg.get("java_exe") or "").strip()
    if configured:
        path = Path(configured)
        if path.is_file():
            return str(path)
    java_home = str(os.environ.get("JAVA_HOME") or "").strip()
    if java_home:
        candidate = Path(java_home) / "bin" / "java.exe"
        if candidate.is_file():
            return str(candidate)
    found = shutil.which("java")
    return found or ""


def _twuiplug_paths(cfg: dict) -> tuple[dict | None, str]:
    root = Path(str(cfg.get("twuiplug_dir") or ""))
    if not str(root) or not root.is_dir():
        return None, "twuiplug 目录不存在：%s" % root
    jars = sorted((root / "lib").glob("jruby-complete-*.jar")) if (root / "lib").is_dir() else []
    if not jars:
        return None, "twuiplug 目录下找不到 lib/jruby-complete-*.jar：%s" % root
    paths = {
        "root": root,
        "jruby": jars[-1],
        "lib": root / "work" / "etwng" / "ui" / "lib",
        "ui2xml": root / "work" / "etwng" / "ui" / "bin" / "ui2xml",
        "gems": root / "work" / "gemsjruby",
        "xml2ui_driver": root / "work" / "xml2ui_driver.rb",
    }
    missing = [
        str(paths[key]) for key in ("lib", "ui2xml", "gems", "xml2ui_driver")
        if not paths[key].exists()
    ]
    if missing:
        return None, "twuiplug 文件不完整：%s" % "、".join(missing)
    return paths, ""


def status(cfg: dict | None = None) -> dict:
    cfg = cfg or cfgmod.load_config()
    java = _resolve_java(cfg)
    paths, path_reason = _twuiplug_paths(cfg)
    reason = ""
    if not java:
        reason = "找不到 Java。请在「设置」填 Java 可执行文件路径（例如 JDK 的 bin/java.exe），或把 java 加入 PATH。"
    elif paths is None:
        reason = path_reason
    return {
        "available": bool(java and paths),
        "java": java,
        "twuiplug_dir": str(paths["root"]) if paths else str(cfg.get("twuiplug_dir") or ""),
        "reason": reason,
    }


def _run(command: list[str], env: dict | None = None, timeout: int = 240) -> subprocess.CompletedProcess:
    try:
        result = subprocess.run(
            command, capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=timeout, env=env,
        )
    except FileNotFoundError as exc:
        raise UiToolError("找不到转换工具：%s" % exc)
    except subprocess.TimeoutExpired:
        raise UiToolError("twuiplug 转换超时")
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "").strip().splitlines()
        tail = " / ".join(detail[-4:]) if detail else "exit %d" % result.returncode
        raise UiToolError("twuiplug 转换失败：%s" % tail)
    return result


def _tool_context(cfg: dict | None) -> tuple[str, dict]:
    cfg = cfg or cfgmod.load_config()
    info = status(cfg)
    if not info["available"]:
        raise UiToolError(info["reason"] or "UI 工具不可用")
    java = info["java"]
    paths, reason = _twuiplug_paths(cfg)
    if paths is None:
        raise UiToolError(reason)
    return java, paths


def ui_to_xml(ui_bytes: bytes, cfg: dict | None = None) -> str:
    java, paths = _tool_context(cfg)
    with tempfile.TemporaryDirectory(prefix="dsh-ui-", dir=str(cfgmod.DATA_DIR)) as temp:
        source = Path(temp) / "input.ui"
        target = Path(temp) / "output.xml"
        source.write_bytes(ui_bytes)
        command = [
            java, "-jar", str(paths["jruby"]), "-I", str(paths["lib"]),
            str(paths["ui2xml"]), str(source), str(target),
        ]
        _run(command)
        if not target.is_file():
            raise UiToolError("ui2xml 没有生成 XML")
        data = target.read_bytes()
    for encoding in ("utf-8-sig", "utf-16", "gb18030"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("latin-1")


def xml_to_ui(xml_text: str, cfg: dict | None = None) -> bytes:
    java, paths = _tool_context(cfg)
    with tempfile.TemporaryDirectory(prefix="dsh-ui-", dir=str(cfgmod.DATA_DIR)) as temp:
        source = Path(temp) / "input.xml"
        target = Path(temp) / "output.ui"
        source.write_text(xml_text, encoding="utf-8")
        env = os.environ.copy()
        env["GEM_HOME"] = str(paths["gems"])
        env["GEM_PATH"] = str(paths["gems"])
        command = [
            java, "-jar", str(paths["jruby"]), "-I", str(paths["lib"]),
            str(paths["xml2ui_driver"]), str(source), str(target),
        ]
        _run(command, env=env)
        if not target.is_file():
            raise UiToolError("xml2ui 没有生成 .ui")
        return target.read_bytes()
