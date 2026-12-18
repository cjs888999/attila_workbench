"""把工程的有效改动导出为独立的 Mod pack。

只通过 RPFM MCP 创建新的 pack；输出始终位于工作区的 data/exports 下，
不写入游戏目录，也不覆盖任何已存在文件。
"""

from __future__ import annotations

import base64
import hashlib
import json
import re
import sqlite3
import tempfile
from pathlib import Path

from . import config as cfgmod
from .project import ProjectError, ProjectOverlay, _meta_all, _meta_get, _set_meta
from .util import compact_json, make_row_key, now_iso, sha256_file


class ExportError(RuntimeError):
    pass


def _call(session, name: str, arguments: dict | None = None, timeout: int = 900):
    ok, data = session.call_tool(name, arguments or {}, timeout=timeout)
    if not ok:
        raise ExportError("RPFM %s 失败：%s" % (name, data))
    return data


def _unique_export_path(exports_dir: Path, project_id: str, output_pack_name: str, revision: int) -> Path:
    if not re.match(r"^[A-Za-z0-9_.-]+\.pack$", output_pack_name or ""):
        raise ProjectError("输出 pack 名无效：%r" % (output_pack_name,))
    root = exports_dir.resolve()
    out_dir = (exports_dir / project_id).resolve()
    if root not in out_dir.parents:
        raise ProjectError("导出目录不在工作区导出目录下")
    out_dir.mkdir(parents=True, exist_ok=True)
    p = out_dir / output_pack_name
    if p.exists():
        stem, suffix = p.stem, p.suffix
        candidate = out_dir / ("%s_r%s%s" % (stem, revision, suffix))
        n = 1
        while candidate.exists():
            n += 1
            candidate = out_dir / ("%s_r%s_%d%s" % (stem, revision, n, suffix))
        p = candidate
    final = p.resolve()
    if final.parent != out_dir:
        raise ProjectError("导出文件路径越界")
    return final


def _table_info(manager, baseline_conn: sqlite3.Connection, table: str) -> dict:
    info = manager._table_info(baseline_conn, table)
    row = baseline_conn.execute(
        "SELECT schema_name,schema_version FROM tables WHERE name=?", (table,)
    ).fetchone()
    if not row or not row["schema_name"]:
        raise ExportError("表 %s 没有可用的 RPFM schema 名称" % table)
    info["schema_name"] = row["schema_name"]
    info["schema_version"] = int(row["schema_version"] or 0) or None
    return info


def _read_all_rows(session, pack_key: str, path: str, page_size: int = 5000):
    rows = []
    columns = None
    offset = 0
    while True:
        data = _call(session, "table_rows", {
            "file": {"source": {"pack": pack_key}, "path": path},
            "limit": page_size, "offset": offset,
        }, timeout=900)
        if not isinstance(data, dict):
            raise ExportError("RPFM table_rows 返回格式异常：%r" % (data,))
        columns = data.get("columns") or columns or []
        batch = data.get("rows") or []
        rows.extend(batch)
        total = int(data.get("total") or 0)
        offset += len(batch)
        if offset >= total or not batch:
            break
    return columns, rows


def _values_equal(a, b) -> bool:
    if isinstance(a, bool) or isinstance(b, bool):
        return bool(a) == bool(b)
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return float(a) == float(b)
    if a is None or b is None:
        return a is b or (a in (None, "") and b in (None, ""))
    return a == b


def _row_key_from_data(data: dict, key_columns: list[str]) -> str:
    return make_row_key(data, key_columns)


