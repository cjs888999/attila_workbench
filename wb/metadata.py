"""数据字典与关系注册表的文本元数据存储。"""

from __future__ import annotations

import json
import re
from pathlib import Path

from . import config as cfgmod
from .util import atomic_write_json, now_iso, read_json

DOC_STATES = ("official", "verified", "ai_draft", "todo")
STATE_LABELS = {
    "official": "官方原文",
    "verified": "已人工核对",
    "ai_draft": "AI 初稿待核对",
    "todo": "待补充",
}
TABLE_DOC_KEYS = ("name_zh", "name_en", "description_zh", "description_en")
COLUMN_DOC_KEYS = ("name_zh", "description_zh", "description_en")


def _empty_doc() -> dict:
    return {"text": "", "status": "todo"}


def normalize_doc(value) -> dict:
    if not isinstance(value, dict):
        return _empty_doc()
    text = value.get("text")
    text = "" if text is None else str(text)
    status = value.get("status", "todo")
    if status not in DOC_STATES:
        status = "todo"
    return {"text": text, "status": status}


def _doc_meaningful(doc: dict) -> bool:
    return bool(doc.get("text", "").strip()) or (doc.get("status") or "todo") != "todo"


def _clean_doc(doc: dict) -> dict | None:
    doc = normalize_doc(doc)
    if not _doc_meaningful(doc):
        return None
    return doc


def import_draft_doc(value) -> dict | None:
    """把外部批量导入的一条文本规范化为 AI 初稿；不信任传入的状态。"""
    if isinstance(value, dict):
        text = value.get("text")
        if text is None:
            text = value.get("value")
    else:
        text = value
    if text is None:
        return None
    text = str(text)
    if not text.strip():
        return None
    return {"text": text, "status": "ai_draft"}


def merge_import_doc(existing, incoming: dict | None, overwrite: bool = False) -> tuple[dict, bool, bool]:
    """合并 AI 初稿导入；返回 (结果, 是否更新, 是否跳过)。

    已人工核对/官方条目永远不被批量导入覆盖；overwrite 只对已存在的 AI 初稿生效。
    """
    current = normalize_doc(existing)
    if incoming is None:
        return current, False, False
    meaningful = bool(current.get("text", "").strip())
    if meaningful:
        if current.get("status") in ("verified", "official"):
            return current, False, True
        if not overwrite:
            return current, False, True
        if current.get("text") == incoming.get("text") and current.get("status") == "ai_draft":
            return current, False, True
    return incoming, True, False


def _safe_table_file(table: str) -> bool:
    return bool(table) and bool(re.match(r"^[A-Za-z0-9_.-]+$", table)) and ".." not in table


def dictionary_path(table: str) -> Path:
    if not _safe_table_file(table):
        raise ValueError("表名不能用作元数据文件名：%s" % table)
    return cfgmod.DICTIONARY_DIR / ("%s.json" % table)


