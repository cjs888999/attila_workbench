from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime
from pathlib import Path


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def atomic_write_json(path: Path, data, indent: int = 2) -> None:
    atomic_write_text(path, json.dumps(data, ensure_ascii=False, indent=indent, sort_keys=False) + "\n")


def read_json(path: Path, default=None):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def sha256_file(path: Path, chunk_size: int = 4 * 1024 * 1024) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while True:
            chunk = f.read(chunk_size)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def compact_json(value) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def key_text(value, for_component: bool = False) -> str:
    """把键值转成稳定的字符串。字符串保持原样，其他类型用 JSON 表示。"""
    if isinstance(value, str):
        return value
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return json.dumps(value, ensure_ascii=False)
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def make_row_key(row: dict, key_columns: list[str]) -> str:
    """生成行键。单列键保留可读字符串，联合键和兜底键使用 JSON。"""
    if key_columns and all(k in row for k in key_columns):
        vals = [row.get(k) for k in key_columns]
        if len(vals) == 1:
            return key_text(vals[0])
        return compact_json(vals)
    return compact_json({k: row[k] for k in sorted(row)})


def state_label(state: str) -> str:
    return {"official": "官方原文", "verified": "已人工核对", "ai_draft": "AI 初稿待核对", "todo": "待补充"}.get(state, state)
