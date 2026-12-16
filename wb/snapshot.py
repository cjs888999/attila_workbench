from __future__ import annotations

import json
import re
import sqlite3
from pathlib import Path

from . import config as cfgmod
from .util import atomic_write_json, now_iso, read_json

SNAPSHOT_SCHEMA_SQL = """
CREATE TABLE meta(
    key TEXT PRIMARY KEY,
    value TEXT
);
CREATE TABLE layers(
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    path TEXT,
    layer_group TEXT,
    kind TEXT,
    pack_type INTEGER,
    pack_magic TEXT,
    size INTEGER,
    mtime REAL,
    sha256 TEXT,
    file_count INTEGER,
    db_file_count INTEGER DEFAULT 0,
    loc_file_count INTEGER DEFAULT 0,
    imported_rows INTEGER DEFAULT 0,
    imported_loc_rows INTEGER DEFAULT 0,
    resource_only INTEGER DEFAULT 0,
    cache_key TEXT,
    status TEXT,
    note TEXT,
    error TEXT
);
CREATE TABLE tables(
    name TEXT PRIMARY KEY,
    schema_known INTEGER NOT NULL DEFAULT 0,
    schema_name TEXT,
    schema_version INTEGER,
    definition_json TEXT,
    key_columns_json TEXT,
    key_kind TEXT,
    effective_rows INTEGER DEFAULT 0,
    db_files INTEGER DEFAULT 0,
    has_datacore INTEGER DEFAULT 0,
    error TEXT
);
CREATE TABLE db_files(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    table_name TEXT,
    layer_id INTEGER,
    path TEXT,
    is_datacore INTEGER,
    file_order INTEGER,
    row_count INTEGER,
    status TEXT,
    error TEXT
);
CREATE TABLE loc_files(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    layer_id INTEGER,
    path TEXT,
    file_order INTEGER,
    row_count INTEGER,
    status TEXT,
    error TEXT
);
CREATE TABLE row_versions(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    table_name TEXT NOT NULL,
    row_key TEXT NOT NULL,
    layer_id INTEGER NOT NULL,
    file_path TEXT,
    is_datacore INTEGER DEFAULT 0,
    row_ordinal INTEGER,
    data_json TEXT NOT NULL
);
CREATE TABLE effective_rows(
    table_name TEXT NOT NULL,
    row_key TEXT NOT NULL,
    data_json TEXT NOT NULL,
    layer_id INTEGER NOT NULL,
    file_path TEXT,
    is_datacore INTEGER DEFAULT 0,
    PRIMARY KEY(table_name, row_key)
);
CREATE TABLE loc_versions(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    key TEXT NOT NULL,
    text TEXT,
    layer_id INTEGER NOT NULL,
    file_path TEXT,
    row_ordinal INTEGER
);
CREATE TABLE loc_effective(
    key TEXT PRIMARY KEY,
    text TEXT,
    layer_id INTEGER NOT NULL,
    file_path TEXT
);
CREATE TABLE relations(
    id TEXT PRIMARY KEY,
    from_table TEXT NOT NULL,
    from_column TEXT NOT NULL,
    to_table TEXT NOT NULL,
    to_column TEXT NOT NULL,
    source TEXT NOT NULL DEFAULT 'rpfm_schema',
    cardinality TEXT,
    status TEXT NOT NULL DEFAULT 'schema',
    notes TEXT
);
CREATE INDEX idx_row_versions_lookup ON row_versions(table_name, row_key);
CREATE INDEX idx_row_versions_table ON row_versions(table_name);
CREATE INDEX idx_effective_layer ON effective_rows(layer_id);
CREATE INDEX idx_effective_table_layer ON effective_rows(table_name, layer_id);
CREATE INDEX idx_loc_versions_key ON loc_versions(key);
CREATE INDEX idx_loc_effective_layer ON loc_effective(layer_id);
CREATE INDEX idx_relations_from ON relations(from_table, from_column);
CREATE INDEX idx_relations_to ON relations(to_table, to_column);
CREATE INDEX idx_db_files_table ON db_files(table_name);
CREATE INDEX idx_db_files_layer ON db_files(layer_id);
"""

