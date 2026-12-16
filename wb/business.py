"""元数据驱动的业务对象查询。

业务对象定义在 workbench/meta/business_objects.json。字段来源解析、关系展开
都读取当前快照里的 effective_rows / loc_effective / relations。
"""

from __future__ import annotations

import json
import re
import sqlite3
from pathlib import Path

from . import config as cfgmod
from .util import key_text, now_iso, read_json

_CJK_GAP = re.compile(r"(?<=[\u4e00-\u9fff])\s+(?=[\u4e00-\u9fff])")
_CJK_PUNCT_AFTER = re.compile(r"(?<=[，。；：！？、）])\s+")
_CJK_PUNCT_BEFORE = re.compile(r"\s+(?=[，。；：！？、）])")
_MARKUP = re.compile(r"\[\[.*?\]\]")
_TEMPLATE = re.compile(r"\{([A-Za-z0-9_]+)\}")


def clean_loc_text(text: str) -> str:
    if not isinstance(text, str):
        return text
    text = _MARKUP.sub("", text)
    text = _CJK_GAP.sub("", text)
    text = _CJK_PUNCT_AFTER.sub("", text)
    text = _CJK_PUNCT_BEFORE.sub("", text)
    return text.strip()


def _json_path(column: str) -> str:
    return '$."' + column.replace('"', '""') + '"'


def _key_for_match(value) -> str:
    if isinstance(value, str):
        return value
    if value is None:
        return ""
    return key_text(value)


class BusinessObjectStore:
    def __init__(self):
        self._path = cfgmod.META_DIR / "business_objects.json"
        self._cache = None
        self._mtime = None

    def load(self) -> dict:
        if not self._path.exists():
            return {"version": 1, "objects": []}
        mtime = self._path.stat().st_mtime
        if self._cache is not None and self._mtime == mtime:
            return self._cache
        data = read_json(self._path, {})
        if not isinstance(data, dict) or not isinstance(data.get("objects"), list):
            raise ValueError("business_objects.json 格式无效")
        self._cache = data
        self._mtime = mtime
        return data

    def objects(self) -> list[dict]:
        return self.load().get("objects", [])

    def get(self, object_id: str) -> dict | None:
        for obj in self.objects():
            if obj.get("id") == object_id:
                return obj
        return None

    def summaries(self) -> list[dict]:
        out = []
        for obj in self.objects():
            out.append({
                "id": obj.get("id", ""),
                "name_zh": obj.get("name_zh", ""),
                "name_en": obj.get("name_en", ""),
                "description": obj.get("description", ""),
                "primary_table": obj.get("primary_table", ""),
                "primary_key": obj.get("primary_key", ""),
                "display_field": obj.get("display_field", ""),
            })
        return out


