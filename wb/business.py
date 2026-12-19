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
from .metadata import DictionaryStore, RelationStore, relation_rows
from .util import key_text, now_iso, read_json

_CJK_GAP = re.compile(r"(?<=[\u4e00-\u9fff])\s+(?=[\u4e00-\u9fff])")
_CJK_PUNCT_AFTER = re.compile(r"(?<=[，。；：！？、）])\s+")
_CJK_PUNCT_BEFORE = re.compile(r"\s+(?=[，。；：！？、）])")
_MARKUP = re.compile(r"\[\[.*?\]\]")
_TEMPLATE = re.compile(r"\{([A-Za-z0-9_]+)\}")

EFFECT_BUNDLE_TARGET_NAMES = {
    "faction": "派系",
    "province": "行省",
    "character": "人物",
    "force": "军事力量",
    "region": "地区",
}

UNIT_SIMILARITY_FIELDS = {
    "category": ("land_units", "category", "兵种类型"),
    "class": ("land_units", "class", "兵种分类"),
    "caste": ("main_units", "caste", "兵种类别"),
    "weight": ("main_units", "weight", "重量等级"),
    "primary_melee_weapon": ("land_units", "primary_melee_weapon", "主近战武器"),
    "primary_missile_weapon": ("land_units", "primary_missile_weapon", "主远程武器"),
}

FACTION_REVERSE_TABLE_LABELS = {
    "agent_string_faction_overrides": "事务官文本覆盖",
    "battle_siege_vehicle_permissions": "攻城器械权限",
    "battlefield_civilian_type_civilian_group_junctions": "战场平民类型分组",
    "building_chain_availabilities": "建筑链可用性",
    "building_culture_variants": "建筑文化变体",
    "building_units_allowed": "建筑可招募兵种",
    "cai_construction_system_building_values": "CAI 建造偏好",
    "cai_personality_group_overrides": "CAI 个性组覆盖",
    "campaign_bonus_value_battle_context_faction_junctions": "战斗加成上下文",
    "campaign_character_art_set_inheritance_overrides": "角色美术集继承覆盖",
    "campaign_character_art_sets": "角色美术集",
    "campaign_character_attribute_effects": "角色属性效果",
    "campaign_group_member_criteria_factions": "战役组成员条件",
    "campaign_map_attrition_faction_immunities": "战役地图损耗免疫",
    "campaign_mp_coop_groups_to_factions": "多人合作组",
    "campaign_settlement_display_building_ids": "定居点显示建筑",
    "campaign_stance_effects_junctions": "战役姿态效果",
    "campaign_subject_faction_restriction_junctions": "战役附庸限制",
    "campaign_subjects": "战役附庸",
    "campaign_vfx_lookups": "战役特效查找",
    "cdir_faction_junctions": "Cdir 派系关联",
    "character_skill_level_details": "角色技能等级",
    "character_skill_node_sets": "角色技能节点集",
    "character_skill_nodes": "角色技能节点",
    "commander_unit_permissions": "将领卫队权限",
    "cursus_honorum_level_requirements": "官职等级要求",
    "diplomatic_action_faction_restrictions": "外交行动限制",
    "faction_banners": "派系旗帜",
    "faction_civil_war_setups": "派系内战设置",
    "faction_political_parties_junctions": "政治党派（原始关联）",
    "faction_rebellion_units_junctions": "叛军兵种",
    "faction_to_faction_groups_junctions": "派系组（原始关联）",
    "faction_to_mercenary_set_junctions": "雇佣兵组",
    "faction_uniform_colours": "派系统一配色",
    "factions": "派系自引用",
    "historical_characters": "历史人物",
    "mercenary_pool_to_groups_junctions": "雇佣兵池分组",
    "military_force_legacy_emblems": "军队遗产徽章",
    "ministerial_positions_culture_details": "官职文化详情",
    "mountable_artillery_units_custom_battles": "自定义战斗可用骑兵炮",
    "technology_node_sets": "科技节点集",
    "technology_nodes": "科技节点",
    "unit_variants": "兵种变体",
    "unit_variants_colours": "兵种变体配色",
    "unit_variants_ships": "舰船兵种变体",
    "units_custom_battle_permissions": "自定义战斗兵种",
    "units_to_exclusive_faction_permissions": "派系专属兵种",
}

FACTION_REVERSE_RELATION_LABELS = {
    "faction_civil_war_setups.primary_faction->factions.key": "派系内战设置（主派系）",
    "faction_civil_war_setups.secondary_faction->factions.key": "派系内战设置（次派系）",
    "factions.settler_rebellion_faction->factions.key": "作为叛军来源的派系",
}

FACTION_REVERSE_SKIP_TABLES = {
    "faction_to_faction_groups_junctions",
    "faction_political_parties_junctions",
    "commander_unit_permissions",
    "units_custom_battle_permissions",
    "faction_banners",
    "faction_uniform_colours",
    "cai_personality_group_overrides",
}

FACTION_REVERSE_NOTES = {
    "unit_variants": "兵种变体决定该派系的模型外观和兵种卡；纯兵种包可以把 faction 留空作为通用外观。它不决定兵种是否可用或能否作为将军卫队；模型/贴图文件在资源页替换。",
}

FACTION_REVERSE_UNIT_COLUMNS = {
    "unit_variants": "unit",
    "unit_variants_ships": "unit",
    "units_custom_battle_permissions": "unit",
    "commander_unit_permissions": "unit_key",
    "faction_rebellion_units_junctions": "unit_key",
    "units_to_exclusive_faction_permissions": "key",
    "building_units_allowed": "unit",
}

