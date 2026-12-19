from __future__ import annotations

import json
import os
import shutil
from pathlib import Path

from .util import atomic_write_json

WORKBENCH_DIR = Path(__file__).resolve().parent.parent
ROOT_DIR = WORKBENCH_DIR.parent
WEB_DIR = WORKBENCH_DIR / "web"
META_DIR = WORKBENCH_DIR / "meta"
DATA_DIR = WORKBENCH_DIR / "data"
SNAPSHOT_DIR = DATA_DIR / "snapshots"
CACHE_DIR = DATA_DIR / "cache"
LOG_DIR = DATA_DIR / "logs"
JOB_LOG_DIR = LOG_DIR / "jobs"
EXPORT_DIR = DATA_DIR / "exports"
PACK_MERGE_DIR = EXPORT_DIR / "merged"
PROJECT_DIR = WORKBENCH_DIR / "projects"
CACHE_DB = CACHE_DIR / "cache.sqlite"
CONFIG_PATH = WORKBENCH_DIR / "config.local.json"
ACTIVE_PATH = DATA_DIR / "active.json"
OFFICIAL_PACKS_PATH = META_DIR / "official_packs.json"
DICTIONARY_DIR = META_DIR / "dictionary"
RELATIONS_PATH = META_DIR / "relations.json"

APP_VERSION = "0.3.0"

_DEFAULT_GAME_ROOT = os.environ.get(
    "ATTILA_ROOT",
    r"D:\SteamLibrary\steamapps\common\Total War Attila",
)
_DEFAULT_RPFM = os.environ.get(
    "RPFM_SERVER_EXE",
    r"D:\tools\rpfm-v5.3.4-x86_64-pc-windows-msvc\rpfm_server.exe",
)
_DEFAULT_JAVA = os.environ.get("JAVA_EXE", "")
_DEFAULT_TWUIPLUG = os.environ.get("TWUIPLUG_DIR", str(ROOT_DIR / "tools" / "twuiplug"))
_DEFAULT_BLENDER = os.environ.get(
    "BLENDER_EXE",
    str(WORKBENCH_DIR / "data" / "tools" / "blender-4.5.15-windows-x64" / "blender.exe"),
)
_DEFAULT_PYTHON = os.environ.get("ATTILA_WORKBENCH_PYTHON", shutil.which("python") or "")

DEFAULT_CONFIG = {
    "game_root": _DEFAULT_GAME_ROOT,
    "rpfm_server_exe": _DEFAULT_RPFM,
    "java_exe": _DEFAULT_JAVA,
    "twuiplug_dir": _DEFAULT_TWUIPLUG,
    "blender_path": _DEFAULT_BLENDER,
    "python_exe": _DEFAULT_PYTHON,
    "rpfm_port": 45127,
    "auto_start_rpfm": True,
    "mod_load_list": [],
    "open_project_id": "",
    "project_edit_layers": {},
}


def ensure_dirs() -> None:
    for d in (DATA_DIR, SNAPSHOT_DIR, CACHE_DIR, LOG_DIR, JOB_LOG_DIR, EXPORT_DIR, PACK_MERGE_DIR, PROJECT_DIR, META_DIR, DICTIONARY_DIR, WEB_DIR):
        d.mkdir(parents=True, exist_ok=True)


def load_config() -> dict:
    cfg = dict(DEFAULT_CONFIG)
    saved = load_saved_config()
    for key in DEFAULT_CONFIG:
        if key in saved:
            cfg[key] = saved[key]
    if not isinstance(cfg.get("mod_load_list"), list):
        cfg["mod_load_list"] = []
    cfg["mod_load_list"] = [str(item) for item in cfg["mod_load_list"] if str(item)]
    cfg["open_project_id"] = str(cfg.get("open_project_id") or "")
    cfg["java_exe"] = str(cfg.get("java_exe") or "")
    cfg["twuiplug_dir"] = str(cfg.get("twuiplug_dir") or "")
    cfg["blender_path"] = str(cfg.get("blender_path") or "")
    cfg["python_exe"] = str(cfg.get("python_exe") or "")
    layers = cfg.get("project_edit_layers")
    if not isinstance(layers, dict):
        layers = {}
    clean_layers = {}
    for project_id, layer_id in layers.items():
        try:
            clean_layers[str(project_id)] = int(layer_id)
        except (TypeError, ValueError):
            continue
    cfg["project_edit_layers"] = clean_layers
    return cfg


def load_saved_config() -> dict:
    if not CONFIG_PATH.exists():
        return {}
    try:
        saved = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return saved if isinstance(saved, dict) else {}


def mod_load_list_configured() -> bool:
    return "mod_load_list" in load_saved_config()


def load_mod_list() -> list[str]:
    return list(load_config().get("mod_load_list") or [])


