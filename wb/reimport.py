"""把导出 pack 作为临时加载层重新读入，并与工程当前预览比对。

只读验证：使用和正常导入相同的 pack 清单、RPFM 读取与缓存代码路径，
不修改工程、不写快照、不把导出 pack 复制进游戏目录。
"""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
from pathlib import Path

from . import config as cfgmod
from .ingest import _apply_layer_to_snapshot, _pack_file_inventory, _read_pack_into_cache
from .ingest_cache import CacheStore
from .project import ProjectError, ProjectOverlay, _meta_all
from .util import now_iso, sha256_file, sha256_text


def _value_equal(a, b) -> bool:
    if isinstance(a, bool) or isinstance(b, bool):
        return bool(a) == bool(b)
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return abs(float(a) - float(b)) <= 1e-6 * max(1.0, abs(float(a)), abs(float(b)))
    return a == b


def _row_differences(a: dict, b: dict) -> list[str]:
    fields = set(a) | set(b)
    return sorted(k for k in fields if not _value_equal(a.get(k), b.get(k)))


def _compare_rows(actual: dict, expected: dict, limit: int = 20) -> dict:
    actual_keys = set(actual)
    expected_keys = set(expected)
    missing = sorted(expected_keys - actual_keys)
    extra = sorted(actual_keys - expected_keys)
    different = []
    for key in sorted(actual_keys & expected_keys):
        a, b = actual[key], expected[key]
        if not isinstance(a, dict) or not isinstance(b, dict):
            if not _value_equal(a, b):
                different.append({"row_key": key, "fields": ["<value>"]})
            continue
        fields = _row_differences(a, b)
        if fields:
            different.append({"row_key": key, "fields": fields[:40]})
    return {
        "match": not missing and not extra and not different,
        "missing_count": len(missing), "extra_count": len(extra), "different_count": len(different),
        "missing": missing[:limit], "extra": extra[:limit], "different": different[:limit],
        "missing_truncated": len(missing) > limit,
        "extra_truncated": len(extra) > limit,
        "different_truncated": len(different) > limit,
    }


def _build_defs(baseline_conn: sqlite3.Connection, tables: list[str]) -> dict:
    defs = {}
    for table in tables:
        row = baseline_conn.execute(
            "SELECT schema_known,schema_name,schema_version,definition_json,key_columns_json,key_kind,error "
            "FROM tables WHERE name=?", (table,),
        ).fetchone()
        if not row:
            defs[table] = {
                "table": table, "schema_name": table + "_tables", "definition": None,
                "version": None, "key_columns": [], "key_kind": "unknown",
                "error": "基线快照中没有表 %s" % table,
            }
            continue
        definition = None
        if row["schema_known"] and row["definition_json"]:
            try:
                definition = json.loads(row["definition_json"])
            except Exception:
                definition = None
        try:
            keys = json.loads(row["key_columns_json"] or "[]")
        except Exception:
            keys = []
        defs[table] = {
            "table": table, "schema_name": row["schema_name"], "definition": definition,
            "version": row["schema_version"], "key_columns": keys,
            "key_kind": row["key_kind"], "error": None if definition is not None else (row["error"] or "schema 不可用"),
        }
    return defs


def _baseline_rows(conn: sqlite3.Connection, table: str) -> dict:
    rows = {}
    for r in conn.execute(
        "SELECT row_key,data_json FROM effective_rows WHERE table_name=?", (table,)
    ):
        try:
            rows[r["row_key"]] = json.loads(r["data_json"])
        except Exception:
            rows[r["row_key"]] = {}
    return rows