class BusinessResolver:
    def __init__(self, conn: sqlite3.Connection, overlay=None):
        self.conn = conn
        self.overlay = overlay
        self.conn.row_factory = sqlite3.Row
        self.objects = []
        self._layers = None
        self._relations = None
        self._loc_cache = {}
        self._row_cache = {}
        self._keys_cache = {}
        self._related_cache = {}

    # ---------- 基础读取 ----------

    def _layers_map(self) -> dict:
        if self._layers is None:
            self._layers = {}
            for r in self.conn.execute("SELECT id,name,layer_group,kind FROM layers"):
                self._layers[r["id"]] = dict(r)
        return self._layers

    def source(self, layer_id, file_path=None, is_datacore=False) -> dict:
        layer = self._layers_map().get(layer_id, {})
        return {
            "layer_id": layer_id,
            "pack": layer.get("name"),
            "layer_group": layer.get("layer_group"),
            "kind": layer.get("kind"),
            "file": file_path,
            "is_datacore": bool(is_datacore),
        }

    def _normalize_source(self, source):
        if not source:
            return None
        kind = source.get("kind")
        if kind == "base":
            return self.source(source.get("layer_id"), source.get("file"), bool(source.get("is_datacore")))
        if kind == "project":
            out = dict(source)
            out["pack"] = "工程文件"
            out["file"] = None
            out["is_datacore"] = False
            return out
        return source

    def _with_base_source(self, source, base_source):
        normalized = self._normalize_source(source)
        if normalized and base_source:
            normalized = dict(normalized)
            normalized["base_source"] = self._normalize_source(base_source)
        return normalized

    def _relations_map(self) -> dict:
        if self._relations is None:
            self._relations = {}
            for r in self.conn.execute(
                "SELECT id,from_table,from_column,to_table,to_column,cardinality,status FROM relations"
            ):
                self._relations[r["id"]] = dict(r)
        return self._relations

    def _table_keys(self, table: str) -> list[str]:
        if table in self._keys_cache:
            return self._keys_cache[table]
        row = self.conn.execute("SELECT key_columns_json FROM tables WHERE name=?", (table,)).fetchone()
        try:
            keys = json.loads(row["key_columns_json"] or "[]") if row else []
        except Exception:
            keys = []
        self._keys_cache[table] = keys
        return keys

    def _loc(self, key: str):
        if key in self._loc_cache:
            return self._loc_cache[key]
        if self.overlay is not None:
            loc = self.overlay.effective_loc(key)
            if not loc.get("present") or loc.get("text") is None:
                self._loc_cache[key] = None
                return None
            source = self._normalize_source(loc.get("source"))
            result = {
                "text": loc.get("text"),
                "layer_id": source.get("layer_id") if source else None,
                "file_path": source.get("file") if source else None,
                "source": source,
            }
            if loc.get("base_source"):
                result["base_source"] = self._normalize_source(loc.get("base_source"))
            self._loc_cache[key] = result
            return result
        row = self.conn.execute(
            "SELECT text,layer_id,file_path FROM loc_effective WHERE key=?", (key,)
        ).fetchone()
        if not row:
            self._loc_cache[key] = None
            return None
        result = {"text": row["text"], "layer_id": row["layer_id"], "file_path": row["file_path"]}
        self._loc_cache[key] = result
        return result

    def _row(self, table: str, row_key: str):
        cache_key = (table, row_key)
        if cache_key in self._row_cache:
            return self._row_cache[cache_key]
        if self.overlay is not None:
            row = self.overlay.effective_row(table, row_key)
            if not row.get("present"):
                self._row_cache[cache_key] = None
                return None
            result = {
                "row_key": row_key, "data": row.get("data") or {},
                "source": self._with_base_source(row.get("source"), row.get("base_source")),
                "field_sources": {
                    column: self._with_base_source(src, row.get("base_source"))
                    for column, src in (row.get("field_sources") or {}).items()
                },
                "default_source": self._with_base_source(
                    row.get("default_source") or row.get("source"), row.get("base_source")
                ),
            }
            self._row_cache[cache_key] = result
            return result
        row = self.conn.execute(
            "SELECT row_key,data_json,layer_id,file_path,is_datacore FROM effective_rows "
            "WHERE table_name=? AND row_key=?", (table, row_key),
        ).fetchone()
        if not row:
            self._row_cache[cache_key] = None
            return None
        try:
            data = json.loads(row["data_json"])
        except Exception:
            data = {}
        result = {
            "row_key": row["row_key"], "data": data,
            "source": self.source(row["layer_id"], row["file_path"], row["is_datacore"]),
        }
        self._row_cache[cache_key] = result
        return result

    def _rows(self, table: str, match_column: str = None, match_value=None, limit=None) -> list[dict]:
        if self.overlay is not None:
            rows, _ = self.overlay.effective_table(table)
            keys = []
            for row_key, data in rows.items():
                if not isinstance(data, dict):
                    continue
                if match_column is not None and data.get(match_column) != match_value:
                    continue
                keys.append(row_key)
            keys.sort()
            if limit:
                keys = keys[:int(limit)]
            out = []
            for row_key in keys:
                effective = self.overlay.effective_row(table, row_key)
                if not effective.get("present"):
                    continue
                out.append({
                    "row_key": row_key, "data": effective.get("data") or {},
                    "source": self._with_base_source(
                        effective.get("source"), effective.get("base_source")
                    ),
                    "field_sources": {
                        column: self._with_base_source(src, effective.get("base_source"))
                        for column, src in (effective.get("field_sources") or {}).items()
                    },
                    "default_source": self._with_base_source(
                        effective.get("default_source") or effective.get("source"),
                        effective.get("base_source"),
                    ),
                })
            return out
        sql = "SELECT row_key,data_json,layer_id,file_path,is_datacore FROM effective_rows WHERE table_name=?"
        params = [table]
        if match_column is not None:
            sql += " AND json_extract(data_json, ?) = ?"
            params += [_json_path(match_column), match_value]
        sql += " ORDER BY row_key"
        if limit:
            sql += " LIMIT ?"
            params.append(limit)
        out = []
        for r in self.conn.execute(sql, params):
            try:
                data = json.loads(r["data_json"])
            except Exception:
                data = {}
            out.append({
                "row_key": r["row_key"], "data": data,
                "source": self.source(r["layer_id"], r["file_path"], r["is_datacore"]),
            })
        return out

    # ---------- 字段绑定 ----------

    @staticmethod
    def _format(template: str, data: dict) -> str:
        def repl(m):
            key = m.group(1)
            if key not in data or data.get(key) is None:
                return ""
            val = data.get(key)
            return val if isinstance(val, str) else key_text(val)
        return _TEMPLATE.sub(repl, template)

    def _transform(self, raw, binding: dict):
        if raw is None:
            return None, None
        value = raw
        part = binding.get("part")
        if isinstance(value, str) and isinstance(part, dict):
            sep = part.get("separator", "||")
            idx = int(part.get("index", 0))
            pieces = value.split(sep)
            value = pieces[idx] if 0 <= idx < len(pieces) else ""
        if isinstance(value, str) and binding.get("clean", True):
            value = clean_loc_text(value)
        return raw, value

    def _loc_result(self, text, binding: dict, key: str, layer_id, file_path, extra=None,
                    source=None, base_source=None) -> dict:
        raw, value = self._transform(text, binding)
        src = dict(source) if isinstance(source, dict) else self.source(layer_id, file_path)
        src["loc_key"] = key
        if base_source:
            src["base_source"] = base_source
        result = {
            "value": value, "raw": raw, "found": bool(value is not None and (not isinstance(value, str) or value.strip())),
            "source": src, "loc_key": key,
        }
        if extra:
            result.update(extra)
        return result

    def resolve_binding(self, binding: dict, data: dict, row_source: dict, table_name: str,
                        diagnostics: bool = False, field_sources: dict | None = None,
                        default_source: dict | None = None) -> dict:
        if not isinstance(binding, dict):
            return {"value": None, "raw": None, "found": False, "source": None, "error": "绑定不是对象"}
        kind = binding.get("kind")
        if kind == "column":
            col = binding.get("column")
            if col in data:
                src = (field_sources or {}).get(col)
                if src is None:
                    src = default_source or row_source
                return {
                    "value": data.get(col), "raw": data.get(col), "found": True,
                    "source": src,
                }
            return {"value": None, "raw": None, "found": False, "source": row_source, "error": "列不存在：%s" % col}

        if kind == "follow":
            rid = binding.get("relation")
            rel = self._relations_map().get(rid)
            if not rel:
                return {"value": None, "raw": None, "found": False, "source": None, "error": "关系不存在：%s" % rid}
            if rel.get("from_table") != table_name:
                return {"value": None, "raw": None, "found": False, "source": None,
                        "error": "关系 %s 的起点表不是 %s" % (rid, table_name)}
            join_val = data.get(rel["from_column"])
            if join_val is None or join_val == "":
                return {"value": None, "raw": None, "found": False, "source": row_source, "relation": rid}
            target = self._find_target(rel, join_val)
            if not target:
                return {"value": None, "raw": None, "found": False, "source": row_source, "relation": rid}
            col = binding.get("column")
            target_data = target["data"]
            if col in target_data:
                target_field_sources = target.get("field_sources") or {}
                target_source = (
                    target_field_sources.get(col) or target.get("default_source") or target["source"]
                )
                return {
                    "value": target_data.get(col), "raw": target_data.get(col), "found": True,
                    "source": target_source, "relation": rid, "target_key": target["row_key"],
                    "target_source": target["source"],
                }
            return {"value": None, "raw": None, "found": False, "source": target["source"],
                    "relation": rid, "target_key": target["row_key"], "error": "目标列不存在：%s" % col}

        if kind == "loc":
            candidates = []
            for cand in binding.get("candidates") or []:
                template = cand.get("template") if isinstance(cand, dict) else str(cand)
                if not template:
                    continue
                key = self._format(template, data)
                loc = self._loc(key)
                found = bool(loc and isinstance(loc.get("text"), str) and loc["text"].strip()
                             and loc["text"].strip() != "PLACEHOLDER")
                candidates.append({
                    "template": template, "key": key, "found": found,
                    "source": (
                        (loc.get("source") if loc.get("source") is not None else
                         self.source(loc["layer_id"], loc["file_path"], False))
                        if found and loc else None
                    ),
                })
                if found:
                    result = self._loc_result(
                        loc["text"], binding, key, loc["layer_id"], loc["file_path"],
                        source=loc.get("source"), base_source=loc.get("base_source"),
                    )
                    if diagnostics:
                        result["candidates"] = candidates
                    return result
            fallback_col = binding.get("fallback_column")
            if fallback_col and fallback_col in data and data.get(fallback_col) not in (None, ""):
                raw, value = self._transform(data.get(fallback_col), binding)
                fallback_source = (field_sources or {}).get(fallback_col)
                if fallback_source is None:
                    fallback_source = default_source or row_source
                result = {
                    "value": value, "raw": raw, "found": bool(value is not None and (not isinstance(value, str) or value.strip())),
                    "source": fallback_source, "fallback_used": True,
                }
                if diagnostics:
                    result["candidates"] = candidates
                return result
            result = {"value": None, "raw": None, "found": False, "source": None}
            if diagnostics:
                result["candidates"] = candidates
            return result

        if kind == "loc_related":
            child_table = binding.get("table")
            match = binding.get("match") or {}
            if not child_table or not match.get("column"):
                return {"value": None, "raw": None, "found": False, "source": None, "error": "loc_related 绑定不完整"}
            source_val = data.get(match.get("source_column"))
            if source_val is None or source_val == "":
                return {"value": None, "raw": None, "found": False, "source": row_source, "fallback_used": False}
            related_map = self._related_map(child_table, match["column"])
            related = sorted(
                related_map.get(_key_for_match(source_val), []),
                key=lambda item: (self._prefer_rank(item["data"], binding.get("prefer") or []), item["row_key"]),
            )
            templates = binding.get("templates") or ([binding["template"]] if binding.get("template") else [])
            for item in related:
                for template in templates:
                    key = self._format(template, item["data"])
                    loc = self._loc(key)
                    if loc and isinstance(loc.get("text"), str) and loc["text"].strip() and loc["text"].strip() != "PLACEHOLDER":
                        result = self._loc_result(
                            loc["text"], binding, key, loc["layer_id"], loc["file_path"],
                            {"related_key": item["row_key"], "related_source": item["source"]},
                            source=loc.get("source"), base_source=loc.get("base_source"),
                        )
                        if diagnostics:
                            result["candidates"] = [{"key": key, "found": True, "template": template}]
                        return result
            fallback = binding.get("fallback")
            if isinstance(fallback, dict):
                result = self.resolve_binding(
                    fallback, data, row_source, table_name, diagnostics,
                    field_sources=field_sources, default_source=default_source,
                )
                result["fallback_used"] = True
                return result
            return {"value": None, "raw": None, "found": False, "source": row_source, "fallback_used": False}

        if kind == "computed":
            arg_defs = binding.get("args") or []
            if not arg_defs:
                return {"value": None, "raw": None, "found": False, "source": None,
                        "error": "computed 绑定缺少 args"}
            inputs = []
            for idx, arg in enumerate(arg_defs):
                if isinstance(arg, dict) and "binding" in arg:
                    label = arg.get("label") or arg.get("id") or ("参数 %d" % (idx + 1))
                    sub_binding = arg.get("binding")
                else:
                    label = "参数 %d" % (idx + 1)
                    sub_binding = arg
                sub = self.resolve_binding(
                    sub_binding, data, row_source, table_name, diagnostics,
                    field_sources=field_sources, default_source=default_source,
                )
                inputs.append({
                    "label": label, "value": sub.get("value"), "raw": sub.get("raw"),
                    "source": sub.get("source"), "loc_key": sub.get("loc_key"),
                    "found": bool(sub.get("found")), "error": sub.get("error"),
                })
            op = binding.get("op") or "concat"
            if op == "concat":
                if any(not item.get("found") for item in inputs):
                    return {"value": None, "raw": None, "found": False, "source": None,
                            "inputs": inputs, "error": "输入字段或 loc 未找到"}
                separator = binding.get("separator")
                if separator is None:
                    separator = " "
                value = separator.join(
                    "" if item.get("value") is None else str(item.get("value"))
                    for item in inputs
                )
                return {"value": value, "raw": value, "found": True, "source": None,
                        "inputs": inputs}
            numbers = []
            for item in inputs:
                if not item.get("found"):
                    return {"value": None, "raw": None, "found": False, "source": None,
                            "inputs": inputs, "error": "输入字段缺失：%s" % item.get("label")}
                try:
                    if isinstance(item.get("value"), bool):
                        raise ValueError("bool")
                    numbers.append(float(item.get("value")))
                except (TypeError, ValueError):
                    return {"value": None, "raw": None, "found": False, "source": None,
                            "inputs": inputs,
                            "error": "输入不是数字：%s" % item.get("label")}
            if op == "add":
                value = sum(numbers)
            elif op == "subtract":
                value = numbers[0] - sum(numbers[1:])
            elif op == "multiply":
                value = 1.0
                for number in numbers:
                    value *= number
            elif op == "divide":
                if len(numbers) < 2:
                    return {"value": None, "raw": None, "found": False, "source": None,
                            "inputs": inputs, "error": "divide 至少需要两个输入"}
                value = numbers[0]
                for number in numbers[1:]:
                    if number == 0:
                        return {"value": None, "raw": None, "found": False, "source": None,
                                "inputs": inputs, "error": "除数为 0"}
                    value /= number
            else:
                return {"value": None, "raw": None, "found": False, "source": None,
                        "inputs": inputs, "error": "未知计算方式：%s" % op}
            digits = binding.get("round")
            if digits is not None:
                value = round(value, int(digits))
            return {"value": value, "raw": value, "found": True, "source": None,
                    "inputs": inputs}

        if kind == "aggregate":
            table = binding.get("table")
            match = binding.get("match") or {}
            match_column = match.get("column")
            if not table or not match_column:
                return {"value": None, "raw": None, "found": False, "source": None,
                        "error": "aggregate 绑定不完整"}
            source_binding = match.get("source")
            if isinstance(source_binding, str):
                source_binding = {"kind": "column", "column": source_binding}
            elif source_binding is None and match.get("source_column"):
                source_binding = {"kind": "column", "column": match.get("source_column")}
            elif source_binding is None and match_column in data:
                source_binding = {"kind": "column", "column": match_column}
            if not isinstance(source_binding, dict):
                return {"value": None, "raw": None, "found": False, "source": None,
                        "error": "aggregate 绑定缺少匹配来源"}
            source_result = self.resolve_binding(
                source_binding, data, row_source, table_name, diagnostics,
                field_sources=field_sources, default_source=default_source,
            )
            match_value = source_result.get("value")
            inputs = [{
                "label": binding.get("match_label") or "匹配字段",
                "value": match_value, "raw": source_result.get("raw"),
                "source": source_result.get("source"), "found": bool(source_result.get("found")),
                "error": source_result.get("error"),
            }]
            if match_value is None or match_value == "":
                return {"value": None, "raw": None, "found": False, "source": None,
                        "inputs": inputs, "items": [], "total": 0,
                        "error": "匹配字段为空"}
            if self.overlay is not None:
                table_rows, _ = self.overlay.effective_table(table)
                total = sum(
                    1 for row_data in table_rows.values()
                    if isinstance(row_data, dict) and row_data.get(match_column) == match_value
                )
            else:
                count_row = self.conn.execute(
                    "SELECT COUNT(*) FROM effective_rows WHERE table_name=? AND json_extract(data_json,?) = ?",
                    (table, _json_path(match_column), match_value),
                ).fetchone()
                total = count_row[0] if count_row else 0
            limit = min(int(binding.get("limit", 200) or 200), 1000)
            children = self._rows(table, match_column, match_value, limit)
            items = []
            for child in children:
                display = child["row_key"]
                display_binding = binding.get("display")
                if isinstance(display_binding, dict):
                    display_result = self.resolve_binding(
                        display_binding, child["data"], child["source"], table,
                        diagnostics=False, field_sources=child.get("field_sources"),
                        default_source=child.get("default_source"),
                    )
                    if display_result.get("found") and display_result.get("value") not in (None, ""):
                        display = str(display_result.get("value"))
                items.append({
                    "key": child["row_key"], "display": display, "source": child["source"],
                })
            op = binding.get("op") or "count"
            found = True
            if op == "count":
                value = total
            elif op in ("join", "first"):
                column = binding.get("column")
                if not column:
                    return {"value": None, "raw": None, "found": False, "source": None,
                            "inputs": inputs, "items": items, "total": total,
                            "error": "%s 聚合需要 column" % op}
                values = []
                for child in children:
                    val = child["data"].get(column)
                    if val in (None, ""):
                        continue
                    text = str(val)
                    if binding.get("distinct") and text in values:
                        continue
                    values.append(text)
                if op == "first":
                    value = values[0] if values else None
                    found = bool(values)
                else:
                    value = (binding.get("separator") or ", ").join(values)
                    found = True
            else:
                return {"value": None, "raw": None, "found": False, "source": None,
                        "inputs": inputs, "items": items, "total": total,
                        "error": "未知聚合方式：%s" % op}
            return {
                "value": value, "raw": value, "found": found, "source": None,
                "inputs": inputs, "items": items, "total": total,
                "truncated": total > len(items),
            }

        return {"value": None, "raw": None, "found": False, "source": None, "error": "未知绑定类型：%s" % kind}

    @staticmethod
    def _prefer_rank(data: dict, prefer: list) -> int:
        for i, cond in enumerate(prefer):
            if isinstance(cond, dict) and all(data.get(k) == v for k, v in cond.items()):
                return i
        return len(prefer)

    def _related_map(self, table: str, match_column: str) -> dict:
        cache_key = (table, match_column)
        if cache_key in self._related_cache:
            return self._related_cache[cache_key]
        out = {}
        for item in self._rows(table):
            value = item["data"].get(match_column)
            out.setdefault(_key_for_match(value), []).append(item)
        self._related_cache[cache_key] = out
        return out

    def _find_target(self, rel: dict, join_value):
        table = rel["to_table"]
        to_column = rel["to_column"]
        keys = self._table_keys(table)
        if len(keys) == 1 and keys[0] == to_column:
            return self._row(table, key_text(join_value))
        if self.overlay is not None:
            candidates = self._rows(table, to_column, join_value, limit=1)
            return candidates[0] if candidates else None
        row = self.conn.execute(
            "SELECT row_key,data_json,layer_id,file_path,is_datacore FROM effective_rows "
            "WHERE table_name=? AND json_extract(data_json,?) = ? LIMIT 1",
            (table, _json_path(to_column), join_value),
        ).fetchone()
        if not row:
            return None
        try:
            data = json.loads(row["data_json"])
        except Exception:
            data = {}
        return {
            "row_key": row["row_key"], "data": data,
            "source": self.source(row["layer_id"], row["file_path"], row["is_datacore"]),
        }

    # ---------- 过滤器 ----------

    @staticmethod
    def _condition(cond: dict, data: dict) -> bool:
        col = cond.get("column")
        value = data.get(col)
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

    def _matches(self, obj: dict, data: dict) -> bool:
        for cond in obj.get("filters") or []:
            if not self._condition(cond, data):
                return False
        filters_any = obj.get("filters_any") or []
        if filters_any and not any(self._condition(c, data) for c in filters_any):
            return False
        return True

    # ---------- 对外查询 ----------

    def object_def(self, obj: dict) -> dict:
        return {
            "id": obj.get("id", ""), "name_zh": obj.get("name_zh", ""), "name_en": obj.get("name_en", ""),
            "description": obj.get("description", ""), "primary_table": obj.get("primary_table", ""),
        }

    def _primary_rows(self, obj: dict) -> list[dict]:
        table = obj.get("primary_table")
        rows = []
        if self.overlay is not None:
            effective_rows, _ = self.overlay.effective_table(table)
            for row_key in sorted(effective_rows):
                data = effective_rows[row_key]
                if not isinstance(data, dict) or not self._matches(obj, data):
                    continue
                effective = self.overlay.effective_row(table, row_key)
                rows.append({
                    "row_key": row_key, "data": effective.get("data") or data,
                    "source": self._with_base_source(
                        effective.get("source"), effective.get("base_source")
                    ),
                    "field_sources": {
                        column: self._with_base_source(src, effective.get("base_source"))
                        for column, src in (effective.get("field_sources") or {}).items()
                    },
                    "default_source": self._with_base_source(
                        effective.get("default_source") or effective.get("source"),
                        effective.get("base_source"),
                    ),
                })
            return rows
        for r in self.conn.execute(
            "SELECT row_key,data_json,layer_id,file_path,is_datacore FROM effective_rows "
            "WHERE table_name=? ORDER BY row_key", (table,),
        ):
            try:
                data = json.loads(r["data_json"])
            except Exception:
                data = {}
            if self._matches(obj, data):
                rows.append({
                    "row_key": r["row_key"], "data": data,
                    "source": self.source(r["layer_id"], r["file_path"], r["is_datacore"]),
                })
        return rows

    def _display_for(self, obj: dict, row: dict) -> str:
        field_id = obj.get("display_field")
        field = next((f for f in obj.get("fields", []) if f.get("id") == field_id), None)
        if not field:
            return row["row_key"]
        try:
            result = self.resolve_binding(
                field.get("binding"), row["data"], row["source"], obj.get("primary_table"),
                diagnostics=False, field_sources=row.get("field_sources"),
                default_source=row.get("default_source"),
            )
            value = result.get("value") if result.get("found") else None
        except Exception:
            value = None
        if value is None or (isinstance(value, str) and not value.strip()):
            return row["row_key"]
        return str(value)

    def object_types(self) -> list[dict]:
        out = []
        for obj in self.objects:
            rows = self._primary_rows(obj)
            item = self.object_def(obj)
            item["count"] = len(rows)
            out.append(item)
        return out

    def list_objects(self, obj: dict, q: str = "", limit: int = 100, offset: int = 0) -> dict:
        limit = max(1, min(int(limit), 500))
        offset = max(0, int(offset))
        rows = self._primary_rows(obj)
        if q:
            qq = q.casefold()
            filtered = []
            for row in rows:
                display = self._display_for(obj, row)
                if qq in row["row_key"].casefold() or qq in display.casefold():
                    row = dict(row); row["_display"] = display
                    filtered.append(row)
            rows = filtered
        total = len(rows)
        page = rows[offset:offset + limit]
        items = []
        for row in page:
            display = row.get("_display") or self._display_for(obj, row)
            items.append({"key": row["row_key"], "display": display, "source": row["source"]})
        return {
            "type": self.object_def(obj), "total": total, "limit": limit, "offset": offset,
            "items": items,
        }

    def _sections(self, obj: dict, row: dict) -> list[dict]:
        out = []
        for section in obj.get("sections") or []:
            sec = {
                "id": section.get("id", ""), "name_zh": section.get("name_zh", ""),
                "name_en": section.get("name_en", ""), "table": section.get("table", ""),
                "columns": section.get("columns") or [], "items": [], "total": 0, "truncated": False,
                "relation": section.get("relation", ""), "error": None,
            }
            try:
                rel = self._relations_map().get(section.get("relation"))
                if rel and (rel.get("from_table") != section.get("table") or rel.get("from_column") != (section.get("match") or {}).get("column")):
                    sec["error"] = "关系 %s 与 section 的 table/match 不一致" % section.get("relation")
                match = section.get("match") or {}
                source_result = self.resolve_binding(
                    match.get("source"), row["data"], row["source"], obj.get("primary_table"),
                    diagnostics=False, field_sources=row.get("field_sources"),
                    default_source=row.get("default_source"),
                )
                match_value = source_result.get("value")
                if match_value is None or match_value == "":
                    out.append(sec)
                    continue
                if self.overlay is not None:
                    section_rows, _ = self.overlay.effective_table(section.get("table"))
                    sec["total"] = sum(
                        1 for data in section_rows.values()
                        if isinstance(data, dict) and data.get(match.get("column")) == match_value
                    )
                else:
                    count_row = self.conn.execute(
                        "SELECT COUNT(*) FROM effective_rows WHERE table_name=? AND json_extract(data_json,?) = ?",
                        (section.get("table"), _json_path(match.get("column")), match_value),
                    ).fetchone()
                    sec["total"] = count_row[0] if count_row else 0
                sec_limit = min(int(section.get("limit", 200) or 200), 1000)
                display_binding = section.get("display")
                for child in self._rows(section.get("table"), match.get("column"), match_value, sec_limit):
                    display = child["row_key"]
                    if isinstance(display_binding, dict):
                        res = self.resolve_binding(
                            display_binding, child["data"], child["source"], section.get("table"),
                            diagnostics=False, field_sources=child.get("field_sources"),
                            default_source=child.get("default_source"),
                        )
                        if res.get("found") and res.get("value") not in (None, ""):
                            display = str(res.get("value"))
                    sec["items"].append({
                        "key": child["row_key"], "display": display,
                        "data": child["data"], "source": child["source"],
                    })
                sec["truncated"] = sec["total"] > len(sec["items"])
            except Exception as e:
                sec["error"] = str(e)
            out.append(sec)
        return out

    def object_detail(self, obj: dict, key: str) -> dict:
        table = obj.get("primary_table")
        row = self._row(table, key)
        if not row:
            raise KeyError("对象不存在：%s / %s" % (obj.get("id"), key))
        fields = []
        for field in obj.get("fields") or []:
            result = self.resolve_binding(
                field.get("binding"), row["data"], row["source"], table, diagnostics=True,
                field_sources=row.get("field_sources"), default_source=row.get("default_source"),
            )
            fields.append({
                "id": field.get("id", ""), "name_zh": field.get("name_zh", ""),
                "name_en": field.get("name_en", ""), "binding_kind": (field.get("binding") or {}).get("kind"),
                "value": result.get("value"), "raw": result.get("raw"), "found": bool(result.get("found")),
                "source": result.get("source"), "loc_key": result.get("loc_key"),
                "candidates": result.get("candidates") or [],
                "fallback_used": bool(result.get("fallback_used")),
                "related_source": result.get("related_source"),
                "relation": result.get("relation"),
                "target_key": result.get("target_key"),
                "related_key": result.get("related_key"),
                "inputs": result.get("inputs") or [],
                "items": result.get("items") or [],
                "total": result.get("total"),
                "truncated": bool(result.get("truncated")),
                "edit": self._edit_spec(obj, key, field, result),
                "error": result.get("error"),
            })
        display = next((f.get("value") for f in fields if f.get("id") == obj.get("display_field")), None)
        if display is None or (isinstance(display, str) and not display.strip()):
            display = key
        return {
            "type": self.object_def(obj), "key": key, "display": str(display),
            "source": row["source"], "fields": fields, "sections": self._sections(obj, row),
            "raw": row["data"],
        }

    def _edit_spec(self, obj: dict, key: str, field: dict, result: dict) -> dict:
        """把业务字段映射回具体表/行/列或 loc key，供工程编辑使用。"""
        binding = field.get("binding") or {}
        kind = binding.get("kind")
        if kind == "column":
            table = obj.get("primary_table", "")
            column = binding.get("column")
            keys = self._table_keys(table)
            spec = {"kind": "db", "table": table, "row_key": key, "column": column, "editable": column not in keys}
            if not spec["editable"]:
                spec["reason"] = "主键列"
            return spec
        if kind == "follow":
            rel = self._relations_map().get(binding.get("relation"))
            if rel and result.get("target_key"):
                column = binding.get("column")
                keys = self._table_keys(rel["to_table"])
                spec = {
                    "kind": "db", "table": rel["to_table"], "row_key": result["target_key"],
                    "column": column, "relation": binding.get("relation"),
                    "editable": column not in keys,
                }
                if not spec["editable"]:
                    spec["reason"] = "目标列是主键"
                return spec
            return {
                "kind": "db", "table": (rel or {}).get("to_table"),
                "column": binding.get("column"), "relation": binding.get("relation"),
                "editable": False, "reason": "目标行不可用",
            }
        if kind == "loc":
            spec = {
                "kind": "loc", "loc_key": result.get("loc_key"),
                "editable": bool(result.get("loc_key")),
            }
            if not spec["editable"]:
                spec["reason"] = "没有命中的 loc key"
            part = binding.get("part")
            if isinstance(part, dict):
                spec["part"] = {
                    "separator": part.get("separator", "||"),
                    "index": int(part.get("index", 0)),
                }
            return spec
        if kind == "loc_related":
            return {"kind": "loc_related", "editable": False, "reason": "关联 loc 名称暂不支持直接编辑"}
        return {"kind": kind or "unknown", "editable": False, "reason": "该字段没有可编辑映射"}


