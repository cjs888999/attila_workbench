"""合并多个已有 pack：DB 表按行主键、loc 按 key、其他文件按路径后选覆盖。"""

from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path

from . import config as cfgmod
from .ingest import _fetch_definitions, _pack_file_inventory, _read_pack_into_cache
from .ingest_cache import CacheStore
from .snapshot import meta_dict
from .util import sha256_file, sha256_text


def _call(session, name: str, arguments: dict | None = None, timeout: int = 900):
    ok, data = session.call_tool(name, arguments or {}, timeout=timeout)
    if not ok:
        raise RuntimeError("RPFM %s 失败：%s" % (name, data))
    return data


class _SilentJob:
    def set_progress(self, *args, **kwargs):
        return None


def _validate_pack_path(raw: str) -> Path:
    path = Path(str(raw or "").strip())
    if not path.is_file():
        raise FileNotFoundError("pack 文件不存在：%s" % path)
    if path.suffix.lower() != ".pack":
        raise ValueError("请选择 .pack 文件：%s" % path)
    return path


def _pack_summary(path: Path, inventory: dict) -> dict:
    tables = sorted({f["table"] for f in inventory.get("db_files", [])})
    return {
        "path": str(path),
        "name": path.name,
        "size": int(inventory.get("size") or 0),
        "file_count": int(inventory.get("file_count") or 0),
        "pack_type": inventory.get("pack_type") or "",
        "magic": inventory.get("magic") or "",
        "db_tables": tables,
        "db_file_count": len(inventory.get("db_files", [])),
        "loc_file_count": len(inventory.get("loc_files", [])),
        "resource_file_count": len(inventory.get("other_files", []))
                               + len(inventory.get("unparsed_db", [])),
        "reserved_file_count": len(inventory.get("reserved_files", [])),
    }


def inspect_pack(raw_path: str) -> dict:
    path = _validate_pack_path(raw_path)
    try:
        inventory = _pack_file_inventory(path)
    except Exception as exc:
        raise ValueError("无法读取 pack 索引：%s" % exc)
    summary = _pack_summary(path, inventory)
    return summary


def _normalize_output_name(raw_name: str) -> str:
    name = str(raw_name or "").strip()
    if not name:
        name = "merged_%s.pack" % datetime.now().strftime("%Y%m%d_%H%M%S")
    if not name.lower().endswith(".pack"):
        name += ".pack"
    if name.lower() == ".pack" or name in (".", ".."):
        raise ValueError("输出文件名无效")
    if re.search(r'[<>:"/\\|?*\x00-\x1f]', name):
        raise ValueError("输出文件名不能包含路径分隔符或：< > : \" | ? *")
    if len(name) > 180:
        raise ValueError("输出文件名过长")
    return name


def _unique_output_path(name: str) -> Path:
    cfgmod.PACK_MERGE_DIR.mkdir(parents=True, exist_ok=True)
    path = cfgmod.PACK_MERGE_DIR / name
    if not path.exists():
        return path
    stem = path.stem
    n = 2
    while True:
        candidate = cfgmod.PACK_MERGE_DIR / ("%s_%d.pack" % (stem, n))
        if not candidate.exists():
            return candidate
        n += 1


def _schema_context(rpfm, registry) -> tuple[str, str]:
    status = rpfm.ensure_running()
    rpfm_version = str((status or {}).get("version") or "")
    schema_fp = ""
    if registry is not None:
        try:
            snapshot_id = registry.active_id()
            if snapshot_id:
                conn = registry.connect(snapshot_id, readonly=True)
                try:
                    meta = meta_dict(conn)
                finally:
                    conn.close()
                snapshot_version = str(meta.get("rpfm_version") or "")
                if snapshot_version == rpfm_version:
                    schema_fp = str(meta.get("schema_fingerprint") or "")
        except Exception:
            schema_fp = ""
    if not schema_fp:
        schema_fp = sha256_text("packmerge-schema|%s" % (rpfm_version or "unknown"))
    return schema_fp, rpfm_version or "unknown"