def export_project(manager, project_id: str, ignore_errors: bool = False) -> dict:
    project_conn = manager._open(project_id, readonly=False)
    baseline_conn = None
    final_path = None
    success = False
    try:
        project_conn.row_factory = sqlite3.Row
        meta = _meta_all(project_conn)
        baseline_conn = manager._baseline_conn(meta)
        if baseline_conn is None:
            raise ProjectError("基线快照不可用，不能导出")
        baseline_conn.row_factory = sqlite3.Row
        overlay = ProjectOverlay(project_id, project_conn, baseline_conn)
        preview = overlay.preview()
        db_changes = preview.get("db") or []
        loc_changes = preview.get("loc") or []
        file_changes = [
            item for item in (preview.get("files") or [])
            if item.get("operation") != "delete"
        ]
        warnings = list(preview.get("warnings") or [])
        if not db_changes and not loc_changes and not file_changes:
            raise ProjectError("没有有效改动可导出")
        project_validation = manager._validate_project(overlay, preview, baseline_conn)
        if project_validation["counts"]["errors"] and not ignore_errors:
            first = (project_validation.get("errors") or [{}])[0].get("message", "")
            raise ProjectError(
                "校验发现 %d 个错误，已阻止导出%s；如确认忽略请显式选择忽略校验导出"
                % (project_validation["counts"]["errors"], "（首个：%s）" % first if first else "")
            )
        if project_validation["counts"]["errors"]:
            project_validation["ignored_errors"] = True
            project_validation["ignored_error_count"] = project_validation["counts"]["errors"]

        by_table = {}
        for diff in db_changes:
            by_table.setdefault(diff["table"], []).append(diff)

        table_plans = []
        for table, diffs in sorted(by_table.items()):
            info = _table_info(manager, baseline_conn, table)
            has_delete = any(d["status"] == "delete" for d in diffs)
            if has_delete:
                mode = "datacore"
                rows, extra_warnings = overlay.effective_table(table)
                warnings.extend(extra_warnings)
                ordered = [rows[k] for k in sorted(rows)]
            else:
                mode = "fragment"
                ordered = [d["final_data"] for d in sorted(diffs, key=lambda x: x["row_key"])
                           if d["status"] in ("insert", "update") and isinstance(d["final_data"], dict)]
            if not ordered:
                continue
            table_plans.append({
                "table": table,
                "schema_name": info["schema_name"],
                "schema_version": info["schema_version"],
                "columns": info["columns"],
                "key_columns": info["key_columns"],
                "mode": mode,
                "rows": ordered,
                "changed_keys": [d["row_key"] for d in sorted(diffs, key=lambda x: x["row_key"])],
                "path": ("db/%s/%s" % (info["schema_name"], table) if mode == "datacore"
                         else "db/%s/%s_%s" % (info["schema_name"], project_id, table)),
            })

        loc_rows = []
        if loc_changes:
            for diff in sorted(loc_changes, key=lambda x: x["key"]):
                if diff["status"] == "delete":
                    raise ProjectError("当前导出暂不支持删除已有 loc key：%s" % diff["key"])
                if diff["status"] in ("insert", "update"):
                    loc_rows.append({"key": diff["key"], "text": diff["final_text"]})

        file_plans = []
        for diff in file_changes:
            content = overlay.effective_file_content(diff["path"])
            if content is None:
                raise ExportError("导出文件内容缺失：%s" % diff["path"])
            file_plans.append({
                "path": diff["path"],
                "operation": diff.get("operation"),
                "content": content,
                "sha256": hashlib.sha256(content).hexdigest(),
            })

        if not table_plans and not loc_rows and not file_plans:
            raise ProjectError("没有可写入 pack 的有效内容")

        # 导出前检查所有改动行都满足对应表版本的全部列。
        # 这样校验失败时不会在 RPFM 中留下半成品 pack。
        for plan in table_plans:
            columns = plan["columns"]
            for row in plan["rows"]:
                if not isinstance(row, dict):
                    raise ExportError("表 %s 的导出数据不是对象" % plan["table"])
                missing = [c for c in columns if c not in row]
                if missing:
                    raise ExportError("表 %s 的行缺少导出列：%s" % (plan["table"], ", ".join(missing[:12])))

        manager.rpfm.ensure_running()
        session = manager.rpfm.session()
        _call(session, "set_game", {"game": "attila"}, timeout=900)
        _call(session, "close_all_packs")

        revision = int(_meta_get(project_conn, "revision", "0") or 0)
        final_path = _unique_export_path(manager.exports_dir, project_id, meta.get("output_pack_name", ""), revision)
        pack_name = final_path.name
        new_pack = _call(session, "new_pack", {"name": pack_name})
        pack_key = new_pack.get("key") if isinstance(new_pack, dict) else None
        if not pack_key:
            raise ExportError("RPFM 没有返回新 pack 的 key：%r" % (new_pack,))
        try:
            info = _call(session, "pack_info", {"pack": pack_key})
            if info.get("pack_type") != "Mod" or info.get("version") != "PFH4":
                raise ExportError("生成的 pack 不是 PFH4 Mod：%r" % (info,))

            library_manifest = []
            for plan in table_plans:
                file_path = plan["path"]
                kind = {"type": "db", "table_name": plan["schema_name"]}
                if plan["schema_version"]:
                    kind["version"] = plan["schema_version"]
                _call(session, "create_file", {
                    "pack": pack_key, "path": file_path, "kind": kind,
                }, timeout=900)
                table_info = _call(session, "table_info", {
                    "file": {"source": {"pack": pack_key}, "path": file_path},
                }, timeout=900)
                file_columns = [c.get("name") for c in table_info.get("columns", []) if c.get("name")]
                missing_cols = [c for c in file_columns if plan["rows"] and c not in plan["rows"][0]]
                if missing_cols:
                    raise ExportError("表 %s 的导出文件列 %s 在数据行中缺失" % (
                        plan["table"], ", ".join(missing_cols[:12])))
                expected = {}
                pending_edits = []
                for row in plan["rows"]:
                    missing_row_cols = [c for c in file_columns if c not in row]
                    if missing_row_cols:
                        raise ExportError("表 %s 的导出行缺少列：%s" % (
                            plan["table"], ", ".join(missing_row_cols[:12])))
                    vals = {c: row.get(c) for c in file_columns}
                    key = _row_key_from_data(row, plan["key_columns"])
                    expected[key] = vals
                    pending_edits.append({"op": "insert", "values": vals})
                for start in range(0, len(pending_edits), 500):
                    _call(session, "edit_table", {
                        "pack": pack_key, "path": file_path,
                        "edits": pending_edits[start:start + 500],
                    }, timeout=900)
                plan["file_columns"] = file_columns
                plan["expected"] = expected
                library_manifest.append({
                    "table": plan["table"], "mode": plan["mode"], "path": file_path,
                    "row_count": len(plan["rows"]), "changed_keys": plan["changed_keys"],
                })

            loc_path = None
            if loc_rows:
                loc_path = "text/db/%s_changes.loc" % project_id
                _call(session, "create_file", {
                    "pack": pack_key, "path": loc_path, "kind": {"type": "loc"},
                }, timeout=900)
                for row in loc_rows:
                    _call(session, "edit_table", {
                        "pack": pack_key, "path": loc_path,
                        "edits": [{"op": "insert", "values": {"key": row["key"], "text": row["text"]}}],
                    }, timeout=900)
            large_plans = [plan for plan in file_plans if len(plan["content"]) > 512 * 1024]
            for plan in file_plans:
                if len(plan["content"]) > 512 * 1024:
                    continue
                _call(session, "write_file", {
                    "pack": pack_key,
                    "path": plan["path"],
                    "contents": {
                        "kind": "raw",
                        "base64": base64.b64encode(plan["content"]).decode("ascii"),
                    },
                }, timeout=1800)
            if large_plans:
                # RPFM MCP 的 HTTP 请求有体积上限，6-7MB 的 startpos 用 base64 直接
                # write_file 会得到 413。大文件先落到工作区临时文件，再让 RPFM 从磁盘读入。
                with tempfile.TemporaryDirectory(prefix="export_files_", dir=str(cfgmod.CACHE_DIR)) as tmpdir:
                    paths = []
                    pack_paths = []
                    for index, plan in enumerate(large_plans):
                        staged = Path(tmpdir) / ("%06d.bin" % index)
                        staged.write_bytes(plan["content"])
                        paths.append(str(staged))
                        pack_paths.append(plan["path"])
                    _call(session, "add_files_from_disk", {
                        "pack": pack_key, "paths": paths, "pack_paths": pack_paths,
                    }, timeout=1800)
            save = _call(session, "save_pack", {"pack": pack_key, "path": str(final_path)}, timeout=1800)
            _call(session, "close_pack", {"pack": pack_key}, timeout=900)

            # 回读：重新打开导出的 pack，核对每个导出文件和行。
            reopened = _call(session, "open_pack", {"paths": [str(final_path)]}, timeout=900)
            read_key = reopened.get("key") if isinstance(reopened, dict) else None
            if not read_key:
                raise ExportError("导出后无法重新打开 pack：%r" % (reopened,))
            try:
                read_rows_count = 0
                for plan in table_plans:
                    columns, batch = _read_all_rows(session, read_key, plan["path"])
                    if len(batch) != len(plan["rows"]):
                        raise ExportError("回读行数不符：%s 期望 %d 实际 %d" % (
                            plan["path"], len(plan["rows"]), len(batch)))
                    actual = {}
                    for r in batch:
                        values = r.get("values") or []
                        data = dict(zip(columns, values))
                        key = _row_key_from_data(data, plan["key_columns"])
                        actual[key] = data
                    if set(actual) != set(plan["expected"]):
                        raise ExportError("回读主键集合不符：%s" % plan["path"])
                    for key, expected_row in plan["expected"].items():
                        got = actual.get(key) or {}
                        for col in plan["file_columns"]:
                            if not _values_equal(got.get(col), expected_row.get(col)):
                                raise ExportError("回读字段不一致：%s / %s / %s" % (
                                    plan["path"], key, col))
                    read_rows_count += len(batch)
                read_loc_count = 0
                if loc_path:
                    columns, batch = _read_all_rows(session, read_key, loc_path)
                    actual_loc = {}
                    for r in batch:
                        values = r.get("values") or []
                        data = dict(zip(columns, values))
                        actual_loc[data.get("key")] = data.get("text")
                    expected_loc = {r["key"]: r["text"] for r in loc_rows}
                    if actual_loc != expected_loc:
                        raise ExportError("回读 loc 内容不符")
                    read_loc_count = len(batch)
                read_file_count = 0
                for plan in file_plans:
                    raw = _call(session, "read_file", {
                        "file": {"source": {"pack": read_key}, "path": plan["path"]},
                        "format": "raw",
                    }, timeout=1800)
                    contents = raw.get("contents") if isinstance(raw, dict) else None
                    b64 = contents.get("base64") if isinstance(contents, dict) else None
                    if not b64:
                        raise ExportError("回读文件内容缺失：%s" % plan["path"])
                    actual_bytes = base64.b64decode(b64)
                    if hashlib.sha256(actual_bytes).hexdigest() != plan["sha256"]:
                        raise ExportError("回读文件内容不符：%s" % plan["path"])
                    read_file_count += 1
            finally:
                try:
                    _call(session, "close_pack", {"pack": read_key}, timeout=900)
                except Exception:
                    pass
        finally:
            try:
                _call(session, "close_pack", {"pack": pack_key}, timeout=900)
            except Exception:
                pass
            try:
                _call(session, "close_all_packs")
            except Exception:
                pass

        digest = sha256_file(final_path)
        active_layers = [dict(r) for r in project_conn.execute(
            "SELECT id,name,source_type,source_detail,author,created_at FROM layers "
            "WHERE enabled=1 AND reverted_at IS NULL ORDER BY sort_order, id"
        )]
        manifest = {
            "project_id": project_id,
            "name": meta.get("name", project_id),
            "output_pack_name": meta.get("output_pack_name", ""),
            "pack_name": pack_name,
            "pack_path": str(final_path),
            "revision": revision,
            "baseline_snapshot_id": meta.get("baseline_snapshot_id", ""),
            "target_game": meta.get("target_game", ""),
            "output_pack_type": meta.get("output_pack_type", "Mod"),
            "pack_format": meta.get("pack_format", "PFH4"),
            "pack_type": info.get("pack_type") if isinstance(info, dict) else "Mod",
            "pack_size": final_path.stat().st_size,
            "pack_sha256": digest,
            "created_at": now_iso(),
            "layers": active_layers,
            "tables": library_manifest,
            "project_validation": project_validation,
            "loc": ({"path": loc_path, "key_count": len(loc_rows),
                     "keys": [r["key"] for r in loc_rows]} if loc_rows else None),
            "files": ([
                {"path": plan["path"], "operation": plan["operation"],
                 "size": len(plan["content"]), "sha256": plan["sha256"]}
                for plan in file_plans
            ] if file_plans else None),
            "warnings": warnings,
            "readback": {"rows": read_rows_count, "loc_keys": read_loc_count, "files": read_file_count},
        }
        validation = {
            "ok": True,
            "warnings": warnings,
            "baseline_snapshot_id": meta.get("baseline_snapshot_id", ""),
            "layers": [{"id": l["id"], "name": l["name"]} for l in active_layers],
            "readback": manifest["readback"],
            "file_count": len(library_manifest) + (1 if loc_rows else 0) + len(file_plans),
            "project_validation": {
                "counts": project_validation.get("counts"),
                "ignored_errors": bool(project_validation.get("ignored_errors")),
            },
        }
        cur = project_conn.execute(
            "INSERT INTO exports(created_at,revision,output_pack_name,pack_name,pack_path,pack_sha256,"
            "manifest_json,validation_json) VALUES(?,?,?,?,?,?,?,?)",
            (now_iso(), revision, meta.get("output_pack_name", ""), pack_name, str(final_path),
             digest, compact_json(manifest), compact_json(validation)),
        )
        export_id = cur.lastrowid
        _set_meta(project_conn, "updated_at", now_iso())
        project_conn.commit()
        success = True
        return {
            "id": export_id, "created_at": manifest["created_at"], "revision": revision,
            "output_pack_name": meta.get("output_pack_name", ""),
            "pack_name": pack_name, "pack_path": str(final_path), "pack_sha256": digest,
            "manifest": manifest, "validation": validation,
        }
    except Exception:
        if final_path and final_path.exists() and not success:
            try:
                final_path.unlink()
            except OSError:
                pass
        raise
    finally:
        if baseline_conn:
            baseline_conn.close()
        project_conn.close()
