#!/usr/bin/env python3
"""把 Attila 数据库里对象浏览所需的表导入 SQLite，供只读工作台使用。

加载层按顺序保留：
  - data.pack（基础包，从 RPFM game_files 读取）
  - used_mods.txt 里的每个启用 mod 包，按文件顺序

每行值以 JSON 存到 effective_rows，同时保留来源 pack / 文件 / 图层，
方便界面显示对象来自哪里。原型只读，不写游戏目录。
"""
from __future__ import annotations

import json
import os
import re
import socket
import sqlite3
import subprocess
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
from rpfm_mcp import Session  # noqa: E402

from defs import CURATED_LOC_FILES, OBJECT_TYPES, TARGET_TABLES  # noqa: E402

GAME_ROOT = Path(os.environ.get("ATTILA_ROOT", r"D:\SteamLibrary\steamapps\common\Total War Attila"))
DATA_DIR = Path(os.environ.get("ATTILA_DATA_DIR", str(GAME_ROOT / "data")))
USED_MODS = GAME_ROOT / "used_mods.txt"
DB_PATH = Path(__file__).resolve().parent / "attila_workbench.sqlite"
RPFM_SERVER = Path(os.environ.get(
    "RPFM_SERVER_EXE",
    r"D:\tools\rpfm-v5.3.4-x86_64-pc-windows-msvc\rpfm_server.exe",
))


def log(*a):
    print(*a, flush=True)


def ensure_rpfm_server():
    try:
        with socket.create_connection(("127.0.0.1", 45127), timeout=1):
            return
    except OSError:
        pass
    if not RPFM_SERVER.exists():
        raise SystemExit("RPFM server is not running and rpfm_server.exe was not found: %s" % RPFM_SERVER)
    log("starting RPFM server:", RPFM_SERVER)
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    subprocess.Popen([str(RPFM_SERVER)], cwd=str(RPFM_SERVER.parent),
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     creationflags=creationflags)
    for _ in range(60):
        try:
            with socket.create_connection(("127.0.0.1", 45127), timeout=1):
                return
        except OSError:
            time.sleep(0.5)
    raise SystemExit("RPFM server failed to start")


def fetch_rows(s, source, path, limit=2000):
    rows = []
    off = 0
    while True:
        ok, r = s.call_tool("table_rows", {
            "file": {"source": source, "path": path},
            "offset": off, "limit": limit,
        }, timeout=300)
        if not ok:
            raise RuntimeError("table_rows failed for %s: %s" % (path, str(r)[:400]))
        batch = r.get("rows", [])
        columns = r.get("columns", [])
        rows.extend(row_dict(columns, x["values"]) for x in batch)
        if len(batch) < limit:
            break
        off += limit
    return rows


def list_files(s, key, limit=5000):
    out, off = [], 0
    while True:
        ok, r = s.call_tool("list_files", {
            "source": {"pack": key}, "limit": limit, "offset": off,
        }, timeout=300)
        if not ok:
            raise RuntimeError("list_files failed: %s" % str(r)[:400])
        batch = r.get("files", [])
        out.extend(batch)
        if len(batch) < limit:
            break
        off += limit
    return out


def parse_used_mods():
    if not USED_MODS.exists():
        raise SystemExit("used_mods.txt not found: %s" % USED_MODS)
    dirs, mods = [], []
    for line in USED_MODS.read_text(encoding="utf-8-sig").splitlines():
        m = re.search(r'add_working_directory\s+"([^"]+)"', line)
        if m:
            dirs.append(Path(m.group(1)))
        m = re.search(r'mod\s+"([^"]+)"', line)
        if m:
            mods.append(m.group(1))
    resolved = []
    for name in mods:
        found = None
        for d in dirs + [DATA_DIR]:
            p = d / name
            if p.is_file():
                found = p
                break
        if found is None:
            log("WARNING: enabled mod not found:", name)
            continue
        resolved.append((name, found))
    return resolved