class DictionaryStore:
    """每张表一个 JSON 文件；文件只保存人工/AI 的补充说明，技术骨架来自快照。"""

    def load_curated(self, table: str) -> dict:
        path = dictionary_path(table)
        data = read_json(path, {})
        if not isinstance(data, dict):
            data = {}
        return self._clean_curated(data, table)

    def load_raw(self, table: str) -> dict | None:
        path = dictionary_path(table)
        if not path.exists():
            return None
        return read_json(path)

    def _clean_curated(self, data: dict, table: str) -> dict:
        out = {"table": table}
        table_doc = {}
        raw_td = data.get("table_doc") if isinstance(data.get("table_doc"), dict) else {}
        for key in TABLE_DOC_KEYS:
            cleaned = _clean_doc(raw_td.get(key, {}))
            if cleaned:
                table_doc[key] = cleaned
        if table_doc:
            out["table_doc"] = table_doc
        domain = data.get("domain")
        if isinstance(domain, str) and domain.strip():
            out["domain"] = domain.strip()
        cols = {}
        raw_cols = data.get("columns") if isinstance(data.get("columns"), dict) else {}
        for col, raw in raw_cols.items():
            if not isinstance(raw, dict):
                continue
            entry = {}
            for key in COLUMN_DOC_KEYS:
                cleaned = _clean_doc(raw.get(key, {}))
                if cleaned:
                    entry[key] = cleaned
            values = []
            raw_values = raw.get("values")
            if isinstance(raw_values, list):
                seen = set()
                for item in raw_values:
                    if not isinstance(item, dict):
                        continue
                    value = item.get("value")
                    if value is None:
                        continue
                    value = str(value)
                    if value in seen:
                        continue
                    seen.add(value)
                    zh = _clean_doc(item.get("zh", {}))
                    en = _clean_doc(item.get("en", {}))
                    if zh or en:
                        values.append({"value": value, "zh": zh or _empty_doc(), "en": en or _empty_doc()})
            if values:
                entry["values"] = values
            if entry:
                cols[str(col)] = entry
        if cols:
            out["columns"] = cols
        return out

    def save_curated(self, table: str, curated: dict) -> dict:
        if not _safe_table_file(table):
            raise ValueError("表名不能用作元数据文件名：%s" % table)
        data = self._clean_curated(curated if isinstance(curated, dict) else {}, table)
        data["updated_at"] = now_iso()
        atomic_write_json(dictionary_path(table), data)
        return data

    def table_doc_for_merge(self, table: str) -> dict:
        return self.load_curated(table)

    def coverage_for_table(self, table: str, column_count: int, curated: dict | None = None) -> dict:
        curated = curated if curated is not None else self.load_curated(table)
        table_doc = curated.get("table_doc", {})
        table_written = any(d.get("text", "").strip() for d in table_doc.values())
        columns = curated.get("columns", {})
        documented = verified = ai_draft = 0
        values_written = 0
        for col_entry in columns.values():
            zh = col_entry.get("description_zh", {})
            if zh.get("text", "").strip():
                documented += 1
                if zh.get("status") == "verified":
                    verified += 1
                elif zh.get("status") == "ai_draft":
                    ai_draft += 1
            for item in col_entry.get("values", []):
                if item.get("zh", {}).get("text", "").strip() or item.get("en", {}).get("text", "").strip():
                    values_written += 1
        return {
            "columns": column_count,
            "documented_columns": documented,
            "verified_columns": verified,
            "ai_draft_columns": ai_draft,
            "todo_columns": max(0, column_count - documented),
            "table_documented": table_written,
            "values_documented": values_written,
        }


def merged_dictionary(table: str, schema_known: bool, definition: dict | None, curated: dict) -> dict:
    """把 RPFM schema 骨架和人工/AI 补充说明合并成界面使用的结构。"""
    curated = curated if isinstance(curated, dict) else {}
    td = curated.get("table_doc", {})
    table = {
        "name": table,
        "domain": curated.get("domain", ""),
        "name_zh": normalize_doc(td.get("name_zh", {})),
        "name_en": normalize_doc(td.get("name_en", {})),
        "description_zh": normalize_doc(td.get("description_zh", {})),
        "description_en": normalize_doc(td.get("description_en", {})),
    }
    cols = curated.get("columns", {})
    columns = []
    raw_columns = (definition or {}).get("columns", []) if schema_known else []
    for col in raw_columns:
        name = col.get("name", "")
        cd = cols.get(name, {})
        schema_desc = col.get("description") or ""
        ref = col.get("is_reference")
        columns.append({
            "name": name,
            "field_type": col.get("field_type"),
            "is_key": bool(col.get("is_key")),
            "default_value": col.get("default_value"),
            "lookup": col.get("lookup"),
            "unused": bool(col.get("unused")),
            "is_filename": bool(col.get("is_filename")),
            "is_reference": ({"table": ref[0], "column": ref[1]} if isinstance(ref, (list, tuple)) and len(ref) >= 2 else None),
            "schema_description": {
                "text": schema_desc,
                "status": "official" if schema_desc.strip() else "todo",
            },
            "name_zh": normalize_doc(cd.get("name_zh", {})),
            "description_zh": normalize_doc(cd.get("description_zh", {})),
            "description_en": normalize_doc(cd.get("description_en", {})),
            "values": [
                {
                    "value": v.get("value", ""),
                    "zh": normalize_doc(v.get("zh", {})),
                    "en": normalize_doc(v.get("en", {})),
                }
                for v in cd.get("values", [])
            ],
        })
    return {
        "table": table,
        "columns": columns,
        "state_labels": STATE_LABELS,
        "states": list(DOC_STATES),
    }


