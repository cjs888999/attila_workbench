from __future__ import annotations

import json
import sqlite3
import threading
from pathlib import Path

from . import config as cfgmod
from .jobs import JobManager
from .project import ProjectManager, ProjectOverlay
from .metadata import (
    COLUMN_DOC_KEYS, TABLE_DOC_KEYS, DictionaryStore, RelationStore,
    import_draft_doc, merge_import_doc, merged_dictionary, normalize_doc, relation_rows,
)
from .impact import incoming_references
from .rpfm import RpfmError, RpfmExternalStop, get_manager
from .snapshot import SnapshotRegistry, meta_dict
from .util import key_text


def _like(q: str) -> str:
    escaped = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return "%" + escaped + "%"


def _json_path_for(column: str) -> str:
    return '$."' + column.replace('"', '""') + '"'


class Workbench:
    def __init__(self):
        cfgmod.ensure_dirs()
        self.registry = SnapshotRegistry()
        self.dictionary = DictionaryStore()
        self.relations = RelationStore()
        self.jobs = JobManager()
        self.rpfm = get_manager()
        self.projects = ProjectManager(self.registry, self.rpfm)
        self._export_lock = threading.Lock()
        try:
            self._ensure_mod_load_list()
        except Exception:
            pass

    # ---------- 通用 ----------

    def _snapshot(self):
        sid = self.registry.active_id()
        if not sid:
            return None, None
        return sid, self.registry.connect(sid, readonly=True)

    def _ensure_mod_load_list(self):
        """首次升级时，用当前生效快照的 mod 层初始化工作区 Mod 清单。"""
        if cfgmod.mod_load_list_configured():
            return
        sid = self.registry.active_id()
        if not sid:
            return
        conn = self.registry.connect(sid, readonly=True)
        try:
            paths = [
                str(row["path"]) for row in conn.execute(
                    "SELECT path FROM layers WHERE layer_group='mod' ORDER BY id"
                )
            ]
        finally:
            conn.close()
        cfgmod.save_mod_load_list(paths)

    def _require_table(self, conn, name: str):
        row = conn.execute("SELECT * FROM tables WHERE name=?", (name,)).fetchone()
        if not row:
            raise KeyError("表不存在：%s" % name)
        return row

    def _relation_coverage(self, conn) -> dict:
        items = relation_rows(conn, self.relations)
        annotatable = [r for r in items if r.get("kind") in ("schema", "implicit")]
        role_documented = 0
        required_marked = 0
        target_ok = 0
        target_unconfirmed = 0
        target_missing = 0
        status_counts = {"official": 0, "verified": 0, "ai_draft": 0, "todo": 0}
        for r in annotatable:
            if str(r.get("role_zh") or "").strip() or str(r.get("role_en") or "").strip():
                role_documented += 1
            if isinstance(r.get("required"), bool):
                required_marked += 1
            status = r.get("status") or "todo"
            status_counts[status] = status_counts.get(status, 0) + 1
            if r.get("kind") == "schema":
                target_status = r.get("target_state")
                if target_status == "ok":
                    target_ok += 1
                elif target_status == "missing":
                    target_missing += 1
                else:
                    target_unconfirmed += 1
        return {
            "total": len(annotatable),
            "schema": sum(1 for r in items if r.get("kind") == "schema"),
            "implicit": sum(1 for r in items if r.get("kind") == "implicit"),
            "loc_patterns": sum(1 for r in items if r.get("kind") == "loc"),
            "role_documented": role_documented,
            "role_missing": max(0, len(annotatable) - role_documented),
            "required_marked": required_marked,
            "required_missing": max(0, len(annotatable) - required_marked),
            "target_ok": target_ok,
            "target_unconfirmed": target_unconfirmed,
            "target_missing": target_missing,
            "status_counts": status_counts,
        }

    # ---------- 概览 / 表 ----------

    def overview(self) -> dict:
        snapshots = self.registry.list_snapshots()
        active_id = self.registry.active_id()
        if not active_id:
            return {
                "snapshot": None,
                "snapshots": snapshots,
                "coverage": None,
                "schema_missing": 0,
                "layers": {"official": 0, "mod": 0, "resource_only": 0},
            }
        conn = self.registry.connect(active_id, readonly=True)
        try:
            summary = self.registry.summary(active_id)
            trows = conn.execute("SELECT name,schema_known,definition_json FROM tables").fetchall()
            overall = {
                "tables": len(trows), "tables_documented": 0, "columns": 0,
                "documented_columns": 0, "verified_columns": 0, "ai_draft_columns": 0,
                "todo_columns": 0, "values_documented": 0, "table_docs": 0,
            }
            missing = 0
            for t in trows:
                if not t["schema_known"]:
                    missing += 1
                    col_count = 0
                else:
                    try:
                        definition = json.loads(t["definition_json"]) if t["definition_json"] else {}
                        col_count = len(definition.get("columns", []))
                    except Exception:
                        col_count = 0
                cov = self.dictionary.coverage_for_table(t["name"], col_count)
                overall["columns"] += col_count
                overall["documented_columns"] += cov["documented_columns"]
                overall["verified_columns"] += cov["verified_columns"]
                overall["ai_draft_columns"] += cov["ai_draft_columns"]
                overall["values_documented"] += cov["values_documented"]
                if cov["table_documented"]:
                    overall["tables_documented"] += 1
                    overall["table_docs"] += 1
                if cov["documented_columns"] > 0:
                    pass
            overall["todo_columns"] = max(0, overall["columns"] - overall["documented_columns"])
            overall["relations"] = self._relation_coverage(conn)
            layer_groups = {"official": 0, "mod": 0, "resource_only": 0}
            for r in conn.execute("SELECT layer_group, resource_only FROM layers"):
                if r["resource_only"]:
                    layer_groups["resource_only"] += 1
                elif r["layer_group"] in ("official", "mod"):
                    layer_groups[r["layer_group"]] += 1
            for s in snapshots:
                s["active"] = (s["id"] == active_id)
            return {
                "snapshot": summary,
                "snapshots": snapshots,
                "coverage": overall,
                "schema_missing": missing,
                "layers": layer_groups,
            }
        finally:
            conn.close()

    def table_list(self, q: str = "", limit: int = 100, offset: int = 0) -> dict:
        sid, conn = self._snapshot()
        if not conn:
            return {"total": 0, "items": [], "limit": limit, "offset": offset, "snapshot": None}
        try:
            where = ""
            params = []
            if q:
                where = " WHERE name LIKE ? ESCAPE '\\'"
                params.append(_like(q))
            total = conn.execute("SELECT COUNT(*) FROM tables" + where, params).fetchone()[0]
            rows = conn.execute(
                "SELECT name,schema_known,schema_version,key_kind,effective_rows,db_files,has_datacore,error "
                "FROM tables" + where + " ORDER BY name LIMIT ? OFFSET ?",
                params + [max(1, min(limit, 500)), max(0, offset)],
            ).fetchall()
            items = []
            for r in rows:
                definition = None
                col_count = 0
                try:
                    full = conn.execute("SELECT definition_json FROM tables WHERE name=?", (r["name"],)).fetchone()
                    definition = json.loads(full["definition_json"]) if full and full["definition_json"] else None
                    col_count = len((definition or {}).get("columns", []))
                except Exception:
                    pass
                cov = self.dictionary.coverage_for_table(r["name"], col_count)
                items.append({
                    "name": r["name"],
                    "schema_known": bool(r["schema_known"]),
                    "schema_version": r["schema_version"],
                    "key_kind": r["key_kind"],
                    "rows": r["effective_rows"],
                    "db_files": r["db_files"],
                    "has_datacore": bool(r["has_datacore"]),
                    "error": r["error"],
                    "coverage": cov,
                })
            return {"snapshot": sid, "total": total, "limit": limit, "offset": offset, "items": items}
        finally:
            conn.close()

    def table_detail(self, name: str) -> dict:
        sid, conn = self._snapshot()
        if not conn:
            raise KeyError("还没有数据快照，请先导入")
        try:
            t = self._require_table(conn, name)
            definition = None
            if t["definition_json"]:
                try:
                    definition = json.loads(t["definition_json"])
                except Exception:
                    definition = None
            key_columns = []
            try:
                key_columns = json.loads(t["key_columns_json"] or "[]")
            except Exception:
                pass
            curated = self.dictionary.load_curated(name)
            merged = merged_dictionary(name, bool(t["schema_known"]), definition, curated)
            col_count = len(merged["columns"])
            coverage = self.dictionary.coverage_for_table(name, col_count, curated)
            sources = []
            for r in conn.execute(
                """SELECT l.id, l.name, l.layer_group, l.kind,
                          COUNT(f.id) AS files,
                          COALESCE(SUM(f.row_count),0) AS contributions,
                          SUM(CASE WHEN f.is_datacore=1 THEN 1 ELSE 0 END) AS datacore_files,
                          SUM(CASE WHEN f.status='error' THEN 1 ELSE 0 END) AS error_files,
                          (SELECT COUNT(*) FROM effective_rows e WHERE e.table_name=? AND e.layer_id=l.id) AS effective_rows
                   FROM db_files f JOIN layers l ON l.id=f.layer_id
                   WHERE f.table_name=? GROUP BY l.id ORDER BY l.id""",
                (name, name),
            ):
                sources.append(dict(r))
            errors = [dict(r) for r in conn.execute(
                "SELECT layer_id,path,error FROM db_files WHERE table_name=? AND error IS NOT NULL ORDER BY file_order",
                (name,),
            )]
            files = [dict(r) for r in conn.execute(
                "SELECT layer_id,path,is_datacore,file_order,row_count,status,error "
                "FROM db_files WHERE table_name=? ORDER BY layer_id,file_order",
                (name,),
            )]
            rels = relation_rows(conn, self.relations, name)
            for r in rels:
                r["direction"] = "both" if (r["from_table"] == name and r.get("to_table") == name) else (
                    "out" if r["from_table"] == name else "in")
            return {
                "snapshot": sid,
                "name": name,
                "schema": {
                    "known": bool(t["schema_known"]),
                    "version": t["schema_version"],
                    "key_columns": key_columns,
                    "key_kind": t["key_kind"],
                    "error": t["error"],
                },
                "rows": t["effective_rows"],
                "db_files": t["db_files"],
                "has_datacore": bool(t["has_datacore"]),
                "dictionary": merged,
                "coverage": coverage,
                "sources": sources,
                "errors": errors,
                "files": files,
                "relations": rels,
            }
        finally:
            conn.close()

    # ---------- 工程文件 ----------

    def projects_list(self) -> dict:
        return {"items": self.projects.list_projects()}

    def project_detail(self, project_id: str) -> dict:
        return self.projects.project_detail(project_id)

    def project_create(self, name: str, output_pack_name: str, snapshot_id: str | None = None) -> dict:
        return self.projects.create_project(name, output_pack_name, snapshot_id or None)

    def project_duplicate(self, source_id: str, name: str, output_pack_name: str) -> dict:
        return self.projects.duplicate_project(source_id, name, output_pack_name)

    def project_add_layer(self, project_id: str, payload: dict) -> dict:
        self.projects.add_layer(
            project_id,
            str(payload.get("name", "")),
            str(payload.get("source_type", "manual")),
            str(payload.get("source_detail", "") or ""),
            str(payload.get("author", "") or ""),
            str(payload.get("description", "") or ""),
        )
        return self.projects.project_detail(project_id)

    def project_toggle_layer(self, project_id: str, layer_id: int, enabled: bool) -> dict:
        self.projects.toggle_layer(project_id, int(layer_id), bool(enabled))
        return self.projects.project_detail(project_id)

    def project_revert_layer(self, project_id: str, layer_id: int) -> dict:
        self.projects.revert_layer(project_id, int(layer_id))
        return self.projects.project_detail(project_id)

    def project_add_changes(self, project_id: str, layer_id: int, changes: list) -> dict:
        self.projects.add_changes(project_id, int(layer_id), changes)
        return self.projects.project_detail(project_id)

    def project_business_operation(self, project_id: str, operation: str, params: dict) -> dict:
        return self.projects.apply_business_operation(project_id, operation, params if isinstance(params, dict) else {})

    def project_delete(self, project_id: str) -> dict:
        return self.projects.delete_project(project_id)

    def project_rebase(self, project_id: str, snapshot_id: str | None = None) -> dict:
        if self.jobs.busy():
            raise ValueError("有导入任务正在运行，请等待任务结束再重新对齐基线")
        return self.projects.rebase_baseline(project_id, snapshot_id or None)

    def project_export(self, project_id: str, ignore_errors: bool = False) -> dict:
        if self.jobs.busy():
            raise ValueError("有导入任务正在运行，请等待任务结束再导出")
        if not self._export_lock.acquire(blocking=False):
            raise ValueError("已有导出正在进行，请稍候")
        try:
            return self.projects.export_project(project_id, ignore_errors=bool(ignore_errors))
        finally:
            self._export_lock.release()

    def project_verify_export(self, project_id: str, export_id, save_snapshot: bool = False) -> dict:
        if self.jobs.busy():
            raise ValueError("有导入任务正在运行，请等待任务结束再验证导出")
        if not self._export_lock.acquire(blocking=False):
            raise ValueError("已有导出或验证正在进行，请稍候")
        try:
            return self.projects.verify_export(project_id, int(export_id), save_snapshot=bool(save_snapshot))
        finally:
            self._export_lock.release()

    # ---------- 业务对象 ----------

    def _business_service(self):
        from .business import BusinessService
        sid, conn = self._snapshot()
        if not conn:
            raise KeyError("还没有数据快照，请先导入")
        return sid, conn, BusinessService(conn)

    def _business_service_for_project(self, project_id: str):
        from .business import BusinessService
        project_conn = self.projects._open(project_id, readonly=True)
        try:
            meta = {r["key"]: r["value"] for r in project_conn.execute("SELECT key,value FROM meta")}
            baseline_conn = self.projects._baseline_conn(meta)
            if baseline_conn is None:
                raise KeyError("工程基线快照不可用：%s" % project_id)
            overlay = ProjectOverlay(project_id, project_conn, baseline_conn)
            sid = meta.get("baseline_snapshot_id", "")
            return sid, [project_conn, baseline_conn], BusinessService(baseline_conn, overlay=overlay), meta
        except Exception:
            project_conn.close()
            raise

    def object_types(self) -> dict:
        sid, conn, svc = self._business_service()
        try:
            return {"snapshot": sid, "items": svc.object_types()}
        finally:
            conn.close()

    def object_list(self, object_id: str, q: str = "", limit: int = 100, offset: int = 0,
                    project_id: str | None = None) -> dict:
        if project_id:
            sid, conns, svc, meta = self._business_service_for_project(project_id)
        else:
            sid, conn, svc = self._business_service()
            conns = [conn]
            meta = None
        try:
            data = svc.list_objects(object_id, q, int(limit), int(offset))
            data["snapshot"] = sid
            if meta is not None:
                data["project"] = {
                    "id": project_id, "name": meta.get("name", ""),
                    "revision": int(meta.get("revision", "0") or 0),
                    "baseline_snapshot_id": meta.get("baseline_snapshot_id", ""),
                }
            return data
        finally:
            for conn in conns:
                conn.close()

    def object_detail(self, object_id: str, key: str, project_id: str | None = None,
                      campaign: str | None = None) -> dict:
        if project_id:
            sid, conns, svc, meta = self._business_service_for_project(project_id)
        else:
            sid, conn, svc = self._business_service()
            conns = [conn]
            meta = None
        try:
            data = svc.object_detail(object_id, key, campaign=campaign)
            data["snapshot"] = sid
            if meta is not None:
                data["project"] = {
                    "id": project_id, "name": meta.get("name", ""),
                    "revision": int(meta.get("revision", "0") or 0),
                    "baseline_snapshot_id": meta.get("baseline_snapshot_id", ""),
                }
            return data
        finally:
            for conn in conns:
                conn.close()

    def object_field_change(self, project_id: str, layer_id, object_id: str, key: str,
                            field_id: str, new_value) -> dict:
        sid, conn, svc = self._business_service()
        try:
            spec = svc.field_edit_spec(object_id, key, field_id)
        finally:
            conn.close()
        edit = spec.get("edit") or {}
        if not edit.get("editable"):
            raise ValueError("该字段当前不可编辑：%s" % (edit.get("reason") or "没有可编辑映射"))
        drift = self.projects.project_drift(project_id)
        if drift.get("drifted"):
            raise ValueError("工程基线已漂移；业务字段映射基于当前生效快照，请先到工程页处理基线后再编辑")
        if edit.get("kind") == "db":
            change = {
                "kind": "db", "operation": "update", "table_name": edit.get("table"),
                "row_key": edit.get("row_key"), "column": edit.get("column"),
                "new_value": new_value,
            }
        elif edit.get("kind") == "loc":
            change = {
                "kind": "loc", "operation": "update", "key": edit.get("loc_key"),
                "new_text": new_value,
            }
            if edit.get("part"):
                change["replace_part"] = edit["part"]
        else:
            raise ValueError("字段编辑映射不支持：%s" % edit.get("kind"))
        result = self.projects.add_changes(project_id, int(layer_id), [change])
        return {
            "snapshot": sid, "project_id": project_id, "layer_id": int(layer_id),
            "field": spec.get("field"), "edit": edit,
            "added": result.get("changes") or [], "revision": result.get("revision"),
        }

    def table_rows(self, name: str, q: str = "", limit: int = 100, offset: int = 0) -> dict:
        limit = max(1, min(int(limit), 500))
        offset = max(0, int(offset))
        sid, conn = self._snapshot()
        if not conn:
            raise KeyError("还没有数据快照，请先导入")
        try:
            t = self._require_table(conn, name)
            where = ["e.table_name=?"]
            params = [name]
            if q:
                where.append("(e.row_key LIKE ? ESCAPE '\\' OR e.data_json LIKE ? ESCAPE '\\')")
                params += [_like(q), _like(q)]
            where_sql = " AND ".join(where)
            total = conn.execute("SELECT COUNT(*) FROM effective_rows e WHERE " + where_sql, params).fetchone()[0]
            rows = conn.execute(
                """SELECT e.row_key,e.data_json,e.layer_id,e.file_path,e.is_datacore,
                          l.name AS pack_name,l.layer_group,l.kind AS pack_kind
                   FROM effective_rows e LEFT JOIN layers l ON l.id=e.layer_id
                   WHERE """ + where_sql + " ORDER BY e.row_key LIMIT ? OFFSET ?",
                params + [limit, offset],
            ).fetchall()
            columns = []
            if t["schema_known"] and t["definition_json"]:
                try:
                    definition = json.loads(t["definition_json"])
                    columns = [c.get("name") for c in definition.get("columns", []) if c.get("name")]
                except Exception:
                    columns = []
            items = []
            for r in rows:
                try:
                    data = json.loads(r["data_json"])
                except Exception:
                    data = {}
                if not columns:
                    columns = list(data.keys())
                items.append({
                    "row_key": r["row_key"],
                    "data": data,
                    "source": {
                        "layer_id": r["layer_id"],
                        "pack": r["pack_name"],
                        "layer_group": r["layer_group"],
                        "kind": r["pack_kind"],
                        "file": r["file_path"],
                        "is_datacore": bool(r["is_datacore"]),
                    },
                })
            return {"snapshot": sid, "table": name, "columns": columns, "total": total, "limit": limit, "offset": offset, "rows": items}
        finally:
            conn.close()

    def table_history(self, name: str, row_key: str) -> dict:
        sid, conn = self._snapshot()
        if not conn:
            raise KeyError("还没有数据快照，请先导入")
        try:
            self._require_table(conn, name)
            current = conn.execute(
                "SELECT data_json,layer_id,file_path,is_datacore FROM effective_rows WHERE table_name=? AND row_key=?",
                (name, row_key),
            ).fetchone()
            versions = []
            for r in conn.execute(
                """SELECT v.id,v.layer_id,v.file_path,v.is_datacore,v.data_json,
                          l.name AS pack_name,l.layer_group,l.kind AS pack_kind
                   FROM row_versions v LEFT JOIN layers l ON l.id=v.layer_id
                   WHERE v.table_name=? AND v.row_key=? ORDER BY v.id""",
                (name, row_key),
            ):
                try:
                    data = json.loads(r["data_json"])
                except Exception:
                    data = {}
                versions.append({
                    "version_id": r["id"], "layer_id": r["layer_id"], "pack": r["pack_name"],
                    "layer_group": r["layer_group"], "kind": r["pack_kind"],
                    "file": r["file_path"], "is_datacore": bool(r["is_datacore"]),
                    "data": data,
                })
            current_data = None
            if current:
                try:
                    current_data = json.loads(current["data_json"])
                except Exception:
                    current_data = {}
            return {
                "snapshot": sid, "table": name, "row_key": row_key,
                "versions": versions,
                "current": (None if current is None else {
                    "layer_id": current["layer_id"], "file": current["file_path"],
                    "is_datacore": bool(current["is_datacore"]), "data": current_data,
                }),
            }
        finally:
            conn.close()

    def table_impact(self, name: str, row_key: str, limit: int = 50) -> dict:
        sid, conn = self._snapshot()
        if not conn:
            raise KeyError("还没有数据快照，请先导入")
        try:
            self._require_table(conn, name)
            current = conn.execute(
                "SELECT data_json FROM effective_rows WHERE table_name=? AND row_key=?",
                (name, row_key),
            ).fetchone()
            if not current:
                raise KeyError("当前生效数据中不存在这一行：%s / %s" % (name, row_key))
            try:
                target_data = json.loads(current["data_json"])
            except Exception:
                target_data = {}
            layers = {
                r["id"]: dict(r) for r in conn.execute(
                    "SELECT id,name,layer_group,kind FROM layers"
                )
            }

            def find_rows(table, conditions):
                if not table or not conditions:
                    return []
                clauses = []
                params = [table]
                for column, value in conditions:
                    path = '$."' + str(column).replace('"', '""') + '"'
                    clauses.append("json_extract(data_json, ?) = ?")
                    params.extend([path, value])
                sql = (
                    "SELECT row_key,data_json,layer_id,file_path,is_datacore FROM effective_rows "
                    "WHERE table_name=? AND " + " AND ".join(clauses)
                )
                rows = []
                for r in conn.execute(sql, params):
                    try:
                        data = json.loads(r["data_json"])
                    except Exception:
                        data = {}
                    layer = layers.get(r["layer_id"], {})
                    rows.append({
                        "row_key": r["row_key"], "data": data,
                        "source": {
                            "layer_id": r["layer_id"], "pack": layer.get("name"),
                            "layer_group": layer.get("layer_group"), "kind": layer.get("kind"),
                            "file": r["file_path"], "is_datacore": bool(r["is_datacore"]),
                        },
                    })
                return rows

            relations = relation_rows(conn, self.relations, table=name)
            result = incoming_references(
                relations, name, target_data, find_rows,
                max_rows=max(1, min(int(limit), 200)),
            )
            result.update({
                "snapshot": sid, "table": name, "row_key": row_key,
                "target": {"row_key": row_key, "data": target_data},
            })
            return result
        finally:
            conn.close()

    def column_values(self, name: str, column: str, limit: int = 200) -> dict:
        sid, conn = self._snapshot()
        if not conn:
            raise KeyError("还没有数据快照，请先导入")
        try:
            t = self._require_table(conn, name)
            field_type = None
            definition = None
            if t["schema_known"] and t["definition_json"]:
                try:
                    definition = json.loads(t["definition_json"])
                    for c in definition.get("columns", []):
                        if c.get("name") == column:
                            field_type = c.get("field_type")
                            break
                    if field_type is None:
                        raise KeyError("列不存在：%s.%s" % (name, column))
                except KeyError:
                    raise
                except Exception:
                    pass
            path = _json_path_for(column)
            rows = conn.execute(
                "SELECT json_extract(data_json,?) AS v, COUNT(*) AS n FROM effective_rows "
                "WHERE table_name=? AND json_extract(data_json,?) IS NOT NULL "
                "GROUP BY v ORDER BY n DESC, v LIMIT ?",
                (path, name, path, max(1, min(int(limit), 1000))),
            ).fetchall()
            values = []
            for r in rows:
                v = r["v"]
                if field_type == "Boolean":
                    text = "true" if v in (1, True, "true", "True") else "false"
                else:
                    text = key_text(v)
                values.append({"value": text, "count": r["n"]})
            return {"snapshot": sid, "table": name, "column": column, "field_type": field_type, "values": values}
        finally:
            conn.close()

    # ---------- loc ----------

    def loc_list(self, q: str = "", limit: int = 100, offset: int = 0, key_exact: str | None = None) -> dict:
        limit = max(1, min(int(limit), 500))
        offset = max(0, int(offset))
        sid, conn = self._snapshot()
        if not conn:
            return {
                "snapshot": None, "total": 0, "items": [], "limit": limit, "offset": offset,
                "coverage": None,
            }
        try:
            where = []
            params = []
            if key_exact is not None:
                where.append("e.key=?")
                params.append(key_exact)
            elif q:
                where.append("(e.key LIKE ? ESCAPE '\\' OR e.text LIKE ? ESCAPE '\\')")
                params += [_like(q), _like(q)]
            where_sql = (" WHERE " + " AND ".join(where)) if where else ""
            total = conn.execute("SELECT COUNT(*) FROM loc_effective e" + where_sql, params).fetchone()[0]
            rows = conn.execute(
                """SELECT e.key,e.text,e.layer_id,e.file_path,l.name AS pack_name,
                          l.layer_group,l.kind AS pack_kind
                   FROM loc_effective e LEFT JOIN layers l ON l.id=e.layer_id
                   """ + where_sql + " ORDER BY e.key LIMIT ? OFFSET ?",
                params + [limit, offset],
            ).fetchall()
            items = [{
                "key": r["key"], "text": r["text"],
                "source": {"layer_id": r["layer_id"], "pack": r["pack_name"],
                           "layer_group": r["layer_group"], "kind": r["pack_kind"], "file": r["file_path"]},
            } for r in rows]
            return {"snapshot": sid, "total": total, "limit": limit, "offset": offset, "items": items}
        finally:
            conn.close()

    def loc_history(self, key: str) -> dict:
        sid, conn = self._snapshot()
        if not conn:
            raise KeyError("还没有数据快照，请先导入")
        try:
            versions = []
            for r in conn.execute(
                """SELECT v.id,v.text,v.layer_id,v.file_path,l.name AS pack_name,
                          l.layer_group,l.kind AS pack_kind
                   FROM loc_versions v LEFT JOIN layers l ON l.id=v.layer_id
                   WHERE v.key=? ORDER BY v.id""", (key,)
            ):
                versions.append(dict(r))
            return {"snapshot": sid, "key": key, "versions": versions}
        finally:
            conn.close()

    # ---------- 图层 / 快照 ----------

    def layers(self) -> dict:
        sid, conn = self._snapshot()
        if not conn:
            return {"snapshot": None, "items": []}
        try:
            rows = conn.execute(
                "SELECT id,name,path,layer_group,kind,pack_type,pack_magic,size,mtime,sha256,file_count,"
                "db_file_count,loc_file_count,imported_rows,imported_loc_rows,resource_only,status,note,error "
                "FROM layers ORDER BY id"
            ).fetchall()
            return {"snapshot": sid, "items": [dict(r) for r in rows]}
        finally:
            conn.close()

    def snapshots(self) -> dict:
        return {"items": self.registry.list_snapshots(), "active": self.registry.active_id()}

    def activate_snapshot(self, snapshot_id: str) -> dict:
        self.registry.set_active(snapshot_id)
        return {"active": snapshot_id}

    def delete_snapshot(self, snapshot_id: str) -> dict:
        active = self.registry.active_id()
        if snapshot_id == active:
            raise ValueError("不能删除当前生效快照，请先切换到别的快照")
        used_by = self.projects.snapshot_in_use(snapshot_id)
        if used_by:
            raise ValueError("快照被工程文件引用，不能删除：%s" % ", ".join(used_by))
        path = self.registry.path_for(snapshot_id)
        if not path.is_file():
            raise FileNotFoundError("快照不存在：%s" % snapshot_id)
        path.unlink()
        return {"deleted": snapshot_id}

    # ---------- 数据字典 ----------

    def save_dictionary(self, table: str, payload: dict) -> dict:
        sid, conn = self._snapshot()
        if not conn:
            raise KeyError("还没有数据快照，请先导入")
        try:
            t = self._require_table(conn, table)
            saved = self.dictionary.save_curated(table, payload)
            definition = json.loads(t["definition_json"]) if t["definition_json"] else None
            merged = merged_dictionary(table, bool(t["schema_known"]), definition, saved)
            coverage = self.dictionary.coverage_for_table(table, len(merged["columns"]), saved)
            return {"table": table, "dictionary": merged, "coverage": coverage}
        finally:
            conn.close()

    def import_dictionary(self, payload) -> dict:
        if isinstance(payload, str):
            try:
                payload = json.loads(payload)
            except Exception as e:
                raise ValueError("导入内容不是合法 JSON：%s" % e)
        if not isinstance(payload, dict):
            raise ValueError("导入内容必须是 JSON 对象")
        overwrite = bool(payload.get("overwrite", False))
        entries = payload.get("tables")
        if entries is None and payload.get("table"):
            entries = [payload]
        if isinstance(entries, dict):
            entries = [entries]
        if not isinstance(entries, list) or not entries:
            raise ValueError("导入内容需要 tables 数组，或单个带 table 字段的对象")
        sid, conn = self._snapshot()
        if not conn:
            raise KeyError("还没有数据快照，请先导入")
        try:
            result_tables = []
            global_warnings = []
            totals = {"updated_fields": 0, "updated_values": 0, "skipped_fields": 0, "skipped_values": 0}
            for entry in entries:
                if not isinstance(entry, dict):
                    global_warnings.append("跳过不是对象的表项")
                    continue
                table = str(entry.get("table") or "").strip()
                if not table:
                    global_warnings.append("跳过缺少 table 字段的表项")
                    continue
                row = conn.execute(
                    "SELECT schema_known,definition_json FROM tables WHERE name=?", (table,)
                ).fetchone()
                if not row:
                    global_warnings.append("表不存在：%s" % table)
                    continue
                schema_known = bool(row["schema_known"])
                allowed_columns = set()
                if schema_known and row["definition_json"]:
                    try:
                        definition = json.loads(row["definition_json"])
                        allowed_columns = {
                            c.get("name") for c in (definition.get("columns") or []) if c.get("name")
                        }
                    except Exception:
                        allowed_columns = set()
                curated = self.dictionary.load_curated(table)
                warnings = []
                updated_fields = skipped_fields = updated_values = skipped_values = 0
                table_changed = False

                incoming_table_doc = entry.get("table_doc")
                if isinstance(incoming_table_doc, dict):
                    table_doc = curated.setdefault("table_doc", {})
                    for key in TABLE_DOC_KEYS:
                        incoming = import_draft_doc(incoming_table_doc.get(key))
                        if incoming is None:
                            continue
                        merged, updated, skipped = merge_import_doc(
                            table_doc.get(key, {}), incoming, overwrite
                        )
                        if updated:
                            table_doc[key] = merged
                            updated_fields += 1
                            table_changed = True
                        elif skipped:
                            skipped_fields += 1

                incoming_domain = entry.get("domain")
                if isinstance(incoming_domain, str) and incoming_domain.strip():
                    if overwrite or not str(curated.get("domain") or "").strip():
                        if curated.get("domain") != incoming_domain.strip():
                            curated["domain"] = incoming_domain.strip()
                            table_changed = True

                incoming_columns = entry.get("columns")
                if isinstance(incoming_columns, dict):
                    columns = curated.setdefault("columns", {})
                    for column, col_entry in incoming_columns.items():
                        if not isinstance(col_entry, dict):
                            continue
                        column = str(column)
                        if not schema_known:
                            warnings.append("表 %s 缺少 schema，跳过列 %s" % (table, column))
                            continue
                        if column not in allowed_columns:
                            warnings.append("表 %s 不存在列 %s，已跳过" % (table, column))
                            continue
                        current = columns.get(column) or {}
                        for key in COLUMN_DOC_KEYS:
                            incoming = import_draft_doc(col_entry.get(key))
                            if incoming is None:
                                continue
                            merged, updated, skipped = merge_import_doc(
                                current.get(key, {}), incoming, overwrite
                            )
                            if updated:
                                current[key] = merged
                                updated_fields += 1
                                table_changed = True
                            elif skipped:
                                skipped_fields += 1

                        incoming_values = col_entry.get("values")
                        if isinstance(incoming_values, list) and incoming_values:
                            existing_values = current.get("values") if isinstance(
                                current.get("values"), list
                            ) else []
                            by_value = {}
                            order = []
                            for item in existing_values:
                                if not isinstance(item, dict) or item.get("value") is None:
                                    continue
                                value = str(item.get("value"))
                                if value not in by_value:
                                    order.append(value)
                                by_value[value] = {
                                    "value": value,
                                    "zh": normalize_doc(item.get("zh", {})),
                                    "en": normalize_doc(item.get("en", {})),
                                }
                            for item in incoming_values:
                                if not isinstance(item, dict) or item.get("value") is None:
                                    continue
                                value = str(item.get("value"))
                                incoming_zh = import_draft_doc(item.get("zh"))
                                incoming_en = import_draft_doc(item.get("en"))
                                if incoming_zh is None and incoming_en is None:
                                    continue
                                target = by_value.get(value)
                                if target is None:
                                    target = {
                                        "value": value,
                                        "zh": {"text": "", "status": "todo"},
                                        "en": {"text": "", "status": "todo"},
                                    }
                                    by_value[value] = target
                                    order.append(value)
                                    value_changed = False
                                else:
                                    value_changed = False
                                for lang, incoming in (("zh", incoming_zh), ("en", incoming_en)):
                                    if incoming is None:
                                        continue
                                    merged, updated, skipped = merge_import_doc(
                                        target.get(lang, {}), incoming, overwrite
                                    )
                                    if updated:
                                        target[lang] = merged
                                        value_changed = True
                                    elif skipped:
                                        skipped_values += 1
                                if value_changed:
                                    updated_values += 1
                                    table_changed = True
                            if order:
                                current["values"] = [by_value[value] for value in order]
                        if current:
                            columns[column] = current

                saved = False
                if table_changed:
                    curated = self.dictionary.save_curated(table, curated)
                    saved = True
                result_tables.append({
                    "table": table, "saved": saved,
                    "updated_fields": updated_fields, "updated_values": updated_values,
                    "skipped_fields": skipped_fields, "skipped_values": skipped_values,
                    "warnings": warnings,
                })
                totals["updated_fields"] += updated_fields
                totals["updated_values"] += updated_values
                totals["skipped_fields"] += skipped_fields
                totals["skipped_values"] += skipped_values
                global_warnings.extend(warnings)
            return {
                "snapshot": sid, "overwrite": overwrite,
                "tables": result_tables,
                "updated_fields": totals["updated_fields"],
                "updated_values": totals["updated_values"],
                "skipped_fields": totals["skipped_fields"],
                "skipped_values": totals["skipped_values"],
                "warnings": global_warnings,
            }
        finally:
            conn.close()

    # ---------- 关系 ----------

    def relations_list(self, table: str | None = None, q: str = "", kind: str | None = None,
                       limit: int = 200, offset: int = 0) -> dict:
        sid, conn = self._snapshot()
        if not conn:
            return {"snapshot": None, "total": 0, "items": [], "limit": limit, "offset": offset}
        try:
            items = relation_rows(conn, self.relations, table or None)
            if kind:
                items = [x for x in items if x.get("kind") == kind]
            if q:
                qq = q.lower()
                items = [x for x in items if qq in json.dumps(x, ensure_ascii=False).lower()]
            total = len(items)
            items = items[max(0, offset):max(0, offset) + max(1, min(int(limit), 1000))]
            return {
                "snapshot": sid, "total": total, "limit": limit, "offset": offset, "items": items,
                "coverage": self._relation_coverage(conn),
            }
        finally:
            conn.close()

    def annotate_relation(self, relation_id: str, annotation: dict) -> dict:
        # 只允许标注已经存在的 schema 关系
        sid, conn = self._snapshot()
        if not conn:
            raise KeyError("还没有数据快照，请先导入")
        try:
            exists = conn.execute("SELECT 1 FROM relations WHERE id=?", (relation_id,)).fetchone()
        finally:
            conn.close()
        if not exists:
            raise KeyError("找不到 schema 关系：%s" % relation_id)
        return self.relations.annotate(relation_id, annotation)

    def add_implicit_relation(self, item: dict) -> dict:
        if not isinstance(item, dict) or not item.get("from_table") or not item.get("to_table"):
            raise ValueError("隐式关系需要 from_table 和 to_table")
        cols = item.get("from_columns")
        if isinstance(cols, str):
            cols = [x.strip() for x in cols.split(",") if x.strip()]
        item["from_columns"] = cols or []
        tocols = item.get("to_columns")
        if isinstance(tocols, str):
            tocols = [x.strip() for x in tocols.split(",") if x.strip()]
        item["to_columns"] = tocols or []
        if item.get("status") not in ("todo", "ai_draft", "verified"):
            item["status"] = "todo"
        return self.relations.add_implicit(item)

    def delete_implicit_relation(self, item_id: str) -> dict:
        ok = self.relations.delete_implicit(item_id)
        if not ok:
            raise KeyError("找不到隐式关系：%s" % item_id)
        return {"deleted": item_id}

    # ---------- 设置 / RPFM ----------

    def config(self) -> dict:
        return cfgmod.public_config()

    def save_config(self, patch: dict) -> dict:
        cfgmod.save_config(patch if isinstance(patch, dict) else {})
        return cfgmod.public_config()

    def rpfm_status(self) -> dict:
        return self.rpfm.status()

    def rpfm_start(self) -> dict:
        return self.rpfm.start()

    def rpfm_stop(self, allow_external: bool = False) -> dict:
        if self.jobs.busy():
            raise RuntimeError("有任务正在运行，不能停止 RPFM 服务")
        return self.rpfm.stop(allow_external=bool(allow_external))

    def import_options(self) -> dict:
        from .ingest import build_layer_plan, mods_catalog
        self._ensure_mod_load_list()
        game_root = Path(cfgmod.load_config()["game_root"])
        official_layers, warnings = build_layer_plan(game_root, lambda message: None, mod_paths=[])
        official = []
        for layer in official_layers:
            official.append({
                "name": layer["name"],
                "order": layer.get("order"),
                "kind": layer.get("kind"),
                "pack_type": layer.get("pack_type"),
                "note": layer.get("note") or "",
                "mandatory": layer["name"] == "data.pack",
                "db_file_count": len(layer.get("db_files") or []),
                "loc_file_count": len(layer.get("loc_files") or []),
                "resource_only": bool(layer.get("resource_only")),
                "size": layer.get("size"),
                "error": layer.get("inventory_error") or "",
                "default_checked": True,
            })
        catalog = mods_catalog(game_root)
        return {
            "official": official,
            "mods": catalog.get("managed") or [],
            "mandatory": ["data.pack"],
            "warnings": warnings + (catalog.get("warnings") or []),
            "game_root": str(game_root),
        }

    def mods_list(self) -> dict:
        from .ingest import mods_catalog
        self._ensure_mod_load_list()
        game_root = Path(cfgmod.load_config()["game_root"])
        data = mods_catalog(game_root)
        data["game_root"] = str(game_root)
        return data

    def mods_save(self, paths) -> dict:
        if not isinstance(paths, list):
            raise ValueError("mods 必须是路径数组")
        try:
            manifest = json.loads(cfgmod.OFFICIAL_PACKS_PATH.read_text(encoding="utf-8"))
            official = {
                str(name).casefold() for name in (manifest.get("packs") or [])
            }
        except (OSError, ValueError):
            official = set()
        clean = []
        names = set()
        for item in paths:
            value = str(item or "").strip()
            if not value:
                continue
            path = Path(value)
            if not path.is_file() or path.suffix.lower() != ".pack":
                raise ValueError("Mod 文件不存在或不是 .pack：%s" % value)
            try:
                path = path.resolve()
            except OSError:
                pass
            if path.name.casefold() in official:
                raise ValueError("工作区 Mod 清单不能包含官方包：%s" % path.name)
            if path.name.casefold() in names:
                raise ValueError("工作区 Mod 清单中存在同名 pack：%s" % path.name)
            names.add(path.name.casefold())
            text = str(path)
            if text not in clean:
                clean.append(text)
        cfgmod.save_mod_load_list(clean)
        data = self.mods_list()
        data["saved"] = clean
        return data

    def import_start(self, official_names=None, mod_paths=None):
        # 延迟导入，避免启动时加载 ingest 的大量依赖
        from .ingest import ingest_snapshot
        self._ensure_mod_load_list()
        selected_official = None
        if official_names is not None:
            if not isinstance(official_names, list):
                raise ValueError("official_packs 必须是 pack 名称数组")
            selected_official = []
            for name in official_names:
                value = str(name or "").strip()
                if value and value not in selected_official:
                    selected_official.append(value)
            if not selected_official:
                raise ValueError("至少选择一个官方包")
            if "data.pack" not in selected_official:
                raise ValueError("data.pack 是必需的基础包，不能取消勾选")
        managed = cfgmod.load_mod_list()
        selected_mods = None
        if mod_paths is not None:
            if not isinstance(mod_paths, list):
                raise ValueError("mod_paths 必须是路径数组")
            requested = {str(item or "").strip() for item in mod_paths if str(item or "").strip()}
            unknown = sorted(requested - set(managed))
            if unknown:
                raise ValueError("以下 Mod 不在工作区 Mod 加载清单中：%s" % ", ".join(Path(p).name for p in unknown[:5]))
            selected_mods = [path for path in managed if path in requested]
        label = "导入游戏数据快照"
        if selected_official is not None:
            mod_count = len(selected_mods) if selected_mods is not None else len(managed)
            label = "导入游戏数据快照（%d 个 pack）" % (len(selected_official) + mod_count)
        target = lambda job: ingest_snapshot(
            job, official_names=selected_official, mod_paths=selected_mods,
        )
        return self.jobs.start("import", label, target)

    def job(self, job_id: str):
        job = self.jobs.get(job_id)
        if not job:
            raise KeyError("任务不存在：%s" % job_id)
        return job.to_dict()

    def latest_job(self):
        job = self.jobs.latest()
        return None if job is None else job.to_dict()

    # ---------- 文件路径选择 ----------

    def list_fs(self, path: str, show_files: bool = True) -> dict:
        p = Path(path) if path else cfgmod.WORKBENCH_DIR
        try:
            p = p.resolve()
        except OSError:
            pass
        if not p.is_dir():
            raise FileNotFoundError("目录不存在：%s" % p)
        dirs, files = [], []
        try:
            with __import__("os").scandir(p) as it:
                for entry in it:
                    try:
                        is_dir = entry.is_dir()
                        size = None if is_dir else entry.stat().st_size
                    except OSError:
                        continue
                    if is_dir:
                        dirs.append({"name": entry.name, "path": str(Path(entry.path))})
                    elif show_files:
                        files.append({"name": entry.name, "path": str(Path(entry.path)), "size": size})
        except PermissionError:
            raise PermissionError("没有权限读取目录：%s" % p)
        dirs.sort(key=lambda x: x["name"].lower())
        files.sort(key=lambda x: x["name"].lower())
        parent = str(p.parent) if p.parent != p else None
        return {"path": str(p), "parent": parent, "dirs": dirs[:1000], "files": files[:2000]}

    # ---------- 元信息 ----------

    def status(self) -> dict:
        return self.rpfm_status()
