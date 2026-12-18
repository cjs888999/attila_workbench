"""工程文件（.atilaproj）的数据模型、变更层与预览。

工程文件是单个 SQLite 文件：基线引用 + 变更层 + 原子改动 + 修订/导出记录。
导出 pack 的 RPFM 操作在 wb/exporter.py 中实现。
"""

from __future__ import annotations

import json
import hashlib
import re
import sqlite3
import time
import uuid
from pathlib import Path

from . import config as cfgmod
from .impact import incoming_references
from .metadata import RelationStore, relation_rows
from .snapshot import SnapshotRegistry
from .util import atomic_write_json, compact_json, key_text, make_row_key, now_iso, read_json

PROJECT_ID_RE = re.compile(r"^prj_[A-Za-z0-9_]+$")

# unit_variants.unit 在原版数据里同时承载主兵种 key 和陆地兵种 key：
# 例如 main_units.unit=att_ger_grey_hairs 的变体行 unit=att_ger_grey_hairs，
# 而另一条 unit=att_alan_grey_hair（land_units.key）。schema 关系只登记了
# land_units.key，因此工程校验允许这两个目标。
REFERENCE_ALTERNATIVES = {
    ("unit_variants", "unit"): (("land_units", "key"), ("main_units", "unit")),
}

# 目标类型提示：某个引用值没有命中目标表，却在另一个常见的同类 key 表中存在时，
# 把普通悬空引用细化为“目标类型不匹配”，帮助定位拿错 key 命名空间。
REFERENCE_TYPE_HINTS = {
    ("main_units", "unit"): ("兵种主键 main_units.unit", ("land_units", "key"), "陆地单位 key land_units.key"),
    ("land_units", "key"): ("陆地单位 key land_units.key", ("main_units", "unit"), "兵种主键 main_units.unit"),
    ("building_levels", "level_name"): (
        "建筑等级 building_levels.level_name", ("building_chains", "key"), "建筑链 building_chains.key",
    ),
    ("building_chains", "key"): (
        "建筑链 building_chains.key", ("building_levels", "level_name"), "建筑等级 building_levels.level_name",
    ),
}

# 已知引擎哨兵/占位引用：这些值不要求目标表存在同名行；校验时忽略，
# 并把白名单说明展示在工程校验面板，避免以后误删或误建目标行。
REFERENCE_SENTINELS = {
    ("factions", "settler_rebellion_faction"): {
        "values": {"att_faction_false"},
        "note": "游戏哨兵值，表示没有指定定居者叛军派系；不要求 factions 表存在同名行，校验时忽略。",
    },
}

SOURCE_TYPES = {
    "manual": "手动编辑",
    "ai_suggestion": "AI 建议",
    "business_operation": "业务操作",
    "import_pack": "导入已有 pack",
    "batch_import": "批量导入表格",
    "script": "脚本生成",
}

PROJECT_SCHEMA_SQL = """
CREATE TABLE meta(
    key TEXT PRIMARY KEY,
    value TEXT
);
CREATE TABLE layers(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    description TEXT,
    source_type TEXT NOT NULL,
    source_detail TEXT,
    author TEXT,
    created_at TEXT,
    enabled INTEGER NOT NULL DEFAULT 1,
    disabled_at TEXT,
    reverted_at TEXT,
    sort_order INTEGER NOT NULL
);
CREATE TABLE operations(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    layer_id INTEGER NOT NULL,
    kind TEXT,
    name TEXT,
    source_type TEXT,
    source_detail TEXT,
    target_json TEXT,
    note TEXT,
    created_at TEXT
);
CREATE TABLE changes(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    layer_id INTEGER NOT NULL,
    operation_id INTEGER,
    kind TEXT NOT NULL DEFAULT 'db',
    table_name TEXT,
    row_key TEXT,
    column_name TEXT,
    operation TEXT NOT NULL,
    old_value_json TEXT,
    new_value_json TEXT,
    old_source_json TEXT,
    created_at TEXT
);
CREATE INDEX idx_project_changes_layer ON changes(layer_id, id);
CREATE INDEX idx_project_changes_row ON changes(kind, table_name, row_key);
CREATE INDEX idx_project_operations_layer ON operations(layer_id, id);
CREATE TABLE file_blobs(
    sha256 TEXT PRIMARY KEY,
    content BLOB NOT NULL,
    size INTEGER NOT NULL,
    created_at TEXT
);
CREATE TABLE file_changes(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    layer_id INTEGER NOT NULL,
    operation_id INTEGER,
    path TEXT NOT NULL,
    operation TEXT NOT NULL,
    content_sha256 TEXT,
    size INTEGER,
    created_at TEXT
);
CREATE INDEX idx_project_file_changes_layer ON file_changes(layer_id, id);
CREATE INDEX idx_project_file_changes_path ON file_changes(path);
CREATE TABLE revisions(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT,
    event TEXT,
    detail_json TEXT
);
CREATE TABLE exports(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT,
    revision INTEGER,
    output_pack_name TEXT,
    pack_name TEXT,
    pack_path TEXT,
    pack_sha256 TEXT,
    manifest_json TEXT,
    validation_json TEXT
);
"""