class BusinessService:
    def __init__(self, conn, overlay=None):
        self.resolver = BusinessResolver(conn, overlay=overlay)
        self.store = BusinessObjectStore()
        self.objects = self.store.objects()
        self.resolver.objects = self.objects

    def get_object(self, object_id: str) -> dict:
        obj = self.store.get(object_id)
        if not obj:
            raise KeyError("业务对象不存在：%s" % object_id)
        return obj

    def object_types(self) -> list[dict]:
        return self.resolver.object_types()

    def list_objects(self, object_id: str, q: str, limit: int, offset: int) -> dict:
        obj = self.get_object(object_id)
        return self.resolver.list_objects(obj, q, limit, offset)

    def object_detail(self, object_id: str, key: str) -> dict:
        obj = self.get_object(object_id)
        return self.resolver.object_detail(obj, key)

    def field_edit_spec(self, object_id: str, key: str, field_id: str) -> dict:
        obj = self.get_object(object_id)
        table = obj.get("primary_table", "")
        row = self.resolver._row(table, key)
        if not row:
            raise KeyError("对象不存在：%s / %s" % (object_id, key))
        field = next((f for f in obj.get("fields") or [] if f.get("id") == field_id), None)
        if not field:
            raise KeyError("字段不存在：%s" % field_id)
        result = self.resolver.resolve_binding(
            field.get("binding"), row["data"], row["source"], table, diagnostics=True,
            field_sources=row.get("field_sources"), default_source=row.get("default_source"),
        )
        return {
            "type": self.resolver.object_def(obj), "key": key,
            "field": {
                "id": field.get("id", ""), "name_zh": field.get("name_zh", ""),
                "name_en": field.get("name_en", ""),
                "binding_kind": (field.get("binding") or {}).get("kind"),
            },
            "value": result.get("value"), "raw": result.get("raw"),
            "source": result.get("source"), "loc_key": result.get("loc_key"),
            "edit": self.resolver._edit_spec(obj, key, field, result),
        }