def _create_verification_snapshot(manager, project_id: str, export_id: int, meta: dict,
                                  cache: CacheStore, cache_key: str, layer: dict,
                                  inventory: dict, actual_sha: str) -> dict:
    registry = manager.registry
    baseline_id = meta.get("baseline_snapshot_id", "")
    if not baseline_id:
        raise ProjectError("工程没有基线快照，不能保存验证快照")
    baseline_path = registry.path_for(baseline_id)
    if not baseline_path.is_file():
        raise ProjectError("基线快照不存在：%s" % baseline_id)
    snapshot_id = "snap_verify_%s_e%d_%s" % (project_id, int(export_id), actual_sha[:8])
    snapshot_path = registry.path_for(snapshot_id)
    if snapshot_path.is_file():
        info = registry.summary(snapshot_id)
        info["reused"] = True
        return info
    cfgmod.ensure_dirs()
    tmp_path = snapshot_path.with_name(snapshot_path.name + ".part")
    if tmp_path.exists():
        tmp_path.unlink()
    shutil.copy2(baseline_path, tmp_path)
    snap = None
    try:
        snap = sqlite3.connect(str(tmp_path))
        snap.row_factory = sqlite3.Row
        snap.execute("PRAGMA journal_mode=DELETE")
        cache.commit()
        snap.execute("ATTACH DATABASE ? AS cache", (str(cfgmod.CACHE_DB),))
        max_id = snap.execute("SELECT COALESCE(MAX(id),0) FROM layers").fetchone()[0] or 0
        layer_id = int(max_id) + 1
        counts = cache.pack_counts(cache_key)
        now = now_iso()
        note = "导出包验证加载层：%s（工程 %s，导出 #%d）" % (layer["name"], project_id, int(export_id))
        snap.execute(
            "INSERT INTO layers(id,name,path,layer_group,kind,pack_type,pack_magic,size,mtime,sha256,"
            "file_count,db_file_count,loc_file_count,imported_rows,imported_loc_rows,resource_only,"
            "cache_key,status,note,error) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                layer_id, layer["name"], str(layer["path"]), "mod", "local",
                layer.get("pack_type"), layer.get("pack_magic"), layer.get("size"),
                layer["path"].stat().st_mtime, actual_sha, layer.get("file_count"),
                len(layer.get("db_files") or []), len(layer.get("loc_files") or []),
                counts["rows"], counts["locs"], 0, cache_key, "ok", note, None,
            ),
        )
        for f in cache.pack_files(cache_key):
            status = "error" if f.get("error") else "ok"
            if f["kind"] == "db":
                snap.execute(
                    "INSERT INTO db_files(table_name,layer_id,path,is_datacore,file_order,row_count,status,error) "
                    "VALUES(?,?,?,?,?,?,?,?)",
                    (f["table_name"], layer_id, f["path"], f["is_datacore"], f["file_order"],
                     f["row_count"], status, f.get("error")),
                )
            else:
                snap.execute(
                    "INSERT INTO loc_files(layer_id,path,file_order,row_count,status,error) VALUES(?,?,?,?,?,?)",
                    (layer_id, f["path"], f["file_order"], f["row_count"], status, f.get("error")),
                )
        _apply_layer_to_snapshot(snap, cache, layer_id, cache_key)
        snap.execute(
            """UPDATE tables SET
               effective_rows=(SELECT COUNT(*) FROM effective_rows e WHERE e.table_name=tables.name),
               db_files=(SELECT COUNT(*) FROM db_files f WHERE f.table_name=tables.name),
               has_datacore=CASE WHEN EXISTS(SELECT 1 FROM db_files f WHERE f.table_name=tables.name AND f.is_datacore=1)
                                 THEN 1 ELSE 0 END"""
        )
        total_rows = snap.execute("SELECT COUNT(*) FROM effective_rows").fetchone()[0]
        total_locs = snap.execute("SELECT COUNT(*) FROM loc_effective").fetchone()[0]
        total_tables = snap.execute("SELECT COUNT(*) FROM tables").fetchone()[0]
        for key, value in {
            "snapshot_id": snapshot_id,
            "created_at": now,
            "activated_at": "",
            "app_version": cfgmod.APP_VERSION,
            "total_rows": str(total_rows),
            "total_loc_keys": str(total_locs),
            "total_tables": str(total_tables),
            "verification_project_id": project_id,
            "verification_export_id": str(export_id),
            "verification_pack_name": layer["name"],
            "verification_pack_path": str(layer["path"]),
            "verification_pack_sha256": actual_sha,
            "verification_source_snapshot_id": baseline_id,
        }.items():
            snap.execute("INSERT OR REPLACE INTO meta(key,value) VALUES(?,?)", (key, value))
        snap.commit()
        snap.execute("DETACH DATABASE cache")
        snap.close()
        snap = None
        os.replace(tmp_path, snapshot_path)
    except Exception:
        try:
            if snap is not None:
                snap.close()
        except Exception:
            pass
        try:
            if tmp_path.exists():
                tmp_path.unlink()
        except OSError:
            pass
        raise
    info = registry.summary(snapshot_id)
    info["reused"] = False
    return info