def _ensure_project_schema(conn: sqlite3.Connection) -> bool:
    """Migrate older project files to the operation-grouped change schema."""
    changed = False
    cols = {r[1] for r in conn.execute("PRAGMA table_info(changes)")}
    if "operation_id" not in cols:
        conn.execute("ALTER TABLE changes ADD COLUMN operation_id INTEGER")
        changed = True
    exists = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='operations'"
    ).fetchone()
    if not exists:
        conn.execute(
            "CREATE TABLE operations("
            "id INTEGER PRIMARY KEY AUTOINCREMENT,"
            "layer_id INTEGER NOT NULL,"
            "kind TEXT,"
            "name TEXT,"
            "source_type TEXT,"
            "source_detail TEXT,"
            "target_json TEXT,"
            "note TEXT,"
            "created_at TEXT"
            ")"
        )
        changed = True
    conn.execute("CREATE INDEX IF NOT EXISTS idx_project_operations_layer ON operations(layer_id, id)")
    operation_cols = {r[1] for r in conn.execute("PRAGMA table_info(operations)")}
    if "note" not in operation_cols:
        conn.execute("ALTER TABLE operations ADD COLUMN note TEXT")
        changed = True
    file_tables_existed = bool(conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='file_changes'"
    ).fetchone()) and bool(conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='file_blobs'"
    ).fetchone())
    conn.execute(
        "CREATE TABLE IF NOT EXISTS file_blobs("
        "sha256 TEXT PRIMARY KEY, content BLOB NOT NULL, size INTEGER NOT NULL, created_at TEXT"
        ")"
    )
    conn.execute(
        "CREATE TABLE IF NOT EXISTS file_changes("
        "id INTEGER PRIMARY KEY AUTOINCREMENT, layer_id INTEGER NOT NULL, operation_id INTEGER,"
        "path TEXT NOT NULL, operation TEXT NOT NULL, content_sha256 TEXT, size INTEGER, created_at TEXT"
        ")"
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_project_file_changes_layer ON file_changes(layer_id, id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_project_file_changes_path ON file_changes(path)")
    if not file_tables_existed:
        changed = True
    # Group legacy ungrouped changes into one operation per layer.
    if changed:
        legacy = list(conn.execute(
            "SELECT DISTINCT layer_id FROM changes WHERE operation_id IS NULL"
        ))
        for row in legacy:
            layer = conn.execute("SELECT * FROM layers WHERE id=?", (row[0],)).fetchone()
            if not layer:
                continue
            now = now_iso()
            cur = conn.execute(
                "INSERT INTO operations(layer_id,kind,name,source_type,source_detail,target_json,created_at) "
                "VALUES(?,?,?,?,?,?,?)",
                (
                    row[0], "legacy", "历史改动（未分组）",
                    (layer["source_type"] if layer else "manual"),
                    (layer["source_detail"] if layer else ""),
                    compact_json({"legacy": True}), now,
                ),
            )
            conn.execute(
                "UPDATE changes SET operation_id=? WHERE layer_id=? AND operation_id IS NULL",
                (cur.lastrowid, row[0]),
            )
    conn.execute("PRAGMA user_version = 3")
    if changed:
        conn.commit()
    return changed


class ProjectError(ValueError):
    pass


def normalize_file_path(path) -> str:
    raw = str(path or "").replace("\\", "/").strip()
    while raw.startswith("/"):
        raw = raw[1:]
    parts = []
    for part in raw.split("/"):
        if part in ("", "."):
            continue
        if part == "..":
            raise ProjectError("文件路径不允许包含 ..：%s" % path)
        parts.append(part)
    if not parts:
        raise ProjectError("文件路径不能为空")
    normalized = "/".join(parts)
    lower = normalized.casefold()
    if lower.endswith(".rpfm_reserved"):
        raise ProjectError("不能修改 RPFM 元数据文件：%s" % normalized)
    if lower.startswith("db/") or lower.endswith(".loc"):
        raise ProjectError("文件级改动不处理 DB 表和 loc，请用数据表或本地化编辑：%s" % normalized)
    return normalized


def _meta_all(conn: sqlite3.Connection) -> dict:
    return {r["key"]: r["value"] for r in conn.execute("SELECT key,value FROM meta")}


def _meta_get(conn: sqlite3.Connection, key: str, default=None):
    row = conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
    return default if row is None else row["value"]


def _set_meta(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute("INSERT OR REPLACE INTO meta(key,value) VALUES(?,?)", (key, str(value)))


def _project_manifest_from_snapshot(conn: sqlite3.Connection) -> dict:
    layers = []
    for r in conn.execute(
        "SELECT id,name,path,layer_group,kind,sha256,size,mtime,file_count,db_file_count,"
        "loc_file_count,imported_rows,imported_loc_rows,resource_only,status,error "
        "FROM layers ORDER BY id"
    ):
        layers.append(dict(r))
    meta = {r["key"]: r["value"] for r in conn.execute("SELECT key,value FROM meta")}
    return {
        "snapshot_id": meta.get("snapshot_id", ""),
        "created_at": meta.get("created_at", ""),
        "rpfm_version": meta.get("rpfm_version", ""),
        "schema_fingerprint": meta.get("schema_fingerprint", ""),
        "official_manifest_source": meta.get("official_manifest_source", ""),
        "layers": layers,
    }


def _data_layers_for_compare(manifest: dict) -> list[dict]:
    out = []
    for layer in (manifest or {}).get("layers", []):
        if layer.get("resource_only"):
            continue
        out.append({
            "name": layer.get("name"),
            "layer_group": layer.get("layer_group"),
            "kind": layer.get("kind"),
            "sha256": layer.get("sha256"),
            "db_file_count": layer.get("db_file_count"),
            "loc_file_count": layer.get("loc_file_count"),
            "status": layer.get("status"),
            "error": layer.get("error"),
        })
    return out


class ProjectOverlay:
    """把工程的有效改动叠到基线快照上，用于预览与导出。"""

    def __init__(self, project_id: str, project_conn: sqlite3.Connection, baseline_conn: sqlite3.Connection):
        self.project_id = project_id
        self.project = project_conn
        self.baseline = baseline_conn
        self.baseline.row_factory = sqlite3.Row
        self.project.row_factory = sqlite3.Row
        self._base_layers = None
        self._revision_cache = None

    def _base_layer_map(self) -> dict:
        if self._base_layers is None:
            self._base_layers = {}
            for r in self.baseline.execute("SELECT id,name,layer_group,kind FROM layers"):
                self._base_layers[r["id"]] = dict(r)
        return self._base_layers

    def base_source(self, layer_id, file_path, is_datacore=False, loc_key=None) -> dict:
        layer = self._base_layer_map().get(layer_id, {})
        src = {
            "kind": "base",
            "layer_id": layer_id,
            "pack": layer.get("name"),
            "layer_group": layer.get("layer_group"),
            "pack_kind": layer.get("kind"),
            "file": file_path,
            "is_datacore": bool(is_datacore),
        }
        if loc_key is not None:
            src["loc_key"] = loc_key
        return src

    def _project_source(self, change_row: sqlite3.Row) -> dict:
        return {
            "kind": "project",
            "project_id": self.project_id,
            "layer_id": change_row["layer_id"],
            "layer_name": change_row["layer_name"],
            "source_type": change_row["source_type"],
            "source_type_label": SOURCE_TYPES.get(change_row["source_type"], change_row["source_type"]),
            "source_detail": change_row["source_detail"],
            "change_id": change_row["id"],
            "project_revision": self._project_revision(),
        }

    def _project_revision(self) -> str:
        if self._revision_cache is None:
            row = self.project.execute("SELECT value FROM meta WHERE key='revision'").fetchone()
            self._revision_cache = row["value"] if row else ""
        return self._revision_cache

    def _active_change_rows(self, kind: str, key: str, table: str | None = None):
        if kind == "db":
            return list(self.project.execute(
                """SELECT c.*, l.name AS layer_name, l.source_type, l.source_detail, l.sort_order
                   FROM changes c JOIN layers l ON l.id=c.layer_id
                   WHERE c.kind='db' AND c.table_name=? AND c.row_key=?
                     AND l.enabled=1 AND l.reverted_at IS NULL
                   ORDER BY l.sort_order, c.id""", (table, key),
            ))
        return list(self.project.execute(
            """SELECT c.*, l.name AS layer_name, l.source_type, l.source_detail, l.sort_order
               FROM changes c JOIN layers l ON l.id=c.layer_id
               WHERE c.kind='loc' AND c.row_key=?
                 AND l.enabled=1 AND l.reverted_at IS NULL
               ORDER BY l.sort_order, c.id""", (key,),
        ))

    def base_row(self, table: str, row_key: str) -> dict:
        r = self.baseline.execute(
            "SELECT data_json,layer_id,file_path,is_datacore FROM effective_rows WHERE table_name=? AND row_key=?",
            (table, row_key),
        ).fetchone()
        if not r:
            return {"present": False, "data": None, "source": None}
        try:
            data = json.loads(r["data_json"])
        except Exception:
            data = {}
        return {
            "present": True, "data": data,
            "source": self.base_source(r["layer_id"], r["file_path"], r["is_datacore"]),
        }

    def effective_row(self, table: str, row_key: str) -> dict:
        base = self.base_row(table, row_key)
        base_source = base.get("source")
        data = dict(base["data"]) if base["present"] and isinstance(base["data"], dict) else base["data"]
        present = bool(base["present"])
        source = base["source"]
        default_source = base["source"]
        field_sources = {}
        warnings = []
        for ch in self._active_change_rows("db", row_key, table):
            op = ch["operation"]
            if op == "insert":
                try:
                    data = json.loads(ch["new_value_json"])
                except Exception:
                    data = None
                present = isinstance(data, dict)
                source = self._project_source(ch)
                default_source = source
                field_sources = {}
            elif op == "delete":
                data = None
                present = False
                source = None
                default_source = None
                field_sources = {}
            elif op == "update":
                if not present or not isinstance(data, dict):
                    warnings.append("层「%s」的改动 #%s 试图更新不存在的行 %s / %s" % (
                        ch["layer_name"], ch["id"], table, row_key))
                    continue
                try:
                    new_val = json.loads(ch["new_value_json"])
                except Exception:
                    new_val = None
                data = dict(data)
                data[ch["column_name"]] = new_val
                source = self._project_source(ch)
                field_sources[ch["column_name"]] = source
        return {
            "present": present, "data": data, "source": source,
            "base_source": base_source, "default_source": default_source,
            "field_sources": field_sources, "warnings": warnings,
        }

    def effective_table(self, table: str) -> tuple[dict, list[str]]:
        rows = {}
        for r in self.baseline.execute(
            "SELECT row_key,data_json FROM effective_rows WHERE table_name=?", (table,)
        ):
            try:
                rows[r["row_key"]] = json.loads(r["data_json"])
            except Exception:
                rows[r["row_key"]] = {}
        warnings = []
        for ch in self.project.execute(
            """SELECT c.*, l.name AS layer_name, l.source_type, l.source_detail, l.sort_order
               FROM changes c JOIN layers l ON l.id=c.layer_id
               WHERE c.kind='db' AND c.table_name=? AND l.enabled=1 AND l.reverted_at IS NULL
               ORDER BY l.sort_order, c.id""", (table,)
        ):
            op = ch["operation"]
            if op == "insert":
                try:
                    data = json.loads(ch["new_value_json"])
                except Exception:
                    data = None
                if isinstance(data, dict):
                    rows[ch["row_key"]] = data
            elif op == "delete":
                rows.pop(ch["row_key"], None)
            elif op == "update":
                if ch["row_key"] not in rows:
                    warnings.append("层「%s」的改动 #%s 试图更新不存在的行 %s / %s" % (
                        ch["layer_name"], ch["id"], table, ch["row_key"]))
                    continue
                row = dict(rows[ch["row_key"]])
                try:
                    row[ch["column_name"]] = json.loads(ch["new_value_json"])
                except Exception:
                    row[ch["column_name"]] = None
                rows[ch["row_key"]] = row
        return rows, warnings

    def base_loc(self, key: str) -> dict:
        r = self.baseline.execute(
            "SELECT text,layer_id,file_path FROM loc_effective WHERE key=?", (key,)
        ).fetchone()
        if not r:
            return {"present": False, "text": None, "source": None}
        return {
            "present": True, "text": r["text"],
            "source": self.base_source(r["layer_id"], r["file_path"], False, key),
        }

    def effective_loc(self, key: str) -> dict:
        base = self.base_loc(key)
        base_source = base.get("source")
        present = bool(base["present"])
        text = base["text"]
        source = base["source"]
        warnings = []
        for ch in self._active_change_rows("loc", key):
            op = ch["operation"]
            if op == "insert":
                try:
                    text = json.loads(ch["new_value_json"])
                except Exception:
                    text = None
                present = text is not None
                source = self._project_source(ch)
            elif op == "delete":
                text = None
                present = False
                source = None
            elif op == "update":
                if not present:
                    warnings.append("层「%s」的改动 #%s 试图更新不存在的 loc key %s" % (
                        ch["layer_name"], ch["id"], key))
                    continue
                try:
                    text = json.loads(ch["new_value_json"])
                except Exception:
                    text = None
                source = self._project_source(ch)
        return {
            "present": present, "text": text, "source": source,
            "base_source": base_source, "warnings": warnings,
        }

    def touched_db_keys(self) -> list[tuple[str, str]]:
        return [(r[0], r[1]) for r in self.project.execute(
            """SELECT DISTINCT c.table_name, c.row_key
               FROM changes c JOIN layers l ON l.id=c.layer_id
               WHERE c.kind='db' AND l.enabled=1 AND l.reverted_at IS NULL
               ORDER BY c.table_name, c.row_key"""
        )]

    def touched_loc_keys(self) -> list[str]:
        return [r[0] for r in self.project.execute(
            """SELECT DISTINCT c.row_key
               FROM changes c JOIN layers l ON l.id=c.layer_id
               WHERE c.kind='loc' AND l.enabled=1 AND l.reverted_at IS NULL
               ORDER BY c.row_key"""
        )]

    def _has_file_tables(self) -> bool:
        if not hasattr(self, "_file_tables_ok"):
            self._file_tables_ok = bool(self.project.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='file_changes'"
            ).fetchone()) and bool(self.project.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='file_blobs'"
            ).fetchone())
        return self._file_tables_ok

    def _active_file_rows(self) -> list[sqlite3.Row]:
        if not self._has_file_tables():
            return []
        return list(self.project.execute(
            """SELECT fc.*, l.name AS layer_name, l.source_type, l.source_detail, l.sort_order
               FROM file_changes fc JOIN layers l ON l.id=fc.layer_id
               WHERE l.enabled=1 AND l.reverted_at IS NULL
               ORDER BY l.sort_order, fc.id"""
        ))

    def effective_file_changes(self, include_deleted: bool = False) -> list[dict]:
        final = {}
        for ch in self._active_file_rows():
            final[str(ch["path"]).casefold()] = ch
        items = []
        for ch in final.values():
            if not include_deleted and ch["operation"] == "delete":
                continue
            source = self._project_source(ch)
            items.append({
                "path": ch["path"], "operation": ch["operation"],
                "size": ch["size"], "sha256": ch["content_sha256"],
                "change_id": ch["id"], "layer_id": ch["layer_id"],
                "layer_name": ch["layer_name"], "created_at": ch["created_at"],
                "source": source,
            })
        items.sort(key=lambda item: str(item["path"]).casefold())
        return items

    def effective_file_content(self, path: str) -> bytes | None:
        if not self._has_file_tables():
            return None
        rows = [ch for ch in self._active_file_rows() if str(ch["path"]).casefold() == str(path).casefold()]
        if not rows:
            return None
        ch = rows[-1]
        if ch["operation"] == "delete" or not ch["content_sha256"]:
            return None
        blob = self.project.execute(
            "SELECT content FROM file_blobs WHERE sha256=?", (ch["content_sha256"],)
        ).fetchone()
        return bytes(blob["content"]) if blob else None

    def preview(self) -> dict:
        db_changes = []
        warnings = []
        for table, row_key in self.touched_db_keys():
            base = self.base_row(table, row_key)
            final = self.effective_row(table, row_key)
            warnings.extend(final.get("warnings") or [])
            if base["present"] == final["present"] and (not base["present"] or base["data"] == final["data"]):
                continue
            if not base["present"] and final["present"]:
                status = "insert"
            elif base["present"] and not final["present"]:
                status = "delete"
            else:
                status = "update"
            changed_fields = []
            if status == "update" and isinstance(base["data"], dict) and isinstance(final["data"], dict):
                changed_fields = sorted(
                    k for k in set(base["data"]) | set(final["data"])
                    if base["data"].get(k) != final["data"].get(k)
                )
            db_changes.append({
                "table": table, "row_key": row_key, "status": status,
                "base_present": bool(base["present"]), "final_present": bool(final["present"]),
                "base_data": base["data"], "final_data": final["data"],
                "changed_fields": changed_fields, "source": final["source"],
                "base_source": base["source"],
                "conflicts": self._conflicts("db", row_key, table),
            })
        loc_changes = []
        for key in self.touched_loc_keys():
            base = self.base_loc(key)
            final = self.effective_loc(key)
            warnings.extend(final.get("warnings") or [])
            if base["present"] == final["present"] and (not base["present"] or base["text"] == final["text"]):
                continue
            if not base["present"] and final["present"]:
                status = "insert"
            elif base["present"] and not final["present"]:
                status = "delete"
            else:
                status = "update"
            loc_changes.append({
                "key": key, "status": status, "base_present": bool(base["present"]),
                "final_present": bool(final["present"]), "base_text": base["text"],
                "final_text": final["text"], "source": final["source"],
                "base_source": base["source"],
                "conflicts": self._conflicts("loc", key),
            })
        file_changes = self.effective_file_changes(include_deleted=True)
        return {"db": db_changes, "loc": loc_changes, "files": file_changes, "warnings": warnings}

    def _conflicts(self, kind: str, key: str, table: str | None = None) -> list[dict]:
        """列出同一字段/key 被多个启用层改动时的覆盖链。"""
        changes = self._active_change_rows(kind, key, table)
        if kind == "loc":
            groups = {"text": changes}
        else:
            groups = {}
            for ch in changes:
                column = ch["column_name"] if ch["operation"] == "update" else "*"
                groups.setdefault(column, []).append(ch)
        out = []
        for column, items in groups.items():
            if len(items) < 2:
                continue
            chain = []
            for ch in items:
                try:
                    value = json.loads(ch["new_value_json"]) if ch["operation"] != "delete" else None
                except Exception:
                    value = None
                chain.append({
                    "change_id": ch["id"], "layer_id": ch["layer_id"], "layer_name": ch["layer_name"],
                    "operation": ch["operation"], "column": column, "value": value,
                    "source_type": ch["source_type"],
                })
            out.append({"column": column, "changes": chain})
        return out


class ProjectManager:
    def __init__(self, registry: SnapshotRegistry, rpfm_manager=None):
        self.registry = registry
        self.rpfm = rpfm_manager
        cfgmod.ensure_dirs()
        self.projects_dir = cfgmod.PROJECT_DIR
        self.exports_dir = cfgmod.EXPORT_DIR
        self.exports_dir.mkdir(parents=True, exist_ok=True)
        for path in self.projects_dir.glob("*.atilaproj"):
            try:
                conn = sqlite3.connect(str(path))
                conn.row_factory = sqlite3.Row
                try:
                    _ensure_project_schema(conn)
                finally:
                    conn.close()
            except Exception:
                pass

    # ---------- 文件/路径 ----------

    def _path(self, project_id: str) -> Path:
        if not PROJECT_ID_RE.match(project_id or ""):
            raise ProjectError("非法工程 ID：%s" % project_id)
        return self.projects_dir / ("%s.atilaproj" % project_id)

    def _open(self, project_id: str, readonly: bool = True) -> sqlite3.Connection:
        path = self._path(project_id)
        if not path.is_file():
            raise FileNotFoundError("工程不存在：%s" % project_id)
        conn = sqlite3.connect(str(path))
        conn.row_factory = sqlite3.Row
        if not readonly:
            _ensure_project_schema(conn)
        if readonly:
            conn.execute("PRAGMA query_only=ON")
        return conn

    def _new_id(self) -> str:
        base = time.strftime("prj_%Y%m%d_%H%M%S")
        candidate = base
        suffix = 1
        while self._path(candidate).exists():
            suffix += 1
            candidate = "%s_%d" % (base, suffix)
        return candidate

    def _baseline_snapshot_id(self, meta: dict) -> str:
        return meta.get("baseline_snapshot_id", "")

    def _baseline_conn(self, meta: dict, readonly: bool = True):
        sid = self._baseline_snapshot_id(meta)
        if not sid:
            return None
        path = self.registry.path_for(sid)
        if not path.is_file():
            return None
        conn = sqlite3.connect(str(path))
        conn.row_factory = sqlite3.Row
        if readonly:
            conn.execute("PRAGMA query_only=ON")
        return conn

    def _bump_revision(self, conn: sqlite3.Connection, event: str, detail: dict | None = None) -> int:
        cur = conn.execute(
            "INSERT INTO revisions(created_at,event,detail_json) VALUES(?,?,?)",
            (now_iso(), event, compact_json(detail or {})),
        )
        revision = int(cur.lastrowid)
        _set_meta(conn, "revision", str(revision))
        _set_meta(conn, "updated_at", now_iso())
        return revision

    # ---------- 创建 / 列表 / 详情 ----------

    def _official_pack_names(self) -> set:
        try:
            data = read_json(cfgmod.OFFICIAL_PACKS_PATH, {}) or {}
            return {str(x).lower() for x in data.get("packs", [])}
        except Exception:
            return set()

    def create_project(self, name: str, output_pack_name: str, snapshot_id: str | None = None) -> dict:
        name = (name or "").strip()
        if not name:
            raise ProjectError("工程名称不能为空")
        if not re.match(r"^[A-Za-z0-9_.-]+\.pack$", output_pack_name or ""):
            raise ProjectError("输出 pack 名必须是字母数字、下划线、点或连字符组成的 .pack 文件名")
        official = self._official_pack_names()
        if output_pack_name.lower() in official or output_pack_name.lower() == "data.pack":
            raise ProjectError("输出 pack 名不能使用官方包名：%s" % output_pack_name)
        snapshot_id = snapshot_id or self.registry.active_id()
        if not snapshot_id:
            raise ProjectError("还没有数据快照，请先导入")
        snap_path = self.registry.path_for(snapshot_id)
        if not snap_path.is_file():
            raise ProjectError("基线快照不存在：%s" % snapshot_id)
        baseline_conn = self.registry.connect(snapshot_id, readonly=True)
        try:
            manifest = _project_manifest_from_snapshot(baseline_conn)
            snap_meta = {r["key"]: r["value"] for r in baseline_conn.execute("SELECT key,value FROM meta")}
        finally:
            baseline_conn.close()
        cfg = cfgmod.load_config()
        project_id = self._new_id()
        path = self._path(project_id)
        conn = sqlite3.connect(str(path))
        conn.row_factory = sqlite3.Row
        try:
            conn.executescript(PROJECT_SCHEMA_SQL)
            conn.execute("PRAGMA user_version = 3")
            now = now_iso()
            _set_meta(conn, "project_id", project_id)
            _set_meta(conn, "name", name)
            _set_meta(conn, "output_pack_name", output_pack_name)
            _set_meta(conn, "created_at", now)
            _set_meta(conn, "updated_at", now)
            _set_meta(conn, "baseline_snapshot_id", snapshot_id)
            _set_meta(conn, "baseline_manifest_json", compact_json(manifest))
            _set_meta(conn, "baseline_schema_fingerprint", snap_meta.get("schema_fingerprint", ""))
            _set_meta(conn, "baseline_rpfm_version", snap_meta.get("rpfm_version", ""))
            _set_meta(conn, "game_root", cfg.get("game_root", ""))
            _set_meta(conn, "target_game", "Total War: ATTILA 1.6.0")
            _set_meta(conn, "output_pack_type", "Mod")
            _set_meta(conn, "pack_format", "PFH4")
            _set_meta(conn, "notes", "")
            self._bump_revision(conn, "created", {"baseline_snapshot_id": snapshot_id, "name": name})
            conn.commit()
        except Exception:
            conn.rollback()
            conn.close()
            try:
                path.unlink()
            except OSError:
                pass
            raise
        conn.close()
        return self.project_detail(project_id)

    def list_projects(self) -> list[dict]:
        items = []
        active = self.registry.active_id()
        for path in sorted(self.projects_dir.glob("*.atilaproj")):
            pid = path.stem
            try:
                conn = self._open(pid, readonly=True)
                try:
                    meta = _meta_all(conn)
                    layers = conn.execute("SELECT COUNT(*), SUM(CASE WHEN enabled=1 AND reverted_at IS NULL THEN 1 ELSE 0 END) FROM layers").fetchone()
                    changes = conn.execute("SELECT COUNT(*) FROM changes").fetchone()[0]
                    exports = conn.execute("SELECT COUNT(*) FROM exports").fetchone()[0]
                    items.append({
                        "id": pid, "name": meta.get("name", pid), "output_pack_name": meta.get("output_pack_name", ""),
                        "file": str(path), "created_at": meta.get("created_at", ""),
                        "updated_at": meta.get("updated_at", ""), "revision": int(meta.get("revision", "0") or 0),
                        "baseline_snapshot_id": meta.get("baseline_snapshot_id", ""),
                        "active_snapshot_id": active or "",
                        "layer_count": layers[0] if layers else 0,
                        "active_layer_count": layers[1] if layers and layers[1] is not None else 0,
                        "change_count": changes, "export_count": exports,
                        "snapshot_id_differs": (meta.get("baseline_snapshot_id", "") != (active or "")),
                    })
                finally:
                    conn.close()
            except Exception as e:
                items.append({"id": pid, "name": pid, "error": str(e), "file": str(path)})
        items.sort(key=lambda x: x.get("updated_at", ""), reverse=True)
        return items

    def duplicate_project(self, source_id: str, name: str, output_pack_name: str) -> dict:
        """复制工程：沿用源码的基线和全部变更层/改动，不复制导出记录和旧修订。"""
        source_conn = self._open(source_id, readonly=True)
        try:
            source_meta = _meta_all(source_conn)
            source_layers = [dict(r) for r in source_conn.execute(
                "SELECT id,name,description,source_type,source_detail,author,created_at,enabled,"
                "disabled_at,reverted_at,sort_order FROM layers ORDER BY sort_order, id"
            )]
            source_operations = [dict(r) for r in source_conn.execute(
                "SELECT id,layer_id,kind,name,source_type,source_detail,target_json,created_at "
                "FROM operations ORDER BY id"
            )]
            source_changes = [dict(r) for r in source_conn.execute(
                "SELECT id,layer_id,operation_id,kind,table_name,row_key,column_name,operation,old_value_json,"
                "new_value_json,old_source_json,created_at FROM changes ORDER BY id"
            )]
            source_has_files = bool(source_conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='file_changes'"
            ).fetchone())
            source_file_changes = [dict(r) for r in source_conn.execute(
                "SELECT id,layer_id,operation_id,path,operation,content_sha256,size,created_at "
                "FROM file_changes ORDER BY id"
            )] if source_has_files else []
            source_file_blobs = [dict(r) for r in source_conn.execute(
                "SELECT sha256,content,size,created_at FROM file_blobs"
            )] if source_has_files else []
        finally:
            source_conn.close()
        baseline_id = source_meta.get("baseline_snapshot_id", "")
        if not baseline_id:
            raise ProjectError("源工程没有基线快照，不能复制")
        new_detail = self.create_project(name, output_pack_name, snapshot_id=baseline_id)
        new_id = new_detail["id"]
        new_conn = self._open(new_id, readonly=False)
        try:
            for layer in source_layers:
                new_conn.execute(
                    "INSERT INTO layers(id,name,description,source_type,source_detail,author,created_at,enabled,"
                    "disabled_at,reverted_at,sort_order) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        layer["id"], layer["name"], layer["description"], layer["source_type"],
                        layer["source_detail"], layer["author"], layer["created_at"], layer["enabled"],
                        layer["disabled_at"], layer["reverted_at"], layer["sort_order"],
                    ),
                )
            for operation in source_operations:
                new_conn.execute(
                    "INSERT INTO operations(id,layer_id,kind,name,source_type,source_detail,target_json,created_at) "
                    "VALUES(?,?,?,?,?,?,?,?)",
                    (
                        operation["id"], operation["layer_id"], operation["kind"], operation["name"],
                        operation["source_type"], operation["source_detail"], operation["target_json"],
                        operation["created_at"],
                    ),
                )
            for change in source_changes:
                new_conn.execute(
                    "INSERT INTO changes(id,layer_id,operation_id,kind,table_name,row_key,column_name,operation,old_value_json,"
                    "new_value_json,old_source_json,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        change["id"], change["layer_id"], change["operation_id"], change["kind"], change["table_name"],
                        change["row_key"], change["column_name"], change["operation"], change["old_value_json"],
                        change["new_value_json"], change["old_source_json"], change["created_at"],
                    ),
                )
            for blob in source_file_blobs:
                new_conn.execute(
                    "INSERT OR IGNORE INTO file_blobs(sha256,content,size,created_at) VALUES(?,?,?,?)",
                    (blob["sha256"], blob["content"], blob["size"], blob["created_at"]),
                )
            for change in source_file_changes:
                new_conn.execute(
                    "INSERT INTO file_changes(id,layer_id,operation_id,path,operation,content_sha256,size,created_at) "
                    "VALUES(?,?,?,?,?,?,?,?)",
                    (
                        change["id"], change["layer_id"], change["operation_id"], change["path"],
                        change["operation"], change["content_sha256"], change["size"],
                        change["created_at"],
                    ),
                )
            excluded = {"project_id", "name", "output_pack_name", "created_at", "updated_at", "revision"}
            for key, value in source_meta.items():
                if key not in excluded:
                    _set_meta(new_conn, key, value)
            new_conn.execute("DELETE FROM revisions")
            new_conn.execute("DELETE FROM sqlite_sequence WHERE name='revisions'")
            _set_meta(new_conn, "revision", "0")
            self._bump_revision(new_conn, "project_copied", {
                "source_project_id": source_id,
                "source_name": source_meta.get("name", ""),
                "layers": len(source_layers),
                "changes": len(source_changes),
                "files": len(source_file_changes),
                "baseline_snapshot_id": baseline_id,
            })
            new_conn.commit()
        except Exception:
            new_conn.rollback()
            new_conn.close()
            try:
                self._path(new_id).unlink()
            except OSError:
                pass
            raise
        new_conn.close()
        return self.project_detail(new_id)

    def _drift(self, meta: dict) -> dict:
        baseline_id = meta.get("baseline_snapshot_id", "")
        try:
            baseline_manifest = json.loads(meta.get("baseline_manifest_json") or "{}")
        except Exception:
            baseline_manifest = {}
        active_id = self.registry.active_id()
        details = []
        baseline_path = self.registry.path_for(baseline_id) if baseline_id else None
        if not baseline_path or not baseline_path.is_file():
            return {
                "baseline_snapshot_id": baseline_id, "active_snapshot_id": active_id,
                "drifted": True, "baseline_missing": True,
                "details": [{"type": "baseline", "message": "基线快照不存在：%s" % baseline_id}],
            }
        # 当前生效快照 vs 基线清单
        if active_id:
            try:
                active_conn = self.registry.connect(active_id, readonly=True)
                try:
                    active_manifest = _project_manifest_from_snapshot(active_conn)
                finally:
                    active_conn.close()
                if _data_layers_for_compare(baseline_manifest) != _data_layers_for_compare(active_manifest):
                    details.append({"type": "snapshot", "message": "当前生效快照 %s 的数据层清单/哈希与基线 %s 不同" % (active_id, baseline_id)})
                if baseline_manifest.get("schema_fingerprint") != active_manifest.get("schema_fingerprint"):
                    details.append({"type": "schema", "message": "当前快照的 schema 指纹与基线不同"})
            except Exception as e:
                details.append({"type": "snapshot", "message": "无法读取当前生效快照：%s" % e})
        else:
            details.append({"type": "snapshot", "message": "当前没有生效快照"})

        # 磁盘上的基线包文件变化
        for layer in baseline_manifest.get("layers", []):
            if layer.get("resource_only") or not layer.get("sha256"):
                continue
            p = Path(layer.get("path") or "")
            if not p.is_file():
                details.append({"type": "disk", "message": "基线层「%s」的包文件不存在：%s" % (layer.get("name"), p)})
                continue
            try:
                st = p.stat()
                recorded_size = layer.get("size")
                recorded_mtime = layer.get("mtime")
                if (recorded_size is not None and st.st_size != recorded_size) or (
                    recorded_mtime is not None and abs(st.st_mtime - float(recorded_mtime)) > 1.0
                ):
                    details.append({"type": "disk", "message": "基线层「%s」的包文件大小/修改时间已改变" % layer.get("name")})
            except OSError as e:
                details.append({"type": "disk", "message": "无法检查基线层「%s」：%s" % (layer.get("name"), e)})

        # 当前配置的游戏目录变化（仅提示）
        cfg_game_root = cfgmod.load_config().get("game_root", "")
        if meta.get("game_root") and cfg_game_root != meta.get("game_root"):
            details.append({"type": "config", "message": "当前配置的游戏根目录与工程记录不同"})
        return {
            "baseline_snapshot_id": baseline_id, "active_snapshot_id": active_id,
            "drifted": bool(details), "baseline_missing": False, "details": details,
        }

    def _drift_affected(self, project_id: str, meta: dict) -> dict:
        """列出工程改动目标在当前生效快照中与基线不同的行/loc。"""
        active_id = self.registry.active_id()
        baseline_id = meta.get("baseline_snapshot_id", "")
        result = {"items": [], "total": 0, "truncated": False, "basis": active_id or "",
                  "note": ""}
        if not active_id:
            result["note"] = "当前没有生效快照，无法计算受影响改动"
            return result
        if active_id == baseline_id:
            result["note"] = "当前生效快照与工程基线相同；如果漂移来自磁盘 pack 或游戏根目录配置，请先导入新快照"
            return result
        active_path = self.registry.path_for(active_id)
        if not active_path.is_file():
            result["note"] = "当前生效快照文件不存在，无法计算受影响改动"
            return result
        baseline_conn = self._baseline_conn(meta)
        if baseline_conn is None:
            result["note"] = "工程基线快照不可用，无法计算受影响改动"
            return result
        try:
            active_conn = self.registry.connect(active_id, readonly=True)
        except Exception as e:
            baseline_conn.close()
            result["note"] = "无法打开当前生效快照：%s" % e
            return result
        project_conn = None
        try:
            project_conn = self._open(project_id, readonly=True)
            change_ids = {}
            for ch in project_conn.execute(
                "SELECT id,kind,table_name,row_key FROM changes ORDER BY id"
            ):
                key = ("db", ch["table_name"], ch["row_key"]) if ch["kind"] == "db" else ("loc", None, ch["row_key"])
                change_ids.setdefault(key, []).append(ch["id"])

            def fetch_db(conn, table, row_key):
                r = conn.execute(
                    "SELECT data_json FROM effective_rows WHERE table_name=? AND row_key=?",
                    (table, row_key),
                ).fetchone()
                if not r:
                    return None
                try:
                    return json.loads(r["data_json"])
                except Exception:
                    return {}

            def fetch_loc(conn, key):
                r = conn.execute("SELECT text FROM loc_effective WHERE key=?", (key,)).fetchone()
                return None if not r else r["text"]

            items = []
            total = 0
            for (kind, table, target) in sorted(change_ids.keys(), key=lambda x: (x[0], x[1] or "", x[2] or "")):
                if kind == "db":
                    base_data = fetch_db(baseline_conn, table, target)
                    active_data = fetch_db(active_conn, table, target)
                    if base_data == active_data:
                        continue
                    total += 1
                    if len(items) >= 500:
                        continue
                    if base_data is None and active_data is not None:
                        difference = "added"
                        changed_fields = []
                    elif base_data is not None and active_data is None:
                        difference = "removed"
                        changed_fields = []
                    else:
                        difference = "changed"
                        changed_fields = sorted(
                            k for k in set(base_data or {}) | set(active_data or {})
                            if (base_data or {}).get(k) != (active_data or {}).get(k)
                        )
                    items.append({
                        "kind": "db", "table": table, "row_key": target, "difference": difference,
                        "changed_fields": changed_fields, "change_ids": change_ids[(kind, table, target)],
                        "baseline_present": base_data is not None, "active_present": active_data is not None,
                        "baseline_data": base_data, "active_data": active_data,
                    })
                else:
                    base_loc = fetch_loc(baseline_conn, target)
                    active_loc = fetch_loc(active_conn, target)
                    if base_loc == active_loc:
                        continue
                    total += 1
                    if len(items) >= 500:
                        continue
                    if base_loc is None and active_loc is not None:
                        difference = "added"
                    elif base_loc is not None and active_loc is None:
                        difference = "removed"
                    else:
                        difference = "changed"
                    items.append({
                        "kind": "loc", "key": target, "difference": difference,
                        "change_ids": change_ids[(kind, None, target)],
                        "baseline_present": base_loc is not None, "active_present": active_loc is not None,
                        "baseline_text": base_loc, "active_text": active_loc,
                    })
            result["items"] = items
            result["total"] = total
            result["truncated"] = total > len(items)
            result["note"] = "以下工程改动目标在当前生效快照中的行/loc 与工程基线不同"
            return result
        finally:
            if project_conn:
                project_conn.close()
            baseline_conn.close()
            active_conn.close()

    def project_drift(self, project_id: str) -> dict:
        conn = self._open(project_id, readonly=True)
        try:
            return self._drift(_meta_all(conn))
        finally:
            conn.close()

    def rebase_baseline(self, project_id: str, snapshot_id: str | None = None) -> dict:
        target_id = snapshot_id or self.registry.active_id()
        if not target_id:
            raise ProjectError("当前没有生效快照，不能重新对齐基线")
        target_path = self.registry.path_for(target_id)
        if not target_path.is_file():
            raise ProjectError("目标快照不存在：%s" % target_id)
        snap_conn = self.registry.connect(target_id, readonly=True)
        try:
            manifest = _project_manifest_from_snapshot(snap_conn)
            snap_meta = {r["key"]: r["value"] for r in snap_conn.execute("SELECT key,value FROM meta")}
        finally:
            snap_conn.close()
        conn = self._open(project_id, readonly=False)
        try:
            old = _meta_all(conn)
            old_snapshot = old.get("baseline_snapshot_id", "")
            _set_meta(conn, "baseline_snapshot_id", target_id)
            _set_meta(conn, "baseline_manifest_json", compact_json(manifest))
            _set_meta(conn, "baseline_schema_fingerprint", snap_meta.get("schema_fingerprint", ""))
            _set_meta(conn, "baseline_rpfm_version", snap_meta.get("rpfm_version", ""))
            if snap_meta.get("game_root"):
                _set_meta(conn, "game_root", snap_meta.get("game_root"))
            self._bump_revision(conn, "baseline_rebased", {
                "from_snapshot_id": old_snapshot, "to_snapshot_id": target_id,
                "from_schema_fingerprint": old.get("baseline_schema_fingerprint", ""),
                "to_schema_fingerprint": snap_meta.get("schema_fingerprint", ""),
            })
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
        return self.project_detail(project_id)

    def project_detail(self, project_id: str) -> dict:
        conn = self._open(project_id, readonly=True)
        try:
            meta = _meta_all(conn)
            layers = [dict(r) for r in conn.execute("SELECT * FROM layers ORDER BY sort_order, id")]
            changes = [dict(r) for r in conn.execute("SELECT * FROM changes ORDER BY id")]
            has_file_tables = bool(conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='file_changes'"
            ).fetchone())
            file_changes = [dict(r) for r in conn.execute(
                "SELECT * FROM file_changes ORDER BY id"
            )] if has_file_tables else []
            operations_rows = [dict(r) for r in conn.execute(
                "SELECT o.*, l.name AS layer_name, l.enabled AS layer_enabled, "
                "l.reverted_at AS layer_reverted_at "
                "FROM operations o LEFT JOIN layers l ON l.id=o.layer_id ORDER BY o.id"
            )]
            revisions = [dict(r) for r in conn.execute("SELECT * FROM revisions ORDER BY id DESC LIMIT 200")]
            exports = [dict(r) for r in conn.execute("SELECT * FROM exports ORDER BY id DESC LIMIT 100")]
            change_counts = {}
            file_change_counts = {}
            operation_counts = {}
            for c in changes:
                change_counts[c["layer_id"]] = change_counts.get(c["layer_id"], 0) + 1
            for c in file_changes:
                file_change_counts[c["layer_id"]] = file_change_counts.get(c["layer_id"], 0) + 1
            for op in operations_rows:
                operation_counts[op["layer_id"]] = operation_counts.get(op["layer_id"], 0) + 1
            for l in layers:
                l["change_count"] = change_counts.get(l["id"], 0)
                l["file_change_count"] = file_change_counts.get(l["id"], 0)
                l["operation_count"] = operation_counts.get(l["id"], 0)
            operations = []
            changes_by_operation = {}
            files_by_operation = {}
            for c in changes:
                changes_by_operation.setdefault(c.get("operation_id"), []).append(c)
            for c in file_changes:
                files_by_operation.setdefault(c.get("operation_id"), []).append({
                    "id": c.get("id"),
                    "path": c.get("path"),
                    "operation": c.get("operation"),
                    "size": c.get("size"),
                    "content_sha256": c.get("content_sha256"),
                    "created_at": c.get("created_at"),
                })
            for op in operations_rows:
                target = {}
                try:
                    target = json.loads(op.get("target_json") or "{}")
                except Exception:
                    target = {}
                rows = {}
                for c in changes_by_operation.get(op["id"], []):
                    if c.get("kind") == "loc":
                        row_key = ("loc", None, c.get("row_key"))
                        row = rows.get(row_key)
                        if row is None:
                            row = {
                                "kind": "loc", "table": None, "row_key": c.get("row_key"),
                                "action": c.get("operation"), "changes": [],
                            }
                            rows[row_key] = row
                    else:
                        row_key = ("db", c.get("table_name"), c.get("row_key"))
                        row = rows.get(row_key)
                        if row is None:
                            row = {
                                "kind": "db", "table": c.get("table_name"),
                                "row_key": c.get("row_key"), "action": c.get("operation"),
                                "changes": [],
                            }
                            rows[row_key] = row
                    row["changes"].append(c)
                    if c.get("operation") in ("insert", "delete"):
                        row["action"] = c.get("operation")
                row_list = []
                for (kind, table, row_key), row in rows.items():
                    row["change_count"] = len(row["changes"])
                    row_list.append(row)
                row_list.sort(key=lambda item: (
                    item.get("table") or "", item.get("row_key") or ""
                ))
                operations.append({
                    "id": op["id"], "layer_id": op["layer_id"],
                    "layer_name": op.get("layer_name") or "",
                    "layer_enabled": bool(op.get("layer_enabled")),
                    "layer_reverted_at": op.get("layer_reverted_at"),
                    "kind": op.get("kind") or "",
                    "name": op.get("name") or "",
                    "source_type": op.get("source_type") or "",
                    "source_type_label": SOURCE_TYPES.get(op.get("source_type"), op.get("source_type") or ""),
                    "source_detail": op.get("source_detail") or "",
                    "note": op.get("note") or "",
                    "target": target, "created_at": op.get("created_at") or "",
                    "rows": row_list,
                    "files": files_by_operation.get(op["id"], []),
                    "file_count": len(files_by_operation.get(op["id"], [])),
                    "row_count": len(row_list),
                    "change_count": len(changes_by_operation.get(op["id"], [])),
                    "table_count": len({row.get("table") for row in row_list if row.get("table")}),
                })
            baseline_manifest = {}
            try:
                baseline_manifest = json.loads(meta.get("baseline_manifest_json") or "{}")
            except Exception:
                pass
            drift = self._drift(meta)
            if drift.get("drifted") and not drift.get("baseline_missing"):
                drift["affected"] = self._drift_affected(project_id, meta)
            else:
                drift["affected"] = {
                    "items": [], "total": 0, "truncated": False,
                    "basis": drift.get("active_snapshot_id", ""),
                    "note": "当前没有需要提示的基线漂移",
                }
            preview = None
            export_plan = None
            validation = None
            preview_error = None
            baseline_conn = self._baseline_conn(meta)
            if baseline_conn:
                try:
                    baseline_conn.row_factory = sqlite3.Row
                    overlay = ProjectOverlay(project_id, conn, baseline_conn)
                    preview = overlay.preview()
                    export_plan = self._export_plan(overlay, preview, baseline_conn)
                    validation = self._validate_project(overlay, preview, baseline_conn)
                except Exception as e:
                    preview_error = str(e)
                finally:
                    baseline_conn.close()
            else:
                preview_error = "基线快照不可用"
            return {
                "id": project_id, "name": meta.get("name", project_id),
                "output_pack_name": meta.get("output_pack_name", ""),
                "file": str(self._path(project_id)),
                "created_at": meta.get("created_at", ""), "updated_at": meta.get("updated_at", ""),
                "revision": int(meta.get("revision", "0") or 0),
                "notes": meta.get("notes", ""),
                "target_game": meta.get("target_game", ""),
                "output_pack_type": meta.get("output_pack_type", "Mod"),
                "pack_format": meta.get("pack_format", "PFH4"),
                "baseline": {
                    "snapshot_id": meta.get("baseline_snapshot_id", ""),
                    "created_at": baseline_manifest.get("created_at", ""),
                    "schema_fingerprint": meta.get("baseline_schema_fingerprint", ""),
                    "rpfm_version": meta.get("baseline_rpfm_version", ""),
                    "layer_count": len(baseline_manifest.get("layers", [])),
                },
                "drift": drift, "layers": layers, "changes": changes,
                "operations": operations,
                "revisions": revisions, "exports": exports,
                "preview": preview, "preview_error": preview_error,
                "export_plan": export_plan,
                "validation": validation,
                "source_types": SOURCE_TYPES,
            }
        finally:
            conn.close()

    def _export_plan(self, overlay: ProjectOverlay, preview: dict, baseline_conn: sqlite3.Connection) -> dict:
        """导出前清单：每个表走 fragment 还是 datacore、将写入的行数。"""
        by_table = {}
        for diff in preview.get("db") or []:
            by_table.setdefault(diff["table"], []).append(diff)
        tables = []
        for table, diffs in sorted(by_table.items()):
            inserts = sum(1 for d in diffs if d["status"] == "insert")
            updates = sum(1 for d in diffs if d["status"] == "update")
            deletes = sum(1 for d in diffs if d["status"] == "delete")
            base_count = baseline_conn.execute(
                "SELECT COUNT(*) FROM effective_rows WHERE table_name=?", (table,)
            ).fetchone()[0]
            mode = "datacore" if deletes else "fragment"
            if mode == "datacore":
                row_count = base_count + inserts - deletes
            else:
                row_count = inserts + updates
            tables.append({
                "table": table, "mode": mode, "row_count": row_count,
                "baseline_rows": base_count, "inserts": inserts, "updates": updates, "deletes": deletes,
                "changed_keys": [d["row_key"] for d in sorted(diffs, key=lambda x: x["row_key"])],
            })
        loc = preview.get("loc") or []
        file_changes = [
            item for item in (preview.get("files") or [])
            if item.get("operation") != "delete"
        ]
        return {
            "tables": tables,
            "loc": {"key_count": len(loc), "keys": sorted(d["key"] for d in loc)},
            "files": {
                "count": len(file_changes),
                "paths": sorted(item["path"] for item in file_changes),
                "items": [
                    {"path": item["path"], "operation": item.get("operation"), "size": item.get("size")}
                    for item in sorted(file_changes, key=lambda x: x["path"])
                ],
            },
            "warnings": preview.get("warnings") or [],
            "has_changes": bool(tables or loc or file_changes),
        }

    def _validate_project(self, overlay: ProjectOverlay, preview: dict, baseline_conn: sqlite3.Connection) -> dict:
        """工程级校验：结构、悬空引用、重复 BUA 组合、缺 loc 提示和层冲突。"""
        errors = []
        warnings = []
        infos = []
        counts = {"errors": 0, "warnings": 0, "infos": 0}
        plural = {"error": "errors", "warning": "warnings", "info": "infos"}
        buckets = {"error": errors, "warning": warnings, "info": infos}
        max_items = 200

        def add(level, code, message, **loc):
            counts[plural[level]] += 1
            bucket = buckets[level]
            if len(bucket) < max_items:
                item = {"level": level, "code": code, "message": message}
                item.update({k: v for k, v in loc.items() if v is not None})
                bucket.append(item)

        for warning in preview.get("warnings") or []:
            add("error", "change_not_applicable", warning)
        for diff in (preview.get("db") or []) + (preview.get("loc") or []):
            for conflict in diff.get("conflicts") or []:
                chain = (conflict.get("changes") or [])
                winner = chain[-1] if chain else {}
                add("info", "layer_conflict",
                    "同一字段/key 被多层修改，最终采用层 %s" % (winner.get("layer_name") or winner.get("layer_id") or "?"),
                    table=diff.get("table"), row_key=diff.get("row_key") or diff.get("key"),
                    column=conflict.get("column"))

        touched_tables = sorted({d["table"] for d in (preview.get("db") or [])})
        for table in touched_tables:
            row = baseline_conn.execute("SELECT schema_known FROM tables WHERE name=?", (table,)).fetchone()
            if not row or not row["schema_known"]:
                add("error", "schema_missing", "表 %s 没有 RPFM schema" % table, table=table)

        relations = {}
        for r in baseline_conn.execute(
            "SELECT from_table,from_column,to_table,to_column FROM relations WHERE source='rpfm_schema'"
        ):
            relations.setdefault(r["from_table"], []).append((r["from_column"], r["to_table"], r["to_column"]))
        target_cache = {}
        target_schema = {}

        def target_values(table, column):
            cache_key = (table, column)
            if cache_key in target_cache:
                return target_cache[cache_key]
            if table not in target_schema:
                row = baseline_conn.execute("SELECT schema_known FROM tables WHERE name=?", (table,)).fetchone()
                target_schema[table] = bool(row and row["schema_known"])
            if not target_schema[table]:
                target_cache[cache_key] = None
                return None
            rows, _ = overlay.effective_table(table)
            values = {
                value for item in rows.values()
                if (value := item.get(column)) is not None and value != ""
            }
            target_cache[cache_key] = values
            return values

        for diff in preview.get("db") or []:
            if diff.get("status") == "delete" or not isinstance(diff.get("final_data"), dict):
                continue
            table = diff["table"]
            data = diff["final_data"]
            fields = None if diff.get("status") == "insert" else set(diff.get("changed_fields") or [])
            for from_column, to_table, to_column in relations.get(table, []):
                if fields is not None and from_column not in fields:
                    continue
                value = data.get(from_column)
                if value is None or value == "":
                    continue
                sentinel = REFERENCE_SENTINELS.get((table, from_column))
                if sentinel and value in sentinel.get("values", set()):
                    continue
                target = target_values(to_table, to_column)
                if target is None:
                    continue
                matched = value in target
                if not matched:
                    for alt_table, alt_column in REFERENCE_ALTERNATIVES.get((table, from_column), ()):
                        alt_target = target_values(alt_table, alt_column)
                        if alt_target is not None and value in alt_target:
                            matched = True
                            break
                if not matched:
                    hint = REFERENCE_TYPE_HINTS.get((to_table, to_column))
                    if hint:
                        expected_label, alt_pair, alt_label = hint
                        alt_table, alt_column = alt_pair
                        alt_values = target_values(alt_table, alt_column)
                        if alt_values is not None and value in alt_values:
                            add("error", "reference_type_mismatch",
                                "%s.%s 的值 %s 不在 %s 中，但在 %s 中存在；目标类型不匹配" % (
                                    table, from_column, value, expected_label, alt_label),
                                table=table, row_key=diff.get("row_key"), column=from_column,
                                to_table=to_table, to_column=to_column, value=value,
                                alternative_table=alt_table, alternative_column=alt_column)
                            continue
                    add("error", "dangling_reference",
                        "%s.%s 的值 %s 在 %s.%s 中找不到" % (table, from_column, value, to_table, to_column),
                        table=table, row_key=diff.get("row_key"), column=from_column,
                        to_table=to_table, to_column=to_column, value=value)

        for diff in preview.get("db") or []:
            if diff.get("table") != "effect_bundles_to_effects_junctions":
                continue
            if diff.get("status") == "delete":
                continue
            final = diff.get("final_data") or {}
            if not str(final.get("advancement_stage") or "").strip():
                add("error", "effect_bundle_stage_missing",
                    "effect_bundles_to_effects_junctions 的 advancement_stage 为空；原版所有行都有有效阶段，空值可能导致游戏加载异常",
                    table=diff.get("table"), row_key=diff.get("row_key"),
                    column="advancement_stage")

        deleted_diffs = [
            diff for diff in (preview.get("db") or [])
            if diff.get("status") == "delete" and isinstance(diff.get("base_data"), dict)
        ]
        if deleted_diffs:
            reverse_relations = relation_rows(baseline_conn, RelationStore())
            reverse_row_cache = {}

            def find_reverse_rows(table, conditions):
                if table not in reverse_row_cache:
                    rows, _ = overlay.effective_table(table)
                    reverse_row_cache[table] = rows
                rows = reverse_row_cache[table]
                matches = []
                for row_key, data in rows.items():
                    if not isinstance(data, dict):
                        continue
                    if all(data.get(column) == value for column, value in conditions):
                        matches.append({"row_key": row_key, "data": data})
                return matches

            for diff in deleted_diffs:
                impact = incoming_references(
                    reverse_relations, diff["table"], diff["base_data"], find_reverse_rows, max_rows=10
                )
                for group in impact.get("relations") or []:
                    sample_rows = [row.get("row_key") for row in (group.get("rows") or [])]
                    add("error", "dangling_reverse_reference",
                        "删除 %s %s 后仍有 %s 行 %s.%s 引用它（关系 %s）" % (
                            diff["table"], diff.get("row_key"),
                            group.get("total", 0), group.get("from_table"),
                            ",".join(group.get("from_columns") or []),
                            group.get("id", "")),
                        table=diff["table"], row_key=diff.get("row_key"),
                        from_table=group.get("from_table"),
                        from_column=",".join(group.get("from_columns") or []),
                        to_table=group.get("to_table"),
                        to_column=",".join(group.get("to_columns") or []),
                        relation=group.get("id"), referencing_count=group.get("total", 0),
                        referencing_rows=sample_rows)

        if any(d["table"] == "building_units_allowed" for d in (preview.get("db") or [])):
            baseline_counts = {}
            for r in baseline_conn.execute(
                "SELECT json_extract(data_json,'$.building') AS building, "
                "json_extract(data_json,'$.unit') AS unit, "
                "COALESCE(json_extract(data_json,'$.faction'),'') AS faction, COUNT(*) AS n "
                "FROM effective_rows WHERE table_name='building_units_allowed' GROUP BY building, unit, faction"
            ):
                baseline_counts[(r["building"], r["unit"], r["faction"])] = r["n"]
            current, _ = overlay.effective_table("building_units_allowed")
            current_counts = {}
            current_keys = {}
            for row_key, row in current.items():
                combo = (row.get("building"), row.get("unit"), row.get("faction") or "")
                current_counts[combo] = current_counts.get(combo, 0) + 1
                current_keys.setdefault(combo, []).append(row_key)
            for combo, n in current_counts.items():
                if n > max(baseline_counts.get(combo, 0), 1):
                    add("warning", "duplicate_bua",
                        "building_units_allowed 组合重复：%s / %s / %s（%d 行）" % (combo[0], combo[1], combo[2], n),
                        table="building_units_allowed", building=combo[0], unit=combo[1],
                        faction=combo[2], rows=current_keys.get(combo, [])[:20])

        loc_meta = read_json(cfgmod.META_DIR / "relations.json", {}) or {}
        patterns_by_table = {}
        for pattern in loc_meta.get("loc_patterns") or []:
            patterns_by_table.setdefault(pattern.get("from_table"), []).append(pattern)
        loc_cache = {}

        def loc_exists(key):
            if key not in loc_cache:
                loc_cache[key] = bool(overlay.effective_loc(key).get("present"))
            return loc_cache[key]

        placeholder_re = re.compile(r"\{([A-Za-z0-9_]+)\}")

        def format_loc(template, data):
            missing = []

            def repl(m):
                name = m.group(1)
                if name not in data or data.get(name) in (None, ""):
                    missing.append(name)
                    return ""
                value = data.get(name)
                return value if isinstance(value, str) else key_text(value)

            key = placeholder_re.sub(repl, template)
            return None if missing else key

        for diff in preview.get("db") or []:
            if diff.get("status") == "delete" or not isinstance(diff.get("final_data"), dict):
                continue
            table = diff["table"]
            data = diff["final_data"]
            for pattern in patterns_by_table.get(table, []):
                from_columns = pattern.get("from_columns") or []
                if diff.get("status") == "update" and not any(
                    c in (diff.get("changed_fields") or []) for c in from_columns
                ):
                    continue
                keys = []
                for template in pattern.get("keys") or []:
                    key = format_loc(template, data)
                    if key:
                        keys.append(key)
                if not keys:
                    continue
                if pattern.get("require_all"):
                    missing = [key for key in keys if not loc_exists(key)]
                    if missing:
                        add("warning", "missing_loc",
                            "缺少 loc：%s" % "；".join(missing), table=table,
                            row_key=diff.get("row_key"), loc_keys=missing)
                elif not any(loc_exists(key) for key in keys):
                    add("warning", "missing_loc",
                        "缺少 loc：%s" % "；".join(keys), table=table,
                        row_key=diff.get("row_key"), loc_keys=keys)

        business_meta = read_json(cfgmod.META_DIR / "business_objects.json", {}) or {}
        validation_meta = read_json(cfgmod.META_DIR / "business_validation.json", {}) or {}
        objects_by_id = {
            obj.get("id"): obj for obj in (business_meta.get("objects") or [])
            if isinstance(obj, dict) and obj.get("id")
        }
        section_index_cache = {}

        def object_condition(cond: dict, data: dict) -> bool:
            column = cond.get("column")
            value = data.get(column)
            op = cond.get("op", "equals")
            if op == "equals":
                return value == cond.get("value")
            if op == "not_equals":
                return value != cond.get("value")
            if op == "in":
                return value in (cond.get("values") or [])
            if op == "not_in":
                return value not in (cond.get("values") or [])
            if op == "truthy":
                return bool(value)
            if op == "falsy":
                return not bool(value)
            if op == "non_empty":
                return value not in (None, "", [])
            if op == "empty":
                return value in (None, "", [])
            return False

        def object_matches(obj: dict, data: dict) -> bool:
            for cond in obj.get("filters") or []:
                if not object_condition(cond, data):
                    return False
            filters_any = obj.get("filters_any") or []
            if filters_any and not any(object_condition(cond, data) for cond in filters_any):
                return False
            return True

        def section_has_rows(section: dict, data: dict) -> bool:
            match = section.get("match") or {}
            source = match.get("source") or {}
            column = match.get("column")
            source_column = source.get("column")
            if source.get("kind") != "column" or not column or not source_column:
                return True
            value = data.get(source_column)
            if value is None or value == "":
                return False
            cache_key = (section.get("table"), column)
            if cache_key not in section_index_cache:
                rows, _ = overlay.effective_table(section.get("table"))
                section_index_cache[cache_key] = {
                    item.get(column) for item in rows.values()
                    if item.get(column) is not None and item.get(column) != ""
                }
            return value in section_index_cache[cache_key]

        def section_source_columns(section: dict) -> set[str]:
            source = (section.get("match") or {}).get("source") or {}
            if source.get("kind") == "column" and source.get("column"):
                return {source["column"]}
            return set()

        for object_id, rules in (validation_meta.get("objects") or {}).items():
            if not isinstance(rules, dict):
                continue
            obj = objects_by_id.get(object_id)
            if not obj:
                continue
            primary_table = obj.get("primary_table")
            if not primary_table:
                continue
            sections = {
                section.get("id"): section for section in (obj.get("sections") or [])
                if isinstance(section, dict) and section.get("id")
            }
            object_label = obj.get("name_zh") or object_id
            required_sections = [
                section_id for section_id in (rules.get("required_sections") or [])
                if section_id in sections
            ]
            any_of_groups = [
                [section_id for section_id in group if section_id in sections]
                for group in (rules.get("recommended_any_of") or [])
                if isinstance(group, list)
            ]
            any_of_groups = [group for group in any_of_groups if group]
            for diff in preview.get("db") or []:
                if (diff.get("table") != primary_table or diff.get("status") not in ("insert", "update")
                        or not isinstance(diff.get("final_data"), dict)):
                    continue
                data = diff["final_data"]
                if not object_matches(obj, data):
                    continue
                is_insert = diff.get("status") == "insert"
                row_key = diff.get("row_key") or data.get(obj.get("primary_key"))
                changed = set(diff.get("changed_fields") or [])
                for section_id in required_sections:
                    section = sections[section_id]
                    trigger_columns = set()
                    if not is_insert:
                        trigger_columns = section_source_columns(section) & changed
                        if not trigger_columns:
                            continue
                    if section_has_rows(sections[section_id], data):
                        continue
                    action = "新增" if is_insert else "更新"
                    suffix = "" if is_insert else "（修改 %s 后）" % "、".join(sorted(trigger_columns))
                    add("warning", "business_required_section",
                        "%s%s %s%s缺少必需关联区「%s」（%s）" % (
                            action, object_label, row_key, suffix,
                            section.get("name_zh") or section_id,
                            section.get("table") or ""),
                        object=object_id, table=primary_table, row_key=row_key,
                        section=section_id, section_table=section.get("table"),
                        section_name=section.get("name_zh") or section_id)
                for group in any_of_groups:
                    group_trigger = set()
                    if not is_insert:
                        for section_id in group:
                            group_trigger |= section_source_columns(sections[section_id]) & changed
                        if not group_trigger:
                            continue
                    if any(section_has_rows(sections[section_id], data) for section_id in group):
                        continue
                    names = "、".join(
                        str(sections[section_id].get("name_zh") or section_id) for section_id in group
                    )
                    action = "新增" if is_insert else "更新"
                    suffix = "" if is_insert else "（修改 %s 后）" % "、".join(sorted(group_trigger))
                    add("warning", "business_recommended_section",
                        "%s%s %s%s没有%s；可能无法通过常规战役途径出现，如为特殊对象可忽略" % (
                            action, object_label, row_key, suffix, names),
                        object=object_id, table=primary_table, row_key=row_key,
                        sections=group)

            for chain_rule in rules.get("cumulative_chains") or []:
                if not isinstance(chain_rule, dict):
                    continue
                section = sections.get(chain_rule.get("section"))
                if not section:
                    continue
                section_table = section.get("table")
                match_column = (section.get("match") or {}).get("column")
                building_column = chain_rule.get("building_column")
                level_table = chain_rule.get("level_table")
                level_key_column = chain_rule.get("level_key_column")
                chain_column = chain_rule.get("chain_column")
                upgrade_table = chain_rule.get("upgrade_table")
                upgrade_from = chain_rule.get("upgrade_from_column")
                upgrade_to = chain_rule.get("upgrade_to_column")
                if not all((section_table, match_column, building_column, level_table,
                            level_key_column, chain_column, upgrade_table, upgrade_from, upgrade_to)):
                    continue
                affected = set()
                for diff in preview.get("db") or []:
                    if diff.get("table") != section_table:
                        continue
                    for field in ("final_data", "base_data"):
                        data = diff.get(field)
                        if isinstance(data, dict):
                            value = data.get(match_column)
                            if value is not None and value != "":
                                affected.add(value)
                if not affected:
                    continue
                current_rows, _ = overlay.effective_table(section_table)
                current_by_key = {}
                for row in current_rows.values():
                    value = row.get(match_column)
                    if value is not None and value != "":
                        current_by_key.setdefault(value, []).append(row)
                baseline_by_key = {}
                for baseline_row in baseline_conn.execute(
                    "SELECT data_json FROM effective_rows WHERE table_name=?", (section_table,)
                ):
                    try:
                        row = json.loads(baseline_row["data_json"])
                    except (TypeError, ValueError, json.JSONDecodeError):
                        continue
                    value = row.get(match_column)
                    if value is not None and value != "":
                        baseline_by_key.setdefault(value, []).append(row)
                level_rows, _ = overlay.effective_table(level_table)
                level_map = {}
                for row in level_rows.values():
                    level_key = row.get(level_key_column)
                    if level_key is None or level_key == "":
                        continue
                    level_map[level_key] = row.get(chain_column)
                upgrade_rows, _ = overlay.effective_table(upgrade_table)
                upgrade_edges = []
                for row in upgrade_rows.values():
                    source_key = row.get(upgrade_from)
                    target_key = row.get(upgrade_to)
                    if source_key in (None, "") or target_key in (None, ""):
                        continue
                    if source_key in level_map and target_key in level_map:
                        upgrade_edges.append((source_key, target_key))
                group_columns = [
                    column for column in (chain_rule.get("group_columns") or [])
                    if isinstance(column, str)
                ]

                def missing_upgrades_by_group(rows: list[dict]) -> dict:
                    grouped = {}
                    for row in rows:
                        building = row.get(building_column)
                        if building not in level_map:
                            continue
                        group_key = tuple(row.get(column) for column in group_columns)
                        grouped.setdefault(group_key, set()).add(building)
                    result = {}
                    for group_key, present in grouped.items():
                        missing = {
                            (source_key, target_key)
                            for source_key, target_key in upgrade_edges
                            if source_key in present and target_key not in present
                        }
                        if missing:
                            result[group_key] = missing
                    return result

                for key in sorted(affected, key=lambda value: str(value)):
                    baseline_missing = missing_upgrades_by_group(baseline_by_key.get(key, []))
                    current_missing = missing_upgrades_by_group(current_by_key.get(key, []))
                    for group_key, missing_upgrades in sorted(
                        current_missing.items(), key=lambda item: str(item[0])
                    ):
                        new_missing = missing_upgrades - baseline_missing.get(group_key, set())
                        if not new_missing:
                            continue
                        group_text = ""
                        if group_columns:
                            group_values = [
                                "%s=%s" % (column, value if value not in (None, "") else "（空）")
                                for column, value in zip(group_columns, group_key)
                            ]
                            group_text = "（%s）" % "、".join(group_values)
                        for source_key, target_key in sorted(new_missing):
                            chain_name = level_map.get(source_key)
                            add("warning", "business_incomplete_chain",
                                "%s %s 在建筑链 %s%s 已解锁建筑 %s，但缺少升级目标 %s 的解锁行；升级后该兵种可能从招募列表消失（如为特殊解锁可忽略）" % (
                                    obj.get("name_zh") or object_id, key, chain_name, group_text,
                                    source_key, target_key),
                                object=object_id, table=section_table, row_key=key,
                                section=section.get("id"), chain=chain_name,
                                building_from=source_key, building_to=target_key,
                                missing_upgrades=[[source_key, target_key]])

        try:
            from .business import BusinessResolver
            display_resolver = BusinessResolver(baseline_conn, overlay=overlay)
        except Exception:
            display_resolver = None
        if display_resolver is not None:
            def display_columns(binding: dict) -> set[str]:
                if not isinstance(binding, dict):
                    return set()
                kind = binding.get("kind")
                cols = set()
                if kind == "column":
                    if binding.get("column"):
                        cols.add(binding.get("column"))
                elif kind == "follow":
                    relation_id = binding.get("relation") or ""
                    if "->" in relation_id:
                        left = relation_id.split("->", 1)[0]
                        if "." in left:
                            cols.add(left.rsplit(".", 1)[-1])
                elif kind == "loc":
                    for candidate in binding.get("candidates") or []:
                        template = (
                            candidate.get("template") if isinstance(candidate, dict)
                            else str(candidate)
                        )
                        if template:
                            cols.update(re.findall(r"\{(\w+)\}", str(template)))
                    if binding.get("fallback_column"):
                        cols.add(binding.get("fallback_column"))
                elif kind == "loc_related":
                    match = binding.get("match") or {}
                    if match.get("source_column"):
                        cols.add(match.get("source_column"))
                    source = match.get("source")
                    if isinstance(source, dict) and source.get("kind") == "column" and source.get("column"):
                        cols.add(source.get("column"))
                elif kind in ("computed", "aggregate"):
                    for arg in binding.get("args") or []:
                        sub = arg.get("binding") if isinstance(arg, dict) and "binding" in arg else arg
                        cols |= display_columns(sub)
                    if kind == "aggregate":
                        source = (binding.get("match") or {}).get("source")
                        if isinstance(source, dict) and source.get("kind") == "column" and source.get("column"):
                            cols.add(source.get("column"))
                if isinstance(binding.get("fallback"), dict):
                    cols |= display_columns(binding["fallback"])
                return cols

            objects_by_table = {}
            for obj in business_meta.get("objects") or []:
                if not isinstance(obj, dict):
                    continue
                primary_table = obj.get("primary_table")
                if primary_table:
                    objects_by_table.setdefault(primary_table, []).append(obj)
            for diff in preview.get("db") or []:
                if diff.get("status") not in ("insert", "update") or not isinstance(diff.get("final_data"), dict):
                    continue
                table = diff.get("table")
                data = diff["final_data"]
                changed = set(diff.get("changed_fields") or [])
                for obj in objects_by_table.get(table) or []:
                    if not object_matches(obj, data):
                        continue
                    field = next(
                        (item for item in obj.get("fields") or []
                         if item.get("id") == obj.get("display_field")),
                        None,
                    )
                    binding = field.get("binding") if isinstance(field, dict) else None
                    if not isinstance(binding, dict):
                        continue
                    if diff.get("status") == "update":
                        trigger_columns = display_columns(binding) & changed
                        if not trigger_columns:
                            continue
                    result = display_resolver.resolve_binding(
                        binding, data, diff.get("source") or {}, table, diagnostics=True)
                    value = result.get("value")
                    resolved = (
                        bool(result.get("found")) and value is not None
                        and (not isinstance(value, str) or bool(value.strip()))
                    )
                    if resolved:
                        continue
                    row_key = diff.get("row_key") or data.get(obj.get("primary_key"))
                    action = "新增" if diff.get("status") == "insert" else "更新"
                    detail = result.get("error") or "没有命中可用的显示名/loc"
                    add("warning", "business_display_name_unresolved",
                        "%s%s %s 的显示名无法解析（%s：%s）" % (
                            action, obj.get("name_zh") or obj.get("id"), row_key,
                            obj.get("display_field"), detail),
                        object=obj.get("id"), table=table, row_key=row_key,
                        field=obj.get("display_field"), binding_kind=binding.get("kind"),
                        error=result.get("error"), loc_key=result.get("loc_key"),
                        loc_keys=[c.get("key") for c in (result.get("candidates") or []) if c.get("key")])

        if any(d.get("status") == "delete" for d in preview.get("db") or []):
            add("warning", "datacore_required",
                "包含删除行的表将使用 datacore 整表替换，请在导出前清单确认影响")
        return {
            "errors": errors, "warnings": warnings, "infos": infos,
            "counts": counts,
            "truncated": any(len(buckets[k]) >= max_items and counts[plural[k]] > max_items
                             for k in buckets),
            "generated_at": now_iso(),
            "reference_sentinels": [
                {
                    "table": table,
                    "column": column,
                    "values": sorted(spec.get("values") or []),
                    "note": spec.get("note") or "",
                }
                for (table, column), spec in REFERENCE_SENTINELS.items()
            ],
        }

    # ---------- 层与改动 ----------

    def _layer(self, conn: sqlite3.Connection, layer_id: int) -> sqlite3.Row:
        row = conn.execute("SELECT * FROM layers WHERE id=?", (layer_id,)).fetchone()
        if not row:
            raise KeyError("变更层不存在：%s" % layer_id)
        return row

    def add_layer(self, project_id: str, name: str, source_type: str, source_detail: str = "",
                  author: str = "", description: str = "") -> dict:
        name = (name or "").strip()
        if not name:
            raise ProjectError("变更层名称不能为空")
        if source_type not in SOURCE_TYPES:
            raise ProjectError("不支持的改动来源类型：%s" % source_type)
        conn = self._open(project_id, readonly=False)
        try:
            max_order = conn.execute("SELECT COALESCE(MAX(sort_order),0) FROM layers").fetchone()[0] or 0
            now = now_iso()
            cur = conn.execute(
                "INSERT INTO layers(name,description,source_type,source_detail,author,created_at,enabled,sort_order) "
                "VALUES(?,?,?,?,?,?,1,?)",
                (name, description or "", source_type, source_detail or "", author or "", now, max_order + 1),
            )
            layer_id = cur.lastrowid
            self._bump_revision(conn, "layer_added", {"layer_id": layer_id, "name": name, "source_type": source_type})
            conn.commit()
            return dict(self._layer(conn, layer_id))
        finally:
            conn.close()

    def delete_project(self, project_id: str) -> dict:
        path = self._path(project_id)
        if not path.is_file():
            raise FileNotFoundError("工程不存在：%s" % project_id)
        path.unlink()
        return {"deleted": project_id}

    def snapshot_in_use(self, snapshot_id: str) -> list[str]:
        used = []
        for path in self.projects_dir.glob("*.atilaproj"):
            try:
                conn = self._open(path.stem, readonly=True)
                try:
                    meta = _meta_all(conn)
                    if meta.get("baseline_snapshot_id") == snapshot_id:
                        used.append(path.stem)
                finally:
                    conn.close()
            except Exception:
                continue
        return used

    def toggle_layer(self, project_id: str, layer_id: int, enabled: bool) -> dict:
        conn = self._open(project_id, readonly=False)
        try:
            layer = self._layer(conn, layer_id)
            if layer["reverted_at"]:
                raise ProjectError("已撤回的变更层不能重新开关")
            conn.execute(
                "UPDATE layers SET enabled=?, disabled_at=? WHERE id=?",
                (1 if enabled else 0, None if enabled else now_iso(), layer_id),
            )
            self._bump_revision(conn, "layer_toggled", {"layer_id": layer_id, "enabled": bool(enabled)})
            conn.commit()
            return dict(self._layer(conn, layer_id))
        finally:
            conn.close()

    def revert_layer(self, project_id: str, layer_id: int) -> dict:
        conn = self._open(project_id, readonly=False)
        try:
            layer = self._layer(conn, layer_id)
            if layer["reverted_at"]:
                return dict(layer)
            now = now_iso()
            conn.execute("UPDATE layers SET enabled=0, reverted_at=? WHERE id=?", (now, layer_id))
            self._bump_revision(conn, "layer_reverted", {"layer_id": layer_id})
            conn.commit()
            return dict(self._layer(conn, layer_id))
        finally:
            conn.close()

    def remove_change(self, project_id: str, change_id: int) -> dict:
        conn = self._open(project_id, readonly=False)
        try:
            row = conn.execute("SELECT * FROM changes WHERE id=?", (int(change_id),)).fetchone()
            if not row:
                raise ProjectError("找不到改动：%s" % change_id)
            operation_id = row["operation_id"]
            conn.execute("DELETE FROM changes WHERE id=?", (int(change_id),))
            removed_operation = False
            if operation_id:
                remaining = conn.execute(
                    "SELECT COUNT(*) FROM changes WHERE operation_id=?", (operation_id,)
                ).fetchone()[0]
                remaining += conn.execute(
                    "SELECT COUNT(*) FROM file_changes WHERE operation_id=?", (operation_id,)
                ).fetchone()[0]
                if remaining == 0:
                    conn.execute("DELETE FROM operations WHERE id=?", (operation_id,))
                    removed_operation = True
            revision = self._bump_revision(conn, "change_removed", {
                "change_id": int(change_id), "layer_id": row["layer_id"],
                "operation_id": operation_id, "table_name": row["table_name"],
                "row_key": row["row_key"], "column_name": row["column_name"],
                "removed_operation": removed_operation,
            })
            conn.commit()
            return {
                "change_id": int(change_id), "operation_id": operation_id,
                "removed_operation": removed_operation, "revision": revision,
            }
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def remove_operation(self, project_id: str, operation_id: int) -> dict:
        conn = self._open(project_id, readonly=False)
        try:
            operation_id = int(operation_id)
            op = conn.execute(
                "SELECT * FROM operations WHERE id=?", (operation_id,)
            ).fetchone()
            if not op:
                raise ProjectError("找不到操作：%s" % operation_id)
            change_count = conn.execute(
                "DELETE FROM changes WHERE operation_id=?", (operation_id,)
            ).rowcount
            file_count = conn.execute(
                "DELETE FROM file_changes WHERE operation_id=?", (operation_id,)
            ).rowcount
            conn.execute("DELETE FROM operations WHERE id=?", (operation_id,))
            revision = self._bump_revision(conn, "operation_removed", {
                "operation_id": operation_id, "layer_id": op["layer_id"],
                "name": op["name"] or "", "change_count": change_count,
                "file_count": file_count,
            })
            conn.commit()
            return {
                "operation_id": operation_id, "earlier_change_count": change_count,
                "file_count": file_count, "revision": revision,
            }
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _coerce(self, field_type: str, value):
        if value is None:
            return None
        if not isinstance(field_type, str):
            return value
        t = field_type or ""
        if "Boolean" in t:
            if isinstance(value, bool):
                return value
            if isinstance(value, (int, float)) and value in (0, 1):
                return bool(value)
            if isinstance(value, str):
                v = value.strip().lower()
                if v in ("true", "1", "yes", "on"):
                    return True
                if v in ("false", "0", "no", "off", ""):
                    return False
            raise ProjectError("无法转换为 Boolean：%r" % (value,))
        if re.search(r"(^|Optional)(I8|I16|I32|I64|U8|U16|U32|U64)$", t) or t in (
            "I8", "I16", "I32", "I64", "U8", "U16", "U32", "U64"
        ):
            if isinstance(value, bool):
                raise ProjectError("整数字段不接受布尔值")
            try:
                return int(value)
            except (TypeError, ValueError):
                raise ProjectError("无法转换为整数：%r" % (value,))
        if t in ("F32", "F64") or t.endswith("F32") or t.endswith("F64"):
            if isinstance(value, bool):
                raise ProjectError("小数字段不接受布尔值")
            try:
                return float(value)
            except (TypeError, ValueError):
                raise ProjectError("无法转换为小数：%r" % (value,))
        if isinstance(value, str):
            return value
        if value is None:
            return None
        return str(value)

    def _table_info(self, baseline_conn: sqlite3.Connection, table: str) -> dict:
        row = baseline_conn.execute(
            "SELECT name,schema_known,definition_json,key_columns_json,key_kind FROM tables WHERE name=?",
            (table,),
        ).fetchone()
        if not row:
            raise ProjectError("基线快照中找不到表：%s" % table)
        if not row["schema_known"]:
            raise ProjectError("表 %s 没有 RPFM schema，不能编辑或导出" % table)
        try:
            definition = json.loads(row["definition_json"] or "{}")
        except Exception:
            definition = {}
        keys = []
        try:
            keys = json.loads(row["key_columns_json"] or "[]")
        except Exception:
            keys = []
        cols = {c["name"]: c for c in definition.get("columns", []) if c.get("name")}
        return {"definition": definition, "columns": cols, "key_columns": keys, "key_kind": row["key_kind"]}

    def _max_int_field(self, baseline_conn: sqlite3.Connection, project_conn: sqlite3.Connection,
                       table: str, field: str) -> int:
        """扫基线和工程所有层（含关闭/撤回层）中某整数列的最大值，用来分配不冲突的 key。"""
        max_value = 0
        for row in baseline_conn.execute(
            "SELECT data_json FROM effective_rows WHERE table_name=?", (table,)
        ):
            try:
                value = json.loads(row["data_json"]).get(field)
                if value is not None:
                    max_value = max(max_value, int(value))
            except (TypeError, ValueError, json.JSONDecodeError, AttributeError):
                continue
        for ch in project_conn.execute(
            "SELECT operation,column_name,new_value_json FROM changes WHERE kind='db' AND table_name=?",
            (table,),
        ):
            try:
                value = json.loads(ch["new_value_json"])
            except (TypeError, ValueError, json.JSONDecodeError):
                continue
            if ch["operation"] == "insert":
                value = value.get(field) if isinstance(value, dict) else None
            elif ch["operation"] == "update" and ch["column_name"] == field:
                pass
            else:
                continue
            try:
                if value is not None:
                    max_value = max(max_value, int(value))
            except (TypeError, ValueError):
                continue
        return max_value

    def apply_business_operation(self, project_id: str, operation: str, params: dict) -> dict:
        params = params if isinstance(params, dict) else {}
        if operation == "batch_unlock_units":
            return self._business_batch_unlock_units(project_id, params)
        if operation == "clone_unit":
            return self._business_clone_unit(project_id, params)
        if operation == "batch_unit_abilities":
            return self._business_unit_abilities(project_id, params)
        if operation == "batch_set_turns":
            return self._business_batch_set_turns(project_id, params)
        raise ProjectError("不支持的业务操作：%s" % operation)

    def _business_batch_unlock_units(self, project_id: str, params: dict) -> dict:
        def key_list(value):
            if isinstance(value, str):
                parts = re.split(r"[\s,;]+", value)
            elif isinstance(value, (list, tuple)):
                parts = [str(x) for x in value]
            else:
                parts = []
            return list(dict.fromkeys(x.strip() for x in parts if x and x.strip()))

        units = key_list(params.get("units"))
        explicit_levels = key_list(params.get("building_levels"))
        chains = key_list(params.get("building_chains"))
        if not units:
            raise ProjectError("请提供至少一个兵种 key")
        if not explicit_levels and not chains:
            raise ProjectError("请提供建筑等级 key 或建筑链 key")
        faction = str(params.get("faction") or "").strip()
        conditions = str(params.get("conditions") or "")
        try:
            xp = int(params.get("XP", params.get("xp", 0)) or 0)
        except (TypeError, ValueError):
            raise ProjectError("XP 必须是整数")
        enabled = params.get("enabled", False)
        if isinstance(enabled, str):
            enabled = enabled.strip().lower() in ("1", "true", "yes", "on")
        enabled = bool(enabled)

        conn = self._open(project_id, readonly=False)
        baseline_conn = None
        try:
            meta = _meta_all(conn)
            baseline_conn = self._baseline_conn(meta)
            if baseline_conn is None:
                raise ProjectError("基线快照不可用，不能执行业务操作")
            baseline_conn.row_factory = sqlite3.Row
            for table in ("building_units_allowed", "main_units", "building_levels", "building_chains"):
                self._table_info(baseline_conn, table)
            bua_info = self._table_info(baseline_conn, "building_units_allowed")
            overlay = ProjectOverlay(project_id, conn, baseline_conn)
            main_rows, main_warnings = overlay.effective_table("main_units")
            level_rows, level_warnings = overlay.effective_table("building_levels")
            chain_rows, chain_warnings = overlay.effective_table("building_chains")
            bua_rows, bua_warnings = overlay.effective_table("building_units_allowed")
            missing_units = [u for u in units if u not in main_rows]
            if missing_units:
                raise ProjectError("兵种不存在：%s" % ", ".join(missing_units[:20]))
            missing_chains = [c for c in chains if c not in chain_rows]
            if missing_chains:
                raise ProjectError("建筑链不存在：%s" % ", ".join(missing_chains[:20]))
            resolved_levels = list(explicit_levels)
            for chain in chains:
                for row_key, row in level_rows.items():
                    if row.get("chain") == chain:
                        resolved_levels.append(row_key)
            resolved_levels = list(dict.fromkeys(resolved_levels))
            if not resolved_levels:
                raise ProjectError("建筑链没有可用等级，也没有提供建筑等级 key")
            missing_levels = [x for x in resolved_levels if x not in level_rows]
            if missing_levels:
                raise ProjectError("建筑等级不存在：%s" % ", ".join(missing_levels[:20]))

            existing = {
                (str(row.get("building") or ""), str(row.get("unit") or ""), str(row.get("faction") or ""))
                for row in bua_rows.values()
            }
            pairs = []
            skipped = 0
            for level in resolved_levels:
                for unit in units:
                    marker = (level, unit, faction)
                    if marker in existing:
                        skipped += 1
                        continue
                    existing.add(marker)
                    pairs.append((level, unit))
            if not pairs:
                raise ProjectError("所有建筑等级/兵种/派系组合都已存在，没有新增 BUA 行")
            if len(pairs) > 5000:
                raise ProjectError("一次业务操作最多插入 5000 行，当前将插入 %d 行，请分批执行" % len(pairs))

            max_key = self._max_int_field(baseline_conn, conn, "building_units_allowed", "key")
            next_key = max(max_key + 1, 1000000000)
            changes = []
            for level, unit in pairs:
                wanted = {
                    "building": level, "unit": unit, "XP": xp, "conditions": conditions,
                    "key": next_key, "faction": faction, "enabled": enabled,
                }
                values = {}
                for col, coldef in bua_info["columns"].items():
                    if col in wanted:
                        values[col] = wanted[col]
                    elif coldef.get("default_value") is not None:
                        values[col] = self._coerce(coldef.get("field_type"), coldef.get("default_value"))
                    else:
                        ftype = coldef.get("field_type") or ""
                        if "Boolean" in ftype:
                            values[col] = False
                        elif ftype in ("F32", "F64"):
                            values[col] = 0.0
                        elif re.search(r"(^|Optional)(I8|I16|I32|I64|U8|U16|U32|U64)$", ftype):
                            values[col] = 0
                        else:
                            values[col] = ""
                changes.append({
                    "kind": "db", "operation": "insert", "table_name": "building_units_allowed",
                    "values": values,
                })
                next_key += 1

            layer_name = str(params.get("layer_name") or "").strip()
            if not layer_name:
                layer_name = "批量解锁：%d 个兵种 → %d 个建筑等级" % (len(units), len(resolved_levels))
            author = str(params.get("author") or "工作台业务操作")
            source_detail = (
                "batch_unlock_units; units=%d; building_levels=%d; chains=%s; faction=%s; "
                "XP=%d; conditions=%s; enabled=%s; skipped_existing=%d"
                % (len(units), len(resolved_levels), ",".join(chains) or "-", faction or "-",
                   xp, conditions or "-", "true" if enabled else "false", skipped)
            )
            description = str(params.get("description") or (
                "批量解锁兵种到建筑：插入 %d 行 building_units_allowed，跳过 %d 个已存在组合。" % (len(changes), skipped)
            ))
            max_order = conn.execute("SELECT COALESCE(MAX(sort_order),0) FROM layers").fetchone()[0] or 0
            now = now_iso()
            cur = conn.execute(
                "INSERT INTO layers(name,description,source_type,source_detail,author,created_at,enabled,sort_order) "
                "VALUES(?,?,?,?,?,?,1,?)",
                (layer_name, description, "business_operation", source_detail, author, now, max_order + 1),
            )
            layer_id = cur.lastrowid
            operation_id = self._create_operation(
                conn, layer_id, "business_operation", layer_name, "business_operation",
                source_detail,
                {"operation": "batch_unlock_units", "layer_name": layer_name},
                str(params.get("note") or ""),
            )
            added = self._apply_changes_to_layer(
                conn, baseline_conn, project_id, layer_id, changes, operation_id=operation_id)
            revision = self._bump_revision(conn, "business_operation", {
                "operation": "batch_unlock_units", "layer_id": layer_id, "operation_id": operation_id,
                "inserted": len(added), "skipped_existing": skipped,
                "note": str(params.get("note") or ""),
                "params": {
                    "units": units, "building_levels": resolved_levels,
                    "building_chains": chains, "faction": faction, "XP": xp,
                    "conditions": conditions, "enabled": enabled,
                },
            })
            conn.commit()
            return {
                "operation": "batch_unlock_units", "layer_id": layer_id,
                "layer": dict(self._layer(conn, layer_id)), "inserted": len(added),
                "skipped_existing": skipped, "revision": revision,
                "warnings": main_warnings + level_warnings + chain_warnings + bua_warnings,
            }
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
            if baseline_conn:
                baseline_conn.close()

    def _business_clone_unit(self, project_id: str, params: dict) -> dict:
        source_unit = str(params.get("source_unit") or "").strip()
        new_unit = str(params.get("new_unit") or "").strip()
        new_land = str(params.get("new_land_unit") or "").strip() or new_unit
        if not source_unit or not new_unit:
            raise ProjectError("克隆兵种需要 source_unit 和 new_unit")
        conn = self._open(project_id, readonly=False)
        baseline_conn = None
        try:
            meta = _meta_all(conn)
            baseline_conn = self._baseline_conn(meta)
            if baseline_conn is None:
                raise ProjectError("基线快照不可用，不能执行克隆兵种")
            baseline_conn.row_factory = sqlite3.Row
            core_tables = (
                "main_units", "land_units", "unit_variants",
                "land_units_to_unit_abilites_junctions", "units_to_groupings_military_permissions",
                "building_units_allowed", "units_custom_battle_permissions",
                "commander_unit_permissions", "units_to_exclusive_faction_permissions",
                "unit_required_technology_junctions",
            )
            for table in core_tables:
                self._table_info(baseline_conn, table)
            overlay = ProjectOverlay(project_id, conn, baseline_conn)
            warnings = []
            main_rows, w = overlay.effective_table("main_units")
            warnings.extend(w)
            if source_unit not in main_rows:
                raise ProjectError("源兵种不存在：%s" % source_unit)
            if new_unit in main_rows:
                raise ProjectError("目标兵种 key 已存在：%s" % new_unit)
            src_main = dict(main_rows[source_unit])
            src_land_key = str(src_main.get("land_unit") or "")
            if not src_land_key:
                raise ProjectError("源兵种没有 land_unit：%s" % source_unit)
            land_rows, w = overlay.effective_table("land_units")
            warnings.extend(w)
            if src_land_key not in land_rows:
                raise ProjectError("源兵种的 land_unit 不存在：%s" % src_land_key)
            if new_land in land_rows:
                raise ProjectError("目标陆地单位 key 已存在：%s" % new_land)
            src_land = dict(land_rows[src_land_key])

            display_name = str(params.get("display_name") or "").strip()
            if not display_name:
                for key in (
                    "land_units_onscreen_name_%s" % src_land_key,
                    "land_units_onscreen_name_%s" % source_unit,
                ):
                    loc = overlay.effective_loc(key)
                    if loc.get("present") and loc.get("text"):
                        display_name = str(loc["text"])
                        break
                if not display_name:
                    raise ProjectError("源兵种没有可用的显示名 loc；请填写 display_name")
            loc_keys = list(dict.fromkeys([
                "land_units_onscreen_name_%s" % new_unit,
                "land_units_onscreen_name_%s" % new_land,
            ]))
            for key in loc_keys:
                if overlay.effective_loc(key).get("present"):
                    raise ProjectError("目标 loc key 已存在：%s" % key)

            next_unique = max(
                self._max_int_field(baseline_conn, conn, "main_units", "unique_index") + 1, 15200
            )
            changes = []
            counts = {}
            main_row = dict(src_main)
            main_row.update({"unit": new_unit, "land_unit": new_land, "unique_index": next_unique})
            changes.append({"kind": "db", "operation": "insert", "table_name": "main_units", "values": main_row})
            counts["main_units"] = 1
            land_row = dict(src_land)
            land_row["key"] = new_land
            changes.append({"kind": "db", "operation": "insert", "table_name": "land_units", "values": land_row})
            counts["land_units"] = 1

            variant_rows, w = overlay.effective_table("unit_variants")
            warnings.extend(w)
            src_unit_variants = [
                row for row in variant_rows.values() if str(row.get("unit") or "") == source_unit
            ]
            src_land_variants = [
                row for row in variant_rows.values() if str(row.get("unit") or "") == src_land_key
            ]
            target_variants = []
            if new_unit == new_land:
                templates = src_land_variants or src_unit_variants
                target_variants = [(new_unit, templates)]
                if not templates:
                    warnings.append("源兵种没有 unit_variants 行")
            else:
                templates = src_unit_variants or src_land_variants
                target_variants.append((new_unit, templates))
                if not templates:
                    warnings.append("源兵种没有可供 %s 使用的 unit_variants 行" % new_unit)
                templates = src_land_variants or src_unit_variants
                target_variants.append((new_land, templates))
                if not templates:
                    warnings.append("源兵种没有可供 %s 使用的 unit_variants 行" % new_land)
            seen_variants = set()
            variant_count = 0
            for target_key, templates in target_variants:
                for row in templates:
                    item = dict(row)
                    item["unit"] = target_key
                    item["name"] = target_key
                    marker = (item.get("faction"), item.get("unit"))
                    if marker in seen_variants:
                        continue
                    seen_variants.add(marker)
                    changes.append({
                        "kind": "db", "operation": "insert", "table_name": "unit_variants", "values": item,
                    })
                    variant_count += 1
            counts["unit_variants"] = variant_count

            def copy_rows(table, filter_fn, mutate_fn):
                rows, w2 = overlay.effective_table(table)
                warnings.extend(w2)
                n = 0
                for row in rows.values():
                    if not filter_fn(row):
                        continue
                    item = dict(row)
                    mutate_fn(item)
                    changes.append({"kind": "db", "operation": "insert", "table_name": table, "values": item})
                    n += 1
                counts[table] = n

            copy_rows(
                "land_units_to_unit_abilites_junctions",
                lambda r: str(r.get("land_unit") or "") == src_land_key,
                lambda r: r.__setitem__("land_unit", new_land),
            )
            copy_rows(
                "units_to_groupings_military_permissions",
                lambda r: str(r.get("unit") or "") == source_unit,
                lambda r: r.__setitem__("unit", new_unit),
            )
            next_bua = max(
                self._max_int_field(baseline_conn, conn, "building_units_allowed", "key") + 1,
                1000000000,
            )

            def mutate_bua(row):
                nonlocal next_bua
                row["unit"] = new_unit
                row["key"] = next_bua
                next_bua += 1

            copy_rows(
                "building_units_allowed",
                lambda r: str(r.get("unit") or "") == source_unit,
                mutate_bua,
            )
            copy_rows(
                "units_custom_battle_permissions",
                lambda r: str(r.get("unit") or "") == source_unit,
                lambda r: r.__setitem__("unit", new_unit),
            )
            copy_rows(
                "commander_unit_permissions",
                lambda r: str(r.get("unit_key") or "") == source_unit,
                lambda r: r.__setitem__("unit_key", new_unit),
            )
            copy_rows(
                "units_to_exclusive_faction_permissions",
                lambda r: str(r.get("key") or "") == source_unit,
                lambda r: r.__setitem__("key", new_unit),
            )
            copy_rows(
                "unit_required_technology_junctions",
                lambda r: str(r.get("unit_key") or "") == source_unit,
                lambda r: r.__setitem__("unit_key", new_unit),
            )
            for key in loc_keys:
                changes.append({"kind": "loc", "operation": "insert", "key": key, "new_text": display_name})
            if len(changes) > 5000:
                raise ProjectError("克隆兵种一次最多写入 5000 条改动，当前 %d 条" % len(changes))

            layer_name = str(params.get("layer_name") or "").strip() or "克隆兵种：%s → %s" % (
                source_unit, new_unit
            )
            author = str(params.get("author") or "工作台业务操作")
            counts_text = ", ".join("%s=%d" % (k, v) for k, v in counts.items() if v)
            source_detail = (
                "clone_unit; source_unit=%s; new_unit=%s; new_land_unit=%s; loc_keys=%d; rows=%d; %s"
                % (source_unit, new_unit, new_land, len(loc_keys), len(changes), counts_text)
            )
            description = str(params.get("description") or (
                "克隆兵种核心定义：插入 %d 条改动（%s），显示名 key %d 个。科技升级、叛军、AI 编组等关联表未复制。"
                % (len(changes), counts_text, len(loc_keys))
            ))
            max_order = conn.execute("SELECT COALESCE(MAX(sort_order),0) FROM layers").fetchone()[0] or 0
            now = now_iso()
            cur = conn.execute(
                "INSERT INTO layers(name,description,source_type,source_detail,author,created_at,enabled,sort_order) "
                "VALUES(?,?,?,?,?,?,1,?)",
                (layer_name, description, "business_operation", source_detail, author, now, max_order + 1),
            )
            layer_id = cur.lastrowid
            operation_id = self._create_operation(
                conn, layer_id, "business_operation", layer_name, "business_operation",
                source_detail,
                {"operation": "clone_unit", "layer_name": layer_name},
                str(params.get("note") or ""),
            )
            added = self._apply_changes_to_layer(
                conn, baseline_conn, project_id, layer_id, changes, operation_id=operation_id)
            revision = self._bump_revision(conn, "business_operation", {
                "operation": "clone_unit", "layer_id": layer_id, "operation_id": operation_id,
                "inserted": len(added),
                "table_counts": counts, "loc_keys": loc_keys, "warnings": warnings,
                "note": str(params.get("note") or ""),
                "params": {
                    "source_unit": source_unit, "new_unit": new_unit,
                    "new_land_unit": new_land, "display_name": display_name,
                },
            })
            conn.commit()
            return {
                "operation": "clone_unit", "layer_id": layer_id,
                "layer": dict(self._layer(conn, layer_id)), "inserted": len(added),
                "table_counts": counts, "loc_keys": loc_keys, "revision": revision,
                "new_unit": new_unit, "new_land_unit": new_land, "warnings": warnings,
            }
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
            if baseline_conn:
                baseline_conn.close()

    def _business_unit_abilities(self, project_id: str, params: dict) -> dict:
        def key_list(value):
            if isinstance(value, str):
                raw = [value]
            elif isinstance(value, (list, tuple)):
                raw = [str(item) for item in value]
            else:
                raw = []
            out = []
            seen = set()
            for item in raw:
                for part in re.split(r"[\s,;]+", item):
                    part = part.strip()
                    if part and part not in seen:
                        seen.add(part)
                        out.append(part)
            return out

        units = key_list(params.get("units"))
        abilities = key_list(params.get("abilities"))
        mode = str(params.get("mode") or "add").strip().lower()
        if mode not in ("add", "remove"):
            raise ProjectError("兵种技能操作模式只能是 add 或 remove")
        if not units:
            raise ProjectError("请指定至少一个兵种 key")
        if not abilities:
            raise ProjectError("请指定至少一个兵种技能 key")
        conn = self._open(project_id, readonly=False)
        baseline_conn = None
        try:
            meta = _meta_all(conn)
            baseline_conn = self._baseline_conn(meta)
            if baseline_conn is None:
                raise ProjectError("基线快照不可用，不能执行兵种技能操作")
            baseline_conn.row_factory = sqlite3.Row
            for table in (
                "main_units", "land_units", "unit_abilities",
                "land_units_to_unit_abilites_junctions",
            ):
                self._table_info(baseline_conn, table)
            overlay = ProjectOverlay(project_id, conn, baseline_conn)
            main_rows, _ = overlay.effective_table("main_units")
            land_rows, _ = overlay.effective_table("land_units")
            ability_rows, _ = overlay.effective_table("unit_abilities")
            junction_rows, _ = overlay.effective_table("land_units_to_unit_abilites_junctions")

            unit_lands = {}
            for unit in units:
                main_row = main_rows.get(unit)
                if not main_row:
                    raise ProjectError("兵种不存在：%s" % unit)
                land_key = str(main_row.get("land_unit") or "")
                if not land_key or land_key not in land_rows:
                    raise ProjectError("兵种 %s 的 land_unit 不存在：%s" % (unit, land_key))
                unit_lands[unit] = land_key
            for ability in abilities:
                if ability not in ability_rows:
                    raise ProjectError("兵种技能不存在：%s" % ability)

            pairs = []
            seen_pairs = set()
            for unit in units:
                land_key = unit_lands[unit]
                for ability in abilities:
                    pair = (ability, land_key)
                    if pair not in seen_pairs:
                        seen_pairs.add(pair)
                        pairs.append(pair)
            if len(pairs) > 5000:
                raise ProjectError("一次最多写入 5000 条兵种技能连接，当前将写入 %d 条" % len(pairs))

            existing_index = {}
            for row_key, row in junction_rows.items():
                ability = str(row.get("ability") or "")
                land_key = str(row.get("land_unit") or "")
                if ability and land_key:
                    existing_index[(ability, land_key)] = row_key

            changes = []
            skipped = 0
            inserted = 0
            deleted = 0
            if mode == "add":
                for ability, land_key in pairs:
                    if (ability, land_key) in existing_index:
                        skipped += 1
                        continue
                    changes.append({
                        "kind": "db", "operation": "insert",
                        "table_name": "land_units_to_unit_abilites_junctions",
                        "values": {"ability": ability, "land_unit": land_key},
                    })
                    inserted += 1
                if not changes:
                    raise ProjectError("所有目标兵种已经拥有所选技能，没有需要添加的连接")
            else:
                for ability, land_key in pairs:
                    row_key = existing_index.get((ability, land_key))
                    if not row_key:
                        skipped += 1
                        continue
                    changes.append({
                        "kind": "db", "operation": "delete",
                        "table_name": "land_units_to_unit_abilites_junctions",
                        "row_key": row_key,
                    })
                    deleted += 1
                if not changes:
                    raise ProjectError("目标兵种没有所选技能连接，没有需要移除的行")

            action_label = "移除" if mode == "remove" else "添加"
            layer_name = str(params.get("layer_name") or "").strip() or (
                "兵种技能%s：%d 个兵种 / %d 个技能" % (action_label, len(units), len(abilities))
            )
            author = str(params.get("author") or "工作台业务操作")
            land_units = []
            for unit in units:
                if unit_lands[unit] not in land_units:
                    land_units.append(unit_lands[unit])
            source_detail = (
                "batch_unit_abilities; mode=%s; units=%s; abilities=%s; land_units=%d; "
                "inserted=%d; deleted=%d; skipped=%d"
                % (mode, ",".join(units), ",".join(abilities), len(land_units), inserted, deleted, skipped)
            )
            description = str(params.get("description") or (
                "为 %d 个兵种（%d 个陆地单位）%s %d 个兵种技能：插入 %d、删除 %d、跳过 %d。"
                "技能连接挂在 land_unit 上，共用同一陆地单位的兵种会共享结果。"
                % (len(units), len(land_units), action_label, len(abilities), inserted, deleted, skipped)
            ))
            max_order = conn.execute("SELECT COALESCE(MAX(sort_order),0) FROM layers").fetchone()[0] or 0
            now = now_iso()
            cur = conn.execute(
                "INSERT INTO layers(name,description,source_type,source_detail,author,created_at,enabled,sort_order) "
                "VALUES(?,?,?,?,?,?,1,?)",
                (layer_name, description, "business_operation", source_detail, author, now, max_order + 1),
            )
            layer_id = cur.lastrowid
            operation_id = self._create_operation(
                conn, layer_id, "business_operation", layer_name, "business_operation",
                source_detail,
                {"operation": "batch_unit_abilities", "layer_name": layer_name},
                str(params.get("note") or ""),
            )
            added = self._apply_changes_to_layer(
                conn, baseline_conn, project_id, layer_id, changes, operation_id=operation_id)
            revision = self._bump_revision(conn, "business_operation", {
                "operation": "batch_unit_abilities", "layer_id": layer_id, "operation_id": operation_id,
                "inserted": inserted, "deleted": deleted, "skipped": skipped,
                "note": str(params.get("note") or ""),
                "params": {
                    "units": units, "abilities": abilities, "mode": mode,
                    "land_units": land_units,
                },
            })
            conn.commit()
            return {
                "operation": "batch_unit_abilities", "layer_id": layer_id,
                "layer": dict(self._layer(conn, layer_id)), "inserted": inserted,
                "deleted": deleted, "skipped": skipped, "revision": revision,
                "units": units, "abilities": abilities, "mode": mode,
            }
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
            if baseline_conn:
                baseline_conn.close()

    def _business_batch_set_turns(self, project_id: str, params: dict) -> dict:
        def key_list(value):
            if isinstance(value, str):
                raw = [value]
            elif isinstance(value, (list, tuple)):
                raw = [str(item) for item in value]
            else:
                raw = []
            out = []
            seen = set()
            for item in raw:
                for part in re.split(r"[\s,;]+", item):
                    part = part.strip()
                    if part and part not in seen:
                        seen.add(part)
                        out.append(part)
            return out

        turn_type = str(params.get("type") or params.get("object_type") or "unit").strip().lower()
        if turn_type in ("building", "buildings", "building_level", "building_levels"):
            turn_type = "building"
            table = "building_levels"
            key_column = "level_name"
            label = "建筑等级"
        elif turn_type in ("unit", "units"):
            turn_type = "unit"
            table = "main_units"
            key_column = "unit"
            label = "兵种"
        else:
            raise ProjectError("批量回合只支持 unit 或 building，收到：%s" % turn_type)
        keys = key_list(params.get("keys") or params.get("objects") or params.get("units") or [])
        if not keys:
            raise ProjectError("请至少选择一个%s" % label)
        if len(keys) > 5000:
            raise ProjectError("一次最多修改 5000 个%s，当前传入 %d 个" % (label, len(keys)))
        try:
            turns = int(params.get("turns"))
        except (TypeError, ValueError):
            raise ProjectError("目标回合数必须是整数")
        if turns < 0 or turns > 99999:
            raise ProjectError("目标回合数必须在 0 到 99999 之间")

        conn = self._open(project_id, readonly=False)
        baseline_conn = None
        try:
            meta = _meta_all(conn)
            baseline_conn = self._baseline_conn(meta)
            if baseline_conn is None:
                raise ProjectError("工程基线不可用，无法执行批量回合修改")
            baseline_conn.row_factory = sqlite3.Row
            info = self._table_info(baseline_conn, table)
            if "create_time" not in info["columns"]:
                raise ProjectError("表 %s 没有 create_time 列" % table)
            overlay = ProjectOverlay(project_id, conn, baseline_conn)
            rows, _ = overlay.effective_table(table)
            changes = []
            skipped = 0
            missing = []
            for key in keys:
                row = rows.get(key)
                if not row:
                    missing.append(key)
                    continue
                current = row.get("create_time")
                if current == turns:
                    skipped += 1
                    continue
                changes.append({
                    "kind": "db", "operation": "update",
                    "table_name": table, "row_key": key,
                    "column": "create_time", "new_value": turns,
                })
            if missing:
                raise ProjectError(
                    "%s不存在：%s%s" % (
                        label, "、".join(missing[:10]),
                        " 等 %d 个" % len(missing) if len(missing) > 10 else "",
                    )
                )
            if not changes:
                raise ProjectError("所选%s的回合数已经是 %d，没有需要修改的行" % (label, turns))

            layer_name = str(params.get("layer_name") or "").strip() or (
                "批量修改回合：%s %d 个 → %d 回合" % (label, len(keys), turns)
            )
            author = str(params.get("author") or "工作台业务操作")
            source_detail = (
                "batch_set_turns; type=%s; turns=%d; keys=%d; skipped=%d"
                % (turn_type, turns, len(keys), skipped)
            )
            description = str(params.get("description") or (
                "修改 %d 个%s的 create_time 为 %d 回合：更新 %d，跳过已是该值的 %d。"
                % (len(keys), label, turns, len(changes), skipped)
            ))
            max_order = conn.execute("SELECT COALESCE(MAX(sort_order),0) FROM layers").fetchone()[0] or 0
            now = now_iso()
            cur = conn.execute(
                "INSERT INTO layers(name,description,source_type,source_detail,author,created_at,enabled,sort_order) "
                "VALUES(?,?,?,?,?,?,1,?)",
                (layer_name, description, "business_operation", source_detail, author, now, max_order + 1),
            )
            layer_id = cur.lastrowid
            operation_id = self._create_operation(
                conn, layer_id, "business_operation", layer_name, "business_operation",
                source_detail,
                {"operation": "batch_set_turns", "type": turn_type, "layer_name": layer_name},
                str(params.get("note") or ""),
            )
            added = self._apply_changes_to_layer(
                conn, baseline_conn, project_id, layer_id, changes, operation_id=operation_id)
            revision = self._bump_revision(conn, "business_operation", {
                "operation": "batch_set_turns", "type": turn_type, "layer_id": layer_id,
                "operation_id": operation_id, "turns": turns,
                "updated": len(added), "skipped": skipped,
                "note": str(params.get("note") or ""),
                "params": {"keys": keys, "turns": turns, "type": turn_type},
            })
            conn.commit()
            return {
                "operation": "batch_set_turns", "type": turn_type,
                "layer_id": layer_id, "layer": dict(self._layer(conn, layer_id)),
                "updated": len(added), "skipped": skipped, "turns": turns,
                "keys": keys, "revision": revision,
            }
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
            if baseline_conn:
                baseline_conn.close()

    def _create_operation(self, conn: sqlite3.Connection, layer_id: int, kind: str, name: str,
                          source_type: str = "manual", source_detail: str = "",
                          target: dict | None = None, note: str = "") -> int:
        cur = conn.execute(
            "INSERT INTO operations(layer_id,kind,name,source_type,source_detail,target_json,note,created_at) "
            "VALUES(?,?,?,?,?,?,?,?)",
            (
                layer_id, kind or "manual_changes", name or "手动改动",
                source_type or "manual", source_detail or "",
                compact_json(target or {}), str(note or "").strip(), now_iso(),
            ),
        )
        return cur.lastrowid

    def add_changes(self, project_id: str, layer_id: int, changes: list[dict],
                    operation: dict | None = None) -> dict:
        if not isinstance(changes, list) or not changes:
            raise ProjectError("没有提供改动")
        conn = self._open(project_id, readonly=False)
        baseline_conn = None
        try:
            meta = _meta_all(conn)
            baseline_conn = self._baseline_conn(meta)
            if baseline_conn is None:
                raise ProjectError("基线快照不可用，不能添加改动")
            baseline_conn.row_factory = sqlite3.Row
            layer = self._layer(conn, layer_id)
            if layer["reverted_at"]:
                raise ProjectError("该变更层已撤回，不能继续添加改动")
            if not layer["enabled"]:
                raise ProjectError("请先启用该变更层再添加改动")
            operation = operation if isinstance(operation, dict) else {}
            operation_id = self._create_operation(
                conn, layer_id,
                str(operation.get("kind") or "manual_changes"),
                str(operation.get("name") or "手动改动"),
                str(operation.get("source_type") or layer["source_type"] or "manual"),
                str(operation.get("source_detail") or layer["source_detail"] or ""),
                operation.get("target") if isinstance(operation.get("target"), dict) else {},
                str(operation.get("note") or ""),
            )
            added = self._apply_changes_to_layer(
                conn, baseline_conn, project_id, layer_id, changes, operation_id=operation_id)
            self._bump_revision(conn, "changes_added", {
                "layer_id": layer_id, "operation_id": operation_id,
                "change_ids": [c["id"] for c in added],
                "note": str(operation.get("note") or ""),
            })
            conn.commit()
            return {
                "layer": dict(layer), "operation_id": operation_id,
                "changes": added, "revision": int(_meta_get(conn, "revision", "0")),
            }
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
            if baseline_conn:
                baseline_conn.close()

    def add_file_changes(self, project_id: str, layer_id: int, files: list[dict],
                         operation: dict | None = None) -> dict:
        if not isinstance(files, list) or not files:
            raise ProjectError("没有提供文件改动")
        conn = self._open(project_id, readonly=False)
        try:
            layer = self._layer(conn, layer_id)
            if layer["reverted_at"]:
                raise ProjectError("该变更层已撤回，不能继续添加文件改动")
            if not layer["enabled"]:
                raise ProjectError("请先启用该变更层再添加文件改动")
            operation = operation if isinstance(operation, dict) else {}
            normalized_files = []
            for raw in files:
                if not isinstance(raw, dict):
                    raise ProjectError("文件改动必须是对象")
                path = normalize_file_path(raw.get("path"))
                op = str(raw.get("operation") or "replace").strip().lower()
                if op not in ("add", "replace", "delete"):
                    raise ProjectError("文件改动只支持 add / replace / delete：%s" % op)
                content = raw.get("content")
                if op == "delete":
                    content = None
                    size = 0
                    sha = None
                else:
                    if content is None:
                        raise ProjectError("文件内容不能为空：%s" % path)
                    if isinstance(content, str):
                        content = content.encode("utf-8")
                    content = bytes(content)
                    size = len(content)
                    sha = hashlib.sha256(content).hexdigest()
                normalized_files.append({
                    "path": path, "operation": op, "content": content,
                    "size": size, "sha256": sha,
                })
            now = now_iso()
            operation_id = self._create_operation(
                conn, layer_id,
                str(operation.get("kind") or "file_changes"),
                str(operation.get("name") or "资源文件修改"),
                str(operation.get("source_type") or layer["source_type"] or "manual"),
                str(operation.get("source_detail") or layer["source_detail"] or ""),
                {"paths": [item["path"] for item in normalized_files]},
                str(operation.get("note") or ""),
            )
            added = []
            for item in normalized_files:
                if item["content"] is not None and item["sha256"]:
                    conn.execute(
                        "INSERT OR IGNORE INTO file_blobs(sha256,content,size,created_at) VALUES(?,?,?,?)",
                        (item["sha256"], sqlite3.Binary(item["content"]), item["size"], now),
                    )
                cur = conn.execute(
                    "INSERT INTO file_changes(layer_id,operation_id,path,operation,content_sha256,size,created_at) "
                    "VALUES(?,?,?,?,?,?,?)",
                    (layer_id, operation_id, item["path"], item["operation"],
                     item["sha256"], item["size"], now),
                )
                added.append({
                    "id": cur.lastrowid, "path": item["path"], "operation": item["operation"],
                    "size": item["size"], "sha256": item["sha256"],
                })
            revision = self._bump_revision(conn, "files_changed", {
                "layer_id": layer_id, "operation_id": operation_id,
                "file_change_ids": [item["id"] for item in added],
                "paths": [item["path"] for item in added],
                "note": str(operation.get("note") or ""),
            })
            conn.commit()
            return {
                "layer": dict(layer), "operation_id": operation_id,
                "files": added, "revision": revision,
            }
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def add_changes_and_files(self, project_id: str, layer_id: int,
                              changes: list[dict] | None = None,
                              files: list[dict] | None = None,
                              operation: dict | None = None) -> dict:
        """在同一操作里原子写入 DB 改动和文件改动（模型编辑使用）。"""
        changes = changes if isinstance(changes, list) else []
        files = files if isinstance(files, list) else []
        if not changes and not files:
            raise ProjectError("没有提供改动")
        conn = self._open(project_id, readonly=False)
        baseline_conn = None
        try:
            meta = _meta_all(conn)
            baseline_conn = self._baseline_conn(meta)
            if baseline_conn is None:
                raise ProjectError("基线快照不可用，不能添加改动")
            baseline_conn.row_factory = sqlite3.Row
            layer = self._layer(conn, layer_id)
            if layer["reverted_at"]:
                raise ProjectError("该变更层已撤回，不能继续添加改动")
            if not layer["enabled"]:
                raise ProjectError("请先启用该变更层再添加改动")
            operation = operation if isinstance(operation, dict) else {}
            operation_id = self._create_operation(
                conn, layer_id,
                str(operation.get("kind") or "model_edit"),
                str(operation.get("name") or "模型改动"),
                str(operation.get("source_type") or layer["source_type"] or "manual"),
                str(operation.get("source_detail") or layer["source_detail"] or ""),
                operation.get("target") if isinstance(operation.get("target"), dict) else {},
                str(operation.get("note") or ""),
            )
            added_changes = []
            if changes:
                added_changes = self._apply_changes_to_layer(
                    conn, baseline_conn, project_id, layer_id, changes, operation_id=operation_id
                )
            added_files = []
            now = now_iso()
            for raw in files:
                if not isinstance(raw, dict):
                    raise ProjectError("文件改动必须是对象")
                path = normalize_file_path(raw.get("path"))
                op = str(raw.get("operation") or "replace").strip().lower()
                if op not in ("add", "replace", "delete"):
                    raise ProjectError("文件改动只支持 add / replace / delete：%s" % op)
                content = raw.get("content")
                if op == "delete":
                    content = None
                    size = 0
                    sha = None
                else:
                    if content is None:
                        raise ProjectError("文件内容不能为空：%s" % path)
                    if isinstance(content, str):
                        content = content.encode("utf-8")
                    content = bytes(content)
                    size = len(content)
                    sha = hashlib.sha256(content).hexdigest()
                if content is not None and sha:
                    conn.execute(
                        "INSERT OR IGNORE INTO file_blobs(sha256,content,size,created_at) VALUES(?,?,?,?)",
                        (sha, sqlite3.Binary(content), size, now),
                    )
                cur = conn.execute(
                    "INSERT INTO file_changes(layer_id,operation_id,path,operation,content_sha256,size,created_at) "
                    "VALUES(?,?,?,?,?,?,?)",
                    (layer_id, operation_id, path, op, sha, size, now),
                )
                added_files.append({
                    "id": cur.lastrowid, "path": path, "operation": op,
                    "size": size, "sha256": sha,
                })
            if added_changes:
                revision = self._bump_revision(conn, "changes_added", {
                    "layer_id": layer_id, "operation_id": operation_id,
                    "change_ids": [item["id"] for item in added_changes],
                    "change_count": len(added_changes),
                    "file_change_ids": [item["id"] for item in added_files],
                    "file_count": len(added_files),
                    "paths": [item["path"] for item in added_files],
                    "note": str(operation.get("note") or ""),
                })
            else:
                revision = self._bump_revision(conn, "files_changed", {
                    "layer_id": layer_id, "operation_id": operation_id,
                    "file_change_ids": [item["id"] for item in added_files],
                    "paths": [item["path"] for item in added_files],
                    "note": str(operation.get("note") or ""),
                })
            conn.commit()
            return {
                "layer": dict(layer), "operation_id": operation_id,
                "changes": added_changes, "files": added_files,
                "revision": revision,
            }
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
            if baseline_conn is not None:
                baseline_conn.close()

    def add_import_pack_layer(self, project_id: str, name: str, source_detail: str,
                              changes: list[dict] | None = None,
                              files: list[dict] | None = None,
                              operation: dict | None = None,
                              description: str = "") -> dict:
        """在一个事务里创建导入层、操作和全部差异改动，失败时整体回滚。"""
        name = (name or "").strip()
        if not name:
            raise ProjectError("变更层名称不能为空")
        changes = changes if isinstance(changes, list) else []
        files = files if isinstance(files, list) else []
        if not changes and not files:
            raise ProjectError("没有可导入的改动")
        source_type = "import_pack"
        if source_type not in SOURCE_TYPES:
            raise ProjectError("不支持的改动来源类型：%s" % source_type)
        conn = self._open(project_id, readonly=False)
        baseline_conn = None
        try:
            meta = _meta_all(conn)
            baseline_conn = self._baseline_conn(meta)
            if baseline_conn is None:
                raise ProjectError("基线快照不可用，不能导入 pack")
            baseline_conn.row_factory = sqlite3.Row
            operation = operation if isinstance(operation, dict) else {}
            max_order = conn.execute(
                "SELECT COALESCE(MAX(sort_order),0) FROM layers"
            ).fetchone()[0] or 0
            now = now_iso()
            cur = conn.execute(
                "INSERT INTO layers(name,description,source_type,source_detail,author,created_at,enabled,sort_order) "
                "VALUES(?,?,?,?,?,?,1,?)",
                (name, description or "", source_type, source_detail or "", "", now, max_order + 1),
            )
            layer_id = cur.lastrowid
            operation_id = self._create_operation(
                conn, layer_id,
                str(operation.get("kind") or "import_pack"),
                str(operation.get("name") or "导入已有 pack"),
                source_type, source_detail or "",
                operation.get("target") if isinstance(operation.get("target"), dict) else {},
                str(operation.get("note") or ""),
            )
            added = self._apply_changes_to_layer(
                conn, baseline_conn, project_id, layer_id, changes, operation_id=operation_id)
            added_files = []
            now = now_iso()
            for raw in files:
                if not isinstance(raw, dict):
                    raise ProjectError("文件改动必须是对象")
                path = normalize_file_path(raw.get("path"))
                op = str(raw.get("operation") or "replace").strip().lower()
                if op not in ("add", "replace", "delete"):
                    raise ProjectError("文件改动只支持 add / replace / delete：%s" % op)
                content = raw.get("content")
                if op == "delete":
                    content = None
                    size = 0
                    sha = None
                else:
                    if content is None:
                        raise ProjectError("文件内容不能为空：%s" % path)
                    if isinstance(content, str):
                        content = content.encode("utf-8")
                    content = bytes(content)
                    size = len(content)
                    sha = hashlib.sha256(content).hexdigest()
                if content is not None and sha:
                    conn.execute(
                        "INSERT OR IGNORE INTO file_blobs(sha256,content,size,created_at) VALUES(?,?,?,?)",
                        (sha, sqlite3.Binary(content), size, now),
                    )
                cur = conn.execute(
                    "INSERT INTO file_changes(layer_id,operation_id,path,operation,content_sha256,size,created_at) "
                    "VALUES(?,?,?,?,?,?,?)",
                    (layer_id, operation_id, path, op, sha, size, now),
                )
                added_files.append({
                    "id": cur.lastrowid, "path": path, "operation": op,
                    "size": size, "sha256": sha,
                })
            self._bump_revision(conn, "import_pack_added", {
                "layer_id": layer_id, "operation_id": operation_id,
                "change_ids": [c["id"] for c in added],
                "file_change_ids": [f["id"] for f in added_files],
                "file_count": len(added_files),
                "paths": [f["path"] for f in added_files],
                "source_detail": source_detail or "",
            })
            conn.commit()
            return {
                "layer": dict(self._layer(conn, layer_id)),
                "operation_id": operation_id,
                "changes": added,
                "files": added_files,
                "revision": int(_meta_get(conn, "revision", "0")),
            }
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
            if baseline_conn:
                baseline_conn.close()

    def _apply_changes_to_layer(self, conn: sqlite3.Connection, baseline_conn: sqlite3.Connection,
                                project_id: str, layer_id: int, changes: list[dict],
                                operation_id: int | None = None) -> list[dict]:
        overlay = ProjectOverlay(project_id, conn, baseline_conn)
        added = []
        for raw in changes:
            if not isinstance(raw, dict):
                raise ProjectError("改动必须是对象")
            kind = raw.get("kind", "db")
            if kind == "db":
                added.append(self._add_db_change(
                    conn, baseline_conn, overlay, layer_id, raw, operation_id=operation_id))
            elif kind == "loc":
                added.append(self._add_loc_change(
                    conn, baseline_conn, overlay, layer_id, raw, operation_id=operation_id))
            else:
                raise ProjectError("不支持的改动类型：%s" % kind)
        return added

    def _insert_change(self, conn, layer_id, kind, table, row_key, column, operation,
                       old_value, new_value, old_source, created_at, operation_id=None):
        cur = conn.execute(
            "INSERT INTO changes(layer_id,operation_id,kind,table_name,row_key,column_name,operation,"
            "old_value_json,new_value_json,old_source_json,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (
                layer_id, operation_id, kind, table, row_key, column, operation,
                None if old_value is None and operation in ("insert",) else compact_json(old_value),
                compact_json(new_value), compact_json(old_source) if old_source is not None else None, created_at,
            ),
        )
        return cur.lastrowid

    def _add_db_change(self, conn, baseline_conn, overlay, layer_id, raw, operation_id=None):
        operation = raw.get("operation")
        table = raw.get("table_name") or raw.get("table")
        if not table:
            raise ProjectError("缺少表名")
        info = self._table_info(baseline_conn, table)
        now = now_iso()
        if operation == "update":
            row_key = str(raw.get("row_key", ""))
            column = raw.get("column_name") or raw.get("column")
            if not row_key or not column:
                raise ProjectError("update 需要 row_key 和 column")
            if column not in info["columns"]:
                raise ProjectError("表 %s 没有列 %s" % (table, column))
            if column in info["key_columns"]:
                raise ProjectError("暂不支持直接修改主键列 %s；请用新增/删除行" % column)
            new_value = self._coerce(info["columns"][column].get("field_type"), raw.get("new_value"))
            current = overlay.effective_row(table, row_key)
            if not current["present"]:
                raise ProjectError("行不存在：%s / %s" % (table, row_key))
            old_value = current["data"].get(column) if isinstance(current["data"], dict) else None
            if old_value == new_value:
                raise ProjectError("字段值没有变化")
            cid = self._insert_change(conn, layer_id, "db", table, row_key, column, "update",
                                      old_value, new_value, current["source"], now, operation_id=operation_id)
            return {"id": cid, "kind": "db", "operation": "update", "table_name": table,
                    "row_key": row_key, "column_name": column, "new_value": new_value}
        if operation == "insert":
            values = raw.get("values")
            if not isinstance(values, dict):
                raise ProjectError("insert 需要 values 对象（完整行）")
            missing = [c for c in info["columns"] if c not in values]
            if missing:
                raise ProjectError("insert 需要完整行，缺少列：%s" % ", ".join(missing[:12]))
            full = {}
            for col, coldef in info["columns"].items():
                full[col] = self._coerce(coldef.get("field_type"), values.get(col))
            row_key = make_row_key(full, info["key_columns"])
            current = overlay.effective_row(table, row_key)
            if current["present"]:
                raise ProjectError("行已存在，不能新增：%s / %s" % (table, row_key))
            cid = self._insert_change(conn, layer_id, "db", table, row_key, "*", "insert",
                                      None, full, None, now, operation_id=operation_id)
            return {"id": cid, "kind": "db", "operation": "insert", "table_name": table,
                    "row_key": row_key, "column_name": "*"}
        if operation == "delete":
            row_key = str(raw.get("row_key", ""))
            if not row_key:
                raise ProjectError("delete 需要 row_key")
            current = overlay.effective_row(table, row_key)
            if not current["present"]:
                raise ProjectError("行不存在：%s / %s" % (table, row_key))
            cid = self._insert_change(conn, layer_id, "db", table, row_key, "*", "delete",
                                      current["data"], None, current["source"], now, operation_id=operation_id)
            return {"id": cid, "kind": "db", "operation": "delete", "table_name": table,
                    "row_key": row_key, "column_name": "*"}
        raise ProjectError("不支持的 DB 操作：%s" % operation)

    def _add_loc_change(self, conn, baseline_conn, overlay, layer_id, raw, operation_id=None):
        operation = raw.get("operation")
        key = str(raw.get("key", ""))
        if not key:
            raise ProjectError("loc 改动需要 key")
        if operation not in ("update", "insert"):
            raise ProjectError("当前只支持 loc update / insert")
        new_text = raw.get("new_text")
        if new_text is None:
            raise ProjectError("缺少 new_text")
        new_text = str(new_text)
        current = overlay.effective_loc(key)
        replace_part = raw.get("replace_part")
        if replace_part is not None:
            if operation != "update":
                raise ProjectError("loc 片段替换只支持 update")
            if not current["present"]:
                raise ProjectError("loc key 不存在：%s" % key)
            sep = str((replace_part or {}).get("separator", "||"))
            try:
                idx = int((replace_part or {}).get("index", 0))
            except (TypeError, ValueError):
                raise ProjectError("loc 片段索引无效")
            pieces = str(current["text"]).split(sep)
            if idx < 0 or idx >= len(pieces):
                raise ProjectError("loc 片段索引超出范围：%s / %s" % (key, idx))
            pieces[idx] = new_text
            new_text = sep.join(pieces)
        if operation == "update":
            if not current["present"]:
                raise ProjectError("loc key 不存在：%s" % key)
            if current["text"] == new_text:
                raise ProjectError("文本没有变化")
            old_text = current["text"]
            old_source = current["source"]
        else:
            if current["present"]:
                raise ProjectError("loc key 已存在：%s" % key)
            old_text = None
            old_source = None
        cid = self._insert_change(conn, layer_id, "loc", None, key, "text", operation,
                                  old_text, new_text, old_source, now_iso(), operation_id=operation_id)
        return {"id": cid, "kind": "loc", "operation": operation, "row_key": key, "new_text": new_text}

    def export_project(self, project_id: str, output_dir: str | None = None, ignore_errors: bool = False) -> dict:
        from .exporter import export_project
        return export_project(self, project_id, ignore_errors=ignore_errors)

    def verify_export(self, project_id: str, export_id: int, save_snapshot: bool = False) -> dict:
        from .reimport import verify_export
        return verify_export(self, project_id, int(export_id), save_snapshot=save_snapshot)
