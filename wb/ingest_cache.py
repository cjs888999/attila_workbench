"""按 pack 哈希和 schema 指纹缓存解出来的行/loc。"""

from __future__ import annotations

import json
import sqlite3

from . import config as cfgmod
from .util import now_iso

CACHE_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS schema_defs(
    fingerprint TEXT NOT NULL,
    table_name TEXT NOT NULL,
    definition_json TEXT NOT NULL,
    version INTEGER,
    fetched_at TEXT,
    PRIMARY KEY(fingerprint, table_name)
);
CREATE TABLE IF NOT EXISTS pack_cache(
    cache_key TEXT PRIMARY KEY,
    pack_sha TEXT,
    schema_fingerprint TEXT,
    name TEXT,
    path TEXT,
    size INTEGER,
    mtime REAL,
    pack_type INTEGER,
    pack_magic TEXT,
    file_count INTEGER,
    db_file_count INTEGER,
    loc_file_count INTEGER,
    resource_only INTEGER,
    status TEXT,
    error TEXT,
    finished_at TEXT
);
CREATE TABLE IF NOT EXISTS pack_files(
    cache_key TEXT NOT NULL,
    kind TEXT NOT NULL,
    file_order INTEGER NOT NULL,
    path TEXT,
    table_name TEXT,
    is_datacore INTEGER,
    row_count INTEGER,
    error TEXT,
    PRIMARY KEY(cache_key, kind, file_order)
);
CREATE TABLE IF NOT EXISTS pack_rows(
    cache_key TEXT NOT NULL,
    table_name TEXT NOT NULL,
    file_path TEXT NOT NULL,
    row_ordinal INTEGER,
    row_key TEXT NOT NULL,
    data_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS pack_locs(
    cache_key TEXT NOT NULL,
    file_path TEXT NOT NULL,
    row_ordinal INTEGER,
    key TEXT NOT NULL,
    text TEXT
);
CREATE INDEX IF NOT EXISTS idx_pack_rows_file ON pack_rows(cache_key, table_name, file_path, row_ordinal);
CREATE INDEX IF NOT EXISTS idx_pack_locs_file ON pack_locs(cache_key, file_path, row_ordinal);
CREATE INDEX IF NOT EXISTS idx_pack_files_kind ON pack_files(cache_key, kind, file_order);
"""


class CacheStore:
    def __init__(self):
        cfgmod.ensure_dirs()
        self.conn = sqlite3.connect(str(cfgmod.CACHE_DB))
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=DELETE")
        self.conn.execute("PRAGMA synchronous=NORMAL")
        self.conn.executescript(CACHE_SCHEMA_SQL)
        self.conn.commit()

    def close(self):
        try:
            self.conn.close()
        except Exception:
            pass

    def commit(self):
        self.conn.commit()

    def get_definition(self, fingerprint: str, schema_name: str):
        row = self.conn.execute(
            "SELECT definition_json FROM schema_defs WHERE fingerprint=? AND table_name=?",
            (fingerprint, schema_name),
        ).fetchone()
        if not row:
            return None
        try:
            return json.loads(row["definition_json"])
        except (TypeError, ValueError):
            return None

    def save_definition(self, fingerprint: str, schema_name: str, definition: dict):
        self.conn.execute(
            "INSERT OR REPLACE INTO schema_defs(fingerprint,table_name,definition_json,version,fetched_at) "
            "VALUES(?,?,?,?,?)",
            (
                fingerprint, schema_name,
                json.dumps(definition, ensure_ascii=False, separators=(",", ":")),
                definition.get("version") if isinstance(definition, dict) else None,
                now_iso(),
            ),
        )

    def begin_pack(self, cache_key: str, layer: dict):
        self.conn.execute("DELETE FROM pack_rows WHERE cache_key=?", (cache_key,))
        self.conn.execute("DELETE FROM pack_locs WHERE cache_key=?", (cache_key,))
        self.conn.execute("DELETE FROM pack_files WHERE cache_key=?", (cache_key,))
        self.conn.execute("DELETE FROM pack_cache WHERE cache_key=?", (cache_key,))
        self.conn.execute(
            """INSERT INTO pack_cache(cache_key,pack_sha,schema_fingerprint,name,path,size,mtime,pack_type,
               pack_magic,file_count,db_file_count,loc_file_count,resource_only,status,error)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                cache_key, layer.get("sha256"), layer.get("schema_fingerprint"), layer.get("name"), str(layer.get("path")),
                layer.get("size"), layer["path"].stat().st_mtime if layer["path"].exists() else None,
                layer.get("pack_type"), layer.get("pack_magic"), layer.get("file_count"),
                len(layer.get("db_files", [])), len(layer.get("loc_files", [])),
                layer.get("resource_only", 0), "building", None,
            ),
        )
        self.conn.commit()

    def insert_rows(self, tuples):
        if not tuples:
            return
        self.conn.executemany(
            "INSERT INTO pack_rows(cache_key,table_name,file_path,row_ordinal,row_key,data_json) "
            "VALUES(?,?,?,?,?,?)", tuples,
        )

    def insert_locs(self, tuples):
        if not tuples:
            return
        self.conn.executemany(
            "INSERT INTO pack_locs(cache_key,file_path,row_ordinal,key,text) VALUES(?,?,?,?,?)",
            tuples,
        )

    def insert_files(self, tuples):
        if not tuples:
            return
        self.conn.executemany(
            "INSERT OR REPLACE INTO pack_files(cache_key,kind,file_order,path,table_name,is_datacore,row_count,error) "
            "VALUES(?,?,?,?,?,?,?,?)", tuples,
        )
        self.conn.commit()

    def finish_pack(self, cache_key: str, status: str, error: str | None):
        self.conn.execute(
            "UPDATE pack_cache SET status=?,error=?,finished_at=? WHERE cache_key=?",
            (status, error, now_iso(), cache_key),
        )
        self.conn.commit()

    def is_pack_cached(self, cache_key: str) -> bool:
        row = self.conn.execute(
            "SELECT status FROM pack_cache WHERE cache_key=?", (cache_key,)
        ).fetchone()
        return bool(row and row["status"] == "done")

    def pack_counts(self, cache_key: str) -> dict:
        rows = self.conn.execute(
            "SELECT COALESCE(SUM(row_count),0) FROM pack_files WHERE cache_key=? AND kind='db' AND error IS NULL",
            (cache_key,),
        ).fetchone()[0]
        locs = self.conn.execute(
            "SELECT COALESCE(SUM(row_count),0) FROM pack_files WHERE cache_key=? AND kind='loc' AND error IS NULL",
            (cache_key,),
        ).fetchone()[0]
        return {"rows": int(rows or 0), "locs": int(locs or 0)}

    def pack_files(self, cache_key: str) -> list[dict]:
        rows = self.conn.execute(
            "SELECT kind,file_order,path,table_name,is_datacore,row_count,error FROM pack_files "
            "WHERE cache_key=? ORDER BY CASE kind WHEN 'db' THEN 0 ELSE 1 END, file_order",
            (cache_key,),
        ).fetchall()
        return [dict(r) for r in rows]