def verify_export(manager, project_id: str, export_id: int, save_snapshot: bool = False) -> dict:
    project_conn = manager._open(project_id, readonly=True)
    baseline_conn = None
    cache = None
    try:
        project_conn.row_factory = sqlite3.Row
        export_row = project_conn.execute("SELECT * FROM exports WHERE id=?", (int(export_id),)).fetchone()
        if not export_row:
            raise KeyError("导出记录不存在：%s" % export_id)
        meta = _meta_all(project_conn)
        baseline_conn = manager._baseline_conn(meta)
        if baseline_conn is None:
            raise ProjectError("基线快照不可用，不能验证导出")
        baseline_conn.row_factory = sqlite3.Row
        pack_path = Path(export_row["pack_path"])
        if not pack_path.is_file():
            raise ProjectError("导出 pack 不存在：%s" % pack_path)
        recorded_sha = export_row["pack_sha256"] or ""
        actual_sha = sha256_file(pack_path)
        sha_ok = (not recorded_sha) or actual_sha == recorded_sha

        base_meta = {r["key"]: r["value"] for r in baseline_conn.execute("SELECT key,value FROM meta")}
        schema_fp = base_meta.get("schema_fingerprint", "")
        rpfm_version = base_meta.get("rpfm_version", "")
        try:
            inventory = _pack_file_inventory(pack_path)
        except Exception as e:
            raise ProjectError("无法读取导出 pack 索引：%s" % e)
        db_tables = sorted({f["table"] for f in inventory.get("db_files", [])})
        defs = _build_defs(baseline_conn, db_tables)
        layer = {
            "name": pack_path.name, "path": pack_path,
            "layer_group": "export_verification", "kind": "local",
            "pack_type": inventory.get("pack_type"), "pack_magic": inventory.get("magic"),
            "file_count": inventory.get("file_count"), "size": inventory.get("size"),
            "db_files": inventory.get("db_files", []), "loc_files": inventory.get("loc_files", []),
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
        overlay = ProjectOverlay(project_id, project_conn, baseline_conn)
        preview = overlay.preview()
        expected_preview_tables = sorted({d["table"] for d in preview.get("db") or []})
        all_tables = sorted(set(db_tables) | set(expected_preview_tables))

        files_by_table = {}
        for f in cache_files:
            if f["kind"] == "db":
                files_by_table.setdefault(f["table_name"], []).append(f)
        tables_report = []
        table_files_missing = []
        for table in all_tables:
            file_list = files_by_table.get(table, [])
            if table in expected_preview_tables and not file_list:
                table_files_missing.append(table)
            actual = _baseline_rows(baseline_conn, table)
            file_errors = []
            for f in file_list:
                if f.get("error"):
                    file_errors.append({"path": f["path"], "error": f["error"]})
                    continue
                rows = {}
                for r in cache.conn.execute(
                    "SELECT row_key,data_json FROM pack_rows WHERE cache_key=? AND table_name=? AND file_path=? "
                    "ORDER BY row_ordinal", (cache_key, table, f["path"]),
                ):
                    try:
                        rows[r["row_key"]] = json.loads(r["data_json"])
                    except Exception:
                        rows[r["row_key"]] = {}
                if f.get("is_datacore"):
                    actual = {}
                actual.update(rows)
            try:
                expected, _warnings = overlay.effective_table(table)
            except Exception as e:
                tables_report.append({
                    "table": table, "mode": "datacore" if any(f.get("is_datacore") for f in file_list) else "fragment",
                    "pack_files": [f["path"] for f in file_list], "pack_rows": sum(int(f.get("row_count") or 0) for f in file_list),
                    "match": False, "error": str(e), "file_errors": file_errors,
                    "verified_effective_rows": len(actual), "expected_effective_rows": None,
                })
                continue
            cmp = _compare_rows(actual, expected)
            tables_report.append({
                "table": table,
                "mode": "datacore" if any(f.get("is_datacore") for f in file_list) else "fragment",
                "pack_files": [f["path"] for f in file_list],
                "pack_rows": sum(int(f.get("row_count") or 0) for f in file_list),
                "pack_key_present": bool(file_list),
                "verified_effective_rows": len(actual), "expected_effective_rows": len(expected),
                "match": cmp["match"] and not file_errors,
                "file_errors": file_errors,
                "missing_count": cmp["missing_count"], "extra_count": cmp["extra_count"],
                "different_count": cmp["different_count"],
                "missing": cmp["missing"], "extra": cmp["extra"], "different": cmp["different"],
                "missing_truncated": cmp["missing_truncated"],
                "extra_truncated": cmp["extra_truncated"],
                "different_truncated": cmp["different_truncated"],
            })

        loc_files = [f for f in cache_files if f["kind"] == "loc"]
        pack_locs = {}
        loc_file_errors = []
        for f in loc_files:
            if f.get("error"):
                loc_file_errors.append({"path": f["path"], "error": f["error"]})
                continue
            for r in cache.conn.execute(
                "SELECT key,text FROM pack_locs WHERE cache_key=? AND file_path=? ORDER BY row_ordinal",
                (cache_key, f["path"]),
            ):
                pack_locs[r["key"]] = r["text"]
        expected_locs = {}
        for d in preview.get("loc") or []:
            key = d["key"]
            expected_locs[key] = overlay.effective_loc(key).get("text")
        loc_missing = sorted(set(expected_locs) - set(pack_locs))
        loc_extra = sorted(set(pack_locs) - set(expected_locs))
        loc_different = []
        for key in sorted(set(expected_locs) & set(pack_locs)):
            if pack_locs.get(key) != expected_locs.get(key):
                loc_different.append({"key": key, "pack_text": pack_locs.get(key), "expected_text": expected_locs.get(key)})
        loc_report = {
            "match": not loc_missing and not loc_extra and not loc_different and not loc_file_errors,
            "files": [f["path"] for f in loc_files],
            "file_errors": loc_file_errors,
            "expected_keys": len(expected_locs), "packed_keys": len(pack_locs),
            "missing_count": len(loc_missing), "extra_count": len(loc_extra),
            "different_count": len(loc_different),
            "missing": loc_missing[:50], "extra": loc_extra[:50], "different": loc_different[:50],
        }

        tables_ok = bool(tables_report) and all(t["match"] for t in tables_report) and not table_files_missing
        if not tables_report and not expected_preview_tables:
            tables_ok = True
        data_ok = tables_ok and loc_report["match"]
        project_revision = int(meta.get("revision", "0") or 0)
        export_revision = int(export_row["revision"] or 0)
        ok = data_ok and sha_ok
        result = {
            "ok": ok,
            "data_ok": data_ok,
            "sha256_ok": sha_ok,
            "export_id": int(export_id),
            "pack_name": export_row["pack_name"],
            "pack_path": str(pack_path),
            "pack_sha256": actual_sha,
            "project_revision": project_revision,
            "export_revision": export_revision,
            "same_revision": project_revision == export_revision,
            "baseline_snapshot_id": meta.get("baseline_snapshot_id", ""),
            "source": {
                "layer_name": pack_path.name, "pack_path": str(pack_path),
                "layer_group": "export_verification", "kind": "local",
                "pack_type": inventory.get("pack_type"), "pack_magic": inventory.get("magic"),
                "db_files": [f["path"] for f in inventory.get("db_files", [])],
                "loc_files": [f["path"] for f in inventory.get("loc_files", [])],
                "note": "验证时把导出 pack 作为临时加载层读入；来源层就是导出 pack 本身，未复制进游戏目录。",
            },
            "tables": tables_report,
            "expected_tables": expected_preview_tables,
            "table_files_missing": table_files_missing,
            "loc": loc_report,
            "checked_at": now_iso(),
        }
        if save_snapshot:
            if not ok:
                raise ProjectError("验证未通过，不能保存为验证快照")
            result["snapshot"] = _create_verification_snapshot(
                manager, project_id, int(export_id), meta, cache, cache_key, layer, inventory, actual_sha
            )
        return result
    finally:
        if cache is not None:
            cache.close()
        if baseline_conn is not None:
            baseline_conn.close()
        project_conn.close()