class RelationStore:
    """显式关系来自 RPFM schema；这里保存人工补充的隐式关系、loc 约定和关系标注。"""

    def load(self) -> dict:
        data = read_json(cfgmod.RELATIONS_PATH, {})
        if not isinstance(data, dict):
            data = {}
        annotations = data.get("annotations") if isinstance(data.get("annotations"), dict) else {}
        implicit = data.get("implicit") if isinstance(data.get("implicit"), list) else []
        loc_patterns = data.get("loc_patterns") if isinstance(data.get("loc_patterns"), list) else []
        return {"version": 1, "annotations": annotations, "implicit": implicit, "loc_patterns": loc_patterns}

    def save(self, data: dict) -> dict:
        clean = {
            "version": 1,
            "annotations": data.get("annotations") if isinstance(data.get("annotations"), dict) else {},
            "implicit": data.get("implicit") if isinstance(data.get("implicit"), list) else [],
            "loc_patterns": data.get("loc_patterns") if isinstance(data.get("loc_patterns"), list) else [],
        }
        clean["updated_at"] = now_iso()
        atomic_write_json(cfgmod.RELATIONS_PATH, clean)
        return clean

    def annotate(self, relation_id: str, annotation: dict) -> dict:
        data = self.load()
        annotation = annotation if isinstance(annotation, dict) else {}
        status = annotation.get("status", "todo")
        if status not in DOC_STATES:
            status = "todo"
        cur = data["annotations"].get(relation_id, {})
        cur.update({
            "role_zh": str(annotation.get("role_zh", cur.get("role_zh", "")) or ""),
            "role_en": str(annotation.get("role_en", cur.get("role_en", "")) or ""),
            "cardinality": str(annotation.get("cardinality", cur.get("cardinality", "")) or ""),
            "status": status,
            "notes": str(annotation.get("notes", cur.get("notes", "")) or ""),
        })
        if annotation.get("required") is not None:
            cur["required"] = bool(annotation.get("required"))
        data["annotations"][relation_id] = cur
        self.save(data)
        return cur

    def add_implicit(self, item: dict) -> dict:
        data = self.load()
        item = dict(item) if isinstance(item, dict) else {}
        if not item.get("id"):
            item["id"] = "implicit:%s.%s->%s" % (
                item.get("from_table", "?"), ",".join(item.get("from_columns") or []),
                item.get("to_table", "?"))
        if item.get("status") not in DOC_STATES:
            item["status"] = "todo"
        item.setdefault("source", "implicit")
        # 同 id 替换，避免重复
        data["implicit"] = [x for x in data["implicit"] if x.get("id") != item["id"]]
        data["implicit"].append(item)
        self.save(data)
        return item

    def delete_implicit(self, item_id: str) -> bool:
        data = self.load()
        before = len(data["implicit"])
        data["implicit"] = [x for x in data["implicit"] if x.get("id") != item_id]
        if len(data["implicit"]) == before:
            return False
        self.save(data)
        return True


