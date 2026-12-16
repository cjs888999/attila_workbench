"""把官方包 + 工作区 Mod 加载清单导入为只读快照。

流程：
  1. 用 pack 索引建立加载层计划（官方包按 manifest 顺序，mod 按工作区维护的加载清单顺序）。
  2. 从 RPFM 取 schema；按（pack 哈希 + schema 指纹）缓存每个包解出来的行/loc。
  3. 新建快照 SQLite：逐层写入行版本并计算生效行，保留来源与 datacore 标记。
"""

from __future__ import annotations

import json
import re
import sqlite3
import sys
import time
from pathlib import Path

from . import config as cfgmod
from .ingest_cache import CacheStore
from .rpfm import McpSession, RpfmError
from .snapshot import SnapshotRegistry, init_snapshot_db
from .util import compact_json, make_row_key, now_iso, sha256_file, sha256_text

VENDOR_TOOLS = cfgmod.WORKBENCH_DIR / "tools"
if str(VENDOR_TOOLS) not in sys.path:
    sys.path.insert(0, str(VENDOR_TOOLS))
from twpack import read_index  # noqa: E402

DB_PATH_RE = re.compile(r"^db/([^/]+)_tables/([^/]+)$")
ATTILA_WORKSHOP_APP_ID = "325610"


def _pack_file_inventory(path: Path) -> dict:
    """读取 pack 索引，返回数据相关文件，不读取文件内容。"""
    idx = read_index(str(path))
    db_files = []
    loc_files = []
    unparsed_db = []
    other_files = []
    reserved_files = []
    for size, inner in idx["entries"]:
        m = DB_PATH_RE.match(inner)
        if m:
            table = m.group(1)
            base = m.group(2)
            is_datacore = (base == table or base.startswith("data__"))
            db_files.append({
                "table": table, "path": inner, "size": size,
                "is_datacore": 1 if is_datacore else 0,
            })
        elif inner.startswith("db/"):
            unparsed_db.append(inner)
        elif inner.startswith("text/db/") and inner.lower().endswith(".loc"):
            loc_files.append({"path": inner, "size": size})
        elif inner.lower().endswith(".rpfm_reserved"):
            reserved_files.append(inner)
        else:
            other_files.append(inner)
    db_files.sort(key=lambda x: (x["table"], 0 if x["is_datacore"] else 1, x["path"]))
    loc_files.sort(key=lambda x: x["path"])
    return {
        "magic": idx["magic"],
        "pack_type": idx["pack_type"],
        "file_count": idx["file_count"],
        "size": idx["file_size"],
        "db_files": db_files,
        "loc_files": loc_files,
        "unparsed_db": unparsed_db,
        "other_files": sorted(other_files),
        "reserved_files": sorted(reserved_files),
    }


def _kind_for_mod(path: Path, data_dir: Path) -> str:
    low = str(path).lower()
    if "workshop" in low:
        return "workshop"
    try:
        if path.parent.resolve() == data_dir.resolve():
            return "local"
    except OSError:
        pass
    return "other"