FACTION_REVERSE_DISPLAY_COLUMNS = {
    "battle_siege_vehicle_permissions": "vehicle",
    "campaign_bonus_value_battle_context_faction_junctions": "battle_context_key",
    "campaign_character_attribute_effects": "attribute_record",
    "campaign_mp_coop_groups_to_factions": "mp_coop_group",
    "campaign_stance_effects_junctions": "stance",
    "cai_construction_system_building_values": "building_chain",
    "cai_personality_group_overrides": "personality_group",
    "campaign_subject_faction_restriction_junctions": "campaign_subject_key",
    "campaign_group_member_criteria_factions": "member",
    "building_chain_availabilities": "set_id",
    "character_skill_level_details": "skill_key",
    "cursus_honorum_level_requirements": "level",
    "faction_banners": "primary_hex",
    "faction_uniform_colours": "primary_colour_hex",
    "faction_to_mercenary_set_junctions": "mercenary_set",
    "unit_variants_colours": "unit_variant",
    "faction_civil_war_setups": "primary_faction",
    "campaign_character_art_sets": "art_set_id",
    "mountable_artillery_units_custom_battles": "mountable_artillery",
    "mercenary_pool_to_groups_junctions": "pool",
    "military_force_legacy_emblems": "icon",
    "ministerial_positions_culture_details": "localised_string_key",
    "historical_characters": "key",
    "campaign_subjects": "key",
}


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
        self._campaigns_cache = None
        self._availability_cache = None
        self._factions_cache = None
        self._chains_cache = None
        self._subcultures_cache = None
        self._faction_avail_cache = {}
        self._object_table_cache = None
        self._column_def_cache = {}
        self._reference_meta_cache = None
        self._effect_editor_meta_cache = None
        self._effect_semantic_types_cache = None
        self._effect_carrier_types_cache = None
        self._dictionary_store = DictionaryStore()
        self._relation_store = RelationStore()
        self._dictionary_cache = {}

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

    # ---------- 派系 / 建筑链可用性 ----------

    def _object_by_id(self, object_id: str):
        for obj in self.objects:
            if obj.get("id") == object_id:
                return obj
        return None

    def _table_columns(self, table: str) -> dict:
        if table in self._column_def_cache:
            return self._column_def_cache[table]
        row = self.conn.execute(
            "SELECT definition_json FROM tables WHERE name=?", (table,)
        ).fetchone()
        columns = {}
        if row and row["definition_json"]:
            try:
                definition = json.loads(row["definition_json"])
                for col in definition.get("columns") or []:
                    if col.get("name"):
                        columns[col["name"]] = col
            except Exception:
                columns = {}
        self._column_def_cache[table] = columns
        return columns

    def _input_spec(self, table: str, column: str) -> dict:
        col = self._table_columns(table).get(column)
        if not col:
            return {"kind": "text", "field_type": "", "optional": True, "is_key": False}
        ftype = str(col.get("field_type") or "")
        base = {
            "field_type": ftype,
            "optional": bool(ftype.startswith("Optional")),
            "is_key": bool(col.get("is_key")),
        }
        if "Boolean" in ftype:
            return {"kind": "boolean", **base}
        ref = col.get("is_reference")
        override = self._reference_source(table, column)
        if override:
            target_table, target_column = override
        elif isinstance(ref, list) and len(ref) >= 2:
            target_table, target_column = str(ref[0]), str(ref[1])
        else:
            target_table, target_column = "", ""
        if target_table:
            target_obj = None
            for obj in self.objects:
                if obj.get("primary_table") == target_table and obj.get("primary_key") == target_column:
                    target_obj = obj
                    break
            spec = {
                "kind": "reference", "table": target_table, "column": target_column,
                **base,
            }
            if target_obj:
                spec["object_type"] = target_obj.get("id")
                spec["object_name_zh"] = target_obj.get("name_zh") or target_obj.get("id")
            return spec
        if re.search(r"(^|Optional)(I8|I16|I32|I64|U8|U16|U32|U64)$", ftype):
            return {"kind": "number", "integer": True, **base}
        if ftype in ("F32", "F64") or ftype.endswith("F32") or ftype.endswith("F64"):
            return {"kind": "number", "integer": False, **base}
        return {"kind": "text", **base}

    def _reference_meta(self) -> dict:
        if self._reference_meta_cache is None:
            data = read_json(cfgmod.META_DIR / "reference_sources.json", {})
            self._reference_meta_cache = data if isinstance(data, dict) else {}
        return self._reference_meta_cache

    def _reference_source(self, table: str, column: str):
        sources = self._reference_meta().get("sources") or {}
        item = sources.get("%s.%s" % (table, column)) if isinstance(sources, dict) else None
        if isinstance(item, dict) and item.get("table") and item.get("column"):
            return str(item["table"]), str(item["column"])
        return None

    def _binding_base(self, binding: dict, table_name: str):
        if not isinstance(binding, dict):
            return None, None
        kind = binding.get("kind")
        if kind == "column":
            return table_name, binding.get("column")
        if kind == "follow":
            rel = self._relations_map().get(binding.get("relation"))
            if rel:
                return rel.get("to_table"), binding.get("column")
            return None, None
        if kind == "labeled":
            return self._binding_base(binding.get("base"), table_name)
        return None, None

    def _reference_target_for_binding(self, binding: dict, table_name: str):
        base_table, base_column = self._binding_base(binding, table_name)
        if not base_table or not base_column:
            return None
        override = self._reference_source(base_table, base_column)
        if override:
            return override
        coldef = self._table_columns(base_table).get(base_column)
        if not coldef:
            return None
        ref = coldef.get("is_reference")
        if isinstance(ref, list) and len(ref) >= 2:
            return str(ref[0]), str(ref[1])
        return None

    def _reference_label(self, target_table: str, target_column: str, value) -> str:
        if value is None or value == "":
            return ""
        text_value = str(value)
        obj = self._object_by_table().get(target_table)
        if obj:
            keys = self._table_keys(target_table)
            if target_column == obj.get("primary_key") or (len(keys) == 1 and keys[0] == target_column):
                row = self._row(target_table, text_value)
                if row:
                    label = self._display_for(obj, row)
                    if label and str(label) != text_value:
                        return str(label)
        entry = (self._reference_meta().get("loc_templates") or {}).get(
            "%s.%s" % (target_table, target_column)
        )
        if entry:
            if isinstance(entry, list):
                templates = entry
                separator = None
                part_index = None
            elif isinstance(entry, dict):
                templates = entry.get("templates") or (
                    [entry.get("template")] if entry.get("template") else []
                )
                separator = entry.get("separator")
                part_index = entry.get("part")
            else:
                templates = []
                separator = None
                part_index = None
            for template in templates:
                loc_key = self._format(str(template), {"value": text_value, "raw": text_value})
                loc = self._loc(loc_key)
                if not loc or not isinstance(loc.get("text"), str) or not loc["text"].strip():
                    continue
                text = loc["text"]
                if separator and part_index is not None:
                    pieces = text.split(str(separator))
                    idx = int(part_index)
                    if 0 <= idx < len(pieces):
                        text = pieces[idx]
                elif "||" in text:
                    text = text.replace("||", "；")
                cleaned = clean_loc_text(text)
                if cleaned:
                    return cleaned
        label = self._dictionary_value_label(target_table, target_column, text_value)
        if label:
            return label
        return ""

    def _augment_reference_result(self, field: dict, result: dict, table_name: str) -> None:
        if not isinstance(result, dict) or not result.get("found"):
            return
        raw = result.get("raw")
        if raw in (None, ""):
            return
        binding = field.get("binding") if isinstance(field.get("binding"), dict) else {}
        kind = binding.get("kind")
        if kind not in ("labeled", "column", "follow"):
            return
        label = ""
        if kind == "labeled":
            value = result.get("value")
            if value not in (None, "") and str(value) != str(raw):
                label = str(value)
        if not label:
            target = self._reference_target_for_binding(binding, table_name)
            if not target:
                return
            label = self._reference_label(target[0], target[1], raw)
        if not label or str(label) == str(raw):
            return
        if str(raw) not in label:
            result["value"] = "%s（%s）" % (label, raw)
            result["reference_display"] = True

    def _column_reference_target(self, table: str, column: str):
        override = self._reference_source(table, column)
        if override:
            return override
        coldef = self._table_columns(table).get(column)
        if not coldef:
            return None
        ref = coldef.get("is_reference")
        if isinstance(ref, list) and len(ref) >= 2:
            return str(ref[0]), str(ref[1])
        return None

    def _column_value_display(self, table: str, column: str, value) -> str:
        if value is None or value == "":
            return ""
        target = self._column_reference_target(table, column)
        if target:
            label = self._reference_label(target[0], target[1], value)
            if label and str(label) != str(value):
                return "%s（%s）" % (label, value)
        return str(value)

    def _effect_editor_meta(self) -> dict:
        if self._effect_editor_meta_cache is None:
            data = read_json(cfgmod.META_DIR / "effect_editor.json", {})
            self._effect_editor_meta_cache = data if isinstance(data, dict) else {}
        return self._effect_editor_meta_cache

    def _effect_column_label(self, table: str, column: str) -> str:
        labels = self._effect_editor_meta().get("column_labels") or {}
        label = labels.get(column) if isinstance(labels, dict) else None
        if label:
            return str(label)
        label = self._dictionary_column_label(table, column)
        if label:
            return label
        return column

    def _effect_semantic_types(self) -> list[dict]:
        if self._effect_semantic_types_cache is not None:
            return self._effect_semantic_types_cache
        meta = self._effect_editor_meta().get("semantic_tables") or {}
        rows = self.conn.execute(
            "SELECT name FROM tables WHERE name LIKE 'effect_bonus_value_%' ORDER BY name"
        ).fetchall()
        out = []
        for row in rows:
            table = str(row["name"])
            columns = self._table_columns(table)
            if not columns or "bonus_value_id" not in columns:
                continue
            effect_column = ""
            if "effect" in columns:
                effect_column = "effect"
            elif "effect_key" in columns:
                effect_column = "effect_key"
            else:
                for cname, coldef in columns.items():
                    ref = coldef.get("is_reference")
                    if isinstance(ref, list) and len(ref) >= 2 and ref[0] == "effects":
                        effect_column = cname
                        break
            if not effect_column:
                continue
            target_columns = [cname for cname in columns
                              if cname not in (effect_column, "bonus_value_id")]
            fields = []
            for cname in ["bonus_value_id"] + target_columns:
                coldef = columns[cname]
                fields.append({
                    "column": cname,
                    "label": self._effect_column_label(table, cname),
                    "input": self._input_spec(table, cname),
                    "required": bool(coldef.get("is_key")) and not str(
                        coldef.get("field_type") or ""
                    ).startswith("Optional"),
                    "is_key": bool(coldef.get("is_key")),
                })
            label_meta = meta.get(table) if isinstance(meta.get(table), dict) else {}
            out.append({
                "table": table,
                "name_zh": label_meta.get("name_zh") or table,
                "order": label_meta.get("order", 9999),
                "effect_column": effect_column,
                "bonus_column": "bonus_value_id",
                "target_columns": target_columns,
                "key_columns": self._table_keys(table),
                "fields": fields,
            })
        out.sort(key=lambda item: (int(item.get("order") or 9999), item.get("name_zh") or item["table"]))
        self._effect_semantic_types_cache = out
        return out

    def _effect_carrier_types(self) -> list[dict]:
        if self._effect_carrier_types_cache is not None:
            return self._effect_carrier_types_cache
        meta = self._effect_editor_meta().get("carriers") or []
        out = []
        for index, item in enumerate(meta):
            if not isinstance(item, dict):
                continue
            table = str(item.get("table") or "")
            columns = self._table_columns(table)
            if not table or not columns:
                continue
            target_column = str(item.get("target_column") or "")
            effect_column = str(item.get("effect_column") or "")
            if not effect_column:
                effect_column = "effect" if "effect" in columns else "effect_key"
            if not target_column or target_column not in columns or effect_column not in columns:
                continue
            fields = []
            for field in item.get("fields") or []:
                if isinstance(field, str):
                    cname, override = field, {}
                elif isinstance(field, dict):
                    cname = field.get("column") or ""
                    override = field
                else:
                    continue
                if not cname or cname not in columns:
                    continue
                fields.append({
                    "column": cname,
                    "label": override.get("label") or self._effect_column_label(table, cname),
                    "input": self._input_spec(table, cname),
                    "required": bool(override.get("required")),
                })
            out.append({
                "table": table,
                "name_zh": item.get("name_zh") or table,
                "order": item.get("order", index + 1),
                "effect_column": effect_column,
                "target_column": target_column,
                "target_label": item.get("target_label") or self._effect_column_label(table, target_column),
                "target_input": self._input_spec(table, target_column),
                "key_columns": self._table_keys(table),
                "fields": fields,
            })
        out.sort(key=lambda entry: int(entry.get("order") or 9999))
        self._effect_carrier_types_cache = out
        return out

    def effect_definition(self, effect_key: str) -> dict:
        effect_key = str(effect_key or "")
        semantic_types = self._effect_semantic_types()
        carrier_types = self._effect_carrier_types()
        semantics = []
        carriers = []
        if effect_key:
            for spec in semantic_types:
                table = spec["table"]
                bonus_column = spec["bonus_column"]
                for row in self._rows(table, spec["effect_column"], effect_key):
                    data = row["data"]
                    targets = []
                    for cname in spec["target_columns"]:
                        value = data.get(cname)
                        targets.append({
                            "column": cname,
                            "label": self._effect_column_label(table, cname),
                            "value": value,
                            "display": self._column_value_display(table, cname, value),
                        })
                    bonus = data.get(bonus_column)
                    semantics.append({
                        "table": table,
                        "type_name_zh": spec["name_zh"],
                        "row_key": row["row_key"],
                        "effect_column": spec["effect_column"],
                        "bonus_column": bonus_column,
                        "bonus_value_id": bonus,
                        "bonus_display": self._column_value_display(table, bonus_column, bonus),
                        "targets": targets,
                        "data": data,
                        "source": row["source"],
                    })
            for spec in carrier_types:
                table = spec["table"]
                for row in self._rows(table, spec["effect_column"], effect_key):
                    data = row["data"]
                    target_value = data.get(spec["target_column"])
                    fields = []
                    for field in spec["fields"]:
                        value = data.get(field["column"])
                        fields.append({
                            "column": field["column"],
                            "label": field["label"],
                            "value": value,
                            "display": self._column_value_display(table, field["column"], value),
                        })
                    carriers.append({
                        "table": table,
                        "name_zh": spec["name_zh"],
                        "row_key": row["row_key"],
                        "effect_column": spec["effect_column"],
                        "target_column": spec["target_column"],
                        "target_label": spec["target_label"],
                        "target_value": target_value,
                        "target_display": self._column_value_display(
                            table, spec["target_column"], target_value
                        ),
                        "fields": fields,
                        "data": data,
                        "source": row["source"],
                    })
        return {
            "effect_key": effect_key,
            "semantics": semantics,
            "carriers": carriers,
            "semantic_types": semantic_types,
            "carrier_types": carrier_types,
        }

    @staticmethod
    def _default_column_value(coldef: dict):
        if coldef.get("default_value") is not None:
            return coldef.get("default_value")
        ftype = str(coldef.get("field_type") or "")
        base = ftype[len("Optional"):] if ftype.startswith("Optional") else ftype
        if "Boolean" in base:
            return False
        if base in ("F32", "F64"):
            return 0.0
        if base in ("I8", "I16", "I32", "I64", "U8", "U16", "U32", "U64"):
            return 0
        return ""

    def _dictionary_column_label(self, table: str, column: str) -> str:
        doc = self._dictionary_cache.get(table)
        if doc is None:
            doc = self._dictionary_store.load_curated(table)
            self._dictionary_cache[table] = doc
        entry = (doc.get("columns") or {}).get(column) or {}
        value = entry.get("name_zh")
        if isinstance(value, dict):
            value = value.get("text")
        return str(value or "")

    @staticmethod
    def _field_column_labels(obj: dict) -> dict:
        labels = {}
        for field in obj.get("fields") or []:
            binding = field.get("binding") or {}
            kind = binding.get("kind")
            column = ""
            if kind == "column":
                column = binding.get("column") or ""
            elif kind == "labeled":
                base = binding.get("base") or {}
                if base.get("kind") == "column":
                    column = base.get("column") or ""
            if column and column not in labels:
                labels[column] = field.get("name_zh") or field.get("name_en") or ""
        return labels

    @staticmethod
    def _filter_default_values(obj: dict, columns: dict) -> dict:
        out = {}

        def apply(cond):
            if not isinstance(cond, dict):
                return
            column = cond.get("column")
            if not column or column not in columns:
                return
            op = cond.get("op", "equals")
            if op == "equals":
                out[column] = cond.get("value")
            elif op == "in" and cond.get("values"):
                out[column] = (cond.get("values") or [None])[0]
            elif op == "truthy":
                out[column] = True
            elif op == "falsy":
                out[column] = False

        for cond in obj.get("filters") or []:
            apply(cond)
        any_conditions = obj.get("filters_any") or []
        if any_conditions:
            apply(any_conditions[0])
        return out

    def _suggest_clone_key(self, table: str, key_columns: list[str], columns: dict,
                           source_data: dict) -> dict:
        if len(key_columns) != 1:
            return {}
        column = key_columns[0]
        coldef = columns.get(column) or {}
        ftype = str(coldef.get("field_type") or "")
        source = (source_data or {}).get(column)
        if "Boolean" in ftype:
            return {}
        integer_types = ("I8", "I16", "I32", "I64", "U8", "U16", "U32", "U64")
        base_type = ftype[len("Optional"):] if ftype.startswith("Optional") else ftype
        if base_type in integer_types:
            try:
                candidate = int(source) + 1
            except (TypeError, ValueError):
                candidate = 1
            while self._rows(table, column, candidate, limit=1):
                candidate += 1
            return {column: candidate}
        base = str(source) if source not in (None, "") else "new"
        candidate = base + "_copy"
        suffix = 2
        while self._rows(table, column, candidate, limit=1):
            candidate = base + "_copy" + str(suffix)
            suffix += 1
        return {column: candidate}

    def row_form_spec(self, obj: dict, source_key: str | None = None) -> dict:
        table = str(obj.get("primary_table") or "")
        columns = self._table_columns(table)
        key_columns = self._table_keys(table)
        if not table or not columns:
            raise ValueError("业务对象的主表没有可用的 schema：%s" % table)
        labels = self._field_column_labels(obj)
        key_set = set(key_columns)
        values = {
            column: self._default_column_value(coldef)
            for column, coldef in columns.items()
        }
        source_row = None
        source_display = ""
        if source_key is not None and str(source_key).strip():
            source_key = str(source_key)
            source_row = self._row(table, source_key)
            if not source_row:
                raise KeyError("源行不存在：%s / %s" % (table, source_key))
            source_data = source_row.get("data") or {}
            values = {
                column: source_data.get(column, self._default_column_value(coldef))
                for column, coldef in columns.items()
            }
            values.update(self._suggest_clone_key(table, key_columns, columns, source_data))
            source_display = self._display_for(obj, source_row)
        else:
            values.update(self._filter_default_values(obj, columns))
        ordered = [column for column in key_columns if column in columns]
        ordered += [column for column in columns if column not in key_set]
        items = []
        for column in ordered:
            coldef = columns.get(column) or {}
            input_spec = self._input_spec(table, column)
            input_spec["is_key"] = column in key_set
            label = labels.get(column) or self._dictionary_column_label(table, column) or column
            items.append({
                "column": column, "label": label,
                "field_type": coldef.get("field_type") or "",
                "is_key": column in key_set,
                "optional": str(coldef.get("field_type") or "").startswith("Optional"),
                "input": input_spec,
                "value": values.get(column),
                "default": self._default_column_value(coldef),
                "description": coldef.get("description") or "",
            })
        notes = [
            "只新增/复制主表一行；关联区、本地化文本和文件改动不会自动创建。"
            "兵种如需完整克隆（含 land_units、变体、技能、loc）请使用工程页的「克隆兵种」。",
        ]
        if source_row is not None:
            if len(key_columns) > 1:
                notes.append("复合主键：已填入源行主键值，请至少修改一个主键列后再保存。")
            else:
                notes.append("已按源 key 给出建议新主键，可修改后保存；重复主键会被拒绝。")
        return {
            "type": self.object_def(obj), "table": table,
            "primary_key": obj.get("primary_key") or "",
            "key_columns": key_columns, "columns": items, "values": values,
            "source_key": str(source_key or ""), "source_display": source_display,
            "note": " ".join(notes),
        }

    def _object_by_table(self) -> dict:
        if self._object_table_cache is None:
            cache = {}
            for obj in self.objects:
                table = obj.get("primary_table")
                if table and table not in cache:
                    cache[table] = obj
            self._object_table_cache = cache
        return self._object_table_cache

    def campaigns(self) -> list[dict]:
        if self._campaigns_cache is not None:
            return self._campaigns_cache
        items = []
        for row in self._rows("campaigns"):
            data = row["data"]
            key = str(data.get("campaign_name") or row["row_key"])
            loc = self._loc("campaigns_onscreen_name_" + key)
            display = clean_loc_text(loc["text"]) if loc and loc.get("text") else key
            items.append({"key": key, "display": display})
        seen = set()
        dedup = []
        for item in items:
            if item["key"] in seen:
                continue
            seen.add(item["key"])
            dedup.append(item)
        dedup.sort(key=lambda item: (0 if item["key"] == "main_attila" else 1, item["key"]))
        self._campaigns_cache = dedup
        return dedup

    def default_campaign(self) -> str:
        items = self.campaigns()
        for item in items:
            if item["key"] == "main_attila":
                return item["key"]
        return items[0]["key"] if items else ""

    def _campaign_display(self, campaign: str) -> str:
        for item in self.campaigns():
            if item["key"] == campaign:
                return item["display"]
        return campaign or "（无战役）"

    def _main_campaign_key(self) -> str:
        return "main_attila" if any(item["key"] == "main_attila" for item in self.campaigns()) else self.default_campaign()

    def _faction_campaign(self, faction_key: str) -> str:
        """按派系 key 前缀推导所属战役。

        当前 ATTILA 数据的战役派系前缀为 bel_ / cha_，主战役为 att_ / cj_；
        没有前缀的派系回退主战役。教程战役沿用主战役派系。
        """
        main = self._main_campaign_key()
        for item in self.campaigns():
            key = item["key"]
            if key == main or key.startswith("pro_"):
                continue
            token = key.split("_", 1)[0]
            if token and faction_key.startswith(token + "_"):
                return key
        return main

    def _faction_in_campaign(self, faction_key: str, campaign: str) -> bool:
        owner = self._faction_campaign(faction_key)
        if campaign.startswith("pro_"):
            return owner == self._main_campaign_key()
        return owner == campaign

    def _availability(self):
        if self._availability_cache is None:
            avail_rows = self._rows("building_chain_availabilities")
            sets_by_id = {}
            chain_sets = {}
            for row in self._rows("building_chain_availability_sets"):
                data = row["data"]
                set_id = data.get("id") or ""
                chain = data.get("building_chain") or ""
                sets_by_id.setdefault(set_id, []).append(chain)
                if chain:
                    chain_sets.setdefault(chain, []).append(set_id)
            self._availability_cache = (avail_rows, sets_by_id, chain_sets)
        return self._availability_cache

    def _faction_rows(self) -> list[dict]:
        if self._factions_cache is None:
            self._factions_cache = self._rows("factions")
        return self._factions_cache

    def _chain_rows(self) -> list[dict]:
        if self._chains_cache is None:
            self._chains_cache = self._rows("building_chains")
        return self._chains_cache

    def _subculture_cultures(self) -> dict:
        if self._subcultures_cache is None:
            self._subcultures_cache = {
                row["row_key"]: row["data"] for row in self._rows("cultures_subcultures")
            }
        return self._subcultures_cache

    def _availability_for_faction(self, faction_row: dict, campaign: str) -> dict:
        """复刻 RPFM available_chains 的规则。

        调用方保证 campaign 非空；规则与 RPFM availability.rs 一致：
        1. 忽略 campaign 与当前战役不同的行；
        2. 无 culture/sub_culture/faction 的全局行总是加入；
        3. 战役行优先于通用行；同组内 faction > subculture > culture。
        """
        data = faction_row["data"]
        key = data.get("key") or faction_row["row_key"]
        subculture = data.get("subculture") or ""
        culture = (self._subculture_cultures().get(subculture) or {}).get("culture") or ""
        cache_key = (campaign, key, subculture, culture)
        if cache_key in self._faction_avail_cache:
            return self._faction_avail_cache[cache_key]

        avail_rows, sets_by_id, _chain_sets = self._availability()
        global_sets = []
        campaign_groups = {0: [], 1: [], 2: []}
        generic_groups = {0: [], 1: [], 2: []}
        for row in avail_rows:
            row_data = row["data"]
            row_campaign = row_data.get("campaign") or ""
            if row_campaign and row_campaign != campaign:
                continue
            row_faction = row_data.get("faction") or ""
            row_subculture = row_data.get("sub_culture") or ""
            row_culture = row_data.get("culture") or ""
            set_id = row_data.get("set_id") or ""
            if not row_faction and not row_subculture and not row_culture:
                global_sets.append(set_id)
                continue
            if row_faction == key:
                level = 0
            elif not row_faction and row_subculture and row_subculture == subculture:
                level = 1
            elif not row_faction and not row_subculture and row_culture and row_culture == culture:
                level = 2
            else:
                continue
            (campaign_groups if row_campaign else generic_groups)[level].append(set_id)

        chosen_level = None
        chosen_group = None
        chosen_sets = []
        for group_name, groups in (("campaign", campaign_groups), ("generic", generic_groups)):
            for level in (0, 1, 2):
                if groups[level]:
                    chosen_level = level
                    chosen_group = group_name
                    chosen_sets = groups[level]
                    break
            if chosen_sets:
                break

        set_ids = set(global_sets) | set(chosen_sets)
        chains = sorted({
            chain
            for set_id in set_ids
            for chain in sets_by_id.get(set_id, [])
            if chain
        })
        scope = {0: "faction", 1: "subculture", 2: "culture"}.get(chosen_level)
        if not scope:
            scope = "global" if global_sets else "none"
        result = {
            "chains": chains,
            "set_ids": sorted(set_ids),
            "global_set_ids": sorted(set(global_sets)),
            "chosen_set_ids": sorted(set(chosen_sets)),
            "scope": scope,
            "group": chosen_group or ("global" if global_sets else "none"),
        }
        self._faction_avail_cache[cache_key] = result
        return result

    def _chain_display(self, chain_row: dict) -> str:
        obj = self._object_by_id("building_chains")
        return self._display_for(obj, chain_row) if obj else chain_row["row_key"]

    def _faction_display(self, faction_row: dict) -> str:
        obj = self._object_by_id("factions")
        return self._display_for(obj, faction_row) if obj else faction_row["row_key"]

    def _faction_available_chain_items(self, faction_row: dict, campaign: str) -> tuple[list[dict], str]:
        avail = self._availability_for_faction(faction_row, campaign)
        chain_rows = {row["row_key"]: row for row in self._chain_rows()}
        items = []
        for chain_key in avail["chains"]:
            chain_row = chain_rows.get(chain_key)
            if not chain_row:
                continue
            items.append({
                "key": chain_key,
                "display": self._chain_display(chain_row),
                "data": chain_row["data"],
                "source": chain_row["source"],
                "target_object": "building_chains",
            })
        items.sort(key=lambda item: (str(item["display"]).casefold(), item["key"]))
        scope_label = {
            "faction": "派系专属", "subculture": "子文化", "culture": "文化",
            "global": "全局", "none": "未命中",
        }.get(avail["scope"], avail["scope"])
        group_label = "战役专属行" if avail["group"] == "campaign" else (
            "通用行" if avail["group"] == "generic" else "全局行"
        )
        set_ids = "、".join(avail["set_ids"][:8]) or "无"
        if len(avail["set_ids"]) > 8:
            set_ids += " 等"
        note = (
            f"当前战役：{self._campaign_display(campaign)}。规则：战役行优先于通用行，"
            f"faction > subculture > culture；命中 {scope_label}（{group_label}）。"
            f"生效可用性集合：{set_ids}。"
        )
        return items, note

    def _chain_available_faction_items(self, chain_key: str, campaign: str) -> tuple[list[dict], str]:
        items = []
        for faction_row in self._faction_rows():
            faction_data = faction_row["data"]
            faction_key = faction_data.get("key") or faction_row["row_key"]
            if not self._faction_in_campaign(faction_key, campaign):
                continue
            avail = self._availability_for_faction(faction_row, campaign)
            if chain_key not in avail["chains"]:
                continue
            items.append({
                "key": faction_key,
                "display": self._faction_display(faction_row),
                "data": faction_data,
                "source": faction_row["source"],
                "target_object": "factions",
            })
        items.sort(key=lambda item: (str(item["display"]).casefold(), item["key"]))
        _avail_rows, _sets_by_id, chain_sets = self._availability()
        set_ids = "、".join(chain_sets.get(chain_key, [])[:8]) or "无"
        if len(chain_sets.get(chain_key, [])) > 8:
            set_ids += " 等"
        note = (
            f"当前战役：{self._campaign_display(campaign)}。按 RPFM availability 规则反查："
            "战役行优先于通用行，faction > subculture > culture。"
            "派系战役归属按 key 前缀推导（att/cj 为主战役，bel/cha 为其余战役；教程战役沿用主战役派系）。"
            f"包含该链的可用性集合：{set_ids}。"
        )
        return items, note

    def _unit_display_by_key(self, unit_key: str) -> str:
        unit_key = str(unit_key or "")
        if not unit_key:
            return ""
        units_obj = self._object_by_id("units")
        row = self._row("main_units", unit_key)
        if row and units_obj:
            return self._display_for(units_obj, row)
        loc = self._loc("land_units_onscreen_name_" + unit_key)
        if loc and isinstance(loc.get("text"), str) and loc["text"].strip():
            return clean_loc_text(loc["text"])
        return unit_key

    def _building_level_display(self, building_key: str) -> str:
        building_key = str(building_key or "")
        if not building_key:
            return ""
        row = self._row("building_levels", building_key)
        obj = self._object_by_id("buildings")
        if row and obj:
            return self._display_for(obj, row)
        return building_key

    def _technology_display(self, technology_key: str) -> str:
        technology_key = str(technology_key or "")
        if not technology_key:
            return ""
        loc = self._loc("technologies_onscreen_name_" + technology_key)
        if loc and isinstance(loc.get("text"), str) and loc["text"].strip():
            return clean_loc_text(loc["text"])
        return technology_key

    def _faction_reverse_columns(self, table: str, skip_columns: set[str]) -> list[str]:
        columns = self._table_columns(table)
        out = []
        for name in self._table_keys(table):
            if name not in skip_columns and name in columns:
                out.append(name)
                if len(out) >= 8:
                    return out
        for name in columns:
            if len(out) >= 8:
                break
            if name in skip_columns or name in out:
                continue
            out.append(name)
        return out

    def _faction_reverse_item(self, table: str, row: dict) -> dict:
        data = row.get("data") or {}
        unit_column = FACTION_REVERSE_UNIT_COLUMNS.get(table)
        if unit_column:
            unit_key = str(data.get(unit_column) or "")
            if unit_key:
                has_unit = self._row("main_units", unit_key) is not None
                return {
                    "key": row["row_key"], "display": self._unit_display_by_key(unit_key),
                    "data": data, "source": row["source"],
                    "target_object": "units" if has_unit else "",
                    "target_key": unit_key if has_unit else "",
                }
        if table == "building_culture_variants":
            building_key = str(data.get("building") or "")
            has_building = bool(building_key) and self._row("building_levels", building_key) is not None
            return {
                "key": row["row_key"], "display": self._building_level_display(building_key),
                "data": data, "source": row["source"],
                "target_object": "buildings" if has_building else "",
                "target_key": building_key if has_building else "",
            }
        if table == "technology_nodes":
            technology_key = str(data.get("technology_key") or "")
            has_technology = bool(technology_key) and self._row("technologies", technology_key) is not None
            return {
                "key": row["row_key"], "display": self._technology_display(technology_key),
                "data": data, "source": row["source"],
                "target_object": "technologies" if has_technology else "",
                "target_key": technology_key if has_technology else "",
            }
        obj = self._object_by_table().get(table)
        if obj:
            return {
                "key": row["row_key"], "display": self._display_for(obj, row),
                "data": data, "source": row["source"],
                "target_object": obj.get("id", ""), "target_key": row["row_key"],
            }
        display_column = FACTION_REVERSE_DISPLAY_COLUMNS.get(table)
        if display_column and data.get(display_column) not in (None, ""):
            display = str(data.get(display_column))
        else:
            display = row["row_key"]
        return {
            "key": row["row_key"], "display": display,
            "data": data, "source": row["source"],
            "target_object": "", "target_key": "",
        }

    def _faction_reverse_sections(self, row: dict) -> list[dict]:
        target_table = "factions"
        target_data = row.get("data") or {}
        relations = [
            item for item in relation_rows(self.conn, self._relation_store, table=target_table)
            if item.get("to_table") == target_table and item.get("kind") in ("schema", "implicit")
        ]
        table_counts = {}
        for relation in relations:
            table = relation.get("from_table") or ""
            table_counts[table] = table_counts.get(table, 0) + 1
        out = []
        for relation in relations:
            from_table = relation.get("from_table") or ""
            if not from_table or from_table in FACTION_REVERSE_SKIP_TABLES:
                continue
            from_columns = list(relation.get("from_columns") or [])
            to_columns = list(relation.get("to_columns") or [])
            if not from_columns or len(from_columns) != len(to_columns):
                continue
            target_values = []
            usable = True
            for to_column in to_columns:
                value = target_data.get(to_column)
                if value in (None, ""):
                    usable = False
                    break
                target_values.append(value)
            if not usable:
                continue
            try:
                if len(from_columns) == 1:
                    matched = self._rows(from_table, from_columns[0], target_values[0])
                else:
                    matched = [
                        child for child in self._rows(from_table)
                        if all((child.get("data") or {}).get(col) == val for col, val in zip(from_columns, target_values))
                    ]
            except Exception:
                continue
            if not matched:
                continue
            relation_id = relation.get("id") or ""
            label = FACTION_REVERSE_RELATION_LABELS.get(relation_id)
            if not label:
                label = FACTION_REVERSE_TABLE_LABELS.get(from_table) or from_table
                if table_counts.get(from_table, 0) > 1:
                    label += "（%s）" % "、".join(from_columns)
            columns = self._faction_reverse_columns(from_table, set(from_columns))
            limit = 500
            items = [self._faction_reverse_item(from_table, child) for child in matched[:limit]]
            items.sort(key=lambda item: (str(item.get("display") or "").casefold(), item.get("key", "")))
            target_obj = self._object_by_table().get(from_table)
            section_id = "faction_reverse_" + re.sub(r"[^A-Za-z0-9_]+", "_", relation_id)
            out.append({
                "id": section_id, "name_zh": label, "name_en": relation_id,
                "table": from_table, "columns": columns,
                "items": items, "total": len(matched), "truncated": len(matched) > limit,
                "relation": relation_id, "error": None, "derived": True,
                "target_object": target_obj.get("id", "") if target_obj else "",
                "note": relation.get("role_zh") or FACTION_REVERSE_NOTES.get(from_table, ""),
            })
        return out

    def _faction_technology_items(self, row: dict, campaign: str) -> tuple[list[dict], str]:
        faction_key = str((row.get("data") or {}).get("key") or row.get("row_key") or "")
        tree = self.technology_tree(campaign=campaign, faction=faction_key)
        items = []
        for category in tree.get("categories") or []:
            for node in category.get("nodes") or []:
                node_row = self._row("technology_nodes", node["key"])
                data = dict(node_row.get("data") or {}) if node_row else {}
                data["category_key"] = category.get("category_key", "")
                data["category_label"] = category.get("category_label", "")
                items.append({
                    "key": node["key"], "display": node.get("display") or node.get("technology_key"),
                    "data": data, "source": (node_row or {}).get("source") or {},
                    "target_object": "technologies",
                    "target_key": node.get("technology_key", ""),
                })
        items.sort(key=lambda item: (
            int(item.get("data", {}).get("tier") or 0),
            str(item.get("display") or "").casefold(), item["key"],
        ))
        note = (
            "当前战役：%s；按派系/文化/子文化匹配 technology_node_sets 后列出可见科技节点。"
            "点击打开科技对象，可编辑节点效果、解锁兵种和需要建筑等级。"
            % self._campaign_display(campaign)
        )
        return items, note

    def _building_chain_items(self, chain_key: str) -> tuple[list[dict], str]:
        chain_rows = {row["row_key"]: row for row in self._chain_rows()}
        chain_row = chain_rows.get(chain_key)
        if not chain_row:
            return [], f"找不到建筑链：{chain_key or '（空）'}"
        return [{
            "key": chain_key,
            "display": self._chain_display(chain_row),
            "data": chain_row["data"],
            "source": chain_row["source"],
            "target_object": "building_chains",
        }], f"当前建筑所属链：{chain_key}。"

    def _target_item(self, object_id: str, row: dict) -> dict:
        obj = self._object_by_id(object_id)
        display = self._display_for(obj, row) if obj else row["row_key"]
        return {
            "key": row["row_key"], "display": display,
            "data": row["data"], "source": row["source"],
            "target_object": object_id, "target_key": row["row_key"],
        }

    def _faction_ruler_party(self, faction_key: str):
        rows = self._rows("faction_political_parties_junctions", "faction_key", faction_key)
        parties = []
        for junction in rows:
            party_key = (junction.get("data") or {}).get("political_party_key")
            if not party_key:
                continue
            row = self._row("political_parties", str(party_key))
            if row:
                parties.append(row)
        if not parties:
            return None

        def score(row):
            data = row.get("data") or {}
            key = str(row.get("row_key") or "").casefold()
            bundle = data.get("effect_bundle")
            return (
                0 if key.endswith("_ruler") else 1,
                0 if data.get("playable") else 1,
                0 if bundle not in (None, "", "att_bundle_dummy") else 1,
            )

        parties.sort(key=lambda row: (score(row), str(row.get("row_key") or "")))
        return parties[0]

    def _faction_group_row(self, faction_key: str):
        rows = self._rows("faction_to_faction_groups_junctions", "faction_key", faction_key, limit=1)
        if not rows:
            return None
        group_key = (rows[0].get("data") or {}).get("faction_group_key")
        if not group_key:
            return None
        return self._row("faction_groups", str(group_key))

    def _effect_bundle_title(self, bundle_key: str):
        if not bundle_key:
            return "", None
        obj = self._object_by_id("effect_bundles")
        row = self._row("effect_bundles", str(bundle_key))
        if not row:
            return str(bundle_key), None
        return (self._display_for(obj, row) if obj else str(bundle_key)), row

    def _faction_trait_binding(self, faction_key: str, group: bool = False) -> dict:
        assignment = self._faction_group_row(faction_key) if group else self._faction_ruler_party(faction_key)
        if not assignment:
            return {"value": None, "raw": None, "found": False, "source": None}
        data = assignment.get("data") or {}
        bundle_key = str(data.get("effect_bundle") or "")
        if not bundle_key:
            return {
                "value": None, "raw": None, "found": False, "source": assignment.get("source"),
                "error": "派系组没有 effect_bundle" if group else "统治政党没有 effect_bundle",
            }
        title, bundle_row = self._effect_bundle_title(bundle_key)
        result = {
            "value": title or bundle_key, "raw": bundle_key, "found": True,
            "source": assignment.get("source"),
            "target_key": bundle_key, "link_key": bundle_key,
            "related_source": (bundle_row or {}).get("source"),
            "relation": "派系组 effect_bundle" if group else "统治政党 effect_bundle",
        }
        if group:
            result["group_key"] = assignment["row_key"]
        else:
            result["party_key"] = assignment["row_key"]
        if bundle_row is None:
            result["error"] = "效果包不存在：%s" % bundle_key
        return result

    def _faction_trait_effect_items(self, faction_key: str, group: bool = False):
        assignment = self._faction_group_row(faction_key) if group else self._faction_ruler_party(faction_key)
        role = "派系组" if group else "统治政党"
        if not assignment:
            return [], "没有找到%s。" % role
        bundle_key = str((assignment.get("data") or {}).get("effect_bundle") or "")
        if not bundle_key:
            return [], "%s没有 effect_bundle。" % role
        title, bundle_row = self._effect_bundle_title(bundle_key)
        description = ""
        loc = self._loc("effect_bundles_localised_description_%s" % bundle_key)
        if loc and loc.get("text"):
            description = clean_loc_text(loc["text"])
        items = []
        effects_obj = self._object_by_id("effects")
        for row in self._rows("effect_bundles_to_effects_junctions", "effect_bundle_key", bundle_key):
            data = row.get("data") or {}
            effect_key = str(data.get("effect_key") or "")
            effect_row = self._row("effects", effect_key) if effect_key else None
            display = (
                self._display_for(effects_obj, effect_row)
                if effects_obj and effect_row else effect_key
            )
            items.append({
                "key": row["row_key"], "display": display, "data": data,
                "source": row["source"], "target_object": "effects",
                "target_key": effect_key,
            })
        note = "%s：%s（%s）" % (role, title or bundle_key, bundle_key)
        if description:
            note += " · " + description
        if bundle_row is None:
            note += " · 效果包不存在"
        return items, note

    def _effect_bundle_ruler_faction_items(self, bundle_key: str):
        if not bundle_key:
            return [], "没有效果包 key，无法反查派系特性使用者。"
        party_rows = self._rows("political_parties", "effect_bundle", bundle_key)
        party_keys = {row["row_key"] for row in party_rows}
        faction_keys = set()
        for party in party_rows:
            for junction in self._rows(
                "faction_political_parties_junctions", "political_party_key", party["row_key"]
            ):
                faction_key = (junction.get("data") or {}).get("faction_key")
                if faction_key:
                    faction_keys.add(str(faction_key))
        factions_obj = self._object_by_id("factions")
        items = []
        for faction_key in sorted(faction_keys):
            ruler = self._faction_ruler_party(faction_key)
            if not ruler or ruler["row_key"] not in party_keys:
                continue
            faction = self._row("factions", faction_key)
            if not faction:
                continue
            display = self._display_for(factions_obj, faction) if factions_obj else faction_key
            items.append({
                "key": faction_key, "display": "%s · %s" % (display, ruler["row_key"]),
                "data": faction["data"], "source": faction["source"],
                "target_object": "factions", "target_key": faction_key,
            })
        items.sort(key=lambda item: (str(item["display"]).casefold(), item["key"]))
        note = (
            "按派系统治政党的 effect_bundle 匹配；其他引用见页面下方「被谁使用（反向引用）」。"
            if items else "没有派系把该效果包用作统治政党特性。"
        )
        return items, note

    def _effect_bundle_group_faction_items(self, bundle_key: str):
        if not bundle_key:
            return [], "没有效果包 key，无法反查派系组特性使用者。"
        groups = self._rows("faction_groups", "effect_bundle", bundle_key)
        faction_groups = {}
        for group in groups:
            for junction in self._rows(
                "faction_to_faction_groups_junctions", "faction_group_key", group["row_key"]
            ):
                faction_key = (junction.get("data") or {}).get("faction_key")
                if faction_key:
                    faction_groups[str(faction_key)] = group["row_key"]
        factions_obj = self._object_by_id("factions")
        items = []
        for faction_key, group_key in sorted(faction_groups.items()):
            faction = self._row("factions", faction_key)
            if not faction:
                continue
            display = self._display_for(factions_obj, faction) if factions_obj else faction_key
            items.append({
                "key": faction_key, "display": "%s · %s" % (display, group_key),
                "data": faction["data"], "source": faction["source"],
                "target_object": "factions", "target_key": faction_key,
            })
        items.sort(key=lambda item: (str(item["display"]).casefold(), item["key"]))
        note = (
            "按 faction_groups.effect_bundle 匹配；修改该效果包会同时影响这些派系。其他引用见页面下方「被谁使用（反向引用）」。"
            if items else "没有派系所属的派系组使用这个效果包。"
        )
        return items, note

    def _effect_option_context(self):
        categories = []
        for row in self._rows("campaign_effect_scope_categories"):
            data = row.get("data") or {}
            key = str(row["row_key"] or data.get("key") or "")
            if not key:
                continue
            loc = self._loc("campaign_effect_scope_categories_name_localised_" + key)
            name = clean_loc_text(loc["text"]) if loc and loc.get("text") else key
            categories.append({
                "key": key, "name_zh": name,
                "sort_order": int(data.get("sort_order") or 0),
            })
        categories.sort(key=lambda item: (item["sort_order"], item["key"]))
        scope_categories = {}
        for row in self._rows("campaign_effect_scope_to_category_junctions"):
            data = row.get("data") or {}
            scope = str(data.get("scope") or "")
            category = str(data.get("category") or "")
            if scope and category:
                scope_categories.setdefault(scope, set()).add(category)
        return categories, scope_categories

    def effect_options(self, q: str = "", bundle_target: str = "", category: str = "",
                       mode: str = "", exclude_bundle_key: str = "",
                       limit: int = 200, offset: int = 0) -> dict:
        """添加包内效果时的候选效果，附带按效果包目标和 scope 分类的使用标签。"""
        q = str(q or "").strip()
        bundle_target = str(bundle_target or "").strip()
        category = str(category or "").strip()
        exclude_bundle_key = str(exclude_bundle_key or "").strip()
        mode = str(mode or "").strip() or ("same" if bundle_target else "used")
        if mode not in ("same", "used", "all"):
            mode = "same" if bundle_target else "used"
        limit = max(1, min(int(limit or 200), 500))
        offset = max(0, int(offset or 0))

        categories, scope_categories = self._effect_option_context()
        category_by_key = {item["key"]: item for item in categories}
        bundle_targets = {}
        for row in self._rows("effect_bundles"):
            target = str((row.get("data") or {}).get("bundle_target") or "")
            if target:
                bundle_targets[row["row_key"]] = target

        usage = {}
        for row in self._rows("effect_bundles_to_effects_junctions"):
            data = row.get("data") or {}
            effect_key = str(data.get("effect_key") or "")
            if not effect_key:
                continue
            entry = usage.setdefault(
                effect_key, {"targets": set(), "categories": set(), "count": 0}
            )
            entry["count"] += 1
            target = bundle_targets.get(str(data.get("effect_bundle_key") or ""))
            if target:
                entry["targets"].add(target)
            for cat in scope_categories.get(str(data.get("effect_scope") or ""), set()):
                entry["categories"].add(cat)

        excluded = set()
        if exclude_bundle_key:
            excluded = {
                str((row.get("data") or {}).get("effect_key") or "")
                for row in self._rows(
                    "effect_bundles_to_effects_junctions",
                    "effect_bundle_key", exclude_bundle_key,
                )
            }

        effects_obj = self._object_by_id("effects")
        all_items = []
        for row in self._rows("effects"):
            key = str(row["row_key"])
            if key in excluded:
                continue
            entry = usage.get(key) or {"targets": set(), "categories": set(), "count": 0}
            target_keys = [name for name in EFFECT_BUNDLE_TARGET_NAMES if name in entry["targets"]]
            target_names = [EFFECT_BUNDLE_TARGET_NAMES[name] for name in target_keys]
            category_keys = [item["key"] for item in categories if item["key"] in entry["categories"]]
            category_names = [
                category_by_key[cat]["name_zh"] for cat in category_keys if cat in category_by_key
            ]
            display = self._display_for(effects_obj, row) if effects_obj else key
            used = entry["count"] > 0
            all_items.append({
                "key": key, "display": display,
                "targets": target_keys, "target_names": target_names,
                "categories": category_keys, "category_names": category_names,
                "used": used, "usage_count": entry["count"],
                "same_target": bool(bundle_target and bundle_target in entry["targets"]),
                "source": row.get("source"),
            })

        q_lower = q.casefold()
        q_items = []
        for item in all_items:
            haystack = " ".join([
                item["key"], item["display"],
                *item["target_names"], *item["category_names"],
            ]).casefold()
            if q_lower and q_lower not in haystack:
                continue
            q_items.append(item)
        counts = {
            "same": (
                sum(1 for item in q_items if item["same_target"])
                if bundle_target else sum(1 for item in q_items if item["used"])
            ),
            "used": sum(1 for item in q_items if item["used"]),
            "all": len(q_items),
        }
        mode_items = []
        for item in q_items:
            if mode == "same":
                if bundle_target and not item["same_target"]:
                    continue
                if not bundle_target and not item["used"]:
                    continue
            elif mode == "used" and not item["used"]:
                continue
            mode_items.append(item)
        category_counts = {
            cat["key"]: sum(1 for effect in mode_items if cat["key"] in effect["categories"])
            for cat in categories
        }
        candidates = [
            item for item in mode_items
            if not category or category in item["categories"]
        ]

        def rank(item):
            target_rank = 0 if (bundle_target and item["same_target"]) else (
                1 if item["used"] else 2
            )
            return (target_rank, str(item["display"]).casefold(), item["key"])

        candidates.sort(key=rank)
        total = len(candidates)
        page = candidates[offset:offset + limit]
        return {
            "items": page,
            "total": total, "limit": limit, "offset": offset,
            "mode": mode, "bundle_target": bundle_target,
            "bundle_target_name": EFFECT_BUNDLE_TARGET_NAMES.get(bundle_target, bundle_target),
            "categories": [{"key": item["key"], "name_zh": item["name_zh"]} for item in categories],
            "category_counts": category_counts,
            "counts": counts,
            "note": (
                "effects 表本身没有分类字段；官方分类在 effect_scope 上"
                "（campaign_effect_scope_categories，共 8 类）。"
                "候选范围与分类标签按效果在现有数据中实际搭配过的效果包目标/范围统计；"
                "未在效果包中使用过的效果没有分类标签。"
            ),
        }

    def effect_scope_options(self, effect_key: str = "", bundle_target: str = "",
                             mode: str = "auto", category: str = "",
                             limit: int = 500, offset: int = 0) -> dict:
        """添加效果时的候选 effect_scope，可按当前效果/同类效果包/全部范围过滤。"""
        effect_key = str(effect_key or "").strip()
        bundle_target = str(bundle_target or "").strip()
        mode = str(mode or "").strip() or "auto"
        if mode not in ("auto", "effect", "target", "used", "all"):
            mode = "auto"
        category = str(category or "").strip()
        limit = max(1, min(int(limit or 500), 500))
        offset = max(0, int(offset or 0))

        categories, scope_categories = self._effect_option_context()
        category_by_key = {item["key"]: item for item in categories}
        bundle_targets = {}
        for row in self._rows("effect_bundles"):
            target = str((row.get("data") or {}).get("bundle_target") or "")
            if target:
                bundle_targets[row["row_key"]] = target

        scopes_by_effect = {}
        scopes_by_target = {}
        used_scopes = set()
        for row in self._rows("effect_bundles_to_effects_junctions"):
            data = row.get("data") or {}
            scope = str(data.get("effect_scope") or "")
            if not scope:
                continue
            used_scopes.add(scope)
            effect = str(data.get("effect_key") or "")
            if effect:
                scopes_by_effect.setdefault(effect, set()).add(scope)
            target = bundle_targets.get(str(data.get("effect_bundle_key") or ""))
            if target:
                scopes_by_target.setdefault(target, set()).add(scope)

        scope_rows = self._rows("campaign_effect_scopes")
        all_scopes = {str(row["row_key"]) for row in scope_rows}
        effect_set = set(scopes_by_effect.get(effect_key, set()))
        target_set = set(scopes_by_target.get(bundle_target, set()))
        mode_sets = {
            "effect": effect_set, "target": target_set,
            "used": used_scopes, "all": all_scopes,
        }
        if mode == "auto":
            if effect_key and effect_set:
                allowed = set(effect_set)
                resolved_mode = "effect"
            elif bundle_target and target_set:
                allowed = set(target_set)
                resolved_mode = "target"
            elif used_scopes:
                allowed = set(used_scopes)
                resolved_mode = "used"
            else:
                allowed = set(all_scopes)
                resolved_mode = "all"
        else:
            allowed = set(mode_sets.get(mode, set()))
            resolved_mode = mode

        category_counts = {
            item["key"]: sum(
                1 for scope in allowed if item["key"] in scope_categories.get(scope, set())
            )
            for item in categories
        }
        if category:
            allowed = {
                scope for scope in allowed
                if category in scope_categories.get(scope, set())
            }

        items = []
        for row in scope_rows:
            key = str(row["row_key"])
            if key not in allowed:
                continue
            scope_categories_for_row = [
                item["key"] for item in categories
                if item["key"] in scope_categories.get(key, set())
            ]
            category_names = [
                category_by_key[item]["name_zh"] for item in scope_categories_for_row
                if item in category_by_key
            ]
            items.append({
                "key": key,
                "label": self._dictionary_value_label("campaign_effect_scopes", "key", key) or key,
                "categories": scope_categories_for_row,
                "category_names": category_names,
            })
        items.sort(key=lambda item: (str(item["label"]).casefold(), item["key"]))
        total = len(items)
        page = items[offset:offset + limit]
        return {
            "items": page, "total": total, "limit": limit, "offset": offset,
            "mode": mode, "resolved_mode": resolved_mode,
            "resolved_label": {
                "effect": "当前效果已使用",
                "target": "同类效果包已使用",
                "used": "所有效果已使用",
                "all": "全部范围",
            }.get(resolved_mode, resolved_mode),
            "effect_key": effect_key, "bundle_target": bundle_target,
            "categories": [
                {"key": item["key"], "name_zh": item["name_zh"]} for item in categories
            ],
            "category_counts": category_counts,
            "mode_counts": {key: len(value) for key, value in mode_sets.items()},
            "note": (
                "范围分类来自 campaign_effect_scope_categories（官方 8 类）。"
                "默认先显示当前效果已使用过的范围；当前效果没有使用记录时，"
                "回退到同类效果包已使用过的范围。"
            ),
        }

    def unit_ability_options(self, unit_key: str = "", mode: str = "similar",
                             conditions: str = "category,class", q: str = "",
                             limit: int = 500, offset: int = 0) -> dict:
        """兵种技能新增候选：按可配置条件找同类兵种并统计技能使用情况。"""
        unit_key = str(unit_key or "").strip()
        mode = str(mode or "similar").strip() or "similar"
        if mode not in ("similar", "used", "all"):
            mode = "similar"
        condition_keys = []
        for raw_key in str(conditions or "").split(","):
            key = raw_key.strip()
            if key in UNIT_SIMILARITY_FIELDS and key not in condition_keys:
                condition_keys.append(key)
        q = str(q or "").strip()
        limit = max(1, min(int(limit or 500), 500))
        offset = max(0, int(offset or 0))
        current = self._row("main_units", unit_key)
        if not current:
            return {
                "items": [], "total": 0, "limit": limit, "offset": offset, "mode": mode,
                "conditions": [], "similar_unit_count": 0, "total_unit_count": 0,
                "counts": {"similar": 0, "used": 0, "all": 0},
                "note": "当前兵种不存在：%s" % unit_key,
            }
        current_data = current.get("data") or {}
        current_land_key = str(current_data.get("land_unit") or "")
        current_land = self._row("land_units", current_land_key) if current_land_key else None
        current_land_data = (current_land or {}).get("data") or {}

        def values_for(main_data, land_data):
            return {
                "category": land_data.get("category"),
                "class": land_data.get("class"),
                "caste": main_data.get("caste"),
                "weight": main_data.get("weight"),
                "primary_melee_weapon": land_data.get("primary_melee_weapon"),
                "primary_missile_weapon": land_data.get("primary_missile_weapon"),
            }

        current_values = values_for(current_data, current_land_data)
        land_rows = {row["row_key"]: row for row in self._rows("land_units")}
        land_abilities = {}
        for row in self._rows("land_units_to_unit_abilites_junctions"):
            data = row.get("data") or {}
            land_key = str(data.get("land_unit") or "")
            ability = str(data.get("ability") or "")
            if land_key and ability:
                land_abilities.setdefault(land_key, set()).add(ability)
        current_abilities = set(land_abilities.get(current_land_key, set()))

        units = []
        total_units = 0
        similar_units = 0
        for row in self._rows("main_units"):
            main_data = row.get("data") or {}
            land_key = str(main_data.get("land_unit") or "")
            land_row = land_rows.get(land_key)
            if not land_row:
                continue
            total_units += 1
            values = values_for(main_data, land_row.get("data") or {})
            self_unit = row["row_key"] == unit_key
            matched = all(values.get(key) == current_values.get(key) for key in condition_keys)
            if not self_unit and matched:
                similar_units += 1
            units.append({
                "key": row["row_key"], "values": values,
                "abilities": land_abilities.get(land_key, set()),
                "self": self_unit, "matched": matched,
            })

        abilities_obj = self._object_by_id("unit_abilities")
        counts = {"similar": 0, "used": 0, "all": 0}
        candidates = []
        q_lower = q.casefold()
        for row in self._rows("unit_abilities"):
            ability = str(row["row_key"])
            if ability in current_abilities:
                continue
            total_count = sum(1 for unit in units if ability in unit["abilities"])
            similar_count = sum(
                1 for unit in units
                if not unit["self"] and unit["matched"] and ability in unit["abilities"]
            )
            counts["all"] += 1
            if total_count:
                counts["used"] += 1
            if similar_count:
                counts["similar"] += 1
            display = self._display_for(abilities_obj, row) if abilities_obj else ability
            if q_lower and q_lower not in (str(display) + " " + ability).casefold():
                continue
            if mode == "similar" and not similar_count:
                continue
            if mode == "used" and not total_count:
                continue
            candidates.append({
                "key": ability, "display": display,
                "similar_count": similar_count, "total_count": total_count,
            })

        candidates.sort(key=lambda item: (
            -item["similar_count"], -item["total_count"],
            str(item["display"]).casefold(), item["key"],
        ))
        total = len(candidates)
        page = candidates[offset:offset + limit]
        condition_summary = " + ".join(
            UNIT_SIMILARITY_FIELDS[key][2] for key in condition_keys
        ) or "无（全部兵种）"
        note = (
            "同类条件：%s；匹配到 %s 个同类兵种（不含当前兵种）。已排除当前兵种已有技能。"
            % (condition_summary, similar_units)
        )
        if not condition_keys:
            note = "未选择同类条件，按全部兵种统计（不含当前兵种）。已排除当前兵种已有技能。"
        return {
            "items": page, "total": total, "limit": limit, "offset": offset, "mode": mode,
            "conditions": [
                {
                    "key": key, "label": UNIT_SIMILARITY_FIELDS[key][2],
                    "value": current_values.get(key),
                }
                for key in condition_keys
            ],
            "similar_unit_count": similar_units, "total_unit_count": total_units,
            "counts": counts,
            "note": note,
        }

    def turn_options(self, turn_type: str = "unit", q: str = "", limit: int = 200) -> dict:
        """批量修改回合数的对象候选，读取当前工程生效数据。"""
        turn_type = str(turn_type or "unit").strip().lower()
        if turn_type in ("building", "buildings", "building_level", "building_levels"):
            turn_type = "building"
            object_id = "buildings"
            table = "building_levels"
            label = "建筑等级"
        elif turn_type in ("unit", "units"):
            turn_type = "unit"
            object_id = "units"
            table = "main_units"
            label = "兵种"
        else:
            raise ValueError("批量回合只支持 unit 或 building，收到：%s" % turn_type)
        limit = max(1, min(int(limit or 200), 500))
        q_lower = str(q or "").strip().casefold()
        obj = self._object_by_id(object_id)
        items = []
        for row in self._rows(table):
            key = str(row["row_key"])
            display = self._display_for(obj, row) if obj else key
            if q_lower and q_lower not in (key + " " + str(display)).casefold():
                continue
            items.append({
                "key": key, "display": display,
                "current_turns": (row.get("data") or {}).get("create_time"),
            })
        items.sort(key=lambda item: (str(item["display"]).casefold(), item["key"]))
        total = len(items)
        return {
            "type": turn_type, "label": label,
            "items": items[:limit], "total": total, "limit": limit,
        }

    def technology_tree(self, campaign: str = "", faction: str = "") -> dict:
        """按战役/派系解析科技节点集，返回分类、节点、依赖和分类 tier 效果包。"""
        campaign = str(campaign or "").strip() or self.default_campaign()
        if campaign not in {item["key"] for item in self.campaigns()}:
            campaign = self.default_campaign()
        faction = str(faction or "").strip()
        if not faction:
            raise ValueError("请选择派系")
        faction_row = self._row("factions", faction)
        if not faction_row:
            raise KeyError("派系不存在：%s" % faction)
        faction_obj = self._object_by_id("factions")
        faction_display = self._display_for(faction_obj, faction_row) if faction_obj else faction
        faction_data = faction_row.get("data") or {}
        subculture = str(faction_data.get("subculture") or "")
        culture = ""
        if subculture:
            sub_row = self._row("cultures_subcultures", subculture)
            if sub_row:
                culture = str((sub_row.get("data") or {}).get("culture") or "")

        def node_set_score(data: dict):
            if data.get("campaign_key") and data.get("campaign_key") != campaign:
                return None
            if data.get("faction_key") and data.get("faction_key") != faction:
                return None
            if data.get("culture") and data.get("culture") != culture:
                return None
            if data.get("subculture") and data.get("subculture") != subculture:
                return None
            return (
                1 if data.get("faction_key") else 0,
                1 if data.get("subculture") else 0,
                1 if data.get("campaign_key") else 0,
                1 if data.get("culture") else 0,
            )

        best_sets = {}
        for row in self._rows("technology_node_sets"):
            data = row.get("data") or {}
            score = node_set_score(data)
            if score is None:
                continue
            category = str(data.get("technology_category") or "")
            if not category:
                continue
            current = best_sets.get(category)
            if current is None or score > current[0] or (
                score == current[0] and str(row["row_key"]) < str(current[1]["row_key"])
            ):
                best_sets[category] = (score, row)

        cat_rows = {
            str((row.get("data") or {}).get("key") or row["row_key"]): row
            for row in self._rows("technology_categories")
        }
        all_nodes = self._rows("technology_nodes")
        all_links = self._rows("technology_node_links")
        all_modules = self._rows("technology_category_modules")
        tech_rows = {row["row_key"]: row for row in self._rows("technologies")}
        tech_obj = self._object_by_id("technologies")
        categories = []
        warnings = []
        for category_key, (_score, set_row) in best_sets.items():
            set_data = set_row.get("data") or {}
            node_rows = []
            for row in all_nodes:
                data = row.get("data") or {}
                if str(data.get("technology_node_set") or "") != str(set_row["row_key"]):
                    continue
                if data.get("campaign_key") and data.get("campaign_key") != campaign:
                    continue
                if data.get("faction_key") and data.get("faction_key") != faction:
                    continue
                node_rows.append(row)
            node_keys = {str(row["row_key"]) for row in node_rows}
            links = []
            for row in all_links:
                data = row.get("data") or {}
                parent = str(data.get("parent_key") or "")
                child = str(data.get("child_key") or "")
                if parent in node_keys and child in node_keys:
                    links.append({
                        "row_key": row["row_key"], "parent_key": parent,
                        "child_key": child,
                        "initial_descent_tiers": data.get("initial_descent_tiers"),
                        "parent_link_position": data.get("parent_link_position"),
                        "child_link_position": data.get("child_link_position"),
                    })
            nodes = []
            for row in node_rows:
                data = row.get("data") or {}
                technology_key = str(data.get("technology_key") or "")
                tech_row = tech_rows.get(technology_key)
                if tech_row and tech_obj:
                    display = self._display_for(tech_obj, tech_row)
                else:
                    display = technology_key or str(row["row_key"])
                    if not tech_row:
                        warnings.append("节点 %s 引用的科技不存在：%s" % (row["row_key"], technology_key))
                nodes.append({
                    "key": row["row_key"], "technology_key": technology_key,
                    "display": display, "tier": data.get("tier"),
                    "indent": data.get("indent"),
                    "research_points_required": data.get("research_points_required"),
                    "cost_per_round": data.get("cost_per_round"),
                })
            nodes.sort(key=lambda item: (
                int(item.get("tier") or 0), int(item.get("indent") or 0),
                str(item.get("display") or item["key"]).casefold(),
            ))
            modules = []
            for row in all_modules:
                data = row.get("data") or {}
                if str(data.get("technology_node_set") or "") != str(set_row["row_key"]):
                    continue
                effect_bundle = str(data.get("effect_bundle") or "")
                title = effect_bundle
                if effect_bundle:
                    loc = self._loc("effect_bundles_localised_title_" + effect_bundle)
                    if loc and isinstance(loc.get("text"), str) and loc["text"].strip():
                        title = clean_loc_text(loc["text"])
                modules.append({
                    "row_key": row["row_key"], "min_tier": data.get("min_tier"),
                    "max_tier": data.get("max_tier"), "effect_bundle": effect_bundle,
                    "effect_bundle_title": title,
                })
            modules.sort(key=lambda item: (
                int(item.get("min_tier") or 0), int(item.get("max_tier") or 0),
                str(item.get("effect_bundle") or ""),
            ))
            cat_row = cat_rows.get(category_key)
            category_position = (cat_row.get("data") or {}).get("position") if cat_row else None
            category_label = self._dictionary_value_label("technology_categories", "key", category_key) or category_key
            categories.append({
                "category_key": category_key, "category_label": category_label,
                "category_position": category_position,
                "node_set_key": set_row["row_key"], "node_set": set_data,
                "nodes": nodes, "links": links, "modules": modules,
            })
        categories.sort(key=lambda item: (
            int(item.get("category_position") if item.get("category_position") is not None else 999),
            str(item.get("category_label") or item.get("category_key")),
        ))
        return {
            "campaign": campaign, "campaign_display": self._campaign_display(campaign),
            "campaigns": self.campaigns(),
            "faction": faction, "faction_display": faction_display,
            "culture": culture, "subculture": subculture,
            "categories": categories, "warnings": warnings,
        }

    def _equipment_unit_items(self, column: str, equipment_key: str) -> tuple[list[dict], str]:
        land_keys = {
            row["row_key"] for row in self._rows("land_units")
            if (row["data"] or {}).get(column) == equipment_key
        }
        items = []
        if land_keys:
            for row in self._rows("main_units"):
                if (row["data"] or {}).get("land_unit") in land_keys:
                    items.append(self._target_item("units", row))
        items.sort(key=lambda item: (str(item["display"]).casefold(), item["key"]))
        return items, f"按 land_units.{column} → main_units.land_unit 推导；同一 land_unit 可能对应多个兵种。"

    def _projectile_missile_weapon_items(self, projectile_key: str) -> tuple[list[dict], str]:
        keys = {
            row["row_key"] for row in self._rows("missile_weapons")
            if (row["data"] or {}).get("default_projectile") == projectile_key
        }
        for row in self._rows("missile_weapons_to_projectiles"):
            data = row["data"] or {}
            if data.get("projectile") == projectile_key and data.get("missile_weapon"):
                keys.add(data.get("missile_weapon"))
        items = [
            self._target_item("missile_weapons", row)
            for row in self._rows("missile_weapons") if row["row_key"] in keys
        ]
        items.sort(key=lambda item: (str(item["display"]).casefold(), item["key"]))
        return items, "包含默认弹药与 missile_weapons_to_projectiles 的陆战远程武器引用。"

    def _projectile_naval_weapon_items(self, projectile_key: str) -> tuple[list[dict], str]:
        items = [
            self._target_item("naval_weapons", row)
            for row in self._rows("naval_weapons")
            if (row["data"] or {}).get("projectile") == projectile_key
        ]
        items.sort(key=lambda item: (str(item["display"]).casefold(), item["key"]))
        return items, "按 naval_weapons.projectile 反查海军武器。"

    def _derived_sections(self, obj: dict, row: dict, campaign: str) -> list[dict]:
        out = []
        for spec in obj.get("derived_sections") or []:
            target_id = spec.get("target_object") or ""
            target_obj = self._object_by_id(target_id) or {}
            sec = {
                "id": spec.get("id", ""), "name_zh": spec.get("name_zh", ""),
                "name_en": spec.get("name_en", ""),
                "table": spec.get("table") or target_obj.get("primary_table", ""),
                "columns": spec.get("columns") or [],
                "items": [], "total": 0, "truncated": False,
                "relation": spec.get("relation", ""), "error": None,
                "derived": True, "target_object": target_id, "note": "",
                "add_action": spec.get("add_action") or "",
                "add_label": spec.get("add_label") or "",
            }
            try:
                resolver = spec.get("resolver")
                if resolver == "effect_bundle_ruler_factions":
                    bundle_key = (row["data"] or {}).get("key") or row["row_key"]
                    items, note = self._effect_bundle_ruler_faction_items(str(bundle_key))
                elif resolver == "effect_bundle_group_factions":
                    bundle_key = (row["data"] or {}).get("key") or row["row_key"]
                    items, note = self._effect_bundle_group_faction_items(str(bundle_key))
                elif resolver == "faction_trait_effects":
                    faction_key = (row["data"] or {}).get("key") or row["row_key"]
                    items, note = self._faction_trait_effect_items(str(faction_key), group=False)
                elif resolver == "faction_group_trait_effects":
                    faction_key = (row["data"] or {}).get("key") or row["row_key"]
                    items, note = self._faction_trait_effect_items(str(faction_key), group=True)
                elif resolver == "faction_chains":
                    items, note = self._faction_available_chain_items(row, campaign)
                elif resolver == "faction_technology":
                    items, note = self._faction_technology_items(row, campaign)
                elif resolver == "chain_factions":
                    items, note = self._chain_available_faction_items(row["row_key"], campaign)
                elif resolver == "building_chain":
                    chain_key = (row["data"] or {}).get("chain") or ""
                    items, note = self._building_chain_items(chain_key)
                elif resolver == "building_chain_factions":
                    chain_key = (row["data"] or {}).get("chain") or ""
                    items, note = self._chain_available_faction_items(chain_key, campaign)
                elif resolver == "equipment_units":
                    column = spec.get("column") or ""
                    equipment_key = (row["data"] or {}).get("key") or row["row_key"]
                    items, note = self._equipment_unit_items(column, equipment_key)
                elif resolver == "projectile_missile_weapons":
                    items, note = self._projectile_missile_weapon_items(row["row_key"])
                elif resolver == "projectile_naval_weapons":
                    items, note = self._projectile_naval_weapon_items(row["row_key"])
                else:
                    raise ValueError("未知派生关系：%s" % resolver)
                sec["items"] = items
                sec["total"] = len(items)
                sec["note"] = note
            except Exception as e:
                sec["error"] = str(e)
            out.append(sec)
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
        if kind == "labeled":
            base = binding.get("base") if isinstance(binding.get("base"), dict) else {}
            base_result = self.resolve_binding(
                base, data, row_source, table_name, diagnostics=False,
                field_sources=field_sources, default_source=default_source,
            )
            if not isinstance(base_result, dict) or not base_result.get("found"):
                return base_result
            raw = base_result.get("raw")
            if raw is None:
                raw = base_result.get("value")
            display = binding.get("display") if isinstance(binding.get("display"), dict) else {}
            result = dict(base_result)
            result["raw"] = raw
            if raw not in (None, "") and display:
                dtype = display.get("kind")
                if dtype == "loc":
                    for cand in display.get("candidates") or []:
                        template = cand.get("template") if isinstance(cand, dict) else str(cand)
                        if not template:
                            continue
                        loc_key = self._format(template, {"value": raw, "raw": raw})
                        loc = self._loc(loc_key)
                        if loc and isinstance(loc.get("text"), str) and loc["text"].strip():
                            result["value"] = clean_loc_text(loc["text"])
                            result["loc_key"] = loc_key
                            break
                elif dtype == "dictionary":
                    label = self._dictionary_value_label(
                        display.get("table") or table_name,
                        display.get("column") or base.get("column") or "",
                        raw,
                    )
                    if label:
                        result["value"] = label
                        result["dictionary_display"] = True
            return result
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

        if kind == "dictionary_value":
            col = binding.get("column")
            if col not in data:
                return {"value": None, "raw": None, "found": False, "source": row_source, "error": "列不存在：%s" % col}
            raw = data.get(col)
            label = self._dictionary_value_label(binding.get("table") or table_name, col, raw)
            if label:
                return {
                    "value": label, "raw": raw, "found": True,
                    "source": row_source, "dictionary_display": True,
                }
            fallback_col = binding.get("fallback_column", col)
            if fallback_col in data and data.get(fallback_col) not in (None, ""):
                return {
                    "value": data.get(fallback_col), "raw": raw, "found": True,
                    "source": row_source, "fallback_used": True,
                }
            return {"value": None, "raw": raw, "found": False, "source": row_source}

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

        if kind in ("faction_trait", "faction_group_trait"):
            if table_name != "factions":
                return {
                    "value": None, "raw": None, "found": False, "source": row_source,
                    "error": "派系特性只能从 factions 主行读取",
                }
            faction_key = str((data or {}).get("key") or "")
            if not faction_key:
                return {"value": None, "raw": None, "found": False, "source": row_source}
            return self._faction_trait_binding(
                faction_key, group=(kind == "faction_group_trait")
            )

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

    def _rows_for_query(self, obj: dict, q: str = "") -> list[dict]:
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
        return rows

    def list_objects(self, obj: dict, q: str = "", limit: int = 100, offset: int = 0) -> dict:
        limit = max(1, min(int(limit), 500))
        offset = max(0, int(offset))
        rows = self._rows_for_query(obj, q)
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

    def export_rows(self, obj: dict, q: str = "") -> list[dict]:
        """按列表搜索条件取全部匹配行，返回与对象字段顺序一致的生效值。"""
        out = []
        fields = obj.get("fields") or []
        for row in self._rows_for_query(obj, q):
            values = []
            for field in fields:
                result = self.resolve_binding(
                    field.get("binding"), row["data"], row["source"], obj.get("primary_table"),
                    diagnostics=False, field_sources=row.get("field_sources"),
                    default_source=row.get("default_source"),
                )
                values.append(result.get("value") if result.get("found") else None)
            out.append({
                "key": row["row_key"],
                "display": row.get("_display") or self._display_for(obj, row),
                "values": values,
            })
        return out

    def _section_edit_spec(self, section: dict) -> dict | None:
        edit = section.get("edit")
        if not isinstance(edit, dict):
            return None
        table = section.get("table", "")

        def field_specs(entries):
            out = []
            for entry in entries or []:
                if isinstance(entry, str):
                    column, override = entry, {}
                elif isinstance(entry, dict):
                    column = entry.get("column") or entry.get("name")
                    override = entry
                else:
                    continue
                if not column:
                    continue
                input_spec = self._input_spec(table, column)
                if isinstance(override.get("input"), dict):
                    input_spec.update(override["input"])
                out.append({
                    "column": column,
                    "label": override.get("label") or column,
                    "input": input_spec,
                    "required": bool(override.get("required")),
                })
            return out

        result = {}
        add = edit.get("add")
        if isinstance(add, dict):
            target_id = str(add.get("target_object") or "")
            target_obj = self._object_by_id(target_id) if target_id else None
            result["add"] = {
                "target_object": target_id,
                "target_name_zh": target_obj.get("name_zh") if target_obj else "",
                "target_primary_key": target_obj.get("primary_key") if target_obj else "",
                "key_column": add.get("key_column") or "",
                "target_picker": add.get("target_picker") or "",
                "fields": field_specs(add.get("fields") or []),
                "auto_key": add.get("auto_key") or {},
            }
        if edit.get("update"):
            result["update"] = field_specs(edit.get("update") or [])
        result["delete"] = bool(edit.get("delete"))
        return result if result else None

    def _sections(self, obj: dict, row: dict) -> list[dict]:
        out = []
        for section in obj.get("sections") or []:
            sec = {
                "id": section.get("id", ""), "name_zh": section.get("name_zh", ""),
                "name_en": section.get("name_en", ""), "table": section.get("table", ""),
                "columns": section.get("columns") or [], "items": [], "total": 0, "truncated": False,
                "relation": section.get("relation", ""), "error": None,
                "note": section.get("note", ""),
                "add_action": section.get("add_action") or "",
                "add_label": section.get("add_label") or "",
            }
            edit_spec = self._section_edit_spec(section)
            if edit_spec:
                sec["edit"] = edit_spec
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
                explicit_target = section.get("target_object")
                target_obj = (
                    self._object_by_id(explicit_target) if explicit_target
                    else self._object_by_table().get(section.get("table"))
                )
                target_key_column = section.get("target_key_column") or ""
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
                        "target_object": target_obj.get("id") if target_obj else "",
                        "target_key": (
                            child["data"].get(target_key_column) if target_key_column else child["row_key"]
                        ),
                    })
                sec["truncated"] = sec["total"] > len(sec["items"])
            except Exception as e:
                sec["error"] = str(e)
            out.append(sec)
        return out

    def object_detail(self, obj: dict, key: str, campaign: str | None = None) -> dict:
        table = obj.get("primary_table")
        row = self._row(table, key)
        if not row:
            raise KeyError("对象不存在：%s / %s" % (obj.get("id"), key))
        campaign = campaign or self.default_campaign()
        campaigns = self.campaigns()
        if campaigns and campaign not in {item["key"] for item in campaigns}:
            campaign = self.default_campaign()
        fields = []
        for field in obj.get("fields") or []:
            result = self.resolve_binding(
                field.get("binding"), row["data"], row["source"], table, diagnostics=True,
                field_sources=row.get("field_sources"), default_source=row.get("default_source"),
            )
            self._augment_reference_result(field, result, table)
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
                "link_key": result.get("link_key") or result.get("raw"),
                "related_key": result.get("related_key"),
                "inputs": result.get("inputs") or [],
                "items": result.get("items") or [],
                "total": result.get("total"),
                "truncated": bool(result.get("truncated")),
                "edit": self._edit_spec(obj, key, field, result),
                "link_object": field.get("link_object") or "",
                "error": result.get("error"),
            })
        display = next((f.get("value") for f in fields if f.get("id") == obj.get("display_field")), None)
        if display is None or (isinstance(display, str) and not display.strip()):
            display = key
        sections = self._sections(obj, row)
        if obj.get("derived_sections"):
            derived_sections = self._derived_sections(obj, row, campaign)
            reverse_sections = []
            if obj.get("id") == "factions":
                reverse_sections = self._faction_reverse_sections(row)
            sections = derived_sections + sections + reverse_sections
        result = {
            "type": self.object_def(obj), "key": key, "display": str(display),
            "source": row["source"], "fields": fields, "sections": sections,
            "raw": row["data"],
        }
        if obj.get("id") == "effects":
            result["effect_definition"] = self.effect_definition(key)
        if obj.get("derived_sections"):
            result["campaign"] = campaign
            result["campaigns"] = campaigns
        return result

    def _dictionary_value_label(self, table: str, column: str, value) -> str:
        if value is None or value == "":
            return ""
        doc = self._dictionary_cache.get(table)
        if doc is None:
            doc = self._dictionary_store.load_curated(table)
            self._dictionary_cache[table] = doc
        entry = (doc.get("columns") or {}).get(column) or {}
        target = _key_for_match(value)
        for item in entry.get("values") or []:
            if not isinstance(item, dict):
                continue
            if _key_for_match(item.get("value")) == target:
                text = ((item.get("zh") or {}).get("text") or "").strip()
                if text:
                    return text
        return ""

    def _edit_spec(self, obj: dict, key: str, field: dict, result: dict) -> dict:
        """把业务字段映射回具体表/行/列或 loc key，供工程编辑使用。"""
        binding = field.get("binding") or {}
        kind = binding.get("kind")
        if kind == "labeled":
            base = binding.get("base") if isinstance(binding.get("base"), dict) else {}
            base_kind = base.get("kind")
            if base_kind == "column":
                table = obj.get("primary_table", "")
                column = base.get("column")
                keys = self._table_keys(table)
                spec = {
                    "kind": "db", "table": table, "row_key": key, "column": column,
                    "editable": column not in keys,
                    "input": self._input_spec(table, column),
                    "initial_value": result.get("raw") or "",
                }
                if not spec["editable"]:
                    spec["reason"] = "主键列"
                return spec
            if base_kind == "follow":
                rel = self._relations_map().get(base.get("relation"))
                if not rel or not result.get("target_key"):
                    return {
                        "kind": "db", "table": (rel or {}).get("to_table", ""),
                        "column": base.get("column"), "editable": False,
                        "reason": "目标行不可用",
                    }
                table = rel["to_table"]
                column = base.get("column")
                keys = self._table_keys(table)
                spec = {
                    "kind": "db", "table": table, "row_key": result["target_key"],
                    "column": column, "relation": base.get("relation"),
                    "editable": column not in keys,
                    "input": self._input_spec(table, column),
                    "initial_value": result.get("raw") or "",
                }
                if not spec["editable"]:
                    spec["reason"] = "主键列"
                return spec
            return {"kind": "db", "editable": False, "reason": "显示映射字段不支持编辑"}
        if kind == "column":
            table = obj.get("primary_table", "")
            column = binding.get("column")
            keys = self._table_keys(table)
            spec = {
                "kind": "db", "table": table, "row_key": key, "column": column,
                "editable": column not in keys,
                "input": self._input_spec(table, column),
                "initial_value": result.get("raw") or "",
            }
            if not spec["editable"]:
                spec["reason"] = "主键列"
            return spec
        if kind == "dictionary_value":
            return {
                "kind": "dictionary_value", "editable": False,
                "reason": "中文名来自数据字典，不写回游戏数据",
            }
        if kind == "follow":
            rel = self._relations_map().get(binding.get("relation"))
            if rel and result.get("target_key"):
                column = binding.get("column")
                keys = self._table_keys(rel["to_table"])
                spec = {
                    "kind": "db", "table": rel["to_table"], "row_key": result["target_key"],
                    "column": column, "relation": binding.get("relation"),
                    "editable": column not in keys,
                    "input": self._input_spec(rel["to_table"], column),
                    "initial_value": result.get("raw") or "",
                }
                if not spec["editable"]:
                    spec["reason"] = "目标列是主键"
                return spec
            return {
                "kind": "db", "table": (rel or {}).get("to_table"),
                "column": binding.get("column"), "relation": binding.get("relation"),
                "editable": False, "reason": "目标行不可用",
            }
        if kind in ("faction_trait", "faction_group_trait"):
            group = kind == "faction_group_trait"
            target_table = "faction_groups" if group else "political_parties"
            target_row = result.get("group_key" if group else "party_key")
            if not target_row:
                return {
                    "kind": "db", "table": target_table, "column": "effect_bundle",
                    "editable": False,
                    "reason": "没有找到派系组" if group else "没有找到统治政党",
                }
            input_spec = self._input_spec(target_table, "effect_bundle")
            input_spec["limit"] = 2000
            return {
                "kind": "db", "table": target_table, "row_key": target_row,
                "column": "effect_bundle", "editable": True, "input": input_spec,
                "initial_value": result.get("raw") or "",
                "note": (
                    "修改派系组的 effect_bundle 会影响同一组所有派系。"
                    if group else
                    "界面显示的派系特性来自统治政党的 effect_bundle；修改会影响使用该政党的派系。"
                ),
            }
        if kind == "loc":
            spec = {
                "kind": "loc", "loc_key": result.get("loc_key"),
                "editable": bool(result.get("loc_key")),
                "input": {"kind": "text"},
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
            if result.get("loc_key"):
                return {
                    "kind": "loc", "loc_key": result.get("loc_key"),
                    "editable": True, "input": {"kind": "text"},
                    "note": "只修改当前显示选中的那条 loc 名称；其他文化/派系变体的名称需要在对应 loc 中维护。",
                }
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

    def campaigns(self) -> list[dict]:
        return self.resolver.campaigns()

    def technology_tree(self, campaign: str = "", faction: str = "") -> dict:
        return self.resolver.technology_tree(campaign=campaign, faction=faction)

    def list_objects(self, object_id: str, q: str, limit: int, offset: int) -> dict:
        obj = self.get_object(object_id)
        return self.resolver.list_objects(obj, q, limit, offset)

    def row_form_spec(self, object_id: str, source_key: str | None = None) -> dict:
        obj = self.get_object(object_id)
        return self.resolver.row_form_spec(obj, source_key=source_key)

    def effect_options(self, q: str = "", bundle_target: str = "", category: str = "",
                       mode: str = "", exclude_bundle_key: str = "",
                       limit: int = 200, offset: int = 0) -> dict:
        return self.resolver.effect_options(
            q=q, bundle_target=bundle_target, category=category, mode=mode,
            exclude_bundle_key=exclude_bundle_key, limit=limit, offset=offset,
        )

    def effect_scope_options(self, effect_key: str = "", bundle_target: str = "",
                             mode: str = "auto", category: str = "",
                             limit: int = 500, offset: int = 0) -> dict:
        return self.resolver.effect_scope_options(
            effect_key=effect_key, bundle_target=bundle_target, mode=mode,
            category=category, limit=limit, offset=offset,
        )

    def unit_ability_options(self, unit_key: str = "", mode: str = "similar",
                             conditions: str = "category,class", q: str = "",
                             limit: int = 500, offset: int = 0) -> dict:
        return self.resolver.unit_ability_options(
            unit_key=unit_key, mode=mode, conditions=conditions, q=q,
            limit=limit, offset=offset,
        )

    def turn_options(self, turn_type: str = "unit", q: str = "", limit: int = 200) -> dict:
        return self.resolver.turn_options(turn_type=turn_type, q=q, limit=limit)

    def export_rows(self, object_id: str, q: str) -> list[dict]:
        obj = self.get_object(object_id)
        return self.resolver.export_rows(obj, q)

    def object_detail(self, object_id: str, key: str, campaign: str | None = None) -> dict:
        obj = self.get_object(object_id)
        return self.resolver.object_detail(obj, key, campaign=campaign)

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