_ID_RE = re.compile(r"^[A-Za-z0-9_.-]+$")


def init_snapshot_db(conn: sqlite3.Connection) -> None:
    conn.executescript(SNAPSHOT_SCHEMA_SQL)
    conn.execute("PRAGMA user_version = 2")


def meta_dict(conn: sqlite3.Connection) -> dict:
    try:
        return {r[0]: r[1] for r in conn.execute("SELECT key,value FROM meta")}
    except sqlite3.Error:
        return {}


def valid_snapshot_id(snapshot_id: str) -> bool:
    return bool(snapshot_id) and bool(_ID_RE.match(snapshot_id)) and ".." not in snapshot_id


class SnapshotRegistry:
    def __init__(self):
        cfgmod.ensure_dirs()

    def path_for(self, snapshot_id: str) -> Path:
        if not valid_snapshot_id(snapshot_id):
            raise ValueError("非法快照 ID")
        return cfgmod.SNAPSHOT_DIR / ("%s.sqlite" % snapshot_id)

    def active_id(self) -> str | None:
        data = read_json(cfgmod.ACTIVE_PATH, {}) or {}
        sid = data.get("snapshot_id")
        if sid and self.path_for(sid).is_file():
            return sid
        latest = self.list_snapshots()
        if latest:
            sid = latest[0]["id"]
            self.set_active(sid)
            return sid
        return None

    def set_active(self, snapshot_id: str) -> None:
        path = self.path_for(snapshot_id)
        if not path.is_file():
            raise FileNotFoundError("快照不存在：%s" % snapshot_id)
        atomic_write_json(cfgmod.ACTIVE_PATH, {"snapshot_id": snapshot_id, "activated_at": now_iso()})

    def connect(self, snapshot_id: str, readonly: bool = True) -> sqlite3.Connection:
        path = self.path_for(snapshot_id)
        if not path.is_file():
            raise FileNotFoundError("快照不存在：%s" % snapshot_id)
        conn = sqlite3.connect(str(path))
        conn.row_factory = sqlite3.Row
        if readonly:
            conn.execute("PRAGMA query_only=ON")
        return conn

    def summary(self, snapshot_id: str) -> dict:
        conn = self.connect(snapshot_id, readonly=True)
        try:
            meta = meta_dict(conn)
            layers = conn.execute("SELECT COUNT(*) FROM layers").fetchone()[0]
            tables = conn.execute("SELECT COUNT(*) FROM tables").fetchone()[0]
            rows = conn.execute("SELECT COUNT(*) FROM effective_rows").fetchone()[0]
            locs = conn.execute("SELECT COUNT(*) FROM loc_effective").fetchone()[0]
            path = self.path_for(snapshot_id)
            return {
                "id": snapshot_id,
                "path": str(path),
                "size_bytes": path.stat().st_size,
                "created_at": meta.get("created_at", ""),
                "activated_at": meta.get("activated_at", ""),
                "tables": tables,
                "rows": rows,
                "loc_keys": locs,
                "layers": layers,
                "schema_fingerprint": meta.get("schema_fingerprint", ""),
                "rpfm_version": meta.get("rpfm_version", ""),
                "app_version": meta.get("app_version", ""),
                "warnings": json.loads(meta.get("warnings_json", "[]") or "[]"),
            }
        finally:
            conn.close()

    def list_snapshots(self) -> list[dict]:
        out = []
        if not cfgmod.SNAPSHOT_DIR.exists():
            return out
        for path in cfgmod.SNAPSHOT_DIR.glob("*.sqlite"):
            sid = path.stem
            if not valid_snapshot_id(sid):
                continue
            try:
                out.append(self.summary(sid))
            except Exception:
                continue
        out.sort(key=lambda x: x.get("created_at") or "", reverse=True)
        return out