def _official_pack_names() -> list[str]:
    try:
        manifest = json.loads(cfgmod.OFFICIAL_PACKS_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    names = manifest.get("packs") if isinstance(manifest, dict) else []
    return [str(name) for name in names] if isinstance(names, list) else []


def _workshop_content_root(game_root: Path) -> Path:
    return game_root.parent.parent / "workshop" / "content" / ATTILA_WORKSHOP_APP_ID


def _is_under(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except (OSError, ValueError):
        return False


def _mod_source(path: Path, game_root: Path) -> tuple[str, str]:
    if _is_under(path, game_root / "data"):
        return "game_data", "游戏 data 目录"
    if _is_under(path, _workshop_content_root(game_root)):
        return "workshop", "创意工坊"
    if _is_under(path, cfgmod.ROOT_DIR / "mod" / "pack"):
        return "workspace_mod", "工作区 mod/pack"
    if _is_under(path, cfgmod.EXPORT_DIR):
        return "workspace_export", "工作区导出"
    return "custom", "自定义路径"


def _mod_info(path: Path, game_root: Path) -> dict:
    try:
        path = path.resolve()
    except OSError:
        pass
    source, source_label = _mod_source(path, game_root)
    exists = path.is_file()
    item = {
        "name": path.name, "path": str(path), "exists": exists,
        "kind": _kind_for_mod(path, game_root / "data"),
        "source": source, "source_label": source_label,
        "db_file_count": 0, "loc_file_count": 0, "resource_only": False,
        "size": path.stat().st_size if exists else None,
        "pack_type": None, "error": "",
    }
    if exists:
        try:
            inv = _pack_file_inventory(path)
            item["db_file_count"] = len(inv.get("db_files") or [])
            item["loc_file_count"] = len(inv.get("loc_files") or [])
            item["resource_only"] = not bool(
                inv.get("db_files") or inv.get("loc_files") or inv.get("unparsed_db")
            )
            item["pack_type"] = inv.get("pack_type")
        except Exception as e:
            item["error"] = str(e)
    return item


def discover_mod_packs(game_root: Path) -> list[dict]:
    """发现可加入工作区 Mod 清单的 pack；不读取 used_mods.txt。"""
    official = {name.casefold() for name in _official_pack_names()}
    data_dir = game_root / "data"
    workshop_root = _workshop_content_root(game_root)
    workspace_dir = cfgmod.ROOT_DIR / "mod" / "pack"
    exports_dir = cfgmod.EXPORT_DIR
    found: list[dict] = []
    seen: set[str] = set()

    def add(path: Path):
        try:
            path = path.resolve()
        except OSError:
            pass
        if not path.is_file() or path.suffix.lower() != ".pack":
            return
        if path.name.casefold() in official:
            return
        key = str(path).casefold()
        if key in seen:
            return
        seen.add(key)
        found.append(_mod_info(path, game_root))

    if data_dir.is_dir():
        for path in sorted(data_dir.glob("*.pack")):
            add(path)
    if workshop_root.is_dir():
        for path in sorted(workshop_root.glob("*/*.pack")):
            add(path)
    if workspace_dir.is_dir():
        for path in sorted(workspace_dir.glob("*.pack")):
            add(path)
    if exports_dir.is_dir():
        for path in sorted(exports_dir.glob("*/*.pack")):
            add(path)
    return found


def mods_catalog(game_root: Path, managed_paths=None) -> dict:
    """返回工作区 Mod 加载清单（有序）和可添加的候选。"""
    if managed_paths is None:
        managed_paths = cfgmod.load_mod_list()
    official = {name.casefold() for name in _official_pack_names()}
    managed: list[dict] = []
    warnings: list[str] = []
    seen_paths: set[str] = set()
    seen_names: set[str] = set()
    for index, raw in enumerate(managed_paths, start=1):
        item = _mod_info(Path(str(raw)), game_root)
        item["order"] = index
        if not item["exists"]:
            warnings.append("工作区 Mod 清单中的文件不存在：%s" % item["path"])
        name_key = item["name"].casefold()
        if name_key in official:
            warnings.append("工作区 Mod 清单包含官方包：%s" % item["name"])
        if name_key in seen_names:
            warnings.append("工作区 Mod 清单中有同名 pack：%s" % item["name"])
        seen_names.add(name_key)
        seen_paths.add(str(item["path"]).casefold())
        managed.append(item)
    available = []
    for item in discover_mod_packs(game_root):
        if str(item["path"]).casefold() in seen_paths:
            continue
        if item["name"].casefold() in seen_names:
            continue
        available.append(item)
    return {"managed": managed, "available": available, "warnings": warnings}


def build_layer_plan(game_root: Path, log, official_names=None, mod_paths=None) -> tuple[list[dict], list[str]]:
    warnings: list[str] = []
    manifest_names = _official_pack_names()
    data_dir = game_root / "data"
    layers: list[dict] = []
    present_official = [name for name in manifest_names if (data_dir / name).is_file()]
    if official_names is None:
        selected_official = list(present_official)
    else:
        requested = {str(name) for name in official_names if str(name)}
        unknown = sorted(requested - set(present_official))
        if unknown:
            raise RuntimeError("所选官方包不存在或未安装：%s" % ", ".join(unknown))
        if "data.pack" not in requested:
            raise RuntimeError("data.pack 是必需的基础包，不能取消勾选")
        selected_official = [name for name in manifest_names if name in requested]
    if "data.pack" not in selected_official:
        raise RuntimeError("游戏 data 目录下找不到 data.pack：%s" % data_dir)
    for name in selected_official:
        p = data_dir / name
        layers.append({
            "name": name, "path": p, "layer_group": "official", "kind": "official",
            "note": "官方包",
        })

    if mod_paths is None:
        mod_paths = cfgmod.load_mod_list()
    official_case = {name.casefold() for name in manifest_names}
    mod_names: set[str] = set()
    for raw in mod_paths:
        path = Path(str(raw))
        try:
            path = path.resolve()
        except OSError:
            pass
        if not path.is_file() or path.suffix.lower() != ".pack":
            raise RuntimeError("工作区 Mod 文件不存在或不是 .pack：%s" % raw)
        if path.name.casefold() in official_case:
            raise RuntimeError("工作区 Mod 清单不能包含官方包：%s" % path.name)
        if path.name.casefold() in mod_names:
            raise RuntimeError("工作区 Mod 清单中存在同名 pack：%s" % path.name)
        mod_names.add(path.name.casefold())
        layers.append({
            "name": path.name, "path": path, "layer_group": "mod",
            "kind": _kind_for_mod(path, data_dir), "note": "工作区 Mod",
            "mod_source": _mod_source(path, game_root)[0],
        })
    log("按工作区配置加载 pack：官方 %d 个，Mod %d 个" % (len(selected_official), len(layers) - len(selected_official)))

    for layer in layers:
        try:
            inv = _pack_file_inventory(layer["path"])
        except Exception as e:
            layer["inventory_error"] = str(e)
            layer["db_files"] = []
            layer["loc_files"] = []
            layer["unparsed_db"] = []
            layer["resource_only"] = 0
            layer["pack_type"] = None
            layer["pack_magic"] = None
            layer["file_count"] = None
            layer["size"] = layer["path"].stat().st_size if layer["path"].exists() else None
            warnings.append("无法解析 pack 索引：%s（%s）" % (layer["name"], e))
            continue
        layer.update(inv)
        layer["resource_only"] = 0 if (inv["db_files"] or inv["loc_files"] or inv["unparsed_db"]) else 1
        if inv["unparsed_db"]:
            warnings.append("%s 中有 %d 个 db/ 路径不符合表的目录规则，未读取：%s" % (
                layer["name"], len(inv["unparsed_db"]), ", ".join(inv["unparsed_db"][:3])))
        if layer["resource_only"]:
            log("  %s：纯资源包，只登记不扫描" % layer["name"])
        else:
            log("  %s：db 文件 %d，loc 文件 %d" % (layer["name"], len(layer["db_files"]), len(layer["loc_files"])))
    for i, layer in enumerate(layers, start=1):
        layer["order"] = i
    return layers, warnings


def _iter_pages(session: McpSession, source: dict, path: str, limit: int = 2000):
    offset = 0
    while True:
        ok, r = session.call_tool("table_rows", {
            "file": {"source": source, "path": path},
            "offset": offset, "limit": limit,
        }, timeout=900)
        if not ok:
            msg = r.get("message") if isinstance(r, dict) else str(r)
            raise RpfmError("读取表失败 %s：%s" % (path, msg))
        if not isinstance(r, dict):
            raise RpfmError("读取表返回了无法解析的结果 %s" % path)
        cols = r.get("columns") or []
        rows = r.get("rows") or []
        yield cols, rows
        if not rows:
            break
        total = r.get("total")
        offset += len(rows)
        if isinstance(total, int) and offset >= total:
            break
        if len(rows) < limit:
            break


def _definition_error_text(e) -> str:
    if isinstance(e, dict):
        return str(e.get("message") or e)[:500]
    return str(e)[:500]


def _fetch_definitions(session, cache: CacheStore, schema_fp: str, table_names: list[str], log, job):
    ok, st = session.call_tool("schema_tables", {"prefix": ""}, timeout=300)
    if not ok:
        raise RpfmError("无法读取 RPFM schema 表列表：%s" % _definition_error_text(st))
    schema_names = set((st or {}).get("tables", {}).keys())
    defs = {}
    total = len(table_names)
    for i, table in enumerate(table_names, start=1):
        schema_name = table + "_tables"
        entry = {
            "table": table, "schema_name": schema_name, "definition": None,
            "version": None, "key_columns": [], "key_kind": "unknown", "error": None,
        }
        if schema_name not in schema_names:
            entry["error"] = "RPFM schema 没有 %s 的定义" % schema_name
            defs[table] = entry
            continue
        cached = cache.get_definition(schema_fp, schema_name)
        if cached is not None:
            definition = cached
        else:
            ok, definition = session.call_tool("table_definition", {"table_name": schema_name}, timeout=300)
            if not ok:
                entry["error"] = "RPFM table_definition 失败：%s" % _definition_error_text(definition)
                defs[table] = entry
                continue
            cache.save_definition(schema_fp, schema_name, definition)
        entry["definition"] = definition
        entry["version"] = definition.get("version") if isinstance(definition, dict) else None
        cols = definition.get("columns", []) if isinstance(definition, dict) else []
        keys = [c.get("name") for c in cols if c.get("is_key") and c.get("name")]
        entry["key_columns"] = keys
        entry["key_kind"] = "schema" if keys else "fallback_fullrow"
        defs[table] = entry
        if i % 100 == 0 or i == total:
            log("  读取 schema 定义 %d/%d" % (i, total))
            job.set_progress(8 + int(7 * i / max(1, total)), "读取 schema 定义 %d/%d" % (i, total))
    return defs


def _read_pack_into_cache(session, cache: CacheStore, layer: dict, cache_key: str,
                          defs: dict, job, log):
    cache.begin_pack(cache_key, layer)
    err = None
    key = None
    try:
        ok, opened = session.call_tool("open_pack", {"paths": [str(layer["path"])]}, timeout=900)
        if not ok:
            raise RpfmError("打开 pack 失败：%s" % _definition_error_text(opened))
        key = opened.get("key")
        if not key:
            raise RpfmError("RPFM 没有返回 pack key")
        source = {"pack": key}

        for order, f in enumerate(layer["db_files"]):
            table = f["table"]
            d = defs.get(table)
            file_err = None
            row_count = 0
            if d is None or d.get("definition") is None:
                file_err = (d or {}).get("error") or "缺少 schema 定义"
            else:
                key_cols = d.get("key_columns") or []
                try:
                    for cols, rows in _iter_pages(session, source, f["path"]):
                        if not rows:
                            continue
                        use_keys = key_cols if (key_cols and all(k in cols for k in key_cols)) else []
                        tuples = []
                        for item in rows:
                            vals = item.get("values") or []
                            data = dict(zip(cols, vals))
                            rk = make_row_key(data, use_keys)
                            ordinal = item.get("index")
                            if not isinstance(ordinal, int):
                                ordinal = row_count
                            tuples.append((cache_key, table, f["path"], ordinal, rk, compact_json(data)))
                            row_count += 1
                        cache.insert_rows(tuples)
                except Exception as e:
                    file_err = _definition_error_text(e)
            cache.insert_files([(cache_key, "db", order, f["path"], table, f["is_datacore"], row_count, file_err)])
            if file_err:
                log("  跳过/部分失败 %s：%s" % (f["path"], file_err))

        for order, f in enumerate(layer["loc_files"]):
            file_err = None
            row_count = 0
            try:
                for cols, rows in _iter_pages(session, source, f["path"]):
                    if not rows:
                        continue
                    if "key" not in cols or "text" not in cols:
                        raise RpfmError("loc 表缺少 key/text 列：%s" % cols)
                    ki, ti = cols.index("key"), cols.index("text")
                    tuples = []
                    for item in rows:
                        vals = item.get("values") or []
                        kval = vals[ki] if ki < len(vals) else None
                        tval = vals[ti] if ti < len(vals) else None
                        if kval is None:
                            continue
                        ordinal = item.get("index")
                        if not isinstance(ordinal, int):
                            ordinal = row_count
                        tuples.append((cache_key, f["path"], ordinal, str(kval), "" if tval is None else str(tval)))
                        row_count += 1
                    cache.insert_locs(tuples)
            except Exception as e:
                file_err = _definition_error_text(e)
            cache.insert_files([(cache_key, "loc", order, f["path"], None, 0, row_count, file_err)])
            if file_err:
                log("  跳过/部分失败 %s：%s" % (f["path"], file_err))
        cache.finish_pack(cache_key, "done", None)
    except Exception as e:
        err = _definition_error_text(e)
        cache.finish_pack(cache_key, "error", err)
        raise
    finally:
        if key:
            try:
                session.call_tool("close_pack", {"pack": key}, timeout=120)
            except Exception:
                pass
    if err:
        log("  pack 读取失败：%s" % err)


def _apply_layer_to_snapshot(snap: sqlite3.Connection, cache: CacheStore, layer_id: int, cache_key: str | None):
    if not cache_key:
        return
    files = cache.pack_files(cache_key)
    for f in files:
        if f["kind"] != "loc":
            continue
        if f["error"]:
            continue
        snap.execute(
            """INSERT INTO loc_versions(key,text,layer_id,file_path,row_ordinal)
               SELECT key,text,?,?,row_ordinal FROM cache.pack_locs
               WHERE cache_key=? AND file_path=? ORDER BY row_ordinal""",
            (layer_id, f["path"], cache_key, f["path"]),
        )
        snap.execute(
            """INSERT INTO loc_effective(key,text,layer_id,file_path)
               SELECT key,text,?,? FROM cache.pack_locs
               WHERE cache_key=? AND file_path=? ORDER BY row_ordinal
               ON CONFLICT(key) DO UPDATE SET text=excluded.text,
                   layer_id=excluded.layer_id, file_path=excluded.file_path""",
            (layer_id, f["path"], cache_key, f["path"]),
        )
    for f in files:
        if f["kind"] != "db" or f["error"]:
            continue
        table = f["table_name"]
        if not table:
            continue
        if f["is_datacore"]:
            snap.execute("DELETE FROM effective_rows WHERE table_name=?", (table,))
        snap.execute(
            """INSERT INTO row_versions(table_name,row_key,layer_id,file_path,is_datacore,row_ordinal,data_json)
               SELECT table_name,row_key,?,?,?,row_ordinal,data_json FROM cache.pack_rows
               WHERE cache_key=? AND table_name=? AND file_path=? ORDER BY row_ordinal""",
            (layer_id, f["path"], f["is_datacore"], cache_key, table, f["path"]),
        )
        snap.execute(
            """INSERT INTO effective_rows(table_name,row_key,data_json,layer_id,file_path,is_datacore)
               SELECT table_name,row_key,data_json,?,?,? FROM cache.pack_rows
               WHERE cache_key=? AND table_name=? AND file_path=? ORDER BY row_ordinal
               ON CONFLICT(table_name,row_key) DO UPDATE SET data_json=excluded.data_json,
                   layer_id=excluded.layer_id, file_path=excluded.file_path, is_datacore=excluded.is_datacore""",
            (layer_id, f["path"], f["is_datacore"], cache_key, table, f["path"]),
        )


def _insert_relations(snap: sqlite3.Connection, defs: dict):
    seen = set()
    for table, d in defs.items():
        definition = d.get("definition")
        if not isinstance(definition, dict):
            continue
        for col in definition.get("columns", []):
            ref = col.get("is_reference")
            if not (isinstance(ref, (list, tuple)) and len(ref) >= 2):
                continue
            to_table, to_column = str(ref[0]), str(ref[1])
            rid = "%s.%s->%s.%s" % (table, col.get("name"), to_table, to_column)
            if rid in seen:
                continue
            seen.add(rid)
            snap.execute(
                "INSERT OR IGNORE INTO relations(id,from_table,from_column,to_table,to_column,source,cardinality,status) "
                "VALUES(?,?,?,?,?, 'rpfm_schema', 'N:1', 'schema')",
                (rid, table, col.get("name"), to_table, to_column),
            )


def ingest_snapshot(job, official_names=None, mod_paths=None) -> dict:
    t0 = time.time()
    cfgmod.ensure_dirs()
    cfg = cfgmod.load_config()
    game_root = Path(cfg["game_root"])
    job.log("游戏目录：%s" % game_root)
    mode = "selected" if (official_names is not None or mod_paths is not None) else "default"
    job.log("pack 选择模式：%s" % ("本次勾选" if mode == "selected" else "默认"))
    job.set_progress(1, "读取 pack 索引与加载顺序")
    layers, warnings = build_layer_plan(
        game_root, job.log, official_names=official_names, mod_paths=mod_paths,
    )
    job.log("加载层共 %d 个" % len(layers))

    # 先把有数据的层整理出来
    data_tables = []
    for layer in layers:
        for f in layer.get("db_files", []):
            data_tables.append(f["table"])
    table_names = sorted(set(data_tables))
    job.log("涉及 DB 表 %d 张" % len(table_names))

    # RPFM 服务
    from . import rpfm as rpfm_mod
    manager = rpfm_mod.get_manager()
    st = manager.ensure_running()
    job.log("RPFM 服务已就绪：version=%s pid=%s" % (st.get("version"), st.get("pid")))
    rpfm_version = str(st.get("version") or "")
    session = manager.session()
    ok, set_res = session.call_tool("set_game", {"game": "attila"}, timeout=900)
    if not ok:
        raise RpfmError("RPFM set_game attila 失败：%s" % _definition_error_text(set_res))
    session.call_tool("close_all_packs", timeout=120)

    cache = CacheStore()
    schema_fp = ""
    try:
        # schema 指纹
        ok, stables = session.call_tool("schema_tables", {"prefix": ""}, timeout=300)
        if not ok:
            raise RpfmError("无法读取 RPFM schema：%s" % _definition_error_text(stables))
        schema_sig = {"tables": (stables or {}).get("tables", {}), "rpfm_version": rpfm_version}
        schema_fp = sha256_text(compact_json(schema_sig))
        job.log("schema 指纹：%s" % schema_fp[:16])
        defs = _fetch_definitions(session, cache, schema_fp, table_names, job.log, job)
        cache.commit()
        missing_schema = [t for t, d in defs.items() if d.get("definition") is None]
        if missing_schema:
            job.log("schema 缺失/无法读取的表 %d 张：%s" % (len(missing_schema), ", ".join(missing_schema[:10])))

        # 每个数据层读取并缓存
        data_layers = [l for l in layers if l.get("db_files") or l.get("loc_files")]
        total_data_layers = len(data_layers)
        done_layers = 0
        for layer in layers:
            if not (layer.get("db_files") or layer.get("loc_files")):
                layer["cache_key"] = None
                layer["imported_rows"] = 0
                layer["imported_loc_rows"] = 0
                continue
            job.set_progress(15 + int(55 * done_layers / max(1, total_data_layers)), "读取/缓存 %s" % layer["name"])
            job.log("处理加载层 %d/%d：%s" % (layer["order"], len(layers), layer["name"]))
            pack_sha = sha256_file(layer["path"])
            layer["sha256"] = pack_sha
            cache_key = sha256_text("%s|%s|%s|v1" % (pack_sha, schema_fp, rpfm_version or ""))
            layer["cache_key"] = cache_key
            layer["schema_fingerprint"] = schema_fp
            if cache.is_pack_cached(cache_key):
                job.log("  缓存命中：%s" % layer["name"])
            else:
                _read_pack_into_cache(session, cache, layer, cache_key, defs, job, job.log)
            counts = cache.pack_counts(cache_key)
            layer["imported_rows"] = counts["rows"]
            layer["imported_loc_rows"] = counts["locs"]
            done_layers += 1

        # 组装快照
        job.set_progress(72, "组装快照")
        registry = SnapshotRegistry()
        snapshot_id = time.strftime("snap_%Y%m%d_%H%M%S")
        suffix = 2
        base_id = snapshot_id
        while registry.path_for(snapshot_id).exists():
            snapshot_id = "%s_%d" % (base_id, suffix)
            suffix += 1
        snap_path = registry.path_for(snapshot_id)
        snap = sqlite3.connect(str(snap_path))
        try:
            snap.execute("PRAGMA journal_mode=DELETE")
            snap.execute("PRAGMA synchronous=NORMAL")
            init_snapshot_db(snap)
            snap.execute("ATTACH DATABASE ? AS cache", (str(cfgmod.CACHE_DB),))
            snap.execute("INSERT OR REPLACE INTO meta(key,value) VALUES('snapshot_id',?)", (snapshot_id,))
            snap.execute("INSERT OR REPLACE INTO meta(key,value) VALUES('game_root',?)", (str(game_root),))
            snap.execute("INSERT OR REPLACE INTO meta(key,value) VALUES('rpfm_version',?)", (rpfm_version,))
            snap.execute("INSERT OR REPLACE INTO meta(key,value) VALUES('schema_fingerprint',?)", (schema_fp,))
            snap.execute("INSERT OR REPLACE INTO meta(key,value) VALUES('app_version',?)", (cfgmod.APP_VERSION,))
            snap.execute("INSERT OR REPLACE INTO meta(key,value) VALUES('pack_selection_mode',?)", (mode,))
            snap.execute("INSERT OR REPLACE INTO meta(key,value) VALUES('selected_packs_json',?)",
                         (compact_json([layer["name"] for layer in layers]),))
            snap.execute("INSERT OR REPLACE INTO meta(key,value) VALUES('selected_official_packs_json',?)",
                         (compact_json([layer["name"] for layer in layers if layer.get("layer_group") == "official"]),))
            snap.execute("INSERT OR REPLACE INTO meta(key,value) VALUES('selected_mod_paths_json',?)",
                         (compact_json([str(layer["path"]) for layer in layers if layer.get("layer_group") == "mod"]),))

            # 层
            for layer in layers:
                snap.execute(
                    """INSERT INTO layers(id,name,path,layer_group,kind,pack_type,pack_magic,size,mtime,sha256,
                       file_count,db_file_count,loc_file_count,imported_rows,imported_loc_rows,resource_only,
                       cache_key,status,note,error)
                       VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (
                        layer["order"], layer["name"], str(layer["path"]), layer.get("layer_group"), layer.get("kind"),
                        layer.get("pack_type"), layer.get("pack_magic"), layer.get("size"),
                        layer["path"].stat().st_mtime if layer["path"].exists() else None, layer.get("sha256"),
                        layer.get("file_count"), len(layer.get("db_files", [])), len(layer.get("loc_files", [])),
                        layer.get("imported_rows", 0), layer.get("imported_loc_rows", 0), layer.get("resource_only", 0),
                        layer.get("cache_key"), "ok" if not layer.get("inventory_error") else "error",
                        layer.get("note"), layer.get("inventory_error"),
                    ),
                )
                cache_key = layer.get("cache_key")
                if cache_key:
                    snap.execute(
                        """INSERT INTO db_files(table_name,layer_id,path,is_datacore,file_order,row_count,status,error)
                           SELECT table_name,?,path,is_datacore,file_order,row_count,
                                  CASE WHEN error IS NULL THEN 'ok' ELSE 'error' END,error
                           FROM cache.pack_files WHERE cache_key=? AND kind='db' ORDER BY file_order""",
                        (layer["order"], cache_key),
                    )
                    snap.execute(
                        """INSERT INTO loc_files(layer_id,path,file_order,row_count,status,error)
                           SELECT ?,path,file_order,row_count,
                                  CASE WHEN error IS NULL THEN 'ok' ELSE 'error' END,error
                           FROM cache.pack_files WHERE cache_key=? AND kind='loc' ORDER BY file_order""",
                        (layer["order"], cache_key),
                    )
            snap.commit()

            # 表
            for table, d in defs.items():
                definition = d.get("definition")
                key_cols = d.get("key_columns") or []
                snap.execute(
                    """INSERT OR REPLACE INTO tables(name,schema_known,schema_name,schema_version,definition_json,
                       key_columns_json,key_kind,error) VALUES(?,?,?,?,?,?,?,?)""",
                    (
                        table, 1 if definition is not None else 0, d.get("schema_name"), d.get("version"),
                        compact_json(definition) if definition is not None else None,
                        compact_json(key_cols), d.get("key_kind"), d.get("error"),
                    ),
                )
            _insert_relations(snap, defs)
            snap.commit()

            for idx, layer in enumerate(layers, start=1):
                cache_key = layer.get("cache_key")
                if cache_key:
                    _apply_layer_to_snapshot(snap, cache, layer["order"], cache_key)
                snap.commit()
                job.set_progress(74 + int(22 * idx / max(1, len(layers))), "写入快照 %d/%d" % (idx, len(layers)))

            snap.execute("""UPDATE tables SET
                effective_rows=(SELECT COUNT(*) FROM effective_rows e WHERE e.table_name=tables.name),
                db_files=(SELECT COUNT(*) FROM db_files f WHERE f.table_name=tables.name),
                has_datacore=CASE WHEN EXISTS(SELECT 1 FROM db_files f WHERE f.table_name=tables.name AND f.is_datacore=1) THEN 1 ELSE 0 END""")
            # 缺 schema 的表错误状态
            snap.execute("UPDATE tables SET error=COALESCE(error,'RPFM schema 缺失') WHERE schema_known=0 AND error IS NULL")
            snap.execute("INSERT OR REPLACE INTO meta(key,value) VALUES('created_at',?)", (now_iso(),))
            snap.execute("INSERT OR REPLACE INTO meta(key,value) VALUES('activated_at',?)", (now_iso(),))
            snap.execute("INSERT OR REPLACE INTO meta(key,value) VALUES('warnings_json',?)", (json.dumps(warnings, ensure_ascii=False),))
            snap.execute("INSERT OR REPLACE INTO meta(key,value) VALUES('official_manifest_source',?)",
                         (json.loads(cfgmod.OFFICIAL_PACKS_PATH.read_text(encoding="utf-8")).get("source", ""),))
            total_rows = snap.execute("SELECT COUNT(*) FROM effective_rows").fetchone()[0]
            total_locs = snap.execute("SELECT COUNT(*) FROM loc_effective").fetchone()[0]
            total_tables = snap.execute("SELECT COUNT(*) FROM tables").fetchone()[0]
            snap.execute("INSERT OR REPLACE INTO meta(key,value) VALUES('total_rows',?)", (str(total_rows),))
            snap.execute("INSERT OR REPLACE INTO meta(key,value) VALUES('total_loc_keys',?)", (str(total_locs),))
            snap.execute("INSERT OR REPLACE INTO meta(key,value) VALUES('total_tables',?)", (str(total_tables),))
            snap.execute("INSERT OR REPLACE INTO meta(key,value) VALUES('elapsed_seconds',?)",
                         (str(round(time.time() - t0, 1)),))
            snap.commit()
            snap.execute("DETACH DATABASE cache")
            snap.commit()
        except Exception:
            snap.close()
            try:
                snap_path.unlink()
            except OSError:
                pass
            raise
        finally:
            try:
                snap.close()
            except Exception:
                pass
        registry.set_active(snapshot_id)
        job.log("快照 %s 完成：表 %d，生效行 %d，loc %d，用时 %.1fs" % (
            snapshot_id, total_tables, total_rows, total_locs, time.time() - t0))
        job.set_progress(100, "快照完成")
        return {
            "snapshot_id": snapshot_id, "tables": total_tables, "rows": total_rows,
            "loc_keys": total_locs, "elapsed_seconds": round(time.time() - t0, 1),
            "layers": len(layers), "selected_packs": [layer["name"] for layer in layers],
            "mod_packs": [str(layer["path"]) for layer in layers if layer.get("layer_group") == "mod"],
        }
    finally:
        try:
            session.call_tool("close_all_packs", timeout=120)
        except Exception:
            pass
        cache.close()
