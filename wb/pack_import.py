"""把只包含 DB 表和 loc 的已有 pack 导入为工程变更层。"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from .ingest import _pack_file_inventory, _read_pack_into_cache, read_index
from .ingest_cache import CacheStore
from .project import ProjectError, ProjectOverlay, _meta_all
from .util import make_row_key, sha256_file, sha256_text


def _unsupported_message(unsupported: list[str]) -> str:
    shown = "、".join(unsupported[:12])
    more = "（共 %d 个）" % len(unsupported) if len(unsupported) > 12 else ""
    return shown + more


def _validate_inventory(inventory: dict) -> None:
    unsupported = list(inventory.get("unparsed_db") or [])
    if unsupported:
        raise ProjectError(
            "导入 pack 目前支持 DB 表、text/db/*.loc 和其他资源文件；"
            "以下 db/ 文件无法解析，仍拒绝导入：%s" % _unsupported_message(unsupported)
        )
    if (not inventory.get("db_files") and not inventory.get("loc_files")
            and not inventory.get("other_files")):
        raise ProjectError("pack 中没有 DB 表、loc 或其他资源文件，无法导入")


def _read_pack_resource_files(pack_path: Path, paths: list[str]) -> list[dict]:
    """读取 pack 中非 DB/loc 资源；当前只支持未设置压缩/特殊标记的 pack。"""
    if not paths:
        return []
    try:
        idx = read_index(str(pack_path))
    except Exception as exc:
        raise ProjectError("无法读取资源文件索引：%s" % exc)
    flags = int(idx.get("flags") or 0)
    if flags:
        raise ProjectError("资源文件导入暂不支持带压缩/特殊标记的 pack（flags=0x%X）" % flags)
    offsets: dict[str, tuple[int, int]] = {}
    offset = int(idx.get("data_start") or 0)
    for size, inner in idx.get("entries") or []:
        offsets[str(inner).replace("\\", "/").casefold()] = (offset, int(size))
        offset += int(size)
    files = []
    with pack_path.open("rb") as handle:
        for raw_path in paths:
            path = str(raw_path).replace("\\", "/")
            item = offsets.get(path.casefold())
            if item is None:
                raise ProjectError("pack 中找不到资源文件：%s" % path)
            start, size = item
            handle.seek(start)
            content = handle.read(size)
            if len(content) != size:
                raise ProjectError("资源文件读取不完整：%s" % path)
            files.append({"path": path, "operation": "replace", "content": content})
    return files


def _file_rows(cache: CacheStore, cache_key: str, table: str, file_path: str) -> dict[str, dict]:
    rows: dict[str, dict] = {}
    for row in cache.conn.execute(
        "SELECT row_key,data_json FROM pack_rows WHERE cache_key=? AND table_name=? AND file_path=? "
        "ORDER BY row_ordinal",
        (cache_key, table, file_path),
    ):
        try:
            data = json.loads(row["data_json"])
        except Exception:
            data = {}
        if isinstance(data, dict):
            rows[row["row_key"]] = data
    return rows


def _normalize_pack_row(manager, info: dict, table: str, key: str, raw: dict) -> tuple[str, dict]:
    columns = info["columns"]
    missing = [name for name in columns if name not in raw]
    if missing:
        raise ProjectError(
            "pack 中表 %s 的行 %s 缺少列：%s" % (table, key, ", ".join(missing[:12]))
        )
    full = {}
    for name, coldef in columns.items():
        full[name] = manager._coerce(coldef.get("field_type"), raw.get(name))
    actual_key = make_row_key(full, info.get("key_columns") or [])
    return actual_key, full


def _normalize_current_row(manager, info: dict, raw: dict) -> dict:
    full = {}
    for name, coldef in info["columns"].items():
        full[name] = manager._coerce(coldef.get("field_type"), raw.get(name))
    return full


def _diff_changes(manager, table: str, info: dict, current: dict, target: dict,
                  full_table: bool) -> list[dict]:
    changes: list[dict] = []
    key_columns = set(info.get("key_columns") or [])
    columns = info["columns"]
    for row_key, row in target.items():
        existing = current.get(row_key)
        if not isinstance(existing, dict):
            changes.append({
                "kind": "db", "operation": "insert", "table_name": table,
                "values": row,
            })
            continue
        normalized_current = _normalize_current_row(manager, info, existing)
        for column in columns:
            if column in key_columns:
                continue
            if normalized_current.get(column) != row.get(column):
                changes.append({
                    "kind": "db", "operation": "update", "table_name": table,
                    "row_key": row_key, "column": column, "new_value": row.get(column),
                })
    if full_table:
        for row_key in sorted(current):
            if row_key not in target:
                changes.append({
                    "kind": "db", "operation": "delete", "table_name": table, "row_key": row_key,
                })
    return changes


def _build_loc_changes(overlay: ProjectOverlay, cache: CacheStore, cache_key: str,
                       loc_files: list[dict]) -> tuple[list[dict], int]:
    texts: dict[str, str] = {}
    for file_info in loc_files:
        for row in cache.conn.execute(
            "SELECT key,text FROM pack_locs WHERE cache_key=? AND file_path=? ORDER BY row_ordinal",
            (cache_key, file_info["path"]),
        ):
            texts[row["key"]] = row["text"]
    changes: list[dict] = []
    for key in sorted(texts):
        text = texts[key]
        current = overlay.effective_loc(key)
        if not current.get("present"):
            changes.append({"kind": "loc", "operation": "insert", "key": key, "new_text": text})
        elif current.get("text") != text:
            changes.append({"kind": "loc", "operation": "update", "key": key, "new_text": text})
    return changes, len(texts)


def import_pack(manager, project_id: str, pack_path: str | Path) -> dict:
    """读取 pack 并与工程当前生效状态比较，创建新的 import_pack 变更层。"""
    pack_path = Path(pack_path)
    if not pack_path.is_file():
        raise ProjectError("pack 文件不存在：%s" % pack_path)
    if pack_path.suffix.lower() != ".pack":
        raise ProjectError("请选择 .pack 文件")
    try:
        inventory = _pack_file_inventory(pack_path)
    except Exception as exc:
        raise ProjectError("无法读取 pack 索引：%s" % exc)
    _validate_inventory(inventory)
    resource_files = _read_pack_resource_files(
        pack_path, list(inventory.get("other_files") or [])
    )

    from .reimport import _build_defs

    project_conn = manager._open(project_id, readonly=True)
    baseline_conn = None
    cache = None
    try:
        meta = _meta_all(project_conn)
        baseline_conn = manager._baseline_conn(meta)
        if baseline_conn is None:
            raise ProjectError("工程基线快照不可用，不能导入 pack")
        baseline_conn.row_factory = sqlite3.Row
        base_meta = {r["key"]: r["value"] for r in baseline_conn.execute("SELECT key,value FROM meta")}
        schema_fp = base_meta.get("schema_fingerprint", "")
        rpfm_version = base_meta.get("rpfm_version", "")

        db_tables = sorted({f["table"] for f in inventory.get("db_files", [])})
        defs = _build_defs(baseline_conn, db_tables)
        missing = [table for table, d in defs.items() if not d.get("definition")]
        if missing:
            raise ProjectError(
                "工程基线缺少这些表的可用 schema，无法导入：%s" %
                _unsupported_message(missing)
            )

        actual_sha = sha256_file(pack_path)
        layer = {
            "name": pack_path.name, "path": pack_path,
            "layer_group": "pack_import", "kind": "local",
            "pack_type": inventory.get("pack_type"), "pack_magic": inventory.get("magic"),
            "file_count": inventory.get("file_count"), "size": inventory.get("size"),
            "db_files": inventory.get("db_files", []), "loc_files": inventory.get("loc_files", []),
            "resource_files": [f["path"] for f in resource_files],
            "resource_only": 0, "sha256": actual_sha, "schema_fingerprint": schema_fp,
        }
        cache_key = sha256_text("%s|%s|%s|v1" % (actual_sha, schema_fp, rpfm_version))
        cache = CacheStore()
        if not cache.is_pack_cached(cache_key):
            manager.rpfm.ensure_running()
            session = manager.rpfm.session()
            ok, set_res = session.call_tool("set_game", {"game": "attila"}, timeout=900)
            if not ok:
                raise ProjectError("RPFM set_game 失败：%s" % set_res)
            session.call_tool("close_all_packs", timeout=120)
            try:
                _read_pack_into_cache(session, cache, layer, cache_key, defs, None, lambda _m: None)
            finally:
                try:
                    session.call_tool("close_all_packs", timeout=120)
                except Exception:
                    pass

        cache_files = cache.pack_files(cache_key)
        bad_files = [f for f in cache_files if f.get("error")]
        if bad_files:
            raise ProjectError(
                "pack 中以下文件无法读取：%s" %
                _unsupported_message(["%s（%s）" % (f["path"], f["error"]) for f in bad_files])
            )

        overlay = ProjectOverlay(project_id, project_conn, baseline_conn)
        changes: list[dict] = []
        db_file_groups: dict[str, list[dict]] = {}
        for file_info in cache_files:
            if file_info["kind"] == "db":
                db_file_groups.setdefault(file_info["table_name"], []).append(file_info)

        for table in sorted(db_file_groups):
            info = manager._table_info(baseline_conn, table)
            target_raw: dict[str, dict] = {}
            is_full_table = False
            for file_info in db_file_groups[table]:
                if file_info.get("is_datacore"):
                    target_raw = {}
                    is_full_table = True
                target_raw.update(_file_rows(cache, cache_key, table, file_info["path"]))
            target: dict[str, dict] = {}
            for cached_key, raw in target_raw.items():
                row_key, row = _normalize_pack_row(manager, info, table, cached_key, raw)
                target[row_key] = row
            current, _warnings = overlay.effective_table(table)
            changes.extend(_diff_changes(manager, table, info, current, target, is_full_table))

        loc_files = [f for f in cache_files if f["kind"] == "loc"]
        loc_changes, loc_key_count = _build_loc_changes(overlay, cache, cache_key, loc_files)
        changes.extend(loc_changes)

        if not changes and not resource_files:
            raise ProjectError("pack 与当前工程生效数据没有差异，未创建变更层")

        name = "导入：%s" % pack_path.name
        target_meta = {
            "pack_path": str(pack_path), "sha256": actual_sha,
            "tables": len(db_tables), "loc_files": len(loc_files), "loc_keys": loc_key_count,
            "resource_files": len(resource_files),
        }
        operation = {
            "kind": "import_pack", "name": name, "source_type": "import_pack",
            "source_detail": str(pack_path), "target": target_meta,
        }
        result = manager.add_import_pack_layer(
            project_id, name, str(pack_path), changes, operation=operation,
            files=resource_files,
            description="由已有 pack 导入；支持 DB 表、text/db/*.loc 和其他资源文件。"
                        "fragment 按行覆盖，datacore 按整表替换；资源文件按内部路径写入文件改动；"
                        "差异基于导入时工程生效数据生成。",
        )
        stats = {
            "tables": len(db_tables), "loc_files": len(loc_files), "loc_keys": loc_key_count,
            "resource_files": len(resource_files),
            "changes": len(changes),
            "insert": sum(1 for c in changes if c.get("operation") == "insert"),
            "update": sum(1 for c in changes if c.get("operation") == "update"),
            "delete": sum(1 for c in changes if c.get("operation") == "delete"),
        }
        result.update({
            "stats": stats, "pack_path": str(pack_path), "pack_sha256": actual_sha,
            "source_type": "import_pack",
        })
        return result
    finally:
        if cache is not None:
            cache.close()
        if baseline_conn is not None:
            baseline_conn.close()
        project_conn.close()