def make_row_key(row, key_cols):
    if not key_cols:
        # 表没有 schema 主键时的兜底：按列顺序使用整行值作为 key。
        return json.dumps(row, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    vals = [row.get(k) for k in key_cols]
    if len(vals) == 1:
        return "" if vals[0] is None else str(vals[0])
    return json.dumps(vals, ensure_ascii=False, separators=(",", ":"))


def row_dict(columns, values):
    return dict(zip(columns, values))


_CJK_GAP = re.compile(r"(?<=[\u4e00-\u9fff])\s+(?=[\u4e00-\u9fff])")


def clean_text(text):
    """清理 patch_cn 汉字间空格和简单颜色标记，仅用于界面显示。"""
    if not isinstance(text, str):
        return text or ""
    text = re.sub(r"\[\[.*?\]\]", "", text)
    text = _CJK_GAP.sub("", text)
    return text.strip()


def base_table_metadata(s):
    meta = {}
    for t in TARGET_TABLES:
        path = "db/%s_tables/%s" % (t, t)
        ok, info = s.call_tool("table_info", {
            "file": {"source": "game_files", "path": path}
        }, timeout=300)
        if not ok:
            log("WARNING: no schema for base table", t, str(info)[:200])
            continue
        cols = info.get("columns", [])
        key_cols = [c["name"] for c in cols if c.get("is_key")]
        meta[t] = {
            "path": path,
            "columns": [c["name"] for c in cols],
            "key_columns": key_cols,
        }
    return meta


def insert_pack(conn, name, path, kind, load_order, writable):
    conn.execute(
        "INSERT INTO packs(name,path,kind,load_order,writable) VALUES(?,?,?,?,?)",
        (name, str(path), kind, load_order, 1 if writable else 0),
    )
    return conn.execute("SELECT last_insert_rowid()").fetchone()[0]


def layer_name(path):
    return Path(path).name


def sort_table_files(paths, table):
    def is_datacore(p):
        b = Path(p).name
        return b == table or b.startswith("data__")
    return sorted(paths, key=lambda p: (0 if is_datacore(p) else 1, p))


def main():
    ensure_rpfm_server()
    log("data dir:", DATA_DIR)
    log("used mods:", USED_MODS)
    if DB_PATH.exists():
        DB_PATH.unlink()
    conn = sqlite3.connect(str(DB_PATH))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.executescript("""
    CREATE TABLE packs(
        id INTEGER PRIMARY KEY,
        name TEXT UNIQUE,
        path TEXT,
        kind TEXT,
        load_order INTEGER,
        writable INTEGER,
        target_files INTEGER DEFAULT 0,
        loc_files INTEGER DEFAULT 0,
        target_tables INTEGER DEFAULT 0
    );
    CREATE TABLE tables(
        name TEXT PRIMARY KEY,
        columns_json TEXT,
        key_columns_json TEXT,
        base_rows INTEGER,
        effective_rows INTEGER
    );
    CREATE TABLE row_versions(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        table_name TEXT NOT NULL,
        row_key TEXT NOT NULL,
        pack_id INTEGER NOT NULL,
        file_path TEXT NOT NULL,
        layer INTEGER NOT NULL,
        is_datacore INTEGER NOT NULL,
        data_json TEXT NOT NULL
    );
    CREATE TABLE effective_rows(
        table_name TEXT NOT NULL,
        row_key TEXT NOT NULL,
        data_json TEXT NOT NULL,
        pack_id INTEGER NOT NULL,
        file_path TEXT,
        layer INTEGER,
        is_datacore INTEGER,
        PRIMARY KEY(table_name, row_key)
    );
    CREATE TABLE loc_effective(
        key TEXT PRIMARY KEY,
        text TEXT,
        pack_id INTEGER
    );
    CREATE TABLE objects(
        object_type TEXT NOT NULL,
        object_key TEXT NOT NULL,
        display_name TEXT,
        summary TEXT,
        source_pack_id INTEGER,
        PRIMARY KEY(object_type, object_key)
    );
    CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT);
    CREATE INDEX idx_versions_lookup ON row_versions(table_name,row_key);
    CREATE INDEX idx_effective_table ON effective_rows(table_name);
    CREATE INDEX idx_objects_type ON objects(object_type);
    """)

    s = Session()
    ok, r = s.call_tool("set_game", {"game": "attila"})
    if not ok:
        raise SystemExit("set_game failed: %s" % r)
    s.call_tool("close_all_packs")

    # ---------- 基础表结构 ----------
    table_meta = base_table_metadata(s)
    missing = sorted(set(TARGET_TABLES) - set(table_meta))
    if missing:
        log("tables without base schema (skipped):", missing)

    # ---------- 基础包记录 ----------
    base_path = DATA_DIR / "data.pack"
    base_pack_id = insert_pack(conn, "data.pack", base_path, "base", 0, False)

    conn.commit()
    log("base metadata:", len(table_meta), "tables")

    # 每张表的 effective 状态：row_key -> (数据, pack_id, 文件, 图层, 是否 datacore)
    effective = {t: {} for t in table_meta}
    row_versions = []  # tuples (table, row_key, pack_id, file, layer, datacore, data_json)

    # ---------- 基础包行 ----------
    base_loc = {}
    # 基础包 loc（英文默认值）
    for fname in sorted(CURATED_LOC_FILES):
        path = "text/db/%s" % fname
        try:
            rows = fetch_rows(s, "game_files", path)
        except Exception:
            continue
        for d in rows:
            if d.get("key") is not None:
                base_loc[str(d["key"])] = d.get("text") or ""
    for t, meta in table_meta.items():
        try:
            rows = fetch_rows(s, "game_files", meta["path"])
        except Exception as e:
            log("WARNING: base table failed", t, str(e)[:200])
            continue
        key_cols = meta["key_columns"]
        for d in rows:
            key = make_row_key(d, key_cols)
            data_json = json.dumps(d, ensure_ascii=False, separators=(",", ":"))
            effective[t][key] = (d, base_pack_id, meta["path"], 0, True)
            row_versions.append((t, key, base_pack_id, meta["path"], 0, 1, data_json))
        log("base rows", t, len(rows))

    # ---------- 启用 mod 包 ----------
    active = parse_used_mods()
    log("active mod packs:", len(active))

    pack_records = {}
    DB_BASE_TABLES = set(table_meta)
    for order, (name, path) in enumerate(active, start=1):
        under_data = path.parent.resolve() == DATA_DIR.resolve()
        if "workshop" in str(path).lower():
            kind = "workshop"
        elif under_data:
            kind = "local"
        else:
            kind = "other"
        writable = under_data and name != "data.pack"
        pid = insert_pack(conn, name, path, kind, order, writable)
        pack_records[pid] = {"name": name, "path": str(path), "kind": kind,
                             "writable": writable, "order": order}
        conn.commit()

    loc_effective = {k: (v, base_pack_id) for k, v in base_loc.items()}

    for order, (name, path) in enumerate(active, start=1):
        pid = next(pid for pid, rec in pack_records.items() if rec["order"] == order)
        log("\nscan pack", order, name)
        ok, p = s.call_tool("open_pack", {"paths": [str(path)]})
        if not ok:
            log("WARNING: open_pack failed", name, str(p)[:200])
            continue
        key = p["key"]
        try:
            files = list_files(s, key)
        except Exception as e:
            log("WARNING: list_files failed", name, str(e)[:200])
            s.call_tool("close_pack", {"pack": key})
            continue

        target_files = defaultdict(list)
        loc_files = []
        for f in files:
            fp = f.get("path", "")
            m = re.match(r"db/([^/]+)_tables/(.+)$", fp)
            if m and m.group(1) in DB_BASE_TABLES:
                target_files[m.group(1)].append(fp)
            elif fp.startswith("text/db/") and fp.endswith(".loc"):
                loc_files.append(fp)

        # patch_cn 有 171 个 loc，只加载可能用于对象命名的文件。
        if name == "patch_cn.pack":
            base_names = set(CURATED_LOC_FILES)
            selected_loc = [fp for fp in loc_files if Path(fp).name in base_names]
        else:
            selected_loc = list(loc_files)
        # 同一个包里短名称覆盖文件要压过批量生成的建筑 loc：
        # 主包的 cj_outlanders_building_names.loc 必须排在 cj_outlanders_buildings.loc 之后。
        selected_loc.sort(key=lambda fp: (1 if Path(fp).name == "cj_outlanders_building_names.loc" else 0, fp))

        target_file_count = 0
        target_table_count = 0
        for table, paths in target_files.items():
            target_table_count += 1
            target_file_count += len(paths)
            files_sorted = sort_table_files(paths, table)
            has_dc = any((Path(fp).name == table or Path(fp).name.startswith("data__")) for fp in files_sorted)
            if has_dc:
                effective[table] = {}
                log("  DATACORE", name, table, [Path(fp).name for fp in files_sorted if Path(fp).name == table or Path(fp).name.startswith("data__")])
            key_cols = table_meta[table]["key_columns"]
            for fp in files_sorted:
                try:
                    rows = fetch_rows(s, {"pack": key}, fp)
                except Exception as e:
                    log("WARNING: rows failed", name, fp, str(e)[:160])
                    continue
                is_dc = Path(fp).name == table or Path(fp).name.startswith("data__")
                for d in rows:
                    row_key = make_row_key(d, key_cols)
                    data_json = json.dumps(d, ensure_ascii=False, separators=(",", ":"))
                    effective[table][row_key] = (d, pid, fp, order, is_dc)
                    row_versions.append((table, row_key, pid, fp, order, 1 if is_dc else 0, data_json))
                log("  rows", name, table, Path(fp).name, len(rows))

        # 加载 loc
        for fp in selected_loc:
            try:
                rows = fetch_rows(s, {"pack": key}, fp)
            except Exception as e:
                log("WARNING: loc failed", name, fp, str(e)[:160])
                continue
            for d in rows:
                if d.get("key") is not None:
                    loc_effective[str(d["key"])] = (d.get("text") or "", pid)
        # 更新 pack 的统计
        conn.execute("UPDATE packs SET target_files=?, loc_files=?, target_tables=? WHERE id=?",
                     (target_file_count, len(selected_loc), target_table_count, pid))
        conn.commit()
        s.call_tool("close_pack", {"pack": key})
        log("  done", name, "target files", target_file_count, "loc", len(selected_loc))

    # ---------- 写入 effective 行 ----------
    for t, rows in effective.items():
        for row_key, (d, pid, fp, layer, is_dc) in rows.items():
            data_json = json.dumps(d, ensure_ascii=False, separators=(",", ":"))
            conn.execute(
                "INSERT INTO effective_rows(table_name,row_key,data_json,pack_id,file_path,layer,is_datacore) VALUES(?,?,?,?,?,?,?)",
                (t, row_key, data_json, pid, fp, layer, 1 if is_dc else 0),
            )
    for k, (text, pid) in loc_effective.items():
        conn.execute("INSERT INTO loc_effective(key,text,pack_id) VALUES(?,?,?)", (k, text, pid))
    # 表结构和计数
    for t, meta in table_meta.items():
        base_rows = sum(1 for v in row_versions if v[0] == t and v[2] == base_pack_id)
        eff_rows = conn.execute("SELECT COUNT(*) FROM effective_rows WHERE table_name=?", (t,)).fetchone()[0]
        conn.execute(
            "INSERT INTO tables(name,columns_json,key_columns_json,base_rows,effective_rows) VALUES(?,?,?,?,?)",
            (t, json.dumps(meta["columns"], ensure_ascii=False), json.dumps(meta["key_columns"], ensure_ascii=False), base_rows, eff_rows),
        )
    conn.executemany(
        "INSERT INTO row_versions(table_name,row_key,pack_id,file_path,layer,is_datacore,data_json) VALUES(?,?,?,?,?,?,?)",
        row_versions,
    )
    conn.execute(
        "UPDATE packs SET target_files=?, target_tables=?, loc_files=? WHERE id=?",
        (len(table_meta), len(table_meta), len(CURATED_LOC_FILES), base_pack_id),
    )
    conn.commit()
    log("effective tables:", len(effective), "row versions:", len(row_versions))

    # ---------- 对象索引 ----------
    eff_rows_by_table = {}
    for t in TARGET_TABLES:
        if t not in table_meta:
            continue
        rows = []
        for data_json, pid in conn.execute(
                "SELECT data_json,pack_id FROM effective_rows WHERE table_name=?", (t,)):
            rows.append((json.loads(data_json), pid))
        eff_rows_by_table[t] = rows

    land_by_key = {d.get("key"): (d, pid) for d, pid in eff_rows_by_table.get("land_units", [])}
    variants_by_building = defaultdict(list)
    for d, pid in eff_rows_by_table.get("building_culture_variants", []):
        variants_by_building[d.get("building")].append((d, pid))
    subculture_names = {}
    for d, pid in eff_rows_by_table.get("cultures_subcultures", []):
        k = d.get("subculture")
        if k:
            subculture_names[k] = loc_effective.get("cultures_subcultures_name_%s" % k, (k, None))[0]
    culture_names = {}
    for d, pid in eff_rows_by_table.get("cultures", []):
        k = d.get("key")
        if k:
            culture_names[k] = loc_effective.get("cultures_name_%s" % k, (k, None))[0]

    def add_object(otype, key, display, summary, pid):
        conn.execute(
            "INSERT OR REPLACE INTO objects(object_type,object_key,display_name,summary,source_pack_id) VALUES(?,?,?,?,?)",
            (otype, key, display or key, summary or "", pid),
        )

    for d, pid in eff_rows_by_table.get("factions", []):
        k = d.get("key")
        name = clean_text(loc_effective.get("factions_screen_name_%s" % k, (d.get("screen_name") or k, None))[0])
        sub = clean_text(subculture_names.get(d.get("subculture"), d.get("subculture") or ""))
        add_object("factions", k, name, "%s · %s" % (sub, d.get("military_group") or ""), pid)

    for d, pid in eff_rows_by_table.get("cultures", []):
        k = d.get("key")
        name = clean_text(culture_names.get(k, k))
        add_object("cultures", k, name, "", pid)

    for d, pid in eff_rows_by_table.get("cultures_subcultures", []):
        k = d.get("subculture")
        name = clean_text(subculture_names.get(k, k))
        add_object("subcultures", k, name, clean_text(culture_names.get(d.get("culture"), d.get("culture") or "")), pid)

    for d, pid in eff_rows_by_table.get("main_units", []):
        k = d.get("unit")
        lu = land_by_key.get(d.get("land_unit"), (None, None))[0]
        if d.get("land_unit"):
            name = None
            for loc_key in ("land_units_onscreen_name_%s" % d.get("land_unit"),
                            "land_units_onscreen_name_%s" % k):
                if loc_key in loc_effective:
                    name = loc_effective[loc_key][0]
                    break
        elif d.get("naval_unit"):
            name = None
            for loc_key in ("naval_units_onscreen_name_%s" % d.get("naval_unit"),
                            "naval_units_onscreen_name_%s" % k):
                if loc_key in loc_effective:
                    name = loc_effective[loc_key][0]
                    break
        else:
            name = None
        name = clean_text(name or k)
        summ = ""
        if lu:
            summ = "%s / %s" % (lu.get("category") or "", lu.get("class") or "")
        elif d.get("is_naval"):
            summ = "naval"
        add_object("units", k, name, summ.strip(" /"), pid)

    for d, pid in eff_rows_by_table.get("building_levels", []):
        k = d.get("level_name")
        b = d.get("chain")
        variants = variants_by_building.get(k, [])
        name = None
        if variants:
            # 优先东罗马/Outlander 文化变体，其次任何能找到 loc 名称的变体。
            def rank(v):
                vd = v[0]
                return 0 if (vd.get("culture") == "att_cult_roman" and vd.get("subculture") == "att_sub_cult_roman_east") else (
                    1 if (vd.get("culture") == "att_cult_roman" or vd.get("subculture") == "att_sub_cult_roman_east") else 2)
            for vd, _ in sorted(variants, key=rank):
                cands = [
                    "building_culture_variants_name_%s%s%s" % (k, vd.get("culture") or "", vd.get("subculture") or ""),
                    "building_culture_variants_name_%s" % k,
                    "building_culture_variants_name_%s%s" % (k, vd.get("culture") or ""),
                ]
                for lk in cands:
                    if lk in loc_effective:
                        name = loc_effective[lk][0]
                        break
                if name:
                    break
        name = clean_text(name or k)
        add_object("buildings", k, name, b or "", pid)

    for d, pid in eff_rows_by_table.get("unit_abilities", []):
        k = d.get("key")
        tooltip = loc_effective.get("unit_abilities_tooltip_text_%s" % k, (d.get("tooltip_text") or "", None))[0]
        parts = [p.strip() for p in tooltip.split("||", 1)]
        name = clean_text(parts[0]) if parts and parts[0] else k
        desc = clean_text(parts[1]) if len(parts) > 1 else ""
        add_object("abilities", k, name, desc[:240], pid)

    for d, pid in eff_rows_by_table.get("effects", []):
        k = d.get("effect")
        desc = clean_text(loc_effective.get("effects_description_%s" % k, ("", None))[0])
        name = desc if desc else k
        add_object("effects", k, name, k, pid)

    conn.executemany("INSERT OR REPLACE INTO meta(key,value) VALUES(?,?)", [
        ("generated_at", time.strftime("%Y-%m-%d %H:%M:%S")),
        ("db_path", str(DB_PATH)),
        ("base_rows", str(sum(1 for v in row_versions if v[2] == base_pack_id))),
        ("row_versions", str(len(row_versions))),
    ])
    conn.commit()
    for rec in ("packs", "effective_rows", "row_versions", "loc_effective", "objects"):
        n = conn.execute("SELECT COUNT(*) FROM %s" % rec).fetchone()[0]
        log("DB", rec, n)
    for t in OBJECT_TYPES:
        n = conn.execute("SELECT COUNT(*) FROM objects WHERE object_type=?", (t["id"],)).fetchone()[0]
        log("objects", t["id"], n)
    conn.close()
    log("DONE", DB_PATH)


if __name__ == "__main__":
    main()