def save_mod_load_list(paths) -> list[str]:
    if not isinstance(paths, list):
        raise ValueError("mod_load_list 必须是路径数组")
    clean = []
    for item in paths:
        value = str(item or "").strip()
        if value and value not in clean:
            clean.append(value)
    cfg = load_config()
    cfg["mod_load_list"] = clean
    atomic_write_json(CONFIG_PATH, cfg)
    return clean


def validate_config(cfg: dict) -> list[str]:
    errors: list[str] = []
    game_root = Path(str(cfg.get("game_root", "")))
    if not game_root.is_dir():
        errors.append("游戏根目录不存在：%s" % game_root)
    else:
        if not (game_root / "data" / "data.pack").is_file():
            errors.append("游戏根目录下找不到 data/data.pack：%s" % game_root)
    exe = Path(str(cfg.get("rpfm_server_exe", "")))
    if not exe.is_file():
        errors.append("RPFM 服务程序不存在：%s" % exe)
    try:
        port = int(cfg.get("rpfm_port", 45127))
        if not (1 <= port <= 65535):
            raise ValueError
    except (TypeError, ValueError):
        errors.append("RPFM 端口必须是 1-65535 的整数")
    if not isinstance(cfg.get("auto_start_rpfm"), bool):
        errors.append("auto_start_rpfm 必须是布尔值")
    if not isinstance(cfg.get("mod_load_list"), list):
        errors.append("mod_load_list 必须是路径数组")
    if not isinstance(cfg.get("open_project_id", ""), str):
        errors.append("open_project_id 必须是字符串")
    if not isinstance(cfg.get("project_edit_layers", {}), dict):
        errors.append("project_edit_layers 必须是对象")
    return errors


def save_config(patch: dict) -> dict:
    cfg = load_config()
    for key in DEFAULT_CONFIG:
        if key in patch:
            cfg[key] = patch[key]
    cfg["rpfm_port"] = int(cfg.get("rpfm_port", 45127))
    cfg["auto_start_rpfm"] = bool(cfg.get("auto_start_rpfm", True))
    cfg["open_project_id"] = str(cfg.get("open_project_id") or "")
    clean_layers = {}
    for project_id, layer_id in (cfg.get("project_edit_layers") or {}).items():
        try:
            clean_layers[str(project_id)] = int(layer_id)
        except (TypeError, ValueError):
            continue
    cfg["project_edit_layers"] = clean_layers
    errors = validate_config(cfg)
    if errors:
        raise ValueError("；".join(errors))
    atomic_write_json(CONFIG_PATH, cfg)
    return cfg


def resolve_blender(cfg: dict | None = None) -> str:
    cfg = cfg or load_config()
    candidates = [str(cfg.get("blender_path") or "").strip()]
    tools_dir = DATA_DIR / "tools"
    if tools_dir.is_dir():
        candidates.extend(str(path) for path in sorted(tools_dir.glob("blender*/blender.exe")))
    which = shutil.which("blender")
    if which:
        candidates.append(which)
    for candidate in candidates:
        if candidate and Path(candidate).is_file():
            return candidate
    return candidates[0] if candidates else ""


def public_config(cfg: dict | None = None) -> dict:
    cfg = cfg or load_config()
    resolved_blender = resolve_blender(cfg)
    return {
        "game_root": cfg["game_root"],
        "rpfm_server_exe": cfg["rpfm_server_exe"],
        "java_exe": cfg.get("java_exe", ""),
        "twuiplug_dir": cfg.get("twuiplug_dir", ""),
        "blender_path": cfg.get("blender_path", ""),
        "blender_effective_path": resolved_blender,
        "blender_available": bool(resolved_blender and Path(resolved_blender).is_file()),
        "python_exe": cfg.get("python_exe", ""),
        "rpfm_port": cfg["rpfm_port"],
        "auto_start_rpfm": cfg["auto_start_rpfm"],
        "config_path": str(CONFIG_PATH),
        "workbench_dir": str(WORKBENCH_DIR),
        "export_dir": str(EXPORT_DIR),
        "pack_merge_dir": str(PACK_MERGE_DIR),
        "open_project_id": cfg.get("open_project_id", ""),
        "project_edit_layers": dict(cfg.get("project_edit_layers") or {}),
    }


def save_open_project(project_id: str | None) -> str:
    """Persist the single open project id in the local workspace config."""
    cfg = load_config()
    cfg["open_project_id"] = str(project_id or "")
    atomic_write_json(CONFIG_PATH, cfg)
    return cfg["open_project_id"]


def save_project_edit_layer(project_id: str, layer_id: int | None) -> dict:
    """Persist the current edit layer per project (only the open project is used)."""
    cfg = load_config()
    layers = dict(cfg.get("project_edit_layers") or {})
    if layer_id is None:
        layers.pop(str(project_id), None)
    else:
        layers[str(project_id)] = int(layer_id)
    cfg["project_edit_layers"] = layers
    atomic_write_json(CONFIG_PATH, cfg)
    return layers