def _file_rows(cache: CacheStore, cache_key: str, table: str, file_path: str) -> dict:
    rows = {}
    for row in cache.conn.execute(
        "SELECT row_key,data_json FROM pack_rows WHERE cache_key=? AND table_name=? "
        "AND file_path=? ORDER BY row_ordinal",
        (cache_key, table, file_path),
    ):
        try:
            data = json.loads(row["data_json"])
        except Exception:
            data = {}
        if isinstance(data, dict):
            rows[row["row_key"]] = data
    return rows


def _merge_rows(target: dict, rows: dict) -> int:
    overrides = 0
    for key, data in rows.items():
        if key in target:
            overrides += 1
        target[key] = data
    return overrides


def _pack_assets(inventory: dict, supported_tables: set[str]) -> list[str]:
    paths = []
    for item in inventory.get("db_files", []):
        if item.get("table") not in supported_tables:
            paths.append(item["path"])
    paths.extend(inventory.get("other_files") or [])
    paths.extend(inventory.get("unparsed_db") or [])
    return paths


def merge_packs(pack_paths, output_name: str, rpfm, registry=None) -> dict:
    if not isinstance(pack_paths, list) or not pack_paths:
        raise ValueError("请至少选择一个 pack")
    paths: list[Path] = []
    seen = set()
    for raw in pack_paths:
        path = _validate_pack_path(raw)
        key = str(path.resolve()).casefold()
        if key in seen:
            raise ValueError("不能重复选择同一个 pack：%s" % path)
        seen.add(key)
        paths.append(path)

    output_name = _normalize_output_name(output_name)
    final_path = _unique_output_path(output_name)
    inventories = []
    for path in paths:
        try:
            inventory = _pack_file_inventory(path)
        except Exception as exc:
            raise ValueError("无法读取 pack 索引（%s）：%s" % (path, exc))
        inventories.append((path, inventory))

    schema_fp, rpfm_version = _schema_context(rpfm, registry)
    cache = None
    session = None
    pack_key = None
    try:
        cache = CacheStore()
        status = rpfm.ensure_running()
        session = rpfm.session()
        _call(session, "set_game", {"game": "attila"}, timeout=900)
        _call(session, "close_all_packs", timeout=120)

        all_tables = sorted({
            item["table"]
            for _path, inventory in inventories
            for item in inventory.get("db_files", [])
        })
        defs = _fetch_definitions(
            session, cache, schema_fp, all_tables,
            lambda _message: None, _SilentJob(),
        )
        supported_tables = {
            table for table, spec in defs.items()
            if isinstance(spec.get("definition"), dict)
        }
        unsupported_tables = sorted(set(all_tables) - supported_tables)

        cache_keys = {}
        pack_summaries = []
        for path, inventory in inventories:
            pack_summaries.append(_pack_summary(path, inventory))
            supported_db = [
                item for item in inventory.get("db_files", [])
                if item.get("table") in supported_tables
            ]
            loc_files = inventory.get("loc_files", []) or []
            if not supported_db and not loc_files:
                continue
            actual_sha = sha256_file(path)
            cache_key = sha256_text("%s|%s|%s|v1" % (actual_sha, schema_fp, rpfm_version))
            cache_keys[str(path)] = cache_key
            if cache.is_pack_cached(cache_key):
                continue
            layer = {
                "name": path.name, "path": path,
                "layer_group": "pack_merge", "kind": "local",
                "pack_type": inventory.get("pack_type"), "pack_magic": inventory.get("magic"),
                "file_count": inventory.get("file_count"), "size": inventory.get("size"),
                "db_files": supported_db, "loc_files": loc_files,
                "resource_only": 0, "sha256": actual_sha, "schema_fingerprint": schema_fp,
            }
            _read_pack_into_cache(session, cache, layer, cache_key, defs, None, lambda _m: None)

        final_rows: dict[str, dict] = {}
        has_datacore: dict[str, bool] = {}
        row_overrides = 0
        merged_locs: dict[str, str] = {}
        loc_overrides = 0
        for path, inventory in inventories:
            cache_key = cache_keys.get(str(path))
            if not cache_key:
                continue
            cache_files = cache.pack_files(cache_key)
            errors = [
                item for item in cache_files
                if item.get("error") and (
                    item.get("kind") != "db" or item.get("table_name") in supported_tables
                )
            ]
            if errors:
                first = errors[0]
                raise ValueError(
                    "pack 数据读取失败：%s / %s（%s）" %
                    (path.name, first.get("path"), first.get("error"))
                )
            files_by_table = {}
            for item in cache_files:
                if item["kind"] == "db" and item.get("table_name") in supported_tables:
                    files_by_table.setdefault(item["table_name"], []).append(item)
            for table, file_list in files_by_table.items():
                rows = final_rows.setdefault(table, {})
                for file_info in file_list:
                    if file_info.get("is_datacore"):
                        rows = {}
                        final_rows[table] = rows
                        has_datacore[table] = True
                    rows_this_file = _file_rows(cache, cache_key, table, file_info["path"])
                    row_overrides += _merge_rows(rows, rows_this_file)
            for file_info in cache_files:
                if file_info["kind"] != "loc":
                    continue
                for row in cache.conn.execute(
                    "SELECT key,text FROM pack_locs WHERE cache_key=? AND file_path=? "
                    "ORDER BY row_ordinal",
                    (cache_key, file_info["path"]),
                ):
                    key = row["key"]
                    if key in merged_locs:
                        loc_overrides += 1
                    merged_locs[key] = row["text"]

        asset_map: dict[str, int] = {}
        asset_overrides = 0
        for index, (path, inventory) in enumerate(inventories):
            for asset in _pack_assets(inventory, supported_tables):
                if asset in asset_map:
                    asset_overrides += 1
                asset_map[asset] = index
        assets_by_source: dict[int, list[str]] = {}
        for asset, index in asset_map.items():
            assets_by_source.setdefault(index, []).append(asset)
        for index in assets_by_source:
            assets_by_source[index].sort()

        data_paths = set()
        table_plans = []
        for table in sorted(final_rows):
            rows = final_rows[table]
            if not rows and not has_datacore.get(table):
                continue
            spec = defs[table]
            schema_name = spec.get("schema_name") or (table + "_tables")
            mode = "datacore" if has_datacore.get(table) else "fragment"
            if mode == "datacore":
                file_path = "db/%s/%s" % (schema_name, table)
            else:
                file_path = "db/%s/packmerge_%s" % (schema_name, table)
            data_paths.add(file_path)
            table_plans.append({
                "table": table, "schema_name": schema_name, "version": spec.get("version"),
                "mode": mode, "path": file_path, "rows": [rows[key] for key in sorted(rows)],
                "source_rows": len(rows),
            })
        loc_path = None
        if merged_locs:
            stem = re.sub(r"[^A-Za-z0-9_.-]+", "_", final_path.stem).strip("._") or "merged"
            loc_path = "text/db/packmerge_%s.loc" % stem
            data_paths.add(loc_path)

        if not table_plans and not merged_locs and not asset_map:
            raise ValueError("所选 pack 中没有可合并的文件")
        collision = sorted(data_paths & set(asset_map))
        if collision:
            raise ValueError(
                "合并输出路径与资源文件冲突：%s" % "、".join(collision[:12])
            )

        new_pack = _call(session, "new_pack", {"name": final_path.name})
        pack_key = new_pack.get("key") if isinstance(new_pack, dict) else None
        if not pack_key:
            raise RuntimeError("RPFM 没有返回新 pack 的 key：%r" % (new_pack,))
        pack_info = _call(session, "pack_info", {"pack": pack_key})
        if pack_info.get("pack_type") != "Mod" or pack_info.get("version") != "PFH4":
            raise RuntimeError("合并结果不是 PFH4 Mod：%r" % (pack_info,))

        for plan in table_plans:
            kind = {"type": "db", "table_name": plan["schema_name"]}
            if plan["version"]:
                kind["version"] = plan["version"]
            _call(session, "create_file", {
                "pack": pack_key, "path": plan["path"], "kind": kind,
            }, timeout=900)
            table_info = _call(session, "table_info", {
                "file": {"source": {"pack": pack_key}, "path": plan["path"]},
            }, timeout=900)
            file_columns = [c.get("name") for c in table_info.get("columns", []) if c.get("name")]
            pending = []
            for row in plan["rows"]:
                missing = [name for name in file_columns if name not in row]
                if missing:
                    raise ValueError(
                        "合并表 %s 时存在缺少列的行：%s" % (plan["table"], ", ".join(missing[:12]))
                    )
                pending.append({"op": "insert", "values": {name: row.get(name) for name in file_columns}})
            for start in range(0, len(pending), 500):
                _call(session, "edit_table", {
                    "pack": pack_key, "path": plan["path"],
                    "edits": pending[start:start + 500],
                }, timeout=900)

        if loc_path:
            _call(session, "create_file", {
                "pack": pack_key, "path": loc_path, "kind": {"type": "loc"},
            }, timeout=900)
            loc_edits = [
                {"op": "insert", "values": {"key": key, "text": merged_locs[key]}}
                for key in sorted(merged_locs)
            ]
            for start in range(0, len(loc_edits), 500):
                _call(session, "edit_table", {
                    "pack": pack_key, "path": loc_path,
                    "edits": loc_edits[start:start + 500],
                }, timeout=900)

        for source_index in sorted(assets_by_source):
            source_path = paths[source_index]
            opened = _call(session, "open_pack", {"paths": [str(source_path)]}, timeout=900)
            source_key = opened.get("key") if isinstance(opened, dict) else None
            if not source_key:
                raise RuntimeError("RPFM 无法打开源 pack：%s" % source_path)
            try:
                for start in range(0, len(assets_by_source[source_index]), 500):
                    _call(session, "copy_files", {
                        "source": {"pack": source_key},
                        "paths": assets_by_source[source_index][start:start + 500],
                        "pack": pack_key,
                    }, timeout=900)
            finally:
                try:
                    _call(session, "close_pack", {"pack": source_key}, timeout=120)
                except Exception:
                    pass

        _call(session, "save_pack", {
            "pack": pack_key, "path": str(final_path),
        }, timeout=1800)
        _call(session, "close_pack", {"pack": pack_key}, timeout=900)
        pack_key = None

        result_inventory = _pack_file_inventory(final_path)
        actual_paths = set()
        for item in result_inventory.get("db_files", []):
            actual_paths.add(item["path"])
        for item in result_inventory.get("loc_files", []):
            actual_paths.add(item["path"])
        actual_paths.update(result_inventory.get("unparsed_db", []))
        actual_paths.update(result_inventory.get("other_files", []))
        actual_paths.update(result_inventory.get("reserved_files", []))
        expected_paths = data_paths | set(asset_map)
        missing_paths = sorted(expected_paths - actual_paths)
        if missing_paths:
            raise RuntimeError(
                "合并结果缺少 %d 个预期文件：%s" %
                (len(missing_paths), "、".join(missing_paths[:12]))
            )

        warnings = []
        if unsupported_tables:
            warnings.append(
                "以下 %d 张表缺少 RPFM schema，相关 DB 文件按文件级合并：%s" %
                (len(unsupported_tables), "、".join(unsupported_tables[:20]))
            )
        return {
            "output_name": final_path.name,
            "output_path": str(final_path),
            "output_dir": str(final_path.parent),
            "size": final_path.stat().st_size,
            "file_count": int(result_inventory.get("file_count") or 0),
            "packs": pack_summaries,
            "tables": {
                "total": len(table_plans),
                "fragment": sum(1 for plan in table_plans if plan["mode"] == "fragment"),
                "datacore": sum(1 for plan in table_plans if plan["mode"] == "datacore"),
                "rows": sum(plan["source_rows"] for plan in table_plans),
                "row_overrides": row_overrides,
            },
            "loc": {"keys": len(merged_locs), "overrides": loc_overrides},
            "resources": {
                "files": len(asset_map),
                "overrides": asset_overrides,
                "ignored_reserved": sum(
                    len(inventory.get("reserved_files") or [])
                    for _path, inventory in inventories
                ),
            },
            "warnings": warnings,
        }
    except Exception:
        if final_path.exists():
            try:
                final_path.unlink()
            except OSError:
                pass
        raise
    finally:
        if session is not None:
            if pack_key:
                try:
                    _call(session, "close_pack", {"pack": pack_key}, timeout=120)
                except Exception:
                    pass
            try:
                _call(session, "close_all_packs", timeout=120)
            except Exception:
                pass
        if cache is not None:
            cache.close()