def relation_rows(conn, relation_store: RelationStore, table: str | None = None) -> list[dict]:
    """合并 schema 显式关系、标注和隐式关系。"""
    store = relation_store.load()
    annotations = store["annotations"]
    out = []
    sql = "SELECT id,from_table,from_column,to_table,to_column,cardinality,status,notes FROM relations"
    params = []
    if table:
        sql += " WHERE from_table=? OR to_table=?"
        params = [table, table]
    sql += " ORDER BY from_table,from_column,to_table,to_column"
    rows = list(conn.execute(sql, params))
    target_names = sorted({r["to_table"] for r in rows})
    target_tables = {}
    if target_names:
        placeholders = ",".join("?" for _ in target_names)
        for t in conn.execute(
            "SELECT name,schema_known,definition_json FROM tables WHERE name IN (%s)" % placeholders,
            target_names,
        ):
            target_tables[t["name"]] = t

    def target_state(to_table: str, to_column: str) -> tuple[str, str]:
        entry = target_tables.get(to_table)
        if entry is None:
            return "unconfirmed", "目标表未出现在当前加载的数据表中，无法确认引用"
        if not entry["schema_known"] or not entry["definition_json"]:
            return "unconfirmed", "目标表缺少 RPFM schema，无法确认引用"
        try:
            definition = json.loads(entry["definition_json"])
            columns = {col.get("name") for col in definition.get("columns", [])}
        except Exception:
            return "unconfirmed", "目标表 schema 无法解析，无法确认引用"
        if not columns:
            return "unconfirmed", "目标表 schema 没有列定义，无法确认引用"
        if to_column not in columns:
            return "missing", "目标列不在目标表 schema 中"
        return "ok", ""

    for r in rows:
        rid = r["id"]
        ann = annotations.get(rid, {})
        target_status, target_issue = target_state(r["to_table"], r["to_column"])
        out.append({
            "id": rid,
            "kind": "schema",
            "from_table": r["from_table"],
            "from_columns": [r["from_column"]],
            "to_table": r["to_table"],
            "to_columns": [r["to_column"]],
            "cardinality": ann.get("cardinality") or r["cardinality"] or "N:1",
            "role_zh": ann.get("role_zh", ""),
            "role_en": ann.get("role_en", ""),
            "status": ann.get("status") or "official",
            "source": "rpfm_schema",
            "notes": ann.get("notes", ""),
            "required": (bool(ann.get("required")) if ann.get("required") is not None else None),
            "target_state": target_status,
            "target_issue": target_issue,
        })
    for it in store["implicit"]:
        if table and it.get("from_table") != table and it.get("to_table") != table:
            continue
        out.append({
            "id": it.get("id", ""), "kind": "implicit",
            "from_table": it.get("from_table", ""),
            "from_columns": it.get("from_columns") or [],
            "to_table": it.get("to_table", ""),
            "to_columns": it.get("to_columns") or [],
            "cardinality": it.get("cardinality", ""),
            "role_zh": it.get("role_zh", ""), "role_en": it.get("role_en", ""),
            "status": it.get("status", "todo"),
            "source": it.get("source", "implicit"),
            "notes": it.get("notes", ""),
            "required": (bool(it.get("required")) if it.get("required") is not None else None),
        })
    for it in store["loc_patterns"]:
        if table and it.get("from_table") != table:
            continue
        out.append({
            "id": it.get("id", ""), "kind": "loc",
            "from_table": it.get("from_table", ""),
            "from_columns": it.get("from_columns") or [],
            "to_table": "loc",
            "to_columns": it.get("keys") or [],
            "cardinality": it.get("cardinality", "N:1"),
            "role_zh": it.get("role_zh", ""), "role_en": it.get("role_en", ""),
            "status": it.get("status", "todo"),
            "source": "loc_pattern",
            "notes": it.get("notes", ""),
            "required": (bool(it.get("required")) if it.get("required") is not None else None),
        })
    return out
