from __future__ import annotations

import base64
import bisect
import hashlib
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
from contextlib import contextmanager
from pathlib import Path

from . import config as cfgmod
from .jobs import JobManager
from .project import ProjectError, ProjectManager, ProjectOverlay
from .metadata import (
    COLUMN_DOC_KEYS, TABLE_DOC_KEYS, DictionaryStore, RelationStore,
    import_draft_doc, merge_import_doc, merged_dictionary, normalize_doc, relation_rows,
)
from .impact import incoming_references
from .excel_export import build_object_workbook
from .pack_import import import_pack
from .pack_merge import inspect_pack, merge_packs
from .rpfm import RpfmError, RpfmExternalStop, get_manager
from .resources import ResourceCatalog, build_preview, resource_type
from .snapshot import SnapshotRegistry, meta_dict
from . import ui_tools
from . import models as model_tools
from . import actions as action_tools
from . import skeleton as skeleton_tools
from . import model_preview as model_preview_tools
from . import model_gltf_fix
from .util import key_text, make_row_key


def _like(q: str) -> str:
    escaped = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return "%" + escaped + "%"


def _json_path_for(column: str) -> str:
    return '$."' + column.replace('"', '""') + '"'


STARTPOS_CAMPAIGNS = ("main_attila", "bel_attila", "cha_attila", "pro_attila")
STARTPOS_MIN_MAIN_BYTES = 5_000_000
ANIMATION_TABLES_PATH = "animations/animation_tables/animation_tables.txt"

CARD_POSE_LABEL_ORDER = (
    "AIM", "SHOOT_READY", "FIRE",
    "ATTACK_1", "ATTACK_2", "ATTACK_3", "ATTACK_4", "ATTACK_5",
    "PIKE_FRONT_ATTACK_1", "PIKE_FRONT_ATTACK_2",
    "COMBAT_READY", "STAND",
    "RIDER_SHOOT_READY", "RIDER_FIRE_FORWARD_LEVEL",
    "RIDER_ATTACK_1", "RIDER_ATTACK_2", "RIDER_ATTACK_3",
    "RIDER_ATTACK_4", "RIDER_ATTACK_5", "RIDER_ATTACK_6",
    "RIDER_COMBAT_READY", "RIDER_CHARGE", "RIDER_STAND",
)

CARD_POSE_STANDING_LABEL = "standing"
CARD_POSE_STANDING_NAME = "固定站姿（备用）"

CARD_POSE_LABEL_NAMES = {
    "AIM": "瞄准",
    "SHOOT_READY": "射击准备",
    "FIRE": "射击",
    "ATTACK_1": "攻击 1",
    "ATTACK_2": "攻击 2",
    "ATTACK_3": "攻击 3",
    "ATTACK_4": "攻击 4",
    "ATTACK_5": "攻击 5",
    "PIKE_FRONT_ATTACK_1": "长枪前刺 1",
    "PIKE_FRONT_ATTACK_2": "长枪前刺 2",
    "COMBAT_READY": "战斗准备",
    "STAND": "站立",
    "RIDER_SHOOT_READY": "骑乘射击准备",
    "RIDER_FIRE_FORWARD_LEVEL": "骑乘平射（正前）",
    "RIDER_ATTACK_1": "骑乘攻击 1",
    "RIDER_ATTACK_2": "骑乘攻击 2",
    "RIDER_ATTACK_3": "骑乘攻击 3",
    "RIDER_ATTACK_4": "骑乘攻击 4",
    "RIDER_ATTACK_5": "骑乘攻击 5",
    "RIDER_ATTACK_6": "骑乘攻击 6",
    "RIDER_COMBAT_READY": "骑乘战斗准备",
    "RIDER_CHARGE": "骑乘冲锋",
    "RIDER_STAND": "骑乘站立",
}

BUILDING_LEVEL_FIELD_LABELS = {
    "building_levels.level_name": "建筑等级 key",
    "building_levels.chain": "建筑链",
    "building_levels.level": "等级（0 起）",
    "building_levels.create_time": "建造时间",
    "building_levels.create_cost": "建造费用",
    "building_levels.upkeep_cost": "维护费用",
    "building_levels.commodity": "商品",
    "building_levels.commodity_vol": "商品数量",
    "building_levels.only_in_capital": "仅首府",
    "building_levels.military_prestige": "军事威望",
    "building_levels.naval_prestige": "海军威望",
    "building_levels.economic_prestige": "经济威望",
    "building_levels.enlightenment_prestige": "启蒙威望",
    "building_levels.destruction_terminator": "毁灭终点",
    "building_levels.faction_unique": "派系独有",
    "building_levels.religion_requirement": "宗教需求",
    "building_levels.first_in_world_bundle": "世界首建效果包",
    "building_levels.resource_requirement": "资源需求",
    "building_levels.unique_index": "唯一索引",
    "building_levels.can_convert": "可转化",
    "building_levels.building_instance_key": "建筑实例",
    "building_levels.audio_building_type": "音频建筑类型",
    "building_levels.should_show_building_level_in_ui_for_technology": "科技树显示",
    "building_levels.health_override": "生命覆盖",
    "building_levels.development_point_cost": "发展点消耗",
    "building_levels.has_aqueduct": "有引水渠",
    "building_levels.can_be_damaged": "可被破坏",
    "building_levels.requires_primary_slot_in_group": "需要主槽位组",
    "building_culture_variants.building": "建筑等级 key",
    "building_culture_variants.culture": "文化",
    "building_culture_variants.battlefield_building": "战场建筑",
    "building_culture_variants.artpiece": "静态部件",
    "building_culture_variants.artpiece_animated": "动画部件",
    "building_culture_variants.description": "长描述 key",
    "building_culture_variants.icon": "图标",
    "building_culture_variants.subculture": "子文化",
    "building_culture_variants.faction": "派系（空=通用）",
    "building_culture_variants.disables": "禁用",
    "building_culture_variants.short_description": "短描述 key",
    "building_culture_variants.flavour": "风味文本 key",
    "building_culture_variants.display_tooltip": "显示提示",
    "building_effects_junction.building": "建筑等级 key",
    "building_effects_junction.effect": "效果",
    "building_effects_junction.effect_scope": "效果范围",
    "building_effects_junction.value": "数值",
    "building_effects_junction.value_damaged": "受损数值",
    "building_effects_junction.value_ruined": "被毁数值",
    "building_units_allowed.building": "建筑等级 key",
    "building_units_allowed.unit": "兵种",
    "building_units_allowed.XP": "XP",
    "building_units_allowed.conditions": "conditions",
    "building_units_allowed.key": "主键 key",
    "building_units_allowed.faction": "派系（空=通用）",
    "building_units_allowed.enabled": "启用",
    "building_level_required_technology_junctions.building_level_key": "建筑等级 key",
    "building_level_required_technology_junctions.technology_key": "科技",
    "building_upgrades_junction.from": "从",
    "building_upgrades_junction.to": "到",
    "building_downgrade_junctions.from": "从",
    "building_downgrade_junctions.to": "到",
    "building_level_armed_citizenry_junctions.building_level": "建筑等级 key",
    "building_level_armed_citizenry_junctions.id": "主键 id",
    "building_level_armed_citizenry_junctions.unit_group": "驻军组",
    "building_requirement_group_junctions.building_level": "建筑等级 key",
    "building_requirement_group_junctions.key": "需求组",
    "building_set_to_building_junctions.building_chain": "建筑链",
    "building_set_to_building_junctions.building_level": "建筑等级 key",
    "building_set_to_building_junctions.building_set": "建筑集",
    "building_set_to_building_junctions.exclude": "排除",
    "campaign_settlement_display_building_ids.building_level_key": "建筑等级 key",
    "campaign_settlement_display_building_ids.culture": "文化",
    "campaign_settlement_display_building_ids.faction": "派系（空=通用）",
    "campaign_settlement_display_building_ids.key": "主键 key",
    "campaign_settlement_display_building_ids.sprawl_piece_level": "扩展等级",
    "campaign_settlement_display_building_ids.sprawl_piece_type": "扩展类型",
    "campaign_settlement_display_building_ids.sub_culture": "子文化",
    "campaign_settlement_display_building_ids.building_model_id": "建筑模型",
    "campaign_settlement_display_building_ids.construction_model_id": "施工模型",
    "loc.key": "loc key",
    "loc.text": "文本",
}

# 新增建筑等级弹窗中列出的关联表。fixed = 固定为当前新建筑，auto = 由后端生成。
BUILDING_LEVEL_ASSOCIATIONS = [
    {
        "id": "culture_variants", "name_zh": "文化变体",
        "table": "building_culture_variants", "fixed": ["building"],
        "auto": [], "required": [], "min_rows": 1,
    },
    {
        "id": "effects", "name_zh": "建筑效果",
        "table": "building_effects_junction", "fixed": ["building"],
        "auto": [], "required": ["effect"], "min_rows": 0,
    },
    {
        "id": "units_allowed", "name_zh": "可招募兵种",
        "table": "building_units_allowed", "fixed": ["building"],
        "auto": ["key"], "required": ["unit"], "min_rows": 0,
    },
    {
        "id": "required_technologies", "name_zh": "所需科技",
        "table": "building_level_required_technology_junctions",
        "fixed": ["building_level_key"], "auto": [], "required": ["technology_key"], "min_rows": 0,
    },
    {
        "id": "upgrades", "name_zh": "升级到",
        "table": "building_upgrades_junction", "fixed": [],
        "auto": [], "required": ["from", "to"], "min_rows": 0,
    },
    {
        "id": "downgrades", "name_zh": "降级到",
        "table": "building_downgrade_junctions", "fixed": [],
        "auto": [], "required": ["from", "to"], "min_rows": 0,
    },
    {
        "id": "garrisons", "name_zh": "驻军",
        "table": "building_level_armed_citizenry_junctions", "fixed": ["building_level"],
        "auto": ["id"], "required": ["unit_group"], "min_rows": 0,
    },
    {
        "id": "requirement_groups", "name_zh": "需求组",
        "table": "building_requirement_group_junctions", "fixed": ["building_level"],
        "auto": [], "required": ["key"], "min_rows": 0,
    },
    {
        "id": "building_sets", "name_zh": "建筑集",
        "table": "building_set_to_building_junctions", "fixed": ["building_level"],
        "auto": [], "required": ["building_set"], "min_rows": 0,
    },
    {
        "id": "display_ids", "name_zh": "地图显示建筑",
        "table": "campaign_settlement_display_building_ids", "fixed": ["building_level_key"],
        "auto": ["key"], "required": ["building_model_id", "construction_model_id"], "min_rows": 0,
    },
    {
        "id": "loc", "name_zh": "额外本地化文本",
        "table": "loc", "fixed": [], "auto": [], "required": ["key"], "min_rows": 0,
    },
]

BUILDING_LEVEL_BASE_DEFAULTS = {
    "level": 0,
    "create_time": 1,
    "create_cost": 0,
    "upkeep_cost": 0,
    "commodity": "",
    "audio_building_type": "town",
}

BUILDING_LEVEL_TEXT_FIELDS = [
    {"name": "display_name", "label": "显示名", "required": True},
    {"name": "short_description", "label": "短简介", "required": False},
    {"name": "flavour", "label": "风味文本", "required": False},
    {"name": "description", "label": "长描述", "required": False},
]

UNIT_FIELD_LABELS = {
    # main_units
    "main_units.unit": "兵种 key",
    "main_units.land_unit": "陆地单位 key",
    "main_units.unique_index": "唯一索引",
    "main_units.additional_building_requirement": "额外建筑需求",
    "main_units.campaign_cap": "战役数量上限",
    "main_units.caste": "兵种类别",
    "main_units.create_time": "招募回合",
    "main_units.is_naval": "是否海军兵种",
    "main_units.num_men": "人数",
    "main_units.multiplayer_cap": "多人数量上限",
    "main_units.multiplayer_cost": "多人招募费用",
    "main_units.naval_unit": "海军单位",
    "main_units.num_ships": "船只数",
    "main_units.min_men_per_ship": "每船最少人数",
    "main_units.max_men_per_ship": "每船最多人数",
    "main_units.prestige": "声望",
    "main_units.recruitment_cost": "招募费用",
    "main_units.recruitment_movie": "招募影片",
    "main_units.religion_requirement": "宗教需求",
    "main_units.upkeep_cost": "维护费用",
    "main_units.weight": "重量等级",
    "main_units.campaign_total_cap": "战役总数量上限",
    "main_units.resource_requirement": "资源需求",
    "main_units.world_leader_only": "仅世界领袖",
    "main_units.can_trade": "可交易",
    "main_units.special_edition_mask": "特别版掩码",
    "main_units.in_encyclopedia": "在图鉴",
    "main_units.region_unit_resource_requirement": "地区单位资源需求",
    "main_units.voiceover": "语音",
    "main_units.ui_unit_group_land": "陆军 UI 组",
    "main_units.ui_unit_group_naval": "海军 UI 组",
    "main_units.tier": "等级",
    # land_units
    "land_units.accuracy": "精准度",
    "land_units.ammo": "弹药",
    "land_units.armour": "护甲",
    "land_units.campaign_action_points": "战役行动点",
    "land_units.category": "兵种类型",
    "land_units.charge_bonus": "冲锋加成",
    "land_units.class": "兵种分类",
    "land_units.dismounted_charge_bonus": "下马冲锋加成",
    "land_units.dismounted_melee_attack": "下马近战攻击",
    "land_units.dismounted_melee_defence": "下马近战防御",
    "land_units.historical_description_text": "历史描述 loc",
    "land_units.key": "陆地单位 key",
    "land_units.man_animation": "动作表",
    "land_units.man_entity": "模型实体",
    "land_units.melee_attack": "近战攻击",
    "land_units.melee_defence": "近战防御",
    "land_units.morale": "士气",
    "land_units.bonus_hit_points": "额外生命",
    "land_units.mount": "坐骑",
    "land_units.num_animals": "动物数量",
    "land_units.animal": "动物",
    "land_units.num_mounts": "坐骑数量",
    "land_units.primary_melee_weapon": "主近战武器",
    "land_units.primary_missile_weapon": "主远程武器",
    "land_units.rank_depth": "队列深度",
    "land_units.shield": "盾牌",
    "land_units.short_description_text": "短描述 loc",
    "land_units.spacing": "间距",
    "land_units.strengths_weaknesses_text": "强弱项 loc",
    "land_units.supports_first_person": "支持第一人称",
    "land_units.training_level": "训练等级",
    "land_units.num_guns": "火炮数量",
    "land_units.officers": "军官",
    "land_units.articulated_record": "铰接记录",
    "land_units.engine": "引擎",
    "land_units.is_male": "男性",
    "land_units.visibility_spotting_range_min": "最小视野范围",
    "land_units.visibility_spotting_range_max": "最大视野范围",
    "land_units.ability_global_recharge": "技能全局充能",
    "land_units.attribute_group": "属性组",
    "land_units.spot_dist_tree": "树木视野",
    "land_units.spot_dist_scrub": "灌木视野",
    "land_units.chariot": "战车",
    "land_units.num_chariots": "战车数量",
    "land_units.reload": "装填",
    "land_units.loose_spacing": "松散队形",
    "land_units.spotting_and_hiding": "视野与隐蔽",
    "land_units.selection_vo": "选中语音",
    "land_units.selected_vo_secondary": "选中语音（二）",
    "land_units.selected_vo_tertiary": "选中语音（三）",
    "land_units.hiding_scalar": "隐蔽系数",
    "land_units.capture_power": "捕获力",
    # 关联表
    "land_units_to_unit_abilites_junctions.ability": "兵种技能",
    "land_units_to_unit_abilites_junctions.land_unit": "陆地单位",
    "units_to_groupings_military_permissions.unit": "兵种",
    "units_to_groupings_military_permissions.military_group": "军事组",
    "building_units_allowed.building": "建筑等级",
    "building_units_allowed.unit": "兵种",
    "building_units_allowed.faction": "派系",
    "building_units_allowed.XP": "经验",
    "building_units_allowed.enabled": "启用",
    "building_units_allowed.conditions": "条件",
    "building_units_allowed.key": "主键（自动）",
    "units_custom_battle_permissions.faction": "派系",
    "units_custom_battle_permissions.unit": "兵种",
    "units_custom_battle_permissions.general_unit": "将领卫队",
    "units_custom_battle_permissions.siege_unit_attacker": "攻城单位（攻方）",
    "units_custom_battle_permissions.siege_unit_defender": "攻城单位（守方）",
    "commander_unit_permissions.unit_key": "兵种",
    "commander_unit_permissions.culture_key": "文化",
    "commander_unit_permissions.faction_key": "派系",
    "commander_unit_permissions.subculture_key": "子文化",
    "units_to_exclusive_faction_permissions.key": "兵种",
    "units_to_exclusive_faction_permissions.faction": "派系",
    "units_to_exclusive_faction_permissions.allowed": "允许",
    "unit_required_technology_junctions.unit_key": "兵种",
    "unit_required_technology_junctions.technology_key": "科技",
}

UNIT_ASSOCIATION_SPECS = [
    {"id": "abilities", "name_zh": "兵种技能", "table": "land_units_to_unit_abilites_junctions",
     "fixed": {"land_unit": "new_land"}, "auto": [], "required": ["ability"], "min_rows": 0},
    {"id": "military_groups", "name_zh": "军事组许可", "table": "units_to_groupings_military_permissions",
     "fixed": {"unit": "new_unit"}, "auto": [], "required": ["military_group"], "min_rows": 0},
    {"id": "buildings_allowed", "name_zh": "可招募建筑", "table": "building_units_allowed",
     "fixed": {"unit": "new_unit"}, "auto": ["key"], "required": ["building"], "min_rows": 0},
    {"id": "custom_battle", "name_zh": "自定义战斗许可", "table": "units_custom_battle_permissions",
     "fixed": {"unit": "new_unit"}, "auto": [], "required": ["faction"], "min_rows": 0},
    {"id": "commander_permissions", "name_zh": "将领卫队权限", "table": "commander_unit_permissions",
     "fixed": {"unit_key": "new_unit"}, "auto": [], "required": [],
     "required_any": ["culture_key", "faction_key", "subculture_key"], "min_rows": 0},
    {"id": "exclusive_factions", "name_zh": "专属派系权限", "table": "units_to_exclusive_faction_permissions",
     "fixed": {"key": "new_unit"}, "auto": [], "required": ["faction"], "min_rows": 0},
    {"id": "required_technologies", "name_zh": "所需科技", "table": "unit_required_technology_junctions",
     "fixed": {"unit_key": "new_unit"}, "auto": [], "required": ["technology_key"], "min_rows": 0},
]

FACTION_FIELD_LABELS = {
    "factions.index": "派系索引",
    "factions.name_group": "名称组",
    "factions.skin": "皮肤",
    "factions.ui_skin": "UI 皮肤",
    "factions.mp_available": "多人可用",
    "factions.mp_available_naval": "多人海军可用",
    "factions.icons_path_units": "单位图标路径",
    "factions.flags_path": "旗帜路径",
    "factions.republican_flag_path": "共和旗帜路径",
    "factions.same_gov_type_revolution_flag_path": "同政体革命旗帜路径",
    "factions.settler_rebellion_faction": "移民叛军派系",
    "factions.movie_death_event": "死亡影片",
    "factions.mp_use_republic_early": "多人早期共和",
    "factions.mp_use_republic_late": "多人晚期共和",
    "factions.unit_regiment_name_group": "兵团名称组",
    "factions.ship_name_group": "舰船名称组",
    "factions.attack_desc": "进攻描述",
    "factions.defend_desc": "防御描述",
    "factions.mp_stats_name": "多人统计名",
    "factions.pre_battle_speech_parameter": "战前演讲参数",
    "factions.senator_total": "元老总数",
    "factions.use_military_force_morale": "使用军队士气",
    "factions.mp_force_gen_template": "多人军队生成模板",
    "factions.win_movie": "胜利影片",
    "factions.voiceover_subculture": "语音子文化",
    "factions.primary_colour_hex": "主色",
    "factions.alt_primary_colour_hex": "备用主色",
    "factions.secondary_colour_hex": "副色",
    "factions.alt_secondary_colour_hex": "备用副色",
    "factions.rebel_colour_hex": "叛军颜色",
    "factions.uniform_colour_hex": "制服颜色",
    "factions.alt_uniform_colour_hex": "备用制服颜色",
    "factions.card_colour_hex": "卡面颜色",
    "building_chains.tech_category_position": "科技页签位置",
}

ADVANCED_FIELD_TABLES = {
    "factions": ["factions"],
    "units": ["main_units", "land_units"],
    "buildings": ["building_levels"],
    "building_chains": ["building_chains"],
}

ADVANCED_FIELD_SKIP = {
    "factions": {"key", "index"},
    "main_units": {"unit", "unique_index"},
    "land_units": {"key"},
    "building_levels": {"level_name", "unique_index"},
    "building_chains": {"key"},
}

ADVANCED_FIELD_TABLE_LABELS = {
    "factions": "factions 字段",
    "main_units": "main_units 字段",
    "land_units": "land_units 字段",
    "building_levels": "building_levels 字段",
    "building_chains": "building_chains 字段",
}


class Workbench:
    def __init__(self):
        cfgmod.ensure_dirs()
        self.registry = SnapshotRegistry()
        self.dictionary = DictionaryStore()
        self.relations = RelationStore()
        self.jobs = JobManager()
        self.rpfm = get_manager()
        self.projects = ProjectManager(self.registry, self.rpfm)
        self.resources = ResourceCatalog(self.registry)
        self._export_lock = threading.Lock()
        self._model_index_cache: dict[tuple, dict] = {}
        self._model_cache_lock = threading.RLock()
        self._startpos_state: dict | None = None
        self._startpos_result: dict | None = None
        self._startpos_source_result: dict | None = None
        self._startpos_clone_result: dict | None = None
        try:
            self._ensure_mod_load_list()
        except Exception:
            pass

    # ---------- 工程会话（同时只打开一个工程） ----------

    def _project_meta_layers(self, project_id: str) -> tuple[dict, list[dict]]:
        conn = self.projects._open(project_id, readonly=True)
        try:
            meta = {r["key"]: r["value"] for r in conn.execute("SELECT key,value FROM meta")}
            layers = [dict(r) for r in conn.execute(
                "SELECT id,name,description,source_type,source_detail,author,created_at,"
                "enabled,disabled_at,reverted_at,sort_order FROM layers ORDER BY sort_order,id"
            )]
        finally:
            conn.close()
        return meta, layers

    def project_session(self) -> dict:
        """当前工作区打开的唯一工程、当前编辑层和编辑前置条件。"""
        cfg = cfgmod.load_config()
        open_project_id = str(cfg.get("open_project_id") or "")
        base = {
            "open_project_id": "",
            "project": None,
            "layers": [],
            "current_layer_id": None,
            "edit_ready": False,
            "blocking_reasons": ["还没有打开工程"],
            "cleared_stale": False,
        }
        if not open_project_id:
            return base
        try:
            meta, layers = self._project_meta_layers(open_project_id)
        except FileNotFoundError:
            cfgmod.save_open_project("")
            cfgmod.save_project_edit_layer(open_project_id, None)
            base["blocking_reasons"] = ["之前打开的工程不存在，已自动关闭"]
            base["cleared_stale"] = True
            return base
        enabled_layers = [layer for layer in layers if layer.get("enabled") and not layer.get("reverted_at")]
        current_layers = cfg.get("project_edit_layers") or {}
        current_layer_id = current_layers.get(open_project_id)
        try:
            current_layer_id = int(current_layer_id) if current_layer_id is not None else None
        except (TypeError, ValueError):
            current_layer_id = None
        current_layer = next((layer for layer in layers if layer["id"] == current_layer_id), None)
        if current_layer and (not current_layer.get("enabled") or current_layer.get("reverted_at")):
            current_layer = None
        drift = {}
        try:
            drift = self.projects.project_drift(open_project_id)
        except Exception as exc:
            drift = {"drifted": True, "error": str(exc)}
        blocking = []
        if not enabled_layers:
            blocking.append("当前工程没有启用中的变更层")
        elif current_layer is None:
            blocking.append("请先在工程页选择当前编辑层")
        if drift.get("drifted"):
            blocking.append("工程基线已漂移，请先处理基线")
        project = {
            "id": open_project_id,
            "name": meta.get("name", open_project_id),
            "revision": int(meta.get("revision", "0") or 0),
            "updated_at": meta.get("updated_at", ""),
            "baseline_snapshot_id": meta.get("baseline_snapshot_id", ""),
            "drifted": bool(drift.get("drifted")),
        }
        return {
            "open_project_id": open_project_id,
            "project": project,
            "layers": layers,
            "current_layer_id": current_layer["id"] if current_layer else None,
            "edit_ready": not blocking,
            "blocking_reasons": blocking,
            "cleared_stale": False,
        }

    def project_open(self, project_id: str, layer_id: int | None = None) -> dict:
        project_id = str(project_id or "").strip()
        if not project_id:
            raise ValueError("缺少工程 ID")
        _meta, layers = self._project_meta_layers(project_id)
        if not layers:
            # 空工程打开后没有可编辑层会让所有业务页面按钮处于禁用状态；
            # 自动创建一个默认编辑层，用户仍可在工程页继续新增、开关或切换层。
            self.projects.add_layer(
                project_id, "默认编辑层", "manual", "打开空工程时自动创建",
                description="工程没有变更层时自动创建，用于直接编辑业务对象。",
            )
            _meta, layers = self._project_meta_layers(project_id)
        enabled = [layer for layer in layers if layer.get("enabled") and not layer.get("reverted_at")]
        chosen = None
        if layer_id is not None:
            chosen = next((layer for layer in enabled if layer["id"] == int(layer_id)), None)
            if chosen is None:
                raise ValueError("当前编辑层不存在或未启用：%s" % layer_id)
        if chosen is None:
            saved = (cfgmod.load_config().get("project_edit_layers") or {}).get(project_id)
            try:
                saved = int(saved) if saved is not None else None
            except (TypeError, ValueError):
                saved = None
            chosen = next((layer for layer in enabled if layer["id"] == saved), None)
        if chosen is None and enabled:
            chosen = enabled[0]
        cfgmod.save_open_project(project_id)
        cfgmod.save_project_edit_layer(project_id, chosen["id"] if chosen else None)
        return self.project_session()

    def project_close(self, project_id: str | None = None) -> dict:
        current = cfgmod.load_config().get("open_project_id") or ""
        if project_id and project_id != current:
            return self.project_session()
        cfgmod.save_open_project("")
        return self.project_session()

    def project_set_edit_layer(self, project_id: str, layer_id: int) -> dict:
        current = cfgmod.load_config().get("open_project_id") or ""
        if project_id != current:
            raise ValueError("只能为当前打开的工程选择编辑层")
        _meta, layers = self._project_meta_layers(project_id)
        layer = next((item for item in layers if item["id"] == int(layer_id)), None)
        if not layer or not layer.get("enabled") or layer.get("reverted_at"):
            raise ValueError("编辑层不存在或未启用：%s" % layer_id)
        cfgmod.save_project_edit_layer(project_id, layer["id"])
        return self.project_session()

    def _edit_session(self, project_id: str | None = None, layer_id=None) -> dict:
        session = self.project_session()
        active_id = session.get("open_project_id") or ""
        if not active_id:
            raise ValueError("请先在工程页打开工程，再编辑到工程")
        if project_id and str(project_id) != active_id:
            raise ValueError("只能编辑当前打开的工程")
        current_layer_id = session.get("current_layer_id")
        if layer_id is not None and current_layer_id is not None and int(layer_id) != int(current_layer_id):
            raise ValueError("请使用工程页选择的当前编辑层")
        if not session.get("edit_ready") or current_layer_id is None:
            reasons = session.get("blocking_reasons") or ["当前工程不可编辑"]
            raise ValueError("当前不能编辑：" + "；".join(reasons))
        return session

    def _open_project_id(self) -> str | None:
        project_id = str(cfgmod.load_config().get("open_project_id") or "")
        if not project_id:
            return None
        if not self.projects._path(project_id).is_file():
            cfgmod.save_open_project("")
            cfgmod.save_project_edit_layer(project_id, None)
            return None
        return project_id

    @contextmanager
    def _data_view(self):
        """Snapshot + open-project overlay (or an empty snapshot context)."""
        project_id = self._open_project_id()
        if project_id:
            project_conn = self.projects._open(project_id, readonly=True)
            baseline_conn = None
            try:
                meta = {r["key"]: r["value"] for r in project_conn.execute("SELECT key,value FROM meta")}
                baseline_conn = self.projects._baseline_conn(meta)
                if baseline_conn is None:
                    raise KeyError("工程基线快照不可用：%s" % project_id)
                overlay = ProjectOverlay(project_id, project_conn, baseline_conn)
                yield {
                    "project_id": project_id, "meta": meta, "sid": meta.get("baseline_snapshot_id", ""),
                    "conn": baseline_conn, "overlay": overlay, "project_conn": project_conn,
                    "touched_tables": {table for table, _key in overlay.touched_db_keys()},
                    "touched_loc_keys": set(overlay.touched_loc_keys()),
                }
            finally:
                if baseline_conn is not None:
                    baseline_conn.close()
                project_conn.close()
            return
        sid, conn = self._snapshot()
        if not conn:
            raise KeyError("还没有数据快照，请先导入")
        try:
            yield {
                "project_id": None, "meta": None, "sid": sid, "conn": conn, "overlay": None,
                "project_conn": None, "touched_tables": set(), "touched_loc_keys": set(),
            }
        finally:
            conn.close()

    def _layers_map(self, conn) -> dict:
        return {r["id"]: dict(r) for r in conn.execute("SELECT id,name,layer_group,kind FROM layers")}

    @staticmethod
    def _normalize_source(source: dict | None, layers: dict) -> dict | None:
        if not source:
            return None
        if source.get("kind") == "base":
            layer = layers.get(source.get("layer_id"), {})
            return {
                "layer_id": source.get("layer_id"),
                "pack": layer.get("name"),
                "layer_group": source.get("layer_group") or layer.get("layer_group"),
                "kind": layer.get("kind"),
                "file": source.get("file"),
                "is_datacore": bool(source.get("is_datacore")),
            }
        return source

    def _open_project_table_overlay(self, table: str) -> dict | None:
        if not self._open_project_id():
            return None
        try:
            with self._data_view() as view:
                if view["overlay"] is None:
                    return None
                if table not in view["touched_tables"]:
                    return None
                rows, _warnings = view["overlay"].effective_table(table)
                changed_rows = [
                    key for touched_table, key in view["overlay"].touched_db_keys()
                    if touched_table == table
                ]
                return {
                    "project_id": view["project_id"],
                    "rows": len(changed_rows),
                    "total_rows": len(rows),
                }
        except Exception:
            return None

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
            project_id = self._open_project_id()
            effective = None
            if project_id:
                try:
                    with self._data_view() as view:
                        overlay = view["overlay"]
                        base_conn = view["conn"]
                        if overlay is not None:
                            base_rows = base_conn.execute(
                                "SELECT COALESCE(SUM(effective_rows),0) FROM tables"
                            ).fetchone()[0]
                            rows_total = int(base_rows)
                            for table in sorted(view["touched_tables"]):
                                base_count = base_conn.execute(
                                    "SELECT COUNT(*) FROM effective_rows WHERE table_name=?", (table,)
                                ).fetchone()[0]
                                table_rows, _warnings = overlay.effective_table(table)
                                rows_total += len(table_rows) - int(base_count)
                            base_loc = base_conn.execute("SELECT COUNT(*) FROM loc_effective").fetchone()[0]
                            loc_total = int(base_loc)
                            for key in view["touched_loc_keys"]:
                                base_present = base_conn.execute(
                                    "SELECT 1 FROM loc_effective WHERE key=?", (key,)
                                ).fetchone() is not None
                                effective_present = bool(overlay.effective_loc(key).get("present"))
                                loc_total += (1 if effective_present else 0) - (1 if base_present else 0)
                            effective = {
                                "snapshot_id": view["sid"], "rows": rows_total,
                                "loc_keys": loc_total, "base_rows": int(base_rows),
                                "base_loc_keys": int(base_loc),
                            }
                except Exception as exc:
                    effective = {"error": str(exc)}
            result = {
                "snapshot": summary,
                "snapshots": snapshots,
                "coverage": overall,
                "schema_missing": missing,
                "layers": layer_groups,
                "open_project_id": project_id or "",
                "effective": effective,
            }
            return result
        finally:
            conn.close()

    def table_list(self, q: str = "", limit: int = 100, offset: int = 0) -> dict:
        with self._data_view() as view:
            sid, conn, overlay = view["sid"], view["conn"], view["overlay"]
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
            touched = view["touched_tables"]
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
                row_count = r["effective_rows"]
                if r["name"] in touched:
                    effective_rows, _warnings = overlay.effective_table(r["name"])
                    row_count = len(effective_rows)
                items.append({
                    "name": r["name"],
                    "schema_known": bool(r["schema_known"]),
                    "schema_version": r["schema_version"],
                    "key_kind": r["key_kind"],
                    "rows": row_count,
                    "db_files": r["db_files"],
                    "has_datacore": bool(r["has_datacore"]),
                    "error": r["error"],
                    "coverage": cov,
                })
            return {"snapshot": sid, "total": total, "limit": limit, "offset": offset, "items": items}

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
            project_overlay = self._open_project_table_overlay(name)
            effective_rows = project_overlay["total_rows"] if project_overlay else None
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
                "rows": t["effective_rows"] if effective_rows is None else effective_rows,
                "project_overlay": project_overlay,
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
        items = self.projects.list_projects()
        session = self.project_session()
        open_id = session.get("open_project_id") or ""
        for item in items:
            item["is_open"] = item.get("id") == open_id
        return {"items": items, "session": session}

    def project_detail(self, project_id: str) -> dict:
        data = self.projects.project_detail(project_id)
        session = self.project_session()
        is_open = session.get("open_project_id") == project_id
        data["session"] = {
            "is_open": is_open,
            "current_layer_id": session.get("current_layer_id") if is_open else None,
            "edit_ready": bool(session.get("edit_ready")) if is_open else False,
            "blocking_reasons": list(session.get("blocking_reasons") or []) if is_open else ["该工程未开启"],
        }
        return data

    def project_create(self, name: str, output_pack_name: str, snapshot_id: str | None = None) -> dict:
        return self.projects.create_project(name, output_pack_name, snapshot_id or None)

    def project_duplicate(self, source_id: str, name: str, output_pack_name: str) -> dict:
        return self.projects.duplicate_project(source_id, name, output_pack_name)

    def project_add_layer(self, project_id: str, payload: dict) -> dict:
        layer = self.projects.add_layer(
            project_id,
            str(payload.get("name", "")),
            str(payload.get("source_type", "manual")),
            str(payload.get("source_detail", "") or ""),
            str(payload.get("author", "") or ""),
            str(payload.get("description", "") or ""),
        )
        try:
            session = self.project_session()
            if session.get("open_project_id") == project_id and session.get("current_layer_id") is None:
                self.project_set_edit_layer(project_id, layer["id"])
        except Exception:
            pass
        return self.projects.project_detail(project_id)

    def project_toggle_layer(self, project_id: str, layer_id: int, enabled: bool) -> dict:
        self.projects.toggle_layer(project_id, int(layer_id), bool(enabled))
        return self.projects.project_detail(project_id)

    def project_revert_layer(self, project_id: str, layer_id: int) -> dict:
        self.projects.revert_layer(project_id, int(layer_id))
        return self.projects.project_detail(project_id)

    def project_add_changes(self, project_id: str, layer_id: int, changes: list,
                            note: str | None = None) -> dict:
        operation = {"note": str(note).strip()} if note and str(note).strip() else None
        self.projects.add_changes(project_id, int(layer_id), changes, operation=operation)
        return self.projects.project_detail(project_id)

    def project_add_file_changes(self, project_id: str, layer_id: int, files: list,
                                 operation: dict | None = None, note: str | None = None) -> dict:
        if not isinstance(files, list) or not files:
            raise ProjectError("没有提供文件改动")
        decoded = []
        for raw in files:
            if not isinstance(raw, dict):
                raise ProjectError("文件改动必须是对象")
            content = None
            if raw.get("content_base64") is not None:
                try:
                    content = base64.b64decode(str(raw.get("content_base64")), validate=True)
                except Exception:
                    raise ProjectError("文件内容 base64 无效：%s" % raw.get("path"))
            elif raw.get("text") is not None:
                content = str(raw.get("text")).encode("utf-8")
            elif raw.get("content") is not None:
                content = raw.get("content")
            decoded.append({
                "path": raw.get("path"),
                "operation": raw.get("operation") or "replace",
                "content": content,
            })
        op = dict(operation) if isinstance(operation, dict) else {}
        if note and str(note).strip():
            op["note"] = str(note).strip()
        return self.projects.add_file_changes(
            project_id, int(layer_id), decoded, operation=op or None
        )

    def project_business_operation(self, project_id: str, operation: str, params: dict,
                                   note: str | None = None) -> dict:
        clean = dict(params) if isinstance(params, dict) else {}
        if note and str(note).strip():
            clean["note"] = str(note).strip()
        return self.projects.apply_business_operation(project_id, operation, clean)

    def project_delete(self, project_id: str) -> dict:
        result = self.projects.delete_project(project_id)
        if (cfgmod.load_config().get("open_project_id") or "") == project_id:
            cfgmod.save_open_project("")
            cfgmod.save_project_edit_layer(project_id, None)
        return result

    def project_remove_change(self, project_id: str, change_id) -> dict:
        if not str(project_id or "").strip():
            raise ValueError("缺少工程 ID")
        return self.projects.remove_change(project_id, int(change_id))

    def project_remove_operation(self, project_id: str, operation_id) -> dict:
        if not str(project_id or "").strip():
            raise ValueError("缺少工程 ID")
        return self.projects.remove_operation(project_id, int(operation_id))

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

    def project_import_pack(self, project_id: str, path: str) -> dict:
        if self.jobs.busy():
            raise ValueError("有导入任务正在运行，请等待任务结束再导入 pack")
        if not self._export_lock.acquire(blocking=False):
            raise ValueError("已有导出、验证或 pack 导入正在进行，请稍候")
        try:
            result = import_pack(self.projects, project_id, path)
            try:
                cfgmod.save_project_edit_layer(project_id, result["layer"]["id"])
            except Exception:
                pass
            result["project"] = self.projects.project_detail(project_id)
            return result
        finally:
            self._export_lock.release()

    def pack_inspect(self, path: str) -> dict:
        return inspect_pack(path)

    def pack_merge(self, paths, output_name: str = "") -> dict:
        if self.jobs.busy():
            raise ValueError("有导入任务正在运行，请等待任务结束再合并 pack")
        if not self._export_lock.acquire(blocking=False):
            raise ValueError("已有导出、验证、导入或 pack 合并正在进行，请稍候")
        try:
            return merge_packs(
                paths if isinstance(paths, list) else [], output_name,
                self.rpfm, self.registry,
            )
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

    def _business_context(self, project_id: str | None = None):
        """Return (project_id, sid, connections, service, meta) for the active view."""
        if project_id is None:
            project_id = self._open_project_id()
        if project_id:
            sid, conns, service, meta = self._business_service_for_project(project_id)
            return project_id, sid, conns, service, meta
        sid, conn, service = self._business_service()
        return None, sid, [conn], service, None

    def object_types(self) -> dict:
        project_id, sid, conns, svc, meta = self._business_context()
        try:
            data = {"snapshot": sid, "items": svc.object_types()}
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

    def campaigns(self) -> dict:
        _project_id, sid, conns, svc, _meta = self._business_context()
        try:
            return {"snapshot": sid, "items": svc.campaigns()}
        finally:
            for conn in conns:
                conn.close()

    def technology_tree(self, campaign: str = "", faction: str = "") -> dict:
        project_id, sid, conns, svc, meta = self._business_context()
        try:
            data = svc.technology_tree(campaign=campaign, faction=faction)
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

    def object_list(self, object_id: str, q: str = "", limit: int = 100, offset: int = 0,
                    project_id: str | None = None) -> dict:
        project_id, sid, conns, svc, meta = self._business_context(project_id)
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

    def effect_options(self, q: str = "", bundle_target: str = "", category: str = "",
                       mode: str = "", exclude_bundle_key: str = "",
                       limit: int = 200, offset: int = 0,
                       project_id: str | None = None) -> dict:
        project_id, sid, conns, svc, meta = self._business_context(project_id)
        try:
            data = svc.effect_options(
                q=q, bundle_target=bundle_target, category=category, mode=mode,
                exclude_bundle_key=exclude_bundle_key, limit=limit, offset=offset,
            )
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

    def effect_scope_options(self, effect_key: str = "", bundle_target: str = "",
                             mode: str = "auto", category: str = "",
                             limit: int = 500, offset: int = 0,
                             project_id: str | None = None) -> dict:
        project_id, sid, conns, svc, meta = self._business_context(project_id)
        try:
            data = svc.effect_scope_options(
                effect_key=effect_key, bundle_target=bundle_target, mode=mode,
                category=category, limit=limit, offset=offset,
            )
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

    def unit_ability_options(self, unit_key: str = "", mode: str = "similar",
                             conditions: str = "category,class", q: str = "",
                             limit: int = 500, offset: int = 0,
                             project_id: str | None = None) -> dict:
        project_id, sid, conns, svc, meta = self._business_context(project_id)
        try:
            data = svc.unit_ability_options(
                unit_key=unit_key, mode=mode, conditions=conditions, q=q,
                limit=limit, offset=offset,
            )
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

    def project_turn_options(self, project_id: str | None, turn_type: str = "unit",
                             q: str = "", limit: int = 200) -> dict:
        project_id, sid, conns, svc, meta = self._business_context(project_id)
        try:
            data = svc.turn_options(turn_type=turn_type, q=q, limit=limit)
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
        project_id, sid, conns, svc, meta = self._business_context(project_id)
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

    def _advanced_field_layout(self, svc, object_id: str, key: str) -> dict:
        obj = svc.get_object(object_id)
        tables = ADVANCED_FIELD_TABLES.get(object_id)
        if not tables:
            raise ValueError("该对象没有更多字段编辑配置：%s" % object_id)
        primary = obj.get("primary_table") or ""
        primary_row = svc.resolver._row(primary, key)
        if not primary_row:
            raise KeyError("对象不存在：%s / %s" % (object_id, key))
        rows = {primary: primary_row}
        shown = {table: set() for table in tables}
        for field in obj.get("fields") or []:
            table, column = svc.resolver._binding_base(
                field.get("binding") or {}, primary,
            )
            if table in shown and column:
                shown[table].add(column)
        for table in tables:
            if table == primary:
                continue
            row = None
            for field in obj.get("fields") or []:
                target_table, _column = svc.resolver._binding_base(
                    field.get("binding") or {}, primary,
                )
                if target_table != table:
                    continue
                result = svc.resolver.resolve_binding(
                    field.get("binding") or {}, primary_row.get("data") or {},
                    primary_row.get("source"), primary, diagnostics=False,
                    field_sources=primary_row.get("field_sources"),
                    default_source=primary_row.get("default_source"),
                )
                target_key = str(result.get("target_key") or "")
                if target_key:
                    row = svc.resolver._row(table, target_key)
                    break
            if row is None:
                raise ValueError("关联表行不存在：%s / %s" % (table, key))
            rows[table] = row
        labels = {}
        labels.update(FACTION_FIELD_LABELS)
        labels.update(UNIT_FIELD_LABELS)
        labels.update(BUILDING_LEVEL_FIELD_LABELS)
        groups = []
        for table in tables:
            columns = svc.resolver._table_columns(table)
            keys = set(svc.resolver._table_keys(table))
            skip = set(ADVANCED_FIELD_SKIP.get(table) or set()) | keys | shown.get(table, set())
            row = rows[table]
            data = row.get("data") or {}
            fields = []
            for name, coldef in columns.items():
                if name in skip:
                    continue
                field_type = str(coldef.get("field_type") or "")
                required = (not field_type.startswith("Optional")
                            and coldef.get("default_value") is None)
                fields.append({
                    "name": name,
                    "label": labels.get("%s.%s" % (table, name), name),
                    "input": svc.resolver._input_spec(table, name),
                    "value": data.get(name),
                    "required": required,
                })
            groups.append({
                "table": table,
                "name_zh": ADVANCED_FIELD_TABLE_LABELS.get(table, table),
                "fields": fields,
            })
        return {
            "object": svc.resolver.object_def(obj), "key": key,
            "rows": rows, "groups": groups,
        }

    def object_advanced_fields(self, object_id: str, key: str) -> dict:
        _project_id, sid, conns, svc, _meta = self._business_context()
        try:
            layout = self._advanced_field_layout(svc, object_id, key)
            return {
                "snapshot": sid,
                "type": layout["object"],
                "key": key,
                "groups": layout["groups"],
                "total": sum(len(g["fields"]) for g in layout["groups"]),
            }
        finally:
            for conn in conns:
                conn.close()

    def object_advanced_fields_change(self, object_id: str, key: str,
                                      values: dict | None = None,
                                      note: str | None = None) -> dict:
        session = self._edit_session()
        active_id = session.get("open_project_id") or ""
        current_layer_id = session.get("current_layer_id")
        _project_id, sid, conns, svc, _meta = self._business_context(active_id)
        changes = []
        try:
            layout = self._advanced_field_layout(svc, object_id, key)
            provided = values if isinstance(values, dict) else {}
            for table, table_values in provided.items():
                group = next((g for g in layout["groups"] if g["table"] == table), None)
                if not group:
                    raise ValueError("字段表不允许编辑：%s" % table)
                if not isinstance(table_values, dict):
                    raise ValueError("字段值必须是对象：%s" % table)
                allowed = {f["name"]: f for f in group["fields"]}
                columns = svc.resolver._table_columns(table)
                current_row = layout["rows"].get(table)
                if current_row is None:
                    raise ValueError("目标行不存在：%s" % table)
                current = current_row.get("data") or {}
                for name, raw in table_values.items():
                    if name not in allowed:
                        raise ValueError("字段不允许编辑：%s.%s" % (table, name))
                    coldef = columns.get(name) or {}
                    coerced = self.projects._coerce(coldef.get("field_type"), raw)
                    old_value = current.get(name)
                    if old_value in (None, "") and coerced in (None, ""):
                        continue
                    if old_value == coerced:
                        continue
                    if allowed[name].get("required") and coerced in (None, ""):
                        raise ValueError("必填字段不能为空：%s.%s" % (table, name))
                    changes.append({
                        "kind": "db", "operation": "update", "table_name": table,
                        "row_key": str(current_row.get("row_key") or key),
                        "column": name, "new_value": raw,
                    })
        finally:
            for conn in conns:
                conn.close()
        if not changes:
            raise ValueError("没有字段发生变化")
        obj = svc.get_object(object_id)
        operation = {
            "kind": "advanced_field_edit",
            "name": "编辑更多字段：%s" % (obj.get("name_zh") or object_id),
            "source_type": "manual",
            "source_detail": "%s / %s / advanced_fields" % (object_id, key),
            "target": {"type": "object", "object_id": object_id, "object_key": key},
            "note": str(note or "").strip(),
        }
        result = self.projects.add_changes(
            active_id, int(current_layer_id), changes, operation=operation,
        )
        return {
            "snapshot": sid, "project_id": active_id, "layer_id": int(current_layer_id),
            "operation_id": result.get("operation_id"),
            "revision": result.get("revision"),
            "changes": result.get("changes") or [],
        }

    def object_export_xlsx(self, object_id: str, key: str | None = None, q: str = "",
                           include_sections: bool = True, project_id: str | None = None,
                           campaign: str | None = None) -> tuple[str, bytes]:
        _pid, _sid, conns, svc, _meta = self._business_context(project_id)
        try:
            return build_object_workbook(
                svc, object_id, key=key or None, q=q or "",
                include_sections=bool(include_sections), campaign=campaign or None,
            )
        finally:
            for conn in conns:
                conn.close()

    def object_field_change(self, project_id: str | None, layer_id, object_id: str, key: str,
                            field_id: str, new_value, note: str | None = None) -> dict:
        session = self._edit_session(project_id, layer_id)
        active_id = session.get("open_project_id") or ""
        current_layer_id = session.get("current_layer_id")
        _pid, sid, conns, svc, _meta = self._business_context(active_id)
        try:
            spec = svc.field_edit_spec(object_id, key, field_id)
        finally:
            for conn in conns:
                conn.close()
        edit = spec.get("edit") or {}
        if not edit.get("editable"):
            raise ValueError("该字段当前不可编辑：%s" % (edit.get("reason") or "没有可编辑映射"))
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
        field = spec.get("field") or {}
        target = {
            "type": "object", "object_id": object_id, "object_key": key,
            "field_id": field_id, "table": edit.get("table"),
            "row_key": edit.get("row_key"), "column": edit.get("column"),
            "loc_key": edit.get("loc_key"),
        }
        operation = {
            "kind": "field_edit",
            "name": "编辑字段：%s" % (field.get("name_zh") or field_id),
            "source_type": "manual",
            "source_detail": "%s / %s / %s" % (object_id, key, field_id),
            "target": target,
            "note": str(note or "").strip(),
        }
        result = self.projects.add_changes(active_id, int(current_layer_id), [change], operation=operation)
        return {
            "snapshot": sid, "project_id": active_id, "layer_id": int(current_layer_id),
            "operation_id": result.get("operation_id"),
            "field": spec.get("field"), "edit": edit,
            "added": result.get("changes") or [], "revision": result.get("revision"),
        }

    def object_row_form(self, object_id: str, source_key: str | None = None) -> dict:
        project_id, sid, conns, svc, meta = self._business_context()
        try:
            data = svc.row_form_spec(object_id, source_key=source_key or None)
            data["snapshot"] = sid
            if meta is not None:
                data["project"] = {
                    "id": project_id, "name": meta.get("name", ""),
                    "revision": int(meta.get("revision", "0") or 0),
                }
            return data
        finally:
            for conn in conns:
                conn.close()

    def object_row_add(self, object_id: str, values: dict, note: str | None = None) -> dict:
        return self._object_row_insert(object_id, values, source_key=None, note=note)

    def object_row_clone(self, object_id: str, source_key: str, values: dict,
                         note: str | None = None) -> dict:
        if not str(source_key or "").strip():
            raise ValueError("克隆需要提供源行 key")
        return self._object_row_insert(object_id, values, source_key=str(source_key), note=note)

    def _object_row_insert(self, object_id: str, values: dict, source_key: str | None = None,
                           note: str | None = None) -> dict:
        session = self._edit_session()
        active_id = session.get("open_project_id") or ""
        current_layer_id = session.get("current_layer_id")
        _pid, sid, conns, svc, _meta = self._business_context(active_id)
        try:
            obj = svc.get_object(object_id)
            table = str(obj.get("primary_table") or "")
            columns = svc.resolver._table_columns(table)
            key_columns = svc.resolver._table_keys(table)
            if not table or not columns:
                raise ValueError("业务对象的主表没有可用的 schema：%s" % table)
            source_row = None
            if source_key is not None:
                source_row = svc.resolver._row(table, source_key)
                if not source_row:
                    raise KeyError("源行不存在：%s / %s" % (table, source_key))
            provided = values if isinstance(values, dict) else {}
            unknown = [column for column in provided if column not in columns]
            if unknown:
                raise ValueError("主表没有这些列：%s" % ", ".join(unknown[:12]))
            base = (source_row or {}).get("data") or None
            full = {}
            for column, coldef in columns.items():
                ftype = coldef.get("field_type")
                if column in provided:
                    raw = provided.get(column)
                elif base is not None and column in base:
                    raw = base.get(column)
                else:
                    raw = svc.resolver._default_column_value(coldef)
                full[column] = self.projects._coerce(ftype, raw)
            for column in key_columns:
                if full.get(column) in (None, ""):
                    field_type = str((columns.get(column) or {}).get("field_type") or "")
                    if not field_type.startswith("Optional"):
                        raise ValueError("缺少主键列：%s" % column)
            if not svc.resolver._matches(obj, full):
                raise ValueError("新行不满足当前业务对象的过滤条件，请检查过滤字段")
            new_key = make_row_key(full, key_columns)
            if svc.resolver._row(table, new_key):
                raise ValueError("主键已存在，不能%s：%s" % ("克隆" if source_key else "新增", new_key))
            change = {
                "kind": "db", "operation": "insert", "table_name": table, "values": full,
            }
            action = "clone" if source_key else "add"
            action_label = "克隆" if source_key else "新增"
            target = {
                "type": "object_row", "object_id": object_id, "object_key": new_key,
                "table": table, "action": action,
            }
            if source_key:
                target["source_key"] = source_key
            operation = {
                "kind": "list_clone" if source_key else "list_add",
                "name": "%s：%s" % (action_label, obj.get("name_zh") or object_id),
                "source_type": "manual",
                "source_detail": "%s; object_id=%s; table=%s; new_key=%s%s" % (
                    action, object_id, table, new_key,
                    "; source_key=%s" % source_key if source_key else "",
                ),
                "target": target,
                "note": str(note or "").strip(),
            }
            result = self.projects.add_changes(
                active_id, int(current_layer_id), [change], operation=operation,
            )
            return {
                "snapshot": sid, "project_id": active_id, "layer_id": int(current_layer_id),
                "operation_id": result.get("operation_id"), "revision": result.get("revision"),
                "type": object_id, "table": table, "row_key": new_key, "action": action,
                "source_key": source_key or "",
                "added": result.get("changes") or [],
            }
        finally:
            for conn in conns:
                conn.close()

    def object_effect_editor(self, object_id: str, source_key: str | None = None) -> dict:
        if object_id != "effects":
            raise ValueError("只有效果对象支持实际效果编辑")
        project_id, sid, conns, svc, meta = self._business_context()
        try:
            form = svc.row_form_spec(object_id, source_key=source_key or None)
            definition = svc.resolver.effect_definition(source_key or "")
            data = {
                "snapshot": sid, "form": form, "definition": definition,
                "source_key": source_key or "",
            }
            if meta is not None:
                data["project"] = {
                    "id": project_id, "name": meta.get("name", ""),
                    "revision": int(meta.get("revision", "0") or 0),
                }
            return data
        finally:
            for conn in conns:
                conn.close()

    def _prepare_effect_base(self, svc, values: dict, source_key: str | None = None) -> dict:
        obj = svc.get_object("effects")
        table = str(obj.get("primary_table") or "")
        columns = svc.resolver._table_columns(table)
        key_columns = svc.resolver._table_keys(table)
        if not table or not columns:
            raise ValueError("效果对象的主表没有可用 schema")
        source_row = None
        if source_key is not None:
            source_row = svc.resolver._row(table, source_key)
            if not source_row:
                raise KeyError("源效果不存在：%s / %s" % (table, source_key))
        provided = values if isinstance(values, dict) else {}
        unknown = [column for column in provided if column not in columns]
        if unknown:
            raise ValueError("效果主表没有这些列：%s" % ", ".join(unknown[:12]))
        base = (source_row or {}).get("data") or None
        full = {}
        for column, coldef in columns.items():
            if column in provided:
                raw = provided.get(column)
            elif base is not None and column in base:
                raw = base.get(column)
            else:
                raw = svc.resolver._default_column_value(coldef)
            full[column] = self.projects._coerce(coldef.get("field_type"), raw)
        for column in key_columns:
            if full.get(column) in (None, ""):
                field_type = str((columns.get(column) or {}).get("field_type") or "")
                if not field_type.startswith("Optional"):
                    raise ValueError("缺少主键列：%s" % column)
        if not svc.resolver._matches(obj, full):
            raise ValueError("新效果不满足当前业务对象的过滤条件")
        new_key = make_row_key(full, key_columns)
        if svc.resolver._row(table, new_key):
            raise ValueError("主键已存在，不能%s：%s" % (
                "克隆" if source_key else "新增", new_key
            ))
        return {
            "obj": obj, "table": table, "columns": columns,
            "key_columns": key_columns, "full": full, "new_key": new_key,
            "source_row": source_row,
        }

    @staticmethod
    def _effect_columns(values: dict, effect_column: str, allowed: set) -> dict:
        provided = values if isinstance(values, dict) else {}
        provided = {key: value for key, value in provided.items() if key != effect_column}
        unknown = [key for key in provided if key not in allowed]
        if unknown:
            raise ValueError("效果行不允许这些列：%s" % ", ".join(unknown[:12]))
        return provided

    def _effect_row_values(self, svc, table: str, effect_column: str, effect_key: str,
                           values: dict, allowed_columns, required_columns=None) -> dict:
        columns = svc.resolver._table_columns(table)
        if not columns:
            raise ValueError("效果子表没有可用 schema：%s" % table)
        allowed = set(allowed_columns)
        provided = self._effect_columns(values, effect_column, allowed)
        key_columns = svc.resolver._table_keys(table)
        key_set = set(key_columns)
        full = {}
        for column, coldef in columns.items():
            if column == effect_column:
                raw = effect_key
            elif column in provided and (provided.get(column) not in (None, "") or column in key_set):
                raw = provided[column]
            else:
                raw = svc.resolver._default_column_value(coldef)
            full[column] = self.projects._coerce(coldef.get("field_type"), raw)
        for column in key_columns:
            if full.get(column) in (None, ""):
                field_type = str((columns.get(column) or {}).get("field_type") or "")
                if not field_type.startswith("Optional"):
                    raise ValueError("效果行缺少主键列：%s" % column)
        for column in required_columns or []:
            if full.get(column) in (None, ""):
                raise ValueError("效果行缺少必填列：%s" % column)
        return full

    def _effect_table_changes(self, svc, table: str, existing_rows: list[dict],
                              desired_rows: list[dict]) -> list[dict]:
        columns = svc.resolver._table_columns(table)
        key_columns = svc.resolver._table_keys(table)
        desired = {}
        for full in desired_rows:
            key = make_row_key(full, key_columns)
            if key in desired:
                raise ValueError("效果行重复：%s" % key)
            desired[key] = full
        existing = {row["row_key"]: row["data"] for row in existing_rows}
        changes = []
        for key in existing:
            if key not in desired:
                changes.append({
                    "kind": "db", "operation": "delete",
                    "table_name": table, "row_key": key,
                })
        for key, full in desired.items():
            if key not in existing:
                if svc.resolver._row(table, key):
                    raise ValueError("效果行已存在：%s" % key)
                changes.append({
                    "kind": "db", "operation": "insert",
                    "table_name": table, "values": full,
                })
                continue
            old = existing[key]
            for column, coldef in columns.items():
                if column in key_columns:
                    continue
                old_value = old.get(column)
                new_value = full.get(column)
                if old_value == new_value:
                    continue
                changes.append({
                    "kind": "db", "operation": "update", "table_name": table,
                    "row_key": key, "column": column, "new_value": new_value,
                })
        return changes

    def object_effect_save(self, payload: dict) -> dict:
        payload = payload if isinstance(payload, dict) else {}
        object_id = str(payload.get("type") or "effects")
        if object_id != "effects":
            raise ValueError("只有效果对象支持实际效果保存")
        mode = str(payload.get("mode") or "add").strip().lower()
        if mode not in ("add", "clone", "edit"):
            raise ValueError("不支持的效果保存方式：%s" % mode)
        source_key = str(payload.get("source_key") or "").strip()
        if mode == "clone" and not source_key:
            raise ValueError("克隆需要提供源效果 key")
        if mode == "edit" and not source_key:
            raise ValueError("编辑需要提供当前效果 key")
        session = self._edit_session()
        active_id = session.get("open_project_id") or ""
        current_layer_id = session.get("current_layer_id")
        _pid, sid, conns, svc, _meta = self._business_context(active_id)
        try:
            effect_key = source_key if mode == "edit" else ""
            changes = []
            prepared = None
            if mode in ("add", "clone"):
                prepared = self._prepare_effect_base(
                    svc, payload.get("values") or {},
                    source_key=source_key if mode == "clone" else None,
                )
                effect_key = prepared["new_key"]
                changes.append({
                    "kind": "db", "operation": "insert",
                    "table_name": prepared["table"], "values": prepared["full"],
                })
            elif not svc.resolver._row("effects", effect_key):
                raise KeyError("效果不存在：%s" % effect_key)

            semantic_specs = {spec["table"]: spec for spec in svc.resolver._effect_semantic_types()}
            carrier_specs = {spec["table"]: spec for spec in svc.resolver._effect_carrier_types()}
            desired_semantics = {table: [] for table in semantic_specs}
            desired_carriers = {table: [] for table in carrier_specs}

            raw_semantics = payload.get("semantics")
            if raw_semantics is None:
                raw_semantics = []
            if not isinstance(raw_semantics, list):
                raise ValueError("semantics 必须是数组")
            for item in raw_semantics:
                if not isinstance(item, dict):
                    raise ValueError("效果语义行必须是对象")
                table = str(item.get("table") or "")
                spec = semantic_specs.get(table)
                if not spec:
                    raise ValueError("不支持的效果语义表：%s" % table)
                allowed = [spec["bonus_column"]] + list(spec["target_columns"])
                full = self._effect_row_values(
                    svc, table, spec["effect_column"], effect_key,
                    item.get("data") or {}, allowed,
                    required_columns=[
                        field["column"] for field in spec["fields"] if field.get("required")
                    ],
                )
                desired_semantics[table].append(full)

            raw_carriers = payload.get("carriers")
            if raw_carriers is None:
                raw_carriers = []
            if not isinstance(raw_carriers, list):
                raise ValueError("carriers 必须是数组")
            for item in raw_carriers:
                if not isinstance(item, dict):
                    raise ValueError("效果数值行必须是对象")
                table = str(item.get("table") or "")
                spec = carrier_specs.get(table)
                if not spec:
                    raise ValueError("不支持的效果数值表：%s" % table)
                allowed = [spec["target_column"]] + [field["column"] for field in spec["fields"]]
                full = self._effect_row_values(
                    svc, table, spec["effect_column"], effect_key,
                    item.get("data") or {}, allowed,
                    required_columns=[
                        field["column"] for field in spec["fields"] if field.get("required")
                    ],
                )
                desired_carriers[table].append(full)

            if mode == "edit":
                for table, spec in semantic_specs.items():
                    existing = svc.resolver._rows(table, spec["effect_column"], effect_key)
                    changes.extend(self._effect_table_changes(
                        svc, table, existing, desired_semantics[table],
                    ))
                for table, spec in carrier_specs.items():
                    existing = svc.resolver._rows(table, spec["effect_column"], effect_key)
                    changes.extend(self._effect_table_changes(
                        svc, table, existing, desired_carriers[table],
                    ))
            else:
                for table, spec in semantic_specs.items():
                    changes.extend(self._effect_table_changes(
                        svc, table, [], desired_semantics[table],
                    ))
                for table, spec in carrier_specs.items():
                    changes.extend(self._effect_table_changes(
                        svc, table, [], desired_carriers[table],
                    ))
            if not changes:
                raise ValueError("没有需要保存的效果变化")

            action_label = {"add": "新增", "clone": "克隆", "edit": "编辑"}[mode]
            target = {
                "type": "effect", "object_id": object_id, "object_key": effect_key,
                "table": "effects", "action": mode,
            }
            if source_key:
                target["source_key"] = source_key
            operation = {
                "kind": "effect_%s" % mode,
                "name": "%s效果：%s" % (action_label, effect_key),
                "source_type": "manual",
                "source_detail": "effect_%s; effect_key=%s%s" % (
                    mode, effect_key, "; source_key=%s" % source_key if source_key else ""
                ),
                "target": target,
                "note": str(payload.get("note") or "").strip(),
            }
            result = self.projects.add_changes(
                active_id, int(current_layer_id), changes, operation=operation,
            )
            return {
                "snapshot": sid, "project_id": active_id, "layer_id": int(current_layer_id),
                "operation_id": result.get("operation_id"), "revision": result.get("revision"),
                "type": object_id, "table": "effects", "row_key": effect_key,
                "action": mode, "source_key": source_key,
                "added": result.get("changes") or [],
            }
        finally:
            for conn in conns:
                conn.close()

    def object_section_change(self, object_id: str, key: str, section_id: str, action: str,
                              row_key: str | None = None, target_key: str | None = None,
                              values: dict | None = None, note: str | None = None) -> dict:
        """Edit an editable association section; all edits go through the open project."""
        session = self._edit_session()
        active_id = session.get("open_project_id") or ""
        layer_id = session.get("current_layer_id")
        _pid, sid, conns, svc, _meta = self._business_context(active_id)
        try:
            obj = svc.get_object(object_id)
            primary_table = obj.get("primary_table")
            parent_row = svc.resolver._row(primary_table, key)
            if not parent_row:
                raise KeyError("对象不存在：%s / %s" % (object_id, key))
            section = next((item for item in (obj.get("sections") or [])
                            if item.get("id") == section_id), None)
            if not section:
                raise KeyError("关联区不存在：%s.%s" % (object_id, section_id))
            edit = section.get("edit") if isinstance(section.get("edit"), dict) else {}
            if not edit:
                raise ValueError("该关联区未配置直接编辑")
            section_table = section.get("table") or ""
            if not section_table:
                raise ValueError("关联区没有目标表")
            match = section.get("match") or {}
            source_result = svc.resolver.resolve_binding(
                match.get("source"), parent_row["data"], parent_row["source"], primary_table,
                diagnostics=False, field_sources=parent_row.get("field_sources"),
                default_source=parent_row.get("default_source"),
            )
            match_value = source_result.get("value")
            if match_value in (None, ""):
                raise ValueError("当前对象没有可匹配的关联值")
            columns = svc.resolver._table_columns(section_table)
            key_columns = svc.resolver._table_keys(section_table)
            provided = values if isinstance(values, dict) else {}

            def list_columns(entries):
                out = []
                for entry in entries or []:
                    if isinstance(entry, str):
                        out.append(entry)
                    elif isinstance(entry, dict) and entry.get("column"):
                        out.append(entry["column"])
                return out

            def list_required(entries):
                out = []
                for entry in entries or []:
                    if isinstance(entry, dict) and entry.get("required") and entry.get("column"):
                        out.append((entry["column"], entry.get("label") or entry["column"]))
                return out

            def effective_row():
                row = svc.resolver._row(section_table, str(row_key or ""))
                if not row:
                    raise KeyError("关联行不存在：%s / %s" % (section_table, row_key))
                if row["data"].get(match.get("column")) != match_value:
                    raise ValueError("该关联行不属于当前对象")
                return row

            def default_for(coldef):
                ftype = str((coldef or {}).get("field_type") or "")
                if "Boolean" in ftype:
                    return False
                if "F32" in ftype or "F64" in ftype:
                    return 0.0
                integer_types = ("I8", "I16", "I32", "I64", "U8", "U16", "U32", "U64")
                numeric_type = ftype[len("Optional"):] if ftype.startswith("Optional") else ftype
                if numeric_type in integer_types:
                    return 0
                return ""

            target_id = ""
            target_obj = None
            if action == "add":
                add = edit.get("add") if isinstance(edit.get("add"), dict) else None
                if not add:
                    raise ValueError("该关联区不支持新增")
                allowed_fields = list_columns(add.get("fields") or [])
                for col in provided:
                    if col not in allowed_fields:
                        raise ValueError("字段不允许新增：%s" % col)
                target_id = str(add.get("target_object") or "")
                key_column = str(add.get("key_column") or "")
                if target_id:
                    target_obj = svc.get_object(target_id)
                    target_key = str(target_key or "")
                    if not target_key:
                        raise ValueError("请选择要添加的目标对象")
                    if not svc.resolver._row(target_obj["primary_table"], target_key):
                        raise KeyError("目标不存在：%s / %s" % (target_id, target_key))
                    key_column = key_column or target_obj.get("primary_key") or ""
                row_values = {
                    col: default_for(coldef) for col, coldef in columns.items()
                }
                row_values[match.get("column")] = match_value
                if key_column:
                    row_values[key_column] = target_key
                for col, raw in provided.items():
                    row_values[col] = raw
                auto_key = add.get("auto_key") if isinstance(add.get("auto_key"), dict) else None
                if auto_key and auto_key.get("column"):
                    field = auto_key["column"]
                    maximum = 0
                    for item in svc.resolver._rows(section_table):
                        try:
                            value = int(item["data"].get(field) or 0)
                            maximum = max(maximum, value)
                        except (TypeError, ValueError):
                            continue
                    row_values[field] = maximum + 1
                unique_by = [str(col) for col in (add.get("unique_by") or []) if col]
                if unique_by:
                    def comparable(value):
                        if isinstance(value, bool):
                            return "1" if value else "0"
                        return str(value if value is not None else "")
                    wanted = tuple(comparable(row_values.get(col)) for col in unique_by)
                    for item in svc.resolver._rows(section_table):
                        data = item.get("data") or {}
                        if tuple(comparable(data.get(col)) for col in unique_by) == wanted:
                            raise ValueError(
                                "已存在相同组合：%s（行 key=%s）" % (
                                    " / ".join(value if value else "（通用）" for value in wanted),
                                    item.get("row_key") or "",
                                )
                            )
                for col in key_columns:
                    if row_values.get(col) in (None, ""):
                        field_type = str((columns.get(col) or {}).get("field_type") or "")
                        if field_type.startswith("Optional"):
                            continue
                        raise ValueError("新增行缺少主键列：%s" % col)
                for col, label in list_required(add.get("fields") or []):
                    if row_values.get(col) in (None, ""):
                        raise ValueError("新增行缺少必填字段：%s" % label)
                required_any = [
                    str(col) for col in (add.get("required_any") or []) if col
                ]
                if required_any and not any(
                    row_values.get(col) not in (None, "") for col in required_any
                ):
                    raise ValueError(
                        "新增行至少需要填写一个限定字段：%s" % "、".join(required_any)
                    )
                changes = [{
                    "kind": "db", "operation": "insert",
                    "table_name": section_table, "values": row_values,
                }]
                operation_name = "新增：%s" % (section.get("name_zh") or section_id)
                operation_kind = "list_add"
                result_row_key = ""
            elif action == "update":
                update_fields = list_columns(edit.get("update") or [])
                if not update_fields:
                    raise ValueError("该关联区不支持编辑")
                current = effective_row()
                for col, label in list_required(edit.get("update") or []):
                    if col in provided:
                        coldef = columns.get(col) or {}
                        value = self.projects._coerce(coldef.get("field_type"), provided[col])
                    else:
                        value = current["data"].get(col)
                    if value in (None, ""):
                        raise ValueError("必填字段不能为空：%s" % label)
                changes = []
                for col, raw in provided.items():
                    if col not in update_fields:
                        raise ValueError("字段不允许编辑：%s" % col)
                    coldef = columns.get(col)
                    if not coldef:
                        raise ValueError("表 %s 没有列 %s" % (section_table, col))
                    coerced = self.projects._coerce(coldef.get("field_type"), raw)
                    if current["data"].get(col) == coerced:
                        continue
                    changes.append({
                        "kind": "db", "operation": "update", "table_name": section_table,
                        "row_key": str(row_key or ""), "column": col, "new_value": raw,
                    })
                if not changes:
                    raise ValueError("没有字段发生变化")
                operation_name = "编辑：%s" % (section.get("name_zh") or section_id)
                operation_kind = "list_update"
                result_row_key = str(row_key or "")
            elif action == "delete":
                if not edit.get("delete"):
                    raise ValueError("该关联区不支持删除")
                effective_row()
                changes = [{
                    "kind": "db", "operation": "delete", "table_name": section_table,
                    "row_key": str(row_key or ""),
                }]
                operation_name = "删除：%s" % (section.get("name_zh") or section_id)
                operation_kind = "list_delete"
                result_row_key = str(row_key or "")
            else:
                raise ValueError("不支持的关联区操作：%s" % action)
            target = {
                "type": "section", "object_id": object_id, "object_key": key,
                "section_id": section_id, "table": section_table,
                "row_key": result_row_key, "action": action,
                "target_object": target_id, "target_key": target_key or "",
            }
            operation = {
                "kind": operation_kind, "name": operation_name,
                "source_type": "manual",
                "source_detail": "%s / %s / %s / %s" % (object_id, key, section_id, action),
                "target": target,
                "note": str(note or "").strip(),
            }
        finally:
            for conn in conns:
                conn.close()
        result = self.projects.add_changes(active_id, int(layer_id), changes, operation=operation)
        return {
            "snapshot": sid, "project_id": active_id, "layer_id": int(layer_id),
            "operation_id": result.get("operation_id"), "section_id": section_id,
            "action": action, "added": result.get("changes") or [],
            "revision": result.get("revision"),
        }

    def faction_add_building_chain(self, faction_key: str, chain_key: str,
                                   campaign: str = "", note: str | None = None) -> dict:
        """给当前派系添加一条建筑链；只改当前派系的可用性范围。"""
        session = self._edit_session()
        active_id = session.get("open_project_id") or ""
        layer_id = session.get("current_layer_id")
        _pid, sid, conns, svc, _meta = self._business_context(active_id)
        try:
            faction_key = str(faction_key or "").strip()
            chain_key = str(chain_key or "").strip()
            campaign = str(campaign or "").strip() or "main_attila"
            if not faction_key:
                raise ValueError("缺少派系 key")
            if not chain_key:
                raise ValueError("缺少建筑链 key")
            campaign_keys = {
                str(item.get("key") or "") for item in (svc.campaigns() or [])
                if isinstance(item, dict)
            }
            if campaign_keys and campaign not in campaign_keys:
                raise ValueError("未知战役：%s" % campaign)
            faction_row = svc.resolver._row("factions", faction_key)
            if not faction_row:
                raise KeyError("派系不存在：%s" % faction_key)
            chain_row = svc.resolver._row("building_chains", chain_key)
            if not chain_row:
                raise KeyError("建筑链不存在：%s" % chain_key)

            avail = svc.resolver._availability_for_faction(faction_row, campaign)
            if chain_key in (avail.get("chains") or []):
                raise ValueError("建筑链已对当前派系生效：%s" % chain_key)
            avail_rows, sets_by_id, _chain_sets = svc.resolver._availability()
            # 需求：跟随页面当前战役，只对该战役生效；即使当前命中通用行，
            # 也新建当前战役的派系专属行，避免影响其他战役。
            target_campaign = campaign
            faction_rows = [
                item for item in avail_rows
                if str((item.get("data") or {}).get("faction") or "") == faction_key
                and str((item.get("data") or {}).get("campaign") or "") == target_campaign
            ]
            set_usage = {}
            for item in avail_rows:
                row_set_id = str((item.get("data") or {}).get("set_id") or "")
                if row_set_id:
                    set_usage[row_set_id] = set_usage.get(row_set_id, 0) + 1
            chosen_chains = set()
            for chosen_set in avail.get("chosen_set_ids") or []:
                chosen_chains.update(
                    str(chain) for chain in (sets_by_id.get(chosen_set) or []) if chain
                )

            changes = []
            reused = False
            availability_row_id = ""
            if len(faction_rows) == 1:
                row_set_id = str((faction_rows[0].get("data") or {}).get("set_id") or "")
                if row_set_id and set_usage.get(row_set_id) == 1:
                    set_id = row_set_id
                    reused = True
                    changes.append({
                        "kind": "db", "operation": "insert",
                        "table_name": "building_chain_availability_sets",
                        "values": {"building_chain": chain_key, "id": set_id},
                    })
            if not reused:
                existing_set_ids = {
                    str((row.get("data") or {}).get("id") or "")
                    for row in svc.resolver._rows("building_chain_availability_set_ids")
                }
                base = "cj_avail_%s%s" % (
                    re.sub(r"[^A-Za-z0-9_]+", "_", faction_key),
                    ("_" + re.sub(r"[^A-Za-z0-9_]+", "_", target_campaign)) if target_campaign else "",
                )
                set_id = base
                suffix = 2
                while set_id in existing_set_ids:
                    set_id = "%s_%d" % (base, suffix)
                    suffix += 1
                changes.append({
                    "kind": "db", "operation": "insert",
                    "table_name": "building_chain_availability_set_ids",
                    "values": {"id": set_id},
                })
                membership = sorted(chosen_chains | {chain_key})
                for item_chain in membership:
                    changes.append({
                        "kind": "db", "operation": "insert",
                        "table_name": "building_chain_availability_sets",
                        "values": {"building_chain": item_chain, "id": set_id},
                    })
                existing_ids = {
                    str((row.get("data") or {}).get("id") or "")
                    for row in avail_rows
                }
                numeric_ids = []
                for value in existing_ids:
                    try:
                        numeric_ids.append(int(value))
                    except (TypeError, ValueError):
                        continue
                next_id = max(numeric_ids or [5000]) + 1
                availability_row_id = str(next_id)
                while availability_row_id in existing_ids:
                    next_id += 1
                    availability_row_id = str(next_id)
                subculture = str((faction_row.get("data") or {}).get("subculture") or "")
                culture = str((svc.resolver._subculture_cultures().get(subculture) or {}).get("culture") or "")
                changes.append({
                    "kind": "db", "operation": "insert",
                    "table_name": "building_chain_availabilities",
                    "values": {
                        "id": availability_row_id, "set_id": set_id,
                        "culture": culture, "sub_culture": subculture,
                        "faction": faction_key, "campaign": target_campaign,
                    },
                })
            operation = {
                "kind": "faction_building_chain_add",
                "name": "派系添加建筑链：%s → %s" % (faction_key, chain_key),
                "source_type": "manual",
                "source_detail": "factions / %s / available_building_chains / add / campaign=%s"
                                  % (faction_key, campaign),
                "target": {
                    "type": "building_chain_availability", "faction": faction_key,
                    "chain": chain_key, "campaign": campaign,
                    "scope_campaign": target_campaign, "set_id": set_id,
                    "reused_set": reused,
                },
                "note": str(note or "").strip(),
            }
        finally:
            for conn in conns:
                conn.close()
        result = self.projects.add_changes(
            active_id, int(layer_id), changes, operation=operation,
        )
        return {
            "snapshot": sid, "project_id": active_id, "layer_id": int(layer_id),
            "operation_id": result.get("operation_id"), "revision": result.get("revision"),
            "faction": faction_key, "chain": chain_key, "campaign": campaign,
            "scope_campaign": target_campaign, "set_id": set_id,
            "reused_set": reused, "availability_row_id": availability_row_id,
            "changes": result.get("changes") or [],
        }

    def faction_clone(self, source_faction: str, new_faction: str,
                      display_name: str = "", screen_adjective: str = "",
                      note: str | None = None) -> dict:
        """克隆一个派系的数据（不含 startpos）。"""
        session = self._edit_session()
        active_id = session.get("open_project_id") or ""
        layer_id = session.get("current_layer_id")
        _project_id, sid, conns, svc, _meta = self._business_context(active_id)
        try:
            source_faction = str(source_faction or "").strip()
            new_faction = str(new_faction or "").strip()
            display_name = str(display_name or "").strip()
            if not source_faction or not new_faction:
                raise ValueError("缺少源派系或新派系 key")
            if not display_name:
                raise ValueError("请填写新派系显示名")
            source_row = svc.resolver._row("factions", source_faction)
            if not source_row:
                raise KeyError("源派系不存在：%s" % source_faction)
            if svc.resolver._row("factions", new_faction):
                raise ValueError("目标派系 key 已存在：%s" % new_faction)
            source_data = dict(source_row.get("data") or {})
            screen_adjective = str(screen_adjective or source_data.get("screen_adjective") or "").strip()
            changes = []
            warnings = []
            max_index = max(
                [int((row.get("data") or {}).get("index") or 0)
                 for row in svc.resolver._rows("factions")] or [0]
            )
            faction_row = dict(source_data)
            faction_row.update({
                "key": new_faction, "index": max_index + 1,
                "screen_name": display_name, "screen_adjective": screen_adjective,
            })
            changes.append({
                "kind": "db", "operation": "insert",
                "table_name": "factions", "values": faction_row,
            })
            for table, field in (
                ("faction_to_faction_groups_junctions", "faction_key"),
                ("faction_political_parties_junctions", "faction_key"),
                ("faction_banners", "key"),
                ("faction_uniform_colours", "faction_name"),
                ("cai_personality_group_overrides", "faction_key"),
            ):
                for row in svc.resolver._rows(table):
                    data = dict(row.get("data") or {})
                    if str(data.get(field) or "") != source_faction:
                        continue
                    data[field] = new_faction
                    changes.append({
                        "kind": "db", "operation": "insert",
                        "table_name": table, "values": data,
                    })
            tech_nodes = [
                row for row in svc.resolver._rows("technology_nodes")
                if str((row.get("data") or {}).get("faction_key") or "") == source_faction
            ]
            node_map = {}
            for row in tech_nodes:
                data = dict(row.get("data") or {})
                old_key = str(data.get("key") or "")
                if not old_key:
                    continue
                new_key = old_key + "_" + new_faction
                node_map[old_key] = new_key
                data["key"] = new_key
                data["faction_key"] = new_faction
                changes.append({
                    "kind": "db", "operation": "insert",
                    "table_name": "technology_nodes", "values": data,
                })
            if node_map:
                for row in svc.resolver._rows("technology_node_links"):
                    data = dict(row.get("data") or {})
                    old_child = str(data.get("child_key") or "")
                    old_parent = str(data.get("parent_key") or "")
                    if old_child not in node_map and old_parent not in node_map:
                        continue
                    data["child_key"] = node_map.get(old_child, old_child)
                    data["parent_key"] = node_map.get(old_parent, old_parent)
                    changes.append({
                        "kind": "db", "operation": "insert",
                        "table_name": "technology_node_links", "values": data,
                    })
            loc_items = {}
            page = 0
            while True:
                page_items = self.loc_list(q=source_faction, limit=500, offset=page)
                for item in page_items.get("items") or []:
                    loc_key = str(item.get("key") or "")
                    if source_faction in loc_key:
                        loc_items[loc_key] = item.get("text", "")
                page += 500
                if page >= int(page_items.get("total") or 0):
                    break
            loc_changes = {}
            for loc_key, text in loc_items.items():
                new_loc_key = loc_key.replace(source_faction, new_faction)
                if new_loc_key != loc_key:
                    loc_changes[new_loc_key] = text
            name_key = "factions_screen_name_" + new_faction
            plural_key = name_key + "_plural"
            adjective_key = "factions_screen_adjective_" + new_faction
            loc_changes[name_key] = display_name
            loc_changes[plural_key] = display_name
            loc_changes[adjective_key] = screen_adjective or display_name
            for loc_key, text in loc_changes.items():
                if svc.resolver._loc(loc_key) is not None:
                    continue
                changes.append({
                    "kind": "loc", "operation": "insert",
                    "key": loc_key, "new_text": str(text or ""),
                })
            warnings.append(
                "已克隆派系数据库行和 loc，但不会修改 startpos；新派系还不会自动出现在新战役中，"
                "仍需 startpos 源表/生成流程。"
            )
            operation = {
                "kind": "faction_clone",
                "name": "克隆派系数据：%s → %s" % (source_faction, new_faction),
                "source_type": "manual",
                "source_detail": "factions / %s / clone / data-only" % source_faction,
                "target": {
                    "type": "faction", "source_faction": source_faction,
                    "faction": new_faction, "startpos": False,
                },
                "note": str(note or "").strip(),
            }
        finally:
            for conn in conns:
                conn.close()
        if not changes:
            raise ValueError("没有可写入的派系克隆改动")
        result = self.projects.add_changes(
            active_id, int(layer_id), changes, operation=operation,
        )
        return {
            "snapshot": sid, "project_id": active_id, "layer_id": int(layer_id),
            "operation_id": result.get("operation_id"), "revision": result.get("revision"),
            "source_faction": source_faction, "faction": new_faction,
            "display_name": display_name, "screen_adjective": screen_adjective,
            "startpos": False, "warnings": warnings,
            "changes": result.get("changes") or [],
        }

    def building_level_form_spec(self) -> dict:
        """建筑链新增建筑弹窗的字段规格。"""
        _project_id, sid, conns, svc, _meta = self._business_context()
        try:
            def fallback_value(field_type):
                if "Boolean" in field_type:
                    return False
                if field_type in ("F32", "F64"):
                    return 0.0
                if re.search(r"(^|Optional)(I8|I16|I32|I64|U8|U16|U32|U64)$", field_type):
                    return 0
                return ""

            def default_value(table, name, coldef):
                if table == "building_levels" and name in BUILDING_LEVEL_BASE_DEFAULTS:
                    raw = BUILDING_LEVEL_BASE_DEFAULTS[name]
                elif coldef.get("default_value") is not None:
                    raw = coldef.get("default_value")
                else:
                    raw = fallback_value(str(coldef.get("field_type") or ""))
                return self.projects._coerce(coldef.get("field_type"), raw)

            def field_spec(table, name, coldef, hidden=False, auto=False, required=False):
                default = "" if auto else default_value(table, name, coldef)
                return {
                    "name": name,
                    "label": BUILDING_LEVEL_FIELD_LABELS.get("%s.%s" % (table, name), name),
                    "input": svc.resolver._input_spec(table, name),
                    "hidden": bool(hidden),
                    "auto": bool(auto),
                    "required": bool(required and not auto),
                    "default": default,
                }

            base_columns = svc.resolver._table_columns("building_levels")
            base_fields = []
            for name, coldef in base_columns.items():
                base_fields.append(field_spec(
                    "building_levels", name, coldef,
                    hidden=name in ("level_name", "chain"),
                    auto=name == "unique_index",
                    required=name == "level",
                ))
            associations = []
            for spec in BUILDING_LEVEL_ASSOCIATIONS:
                table = spec["table"]
                fixed = set(spec.get("fixed") or [])
                auto = set(spec.get("auto") or [])
                required = set(spec.get("required") or [])
                if table == "loc":
                    fields = [
                        {
                            "name": "key", "label": "loc key",
                            "input": {"kind": "text", "field_type": "StringU8", "optional": False, "is_key": True},
                            "hidden": False, "auto": False, "required": True, "default": "",
                        },
                        {
                            "name": "text", "label": "文本",
                            "input": {"kind": "text", "field_type": "StringU8", "optional": True, "is_key": False},
                            "hidden": False, "auto": False, "required": False, "default": "",
                        },
                    ]
                else:
                    columns = svc.resolver._table_columns(table)
                    fields = [
                        field_spec(
                            table, name, coldef,
                            hidden=name in fixed,
                            auto=name in auto,
                            required=name in required,
                        )
                        for name, coldef in columns.items()
                    ]
                associations.append({
                    "id": spec["id"], "name_zh": spec["name_zh"],
                    "table": table, "min_rows": int(spec.get("min_rows") or 0),
                    "fields": fields,
                })
            return {
                "snapshot": sid,
                "base": {"table": "building_levels", "fields": base_fields},
                "text_fields": BUILDING_LEVEL_TEXT_FIELDS,
                "associations": associations,
            }
        finally:
            for conn in conns:
                conn.close()

    def building_level_options(self, chain: str = "", exclude_chain: str = "",
                               q: str = "", limit: int = 200) -> dict:
        """列出建筑等级，供“加入已有建筑”等选择器使用。"""
        _project_id, sid, conns, svc, _meta = self._business_context()
        try:
            limit = max(1, min(int(limit or 200), 500))
            obj = svc.get_object("buildings")
            qq = str(q or "").strip().casefold()
            items = []
            for row in svc.resolver._rows("building_levels"):
                data = row.get("data") or {}
                row_chain = str(data.get("chain") or "")
                if chain and row_chain != chain:
                    continue
                if exclude_chain and row_chain == exclude_chain:
                    continue
                display = svc.resolver._display_for(obj, row)
                key = str(row.get("row_key") or data.get("level_name") or "")
                if qq and qq not in key.casefold() and qq not in display.casefold() and qq not in row_chain.casefold():
                    continue
                items.append({
                    "key": key, "display": display, "chain": row_chain,
                    "level": data.get("level"), "data": data,
                    "source": row.get("source"),
                })
            items.sort(key=lambda item: (
                str(item.get("chain") or "").casefold(),
                int(item.get("level") or 0), item["key"].casefold(),
            ))
            total = len(items)
            return {"snapshot": sid, "total": total, "items": items[:limit]}
        finally:
            for conn in conns:
                conn.close()

    def _complete_building_row(self, svc, table: str, provided: dict | None = None) -> dict:
        """按表 schema 补齐一行，空字符串/None 使用 schema 默认值或类型默认值。"""
        columns = svc.resolver._table_columns(table)
        provided = provided if isinstance(provided, dict) else {}
        out = {}
        for name, coldef in columns.items():
            raw = provided.get(name)
            if raw in (None, ""):
                if coldef.get("default_value") is not None:
                    raw = coldef.get("default_value")
                else:
                    ftype = str(coldef.get("field_type") or "")
                    if "Boolean" in ftype:
                        raw = False
                    elif ftype in ("F32", "F64"):
                        raw = 0.0
                    elif re.search(r"(^|Optional)(I8|I16|I32|I64|U8|U16|U32|U64)$", ftype):
                        raw = 0
                    else:
                        raw = ""
            out[name] = self.projects._coerce(coldef.get("field_type"), raw)
        return out

    def building_chain_add_building(self, chain_key: str, mode: str,
                                    payload: dict | None = None,
                                    note: str | None = None) -> dict:
        """建筑链新增建筑：克隆当前链内等级、完整手填新等级，或改挂已有等级。"""
        session = self._edit_session()
        active_id = session.get("open_project_id") or ""
        layer_id = session.get("current_layer_id")
        _project_id, sid, conns, svc, _meta = self._business_context(active_id)
        payload = payload if isinstance(payload, dict) else {}
        try:
            chain_key = str(chain_key or "").strip()
            mode = str(mode or "").strip()
            if not chain_key:
                raise ValueError("缺少建筑链 key")
            if not svc.resolver._row("building_chains", chain_key):
                raise KeyError("建筑链不存在：%s" % chain_key)
            if mode not in ("clone", "manual", "existing"):
                raise ValueError("新增建筑模式无效：%s" % mode)

            changes = []
            warnings = []
            operation_target = {"type": "building_chain_level_add", "chain": chain_key, "mode": mode}
            new_key = ""
            display_name = ""
            source_level = ""

            def existing_rows(table):
                return svc.resolver._rows(table)

            def max_int_field(table, field, default=0):
                maximum = default
                for row in existing_rows(table):
                    try:
                        maximum = max(maximum, int((row.get("data") or {}).get(field) or 0))
                    except (TypeError, ValueError):
                        continue
                return maximum

            def append_insert(table, values):
                row = self._complete_building_row(svc, table, values)
                changes.append({
                    "kind": "db", "operation": "insert",
                    "table_name": table, "values": row,
                })
                return row

            def variant_name_keys(name, variant):
                culture = str(variant.get("culture") or "")
                subculture = str(variant.get("subculture") or "")
                faction = str(variant.get("faction") or "")
                full = "building_culture_variants_name_" + name + culture + subculture + faction
                if faction:
                    return [full, "building_culture_variants_name_" + name + culture + subculture]
                return [full]

            def add_loc(loc_key, text, allow_existing=False):
                if not loc_key:
                    return
                if svc.resolver._loc(loc_key) is not None:
                    if allow_existing:
                        return
                    raise ValueError("loc key 已存在：%s" % loc_key)
                changes.append({
                    "kind": "loc", "operation": "insert",
                    "key": str(loc_key), "new_text": str(text or ""),
                })

            if mode == "existing":
                source_level = str(payload.get("level_key") or "").strip()
                source = svc.resolver._row("building_levels", source_level) if source_level else None
                if not source:
                    raise KeyError("建筑等级不存在：%s" % source_level)
                source_chain = str((source.get("data") or {}).get("chain") or "")
                if source_chain == chain_key:
                    raise ValueError("该建筑等级已经属于当前建筑链：%s" % source_level)
                changes.append({
                    "kind": "db", "operation": "update",
                    "table_name": "building_levels", "row_key": source_level,
                    "column": "chain", "new_value": chain_key,
                })
                source_level_zero = int((source.get("data") or {}).get("level") or 0) == 0
                if source_level_zero:
                    zero_count = sum(
                        1 for row in existing_rows("building_levels")
                        if str((row.get("data") or {}).get("chain") or "") == source_chain
                        and int((row.get("data") or {}).get("level") or 0) == 0
                    )
                    if zero_count <= 1:
                        warnings.append("原建筑链 %s 将失去唯一的 0 级建筑" % source_chain)
                new_key = source_level
                display_name = svc.resolver._display_for(svc.get_object("buildings"), source)
                operation_target.update({
                    "level_key": source_level, "source_chain": source_chain,
                })

            elif mode == "clone":
                source_level = str(payload.get("source_level") or "").strip()
                new_key = str(payload.get("new_key") or "").strip()
                display_name = str(payload.get("display_name") or "").strip()
                source = svc.resolver._row("building_levels", source_level) if source_level else None
                if not source:
                    raise KeyError("源建筑等级不存在：%s" % source_level)
                if str((source.get("data") or {}).get("chain") or "") != chain_key:
                    raise ValueError("克隆源只能选当前建筑链内的等级")
                if not new_key:
                    raise ValueError("请填写新建筑等级 key")
                if not display_name:
                    raise ValueError("请填写新建筑显示名")
                if svc.resolver._row("building_levels", new_key):
                    raise ValueError("目标建筑等级 key 已存在：%s" % new_key)
                source_data = dict(source.get("data") or {})
                base_values = dict(source_data)
                base_values.update({
                    "level_name": new_key, "chain": chain_key,
                    "level": source_data.get("level") or 0,
                    "unique_index": max_int_field("building_levels", "unique_index") + 1,
                })
                append_insert("building_levels", base_values)

                bua_next = max_int_field("building_units_allowed", "key") + 1
                garrison_next = max_int_field("building_level_armed_citizenry_junctions", "id") + 1
                display_keys = {
                    str((row.get("data") or {}).get("key") or "")
                    for row in existing_rows("campaign_settlement_display_building_ids")
                }
                new_variants = []

                for spec in BUILDING_LEVEL_ASSOCIATIONS:
                    table = spec["table"]
                    if table == "loc":
                        continue
                    fixed = list(spec.get("fixed") or [])
                    for row in existing_rows(table):
                        old = dict(row.get("data") or {})
                        hit = False
                        if table == "building_upgrades_junction":
                            if old.get("from") == source_level or old.get("to") == source_level:
                                if old.get("from") == source_level:
                                    old["from"] = new_key
                                if old.get("to") == source_level:
                                    old["to"] = new_key
                                hit = True
                        elif table == "building_downgrade_junctions":
                            # building_downgrade_junctions 只有一个主键 from，不能为同一个下一级
                            # 同时保留两条降级目标；只复制源等级自己的降级边（from=新等级）。
                            if old.get("from") == source_level:
                                old["from"] = new_key
                                hit = True
                        else:
                            hits = [old.get(col) == source_level for col in fixed]
                            if hits and all(hits):
                                for col in fixed:
                                    old[col] = new_key
                                hit = True
                        if not hit:
                            continue
                        if table == "building_culture_variants":
                            for loc_field in ("description", "short_description", "flavour"):
                                value = old.get(loc_field)
                                if isinstance(value, str) and source_level in value:
                                    old[loc_field] = value.replace(source_level, new_key)
                            new_variants.append(dict(old))
                        elif table == "building_units_allowed":
                            old["key"] = bua_next
                            bua_next += 1
                        elif table == "building_level_armed_citizenry_junctions":
                            old["id"] = garrison_next
                            garrison_next += 1
                        elif table == "campaign_settlement_display_building_ids":
                            old_key = str(old.get("key") or "")
                            candidate = old_key.replace(source_level, new_key) if source_level in old_key else ""
                            if not candidate or candidate in display_keys:
                                candidate = new_key + "_display"
                                suffix = 2
                                while candidate in display_keys:
                                    candidate = new_key + "_display_%d" % suffix
                                    suffix += 1
                            display_keys.add(candidate)
                            old["key"] = candidate
                        append_insert(table, old)
                incoming_downgrades = sorted({
                    str((row.get("data") or {}).get("from") or "")
                    for row in existing_rows("building_downgrade_junctions")
                    if (row.get("data") or {}).get("to") == source_level
                    and (row.get("data") or {}).get("from") != source_level
                })
                if incoming_downgrades:
                    warnings.append(
                        "building_downgrade_junctions 只有 from 单主键，未复制指向新等级的降级边：%s；"
                        "升级连接已双向复制，降级边可按需另配。"
                        % "、".join(item for item in incoming_downgrades if item)
                    )

                loc_changes = {}
                loc_page = 0
                while True:
                    page = self.loc_list(q=source_level, limit=500, offset=loc_page)
                    for item in page.get("items") or []:
                        loc_key = str(item.get("key") or "")
                        if source_level not in loc_key:
                            continue
                        new_loc_key = loc_key.replace(source_level, new_key)
                        text = display_name if loc_key.startswith("building_culture_variants_name_") else item.get("text", "")
                        loc_changes[new_loc_key] = text
                    loc_page += 500
                    if loc_page >= int(page.get("total") or 0):
                        break
                for variant in new_variants:
                    for loc_key in variant_name_keys(new_key, variant):
                        loc_changes.setdefault(loc_key, display_name)
                for variant in new_variants:
                    for loc_field, prefix in (
                        ("short_description", "building_short_description_texts_short_description_"),
                        ("flavour", "building_flavour_texts_flavour_"),
                        ("description", "building_description_texts_long_description_"),
                    ):
                        value = str(variant.get(loc_field) or "")
                        if value and source_level in value:
                            old_key = prefix + value
                            new_value = value.replace(source_level, new_key)
                            if old_key in loc_changes:
                                loc_changes[prefix + new_value] = loc_changes[old_key]
                for loc_key, text in loc_changes.items():
                    add_loc(loc_key, text, allow_existing=True)
                operation_target.update({"level_key": new_key, "source_level": source_level})

            elif mode == "manual":
                building = payload.get("building")
                building = dict(building) if isinstance(building, dict) else {}
                new_key = str(building.get("level_name") or payload.get("new_key") or "").strip()
                display_name = str(payload.get("display_name") or "").strip()
                if not new_key:
                    raise ValueError("请填写新建筑等级 key")
                if not display_name:
                    raise ValueError("请填写新建筑显示名")
                if svc.resolver._row("building_levels", new_key):
                    raise ValueError("目标建筑等级 key 已存在：%s" % new_key)
                building["level_name"] = new_key
                building["chain"] = chain_key
                if building.get("level") in (None, ""):
                    raise ValueError("请填写建筑等级 level")
                unique_index = building.get("unique_index")
                if unique_index in (None, ""):
                    building["unique_index"] = max_int_field("building_levels", "unique_index") + 1
                base_row = self._complete_building_row(svc, "building_levels", building)
                if not base_row.get("unique_index"):
                    raise ValueError("建筑等级缺少 unique_index")
                changes.append({
                    "kind": "db", "operation": "insert",
                    "table_name": "building_levels", "values": base_row,
                })

                short_text = str(payload.get("short_description") or "")
                flavour_text = str(payload.get("flavour") or "")
                description_text = str(payload.get("description") or "")
                explicit_loc = {}
                for item in payload.get("loc") or []:
                    if not isinstance(item, dict):
                        continue
                    loc_key = str(item.get("key") or "").strip()
                    if not loc_key:
                        raise ValueError("本地化文本缺少 loc key")
                    explicit_loc[loc_key] = str(item.get("text") or "")

                new_variants = []
                variants = payload.get("culture_variants")
                variants = variants if isinstance(variants, list) else []
                if not variants:
                    raise ValueError("至少需要添加一条文化变体")
                for item in variants:
                    row = dict(item) if isinstance(item, dict) else {}
                    row["building"] = new_key
                    if not row.get("short_description") and short_text:
                        row["short_description"] = new_key
                    if not row.get("flavour") and flavour_text:
                        row["flavour"] = new_key
                    if not row.get("description") and description_text:
                        row["description"] = new_key
                    variants_done = self._complete_building_row(svc, "building_culture_variants", row)
                    changes.append({
                        "kind": "db", "operation": "insert",
                        "table_name": "building_culture_variants", "values": variants_done,
                    })
                    new_variants.append(variants_done)

                bua_next = max_int_field("building_units_allowed", "key") + 1
                garrison_next = max_int_field("building_level_armed_citizenry_junctions", "id") + 1
                display_keys = {
                    str((row.get("data") or {}).get("key") or "")
                    for row in existing_rows("campaign_settlement_display_building_ids")
                }
                association_payload = {
                    "effects": payload.get("effects"),
                    "units_allowed": payload.get("units_allowed"),
                    "required_technologies": payload.get("required_technologies"),
                    "upgrades": payload.get("upgrades"),
                    "downgrades": payload.get("downgrades"),
                    "garrisons": payload.get("garrisons"),
                    "requirement_groups": payload.get("requirement_groups"),
                    "building_sets": payload.get("building_sets"),
                    "display_ids": payload.get("display_ids"),
                }
                for spec in BUILDING_LEVEL_ASSOCIATIONS:
                    table = spec["table"]
                    if table in ("loc", "building_culture_variants"):
                        continue
                    rows = association_payload.get(spec["id"]) or []
                    rows = rows if isinstance(rows, list) else []
                    fixed = list(spec.get("fixed") or [])
                    auto = set(spec.get("auto") or [])
                    required = set(spec.get("required") or [])
                    for item in rows:
                        row = dict(item) if isinstance(item, dict) else {}
                        for col in fixed:
                            row[col] = new_key
                        if table == "building_units_allowed" and "key" in auto and not row.get("key"):
                            row["key"] = bua_next
                            bua_next += 1
                        if table == "building_level_armed_citizenry_junctions" and "id" in auto and not row.get("id"):
                            row["id"] = garrison_next
                            garrison_next += 1
                        if table == "campaign_settlement_display_building_ids" and "key" in auto:
                            candidate = str(row.get("key") or "")
                            if not candidate:
                                candidate = new_key + "_display"
                                suffix = 2
                                while candidate in display_keys:
                                    candidate = new_key + "_display_%d" % suffix
                                    suffix += 1
                            display_keys.add(candidate)
                            row["key"] = candidate
                        for col in required:
                            if row.get(col) in (None, ""):
                                raise ValueError("%s 需要填写：%s" % (spec["name_zh"], BUILDING_LEVEL_FIELD_LABELS.get("%s.%s" % (table, col), col)))
                        full = self._complete_building_row(svc, table, row)
                        changes.append({
                            "kind": "db", "operation": "insert",
                            "table_name": table, "values": full,
                        })

                loc_changes = dict(explicit_loc)
                if short_text:
                    loc_changes.setdefault(
                        "building_short_description_texts_short_description_" + new_key, short_text,
                    )
                if flavour_text:
                    loc_changes.setdefault(
                        "building_flavour_texts_flavour_" + new_key, flavour_text,
                    )
                if description_text:
                    loc_changes.setdefault(
                        "building_description_texts_long_description_" + new_key, description_text,
                    )
                for variant in new_variants:
                    for loc_key in variant_name_keys(new_key, variant):
                        loc_changes.setdefault(loc_key, display_name)
                for loc_key, text in loc_changes.items():
                    add_loc(loc_key, text)
                operation_target.update({"level_key": new_key})

            operation = {
                "kind": "building_chain_level_add_" + mode,
                "name": {
                    "clone": "新增建筑等级（克隆）：%s → %s" % (source_level, new_key),
                    "manual": "新增建筑等级：%s" % new_key,
                    "existing": "加入已有建筑等级：%s → %s" % (source_level, chain_key),
                }.get(mode, "新增建筑等级"),
                "source_type": "manual",
                "source_detail": "building_chains / %s / levels / %s" % (chain_key, mode),
                "target": operation_target,
                "note": str(note or "").strip(),
            }
        finally:
            for conn in conns:
                conn.close()
        if not changes:
            raise ValueError("没有可写入的建筑改动")
        result = self.projects.add_changes(
            active_id, int(layer_id), changes, operation=operation,
        )
        return {
            "snapshot": sid, "project_id": active_id, "layer_id": int(layer_id),
            "operation_id": result.get("operation_id"), "revision": result.get("revision"),
            "mode": mode, "chain": chain_key, "level_key": new_key,
            "display_name": display_name, "source_level": source_level,
            "warnings": warnings, "changes": result.get("changes") or [],
        }

    def building_chain_clone(self, source_chain: str, new_chain: str,
                             display_name: str = "", level_prefix: str = "cj_",
                             note: str | None = None) -> dict:
        """克隆一条建筑链及其全部等级/关联数据。"""
        session = self._edit_session()
        active_id = session.get("open_project_id") or ""
        layer_id = session.get("current_layer_id")
        _project_id, sid, conns, svc, _meta = self._business_context(active_id)
        try:
            source_chain = str(source_chain or "").strip()
            new_chain = str(new_chain or "").strip()
            level_prefix = str(level_prefix or "").strip() or "cj_"
            if not source_chain or not new_chain:
                raise ValueError("缺少源建筑链或新建筑链 key")
            source_row = svc.resolver._row("building_chains", source_chain)
            if not source_row:
                raise KeyError("源建筑链不存在：%s" % source_chain)
            if svc.resolver._row("building_chains", new_chain):
                raise ValueError("目标建筑链 key 已存在：%s" % new_chain)
            if not display_name:
                display_name = svc.resolver._display_for(svc.get_object("building_chains"), source_row)
            display_name = str(display_name or "").strip()
            if not display_name:
                raise ValueError("请填写新建筑链显示名")
            source_levels = [
                row for row in svc.resolver._rows("building_levels")
                if str((row.get("data") or {}).get("chain") or "") == source_chain
            ]
            if not source_levels:
                raise ValueError("源建筑链没有建筑等级")
            all_level_keys = {
                str(row.get("row_key") or (row.get("data") or {}).get("level_name") or "")
                for row in svc.resolver._rows("building_levels")
            }
            level_map = {}
            for row in source_levels:
                data = row.get("data") or {}
                source_level = str(data.get("level_name") or row.get("row_key") or "")
                if not source_level:
                    continue
                new_level = level_prefix + source_level
                if new_level in all_level_keys:
                    raise ValueError("新等级 key 已存在：%s" % new_level)
                if new_level in level_map.values():
                    raise ValueError("新等级 key 重复：%s" % new_level)
                level_map[source_level] = new_level
            if not level_map:
                raise ValueError("源建筑链没有可克隆的等级 key")

            changes = []
            warnings = []
            changes.append({
                "kind": "db", "operation": "insert", "table_name": "building_chains",
                "values": dict(source_row.get("data") or {}, key=new_chain),
            })

            def clone_chain_rows(table, field, mutate=None):
                for row in svc.resolver._rows(table):
                    data = dict(row.get("data") or {})
                    if str(data.get(field) or "") != source_chain:
                        continue
                    data[field] = new_chain
                    if mutate:
                        mutate(data)
                    changes.append({
                        "kind": "db", "operation": "insert",
                        "table_name": table, "values": data,
                    })

            clone_chain_rows("building_chain_to_slots", "chain")
            clone_chain_rows("effect_bonus_value_building_chain_junctions", "building_chain")
            clone_chain_rows("building_chain_availability_sets", "building_chain")

            for row in svc.resolver._rows("building_set_to_building_junctions"):
                data = dict(row.get("data") or {})
                hit = False
                chain_value = str(data.get("building_chain") or "")
                level_value = str(data.get("building_level") or "")
                if chain_value == source_chain:
                    data["building_chain"] = new_chain
                    hit = True
                if level_value in level_map:
                    data["building_level"] = level_map[level_value]
                    hit = True
                if hit:
                    changes.append({
                        "kind": "db", "operation": "insert",
                        "table_name": "building_set_to_building_junctions", "values": data,
                    })

            next_unique = max(
                [int((row.get("data") or {}).get("unique_index") or 0)
                 for row in svc.resolver._rows("building_levels")] or [0]
            ) + 1
            for row in source_levels:
                data = dict(row.get("data") or {})
                source_level = str(data.get("level_name") or "")
                data["level_name"] = level_map[source_level]
                data["chain"] = new_chain
                data["unique_index"] = next_unique
                next_unique += 1
                changes.append({
                    "kind": "db", "operation": "insert",
                    "table_name": "building_levels", "values": data,
                })

            bua_next = max(
                [int((row.get("data") or {}).get("key") or 0)
                 for row in svc.resolver._rows("building_units_allowed")] or [0]
            ) + 1
            garrison_next = max(
                [int((row.get("data") or {}).get("id") or 0)
                 for row in svc.resolver._rows("building_level_armed_citizenry_junctions")] or [0]
            ) + 1
            display_keys = {
                str((row.get("data") or {}).get("key") or "")
                for row in svc.resolver._rows("campaign_settlement_display_building_ids")
            }
            for table, field, key_field in (
                ("building_culture_variants", "building", None),
                ("building_effects_junction", "building", None),
                ("building_units_allowed", "building", "key"),
                ("building_level_required_technology_junctions", "building_level_key", None),
                ("building_level_armed_citizenry_junctions", "building_level", "id"),
                ("building_requirement_group_junctions", "building_level", None),
                ("campaign_settlement_display_building_ids", "building_level_key", "key"),
            ):
                for row in svc.resolver._rows(table):
                    old = row.get("data") or {}
                    source_level = str(old.get(field) or "")
                    if source_level not in level_map:
                        continue
                    data = dict(old)
                    new_level = level_map[source_level]
                    data[field] = new_level
                    if table == "building_culture_variants":
                        for loc_field in ("description", "short_description", "flavour"):
                            value = data.get(loc_field)
                            if isinstance(value, str) and source_level in value:
                                data[loc_field] = value.replace(source_level, new_level)
                    if table == "building_units_allowed":
                        data[key_field] = bua_next
                        bua_next += 1
                    if table == "building_level_armed_citizenry_junctions":
                        data[key_field] = garrison_next
                        garrison_next += 1
                    if table == "campaign_settlement_display_building_ids":
                        old_key = str(data.get(key_field) or "")
                        candidate = old_key
                        for token in sorted(level_map, key=len, reverse=True):
                            if token in candidate:
                                candidate = candidate.replace(token, level_map[token])
                        if not candidate or candidate == old_key or candidate in display_keys:
                            candidate = new_level + "_display"
                            suffix = 2
                            while candidate in display_keys:
                                candidate = new_level + "_display_%d" % suffix
                                suffix += 1
                        display_keys.add(candidate)
                        data[key_field] = candidate
                    changes.append({
                        "kind": "db", "operation": "insert",
                        "table_name": table, "values": data,
                    })

            for table in ("building_upgrades_junction", "building_downgrade_junctions"):
                for row in svc.resolver._rows(table):
                    data = dict(row.get("data") or {})
                    old_from = str(data.get("from") or "")
                    old_to = str(data.get("to") or "")
                    if old_from not in level_map or old_to not in level_map:
                        continue
                    data["from"] = level_map[old_from]
                    data["to"] = level_map[old_to]
                    changes.append({
                        "kind": "db", "operation": "insert",
                        "table_name": table, "values": data,
                    })

            tokens = dict(level_map)
            tokens[source_chain] = new_chain
            token_list = sorted(tokens, key=len, reverse=True)
            loc_items = {}
            for token in token_list:
                page = 0
                while True:
                    page_items = self.loc_list(q=token, limit=500, offset=page)
                    for item in page_items.get("items") or []:
                        loc_key = str(item.get("key") or "")
                        if token in loc_key:
                            loc_items[loc_key] = item.get("text", "")
                    page += 500
                    if page >= int(page_items.get("total") or 0):
                        break
            loc_changes = {}
            for loc_key, text in loc_items.items():
                new_loc_key = loc_key
                for token in token_list:
                    if token in new_loc_key:
                        new_loc_key = new_loc_key.replace(token, tokens[token])
                if new_loc_key != loc_key:
                    loc_changes[new_loc_key] = text
            chain_name_key = "building_chains_encyclopedia_name_" + new_chain
            chain_tip_key = "building_chains_chain_tooltip_" + new_chain
            loc_changes[chain_name_key] = display_name
            if chain_tip_key in loc_changes:
                loc_changes[chain_tip_key] = display_name
            for loc_key, text in loc_changes.items():
                if svc.resolver._loc(loc_key) is not None:
                    continue
                changes.append({
                    "kind": "loc", "operation": "insert",
                    "key": loc_key, "new_text": str(text or ""),
                })

            operation = {
                "kind": "building_chain_clone",
                "name": "克隆建筑链：%s → %s" % (source_chain, new_chain),
                "source_type": "manual",
                "source_detail": "building_chains / %s / clone" % source_chain,
                "target": {
                    "type": "building_chain", "source_chain": source_chain,
                    "chain": new_chain, "levels": len(level_map),
                },
                "note": str(note or "").strip(),
            }
        finally:
            for conn in conns:
                conn.close()
        if not changes:
            raise ValueError("没有可写入的建筑链克隆改动")
        result = self.projects.add_changes(
            active_id, int(layer_id), changes, operation=operation,
        )
        return {
            "snapshot": sid, "project_id": active_id, "layer_id": int(layer_id),
            "operation_id": result.get("operation_id"), "revision": result.get("revision"),
            "source_chain": source_chain, "chain": new_chain,
            "display_name": display_name, "level_prefix": level_prefix,
            "levels": len(level_map), "warnings": warnings,
            "changes": result.get("changes") or [],
        }

    def unit_create_form_spec(self) -> dict:
        """从零新建兵种弹窗的字段规格。"""
        _project_id, sid, conns, svc, _meta = self._business_context()
        try:
            def fallback_value(field_type):
                if "Boolean" in field_type:
                    return False
                if field_type in ("F32", "F64"):
                    return 0.0
                if re.search(r"(^|Optional)(I8|I16|I32|I64|U8|U16|U32|U64)$", field_type):
                    return 0
                return ""

            def default_value(table, name, coldef):
                if coldef.get("default_value") is not None:
                    raw = coldef.get("default_value")
                else:
                    raw = fallback_value(str(coldef.get("field_type") or ""))
                return self.projects._coerce(coldef.get("field_type"), raw)

            def field_spec(table, name, coldef, hidden=False, auto=False, required=False):
                default = "" if auto else default_value(table, name, coldef)
                return {
                    "name": name,
                    "label": UNIT_FIELD_LABELS.get("%s.%s" % (table, name), name),
                    "input": svc.resolver._input_spec(table, name),
                    "hidden": bool(hidden),
                    "auto": bool(auto),
                    "required": bool(required and not auto),
                    "default": default,
                }

            def required_col(coldef):
                field_type = str(coldef.get("field_type") or "")
                return (not field_type.startswith("Optional")
                        and coldef.get("default_value") is None)

            def base_fields(table, hidden_names):
                columns = svc.resolver._table_columns(table)
                fields = []
                for name, coldef in columns.items():
                    fields.append(field_spec(
                        table, name, coldef,
                        hidden=name in hidden_names,
                        auto=name == "unique_index",
                        required=required_col(coldef),
                    ))
                return fields

            associations = []
            for spec in UNIT_ASSOCIATION_SPECS:
                table = spec["table"]
                fixed = set((spec.get("fixed") or {}).keys())
                auto = set(spec.get("auto") or [])
                required = set(spec.get("required") or [])
                columns = svc.resolver._table_columns(table)
                fields = [
                    field_spec(
                        table, name, coldef,
                        hidden=name in fixed,
                        auto=name in auto,
                        required=name in required,
                    )
                    for name, coldef in columns.items()
                ]
                associations.append({
                    "id": spec["id"], "name_zh": spec["name_zh"], "table": table,
                    "min_rows": int(spec.get("min_rows") or 0),
                    "required_any": list(spec.get("required_any") or []),
                    "fields": fields,
                })
            return {
                "snapshot": sid,
                "bases": [
                    {"table": "main_units", "name_zh": "main_units 字段",
                     "fields": base_fields("main_units", {"unit", "land_unit", "unique_index"})},
                    {"table": "land_units", "name_zh": "land_units 字段",
                     "fields": base_fields("land_units", {"key"})},
                ],
                "associations": associations,
            }
        finally:
            for conn in conns:
                conn.close()

    def unit_create(self, payload: dict | None = None, note: str | None = None) -> dict:
        """从零写入一个新兵种；模型/单位卡从模板兵种复制。"""
        session = self._edit_session()
        active_id = session.get("open_project_id") or ""
        layer_id = session.get("current_layer_id")
        _project_id, sid, conns, svc, _meta = self._business_context(active_id)
        payload = payload if isinstance(payload, dict) else {}
        try:
            new_unit = str(payload.get("unit") or "").strip()
            new_land = str(payload.get("land_unit") or new_unit).strip()
            display_name = str(payload.get("display_name") or "").strip()
            template_unit = str(payload.get("model_template_unit") or "").strip()
            if not new_unit:
                raise ValueError("请填写新兵种 key")
            if not new_land:
                raise ValueError("请填写新陆地单位 key")
            if not display_name:
                raise ValueError("请填写兵种显示名")
            if not template_unit:
                raise ValueError("请选择一个模型/单位卡模板兵种")
            if svc.resolver._row("main_units", new_unit):
                raise ValueError("目标兵种 key 已存在：%s" % new_unit)
            if svc.resolver._row("land_units", new_land):
                raise ValueError("目标陆地单位 key 已存在：%s" % new_land)
            template = svc.resolver._row("main_units", template_unit)
            if not template:
                raise KeyError("模板兵种不存在：%s" % template_unit)
            template_data = template.get("data") or {}
            template_land = str(template_data.get("land_unit") or "")
            land_columns = svc.resolver._table_columns("land_units")
            main_columns = svc.resolver._table_columns("main_units")

            def required_names(table, columns, skip):
                names = []
                for name, coldef in columns.items():
                    if name in skip:
                        continue
                    field_type = str(coldef.get("field_type") or "")
                    if (not field_type.startswith("Optional")
                            and coldef.get("default_value") is None):
                        names.append(name)
                return names

            main_required = required_names("main_units", main_columns, {"unit", "land_unit", "unique_index"})
            land_required = required_names("land_units", land_columns, {"key"})
            changes = []
            warnings = []
            counts = {}
            main_payload = payload.get("main_units") if isinstance(payload.get("main_units"), dict) else {}
            land_payload = payload.get("land_units") if isinstance(payload.get("land_units"), dict) else {}
            main_row = dict(main_payload)
            main_row.update({
                "unit": new_unit, "land_unit": new_land,
                "unique_index": max(
                    int(self._max_int_field_for(svc, "main_units", "unique_index")) + 1,
                    15201,
                ),
            })
            main_row = self._complete_building_row(svc, "main_units", main_row)
            for name in main_required:
                if main_row.get(name) in (None, ""):
                    raise ValueError("main_units 需要填写：%s" % UNIT_FIELD_LABELS.get("main_units.%s" % name, name))
            changes.append({
                "kind": "db", "operation": "insert", "table_name": "main_units", "values": main_row,
            })
            counts["main_units"] = 1
            land_row = dict(land_payload)
            land_row["key"] = new_land
            land_row = self._complete_building_row(svc, "land_units", land_row)
            for name in land_required:
                if land_row.get(name) in (None, ""):
                    raise ValueError("land_units 需要填写：%s" % UNIT_FIELD_LABELS.get("land_units.%s" % name, name))
            changes.append({
                "kind": "db", "operation": "insert", "table_name": "land_units", "values": land_row,
            })
            counts["land_units"] = 1

            loc_keys = list(dict.fromkeys([
                "land_units_onscreen_name_%s" % new_unit,
                "land_units_onscreen_name_%s" % new_land,
            ]))
            if new_unit and new_land and new_unit == new_land:
                loc_keys = ["land_units_onscreen_name_%s" % new_unit]
            for loc_key in loc_keys:
                if svc.resolver._loc(loc_key) is not None:
                    raise ValueError("目标 loc key 已存在：%s" % loc_key)

            variants = svc.resolver._rows("unit_variants")
            for row in variants:
                data = row.get("data") or {}
                if str(data.get("unit") or "") in (new_unit, new_land):
                    raise ValueError("目标兵种已有 unit_variants 行：%s" % data.get("unit"))
            src_unit_variants = [
                dict(row.get("data") or {}) for row in variants
                if str((row.get("data") or {}).get("unit") or "") == template_unit
            ]
            src_land_variants = [
                dict(row.get("data") or {}) for row in variants
                if str((row.get("data") or {}).get("unit") or "") == template_land
            ]
            if new_unit == new_land:
                templates = src_land_variants or src_unit_variants
                target_variants = [(new_unit, templates)]
            else:
                target_variants = [
                    (new_unit, src_unit_variants or src_land_variants),
                    (new_land, src_land_variants or src_unit_variants),
                ]
            variant_count = 0
            seen_variants = set()
            for target_key, templates in target_variants:
                if not templates:
                    raise ValueError("模型/单位卡模板没有 unit_variants 行：%s" % template_unit)
                for source_variant in templates:
                    item = dict(source_variant)
                    item["unit"] = target_key
                    item["name"] = target_key
                    marker = (item.get("faction"), item.get("unit"))
                    if marker in seen_variants:
                        continue
                    seen_variants.add(marker)
                    changes.append({
                        "kind": "db", "operation": "insert",
                        "table_name": "unit_variants", "values": item,
                    })
                    variant_count += 1
            counts["unit_variants"] = variant_count

            next_keys = {}
            for spec in UNIT_ASSOCIATION_SPECS:
                table = spec["table"]
                rows = payload.get(spec["id"]) if isinstance(payload.get(spec["id"]), list) else []
                columns = svc.resolver._table_columns(table)
                required = list(spec.get("required") or [])
                required_any = list(spec.get("required_any") or [])
                fixed = spec.get("fixed") or {}
                auto = set(spec.get("auto") or [])
                for item in rows:
                    if not isinstance(item, dict):
                        continue
                    data = dict(item)
                    for field, source in fixed.items():
                        data[field] = new_unit if source == "new_unit" else new_land
                    if table == "building_units_allowed" and "key" in auto:
                        if "building_units_allowed" not in next_keys:
                            next_keys["building_units_allowed"] = max(
                                [int((row.get("data") or {}).get("key") or 0)
                                 for row in svc.resolver._rows("building_units_allowed")] or [0]
                            ) + 1
                        data["key"] = next_keys["building_units_allowed"]
                        next_keys["building_units_allowed"] += 1
                    full = self._complete_building_row(svc, table, data)
                    for name in required:
                        if full.get(name) in (None, ""):
                            raise ValueError("%s 需要填写：%s" % (
                                spec["name_zh"],
                                UNIT_FIELD_LABELS.get("%s.%s" % (table, name), name),
                            ))
                    if required_any and not any(full.get(name) not in (None, "") for name in required_any):
                        raise ValueError("%s 至少填写一个限定：%s" % (
                            spec["name_zh"], "、".join(required_any),
                        ))
                    changes.append({
                        "kind": "db", "operation": "insert", "table_name": table, "values": full,
                    })
                counts[table] = len(rows)
            if not counts.get("units_to_groupings_military_permissions"):
                warnings.append("未填写军事组许可，兵种不会出现在招募/自定义战斗列表")
            if not counts.get("building_units_allowed"):
                warnings.append("未填写可招募建筑，兵种不会通过建筑解锁")
            for loc_key in loc_keys:
                changes.append({
                    "kind": "loc", "operation": "insert", "key": loc_key, "new_text": display_name,
                })

            operation = {
                "kind": "unit_create",
                "name": "从零新建兵种：%s" % new_unit,
                "source_type": "manual",
                "source_detail": "units / %s / create" % new_unit,
                "target": {
                    "type": "unit", "unit": new_unit, "land_unit": new_land,
                    "model_template_unit": template_unit,
                },
                "note": str(note or "").strip(),
            }
        finally:
            for conn in conns:
                conn.close()
        result = self.projects.add_changes(
            active_id, int(layer_id), changes, operation=operation,
        )
        return {
            "snapshot": sid, "project_id": active_id, "layer_id": int(layer_id),
            "operation_id": result.get("operation_id"), "revision": result.get("revision"),
            "unit": new_unit, "land_unit": new_land, "display_name": display_name,
            "model_template_unit": template_unit, "warnings": warnings,
            "counts": counts, "changes": result.get("changes") or [],
        }

    def _max_int_field_for(self, svc, table: str, field: str) -> int:
        maximum = 0
        for row in svc.resolver._rows(table):
            try:
                maximum = max(maximum, int((row.get("data") or {}).get(field) or 0))
            except (TypeError, ValueError):
                continue
        return maximum

    def table_rows(self, name: str, q: str = "", limit: int = 100, offset: int = 0) -> dict:
        limit = max(1, min(int(limit), 500))
        offset = max(0, int(offset))
        with self._data_view() as view:
            sid, conn, overlay = view["sid"], view["conn"], view["overlay"]
            t = self._require_table(conn, name)
            columns = []
            if t["schema_known"] and t["definition_json"]:
                try:
                    definition = json.loads(t["definition_json"])
                    columns = [c.get("name") for c in definition.get("columns", []) if c.get("name")]
                except Exception:
                    columns = []
            items = []
            if overlay is not None and name in view["touched_tables"]:
                effective_rows, _warnings = overlay.effective_table(name)
                keys = sorted(effective_rows)
                if q:
                    qq = q.casefold()
                    keys = [
                        key for key in keys
                        if qq in key.casefold()
                        or qq in json.dumps(effective_rows[key], ensure_ascii=False).casefold()
                    ]
                total = len(keys)
                layers = self._layers_map(conn)
                for key in keys[offset:offset + limit]:
                    data = effective_rows[key]
                    if not columns:
                        columns = list(data.keys())
                    effective = overlay.effective_row(name, key)
                    source = self._normalize_source(effective.get("source"), layers) or {}
                    items.append({"row_key": key, "data": data, "source": source})
            else:
                where = ["e.table_name=?"]
                params = [name]
                if q:
                    where.append("(e.row_key LIKE ? ESCAPE '\\' OR e.data_json LIKE ? ESCAPE '\\')")
                    params += [_like(q), _like(q)]
                where_sql = " AND ".join(where)
                total = conn.execute(
                    "SELECT COUNT(*) FROM effective_rows e WHERE " + where_sql, params
                ).fetchone()[0]
                rows = conn.execute(
                    """SELECT e.row_key,e.data_json,e.layer_id,e.file_path,e.is_datacore,
                              l.name AS pack_name,l.layer_group,l.kind AS pack_kind
                       FROM effective_rows e LEFT JOIN layers l ON l.id=e.layer_id
                       WHERE """ + where_sql + " ORDER BY e.row_key LIMIT ? OFFSET ?",
                    params + [limit, offset],
                ).fetchall()
                for r in rows:
                    try:
                        data = json.loads(r["data_json"])
                    except Exception:
                        data = {}
                    if not columns:
                        columns = list(data.keys())
                    items.append({
                        "row_key": r["row_key"], "data": data,
                        "source": {
                            "layer_id": r["layer_id"], "pack": r["pack_name"],
                            "layer_group": r["layer_group"], "kind": r["pack_kind"],
                            "file": r["file_path"], "is_datacore": bool(r["is_datacore"]),
                        },
                    })
            return {"snapshot": sid, "table": name, "columns": columns, "total": total, "limit": limit, "offset": offset, "rows": items}

    def table_history(self, name: str, row_key: str) -> dict:
        with self._data_view() as view:
            sid, conn, overlay = view["sid"], view["conn"], view["overlay"]
            self._require_table(conn, name)
            baseline = conn.execute(
                "SELECT data_json,layer_id,file_path,is_datacore FROM effective_rows WHERE table_name=? AND row_key=?",
                (name, row_key),
            ).fetchone()
            layers = self._layers_map(conn)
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
            if overlay is not None and name in view["touched_tables"]:
                effective = overlay.effective_row(name, row_key)
                present = bool(effective.get("present"))
                effective_data = effective.get("data") if present else None
                effective_source = self._normalize_source(effective.get("source"), layers)
                project_changed = (present != (baseline is not None)) or (
                    present and (effective_source or {}).get("kind") == "project"
                )
                current = (
                    {"data": effective_data, "source": effective_source} if present else None
                )
                project_current = (
                    {"present": present, "data": effective_data, "source": effective_source}
                    if project_changed else None
                )
            else:
                current_data = None
                if baseline is not None:
                    try:
                        current_data = json.loads(baseline["data_json"])
                    except Exception:
                        current_data = {}
                current = (
                    {
                        "layer_id": baseline["layer_id"], "file": baseline["file_path"],
                        "is_datacore": bool(baseline["is_datacore"]), "data": current_data,
                    }
                    if baseline is not None else None
                )
                project_current = None
            return {
                "snapshot": sid, "table": name, "row_key": row_key,
                "versions": versions,
                "current": current,
                "project_current": project_current,
            }

    def table_impact(self, name: str, row_key: str, limit: int = 50) -> dict:
        with self._data_view() as view:
            sid, conn, overlay = view["sid"], view["conn"], view["overlay"]
            self._require_table(conn, name)
            layers = self._layers_map(conn)
            if overlay is not None and name in view["touched_tables"]:
                effective = overlay.effective_row(name, row_key)
                if not effective.get("present"):
                    raise KeyError("当前生效数据中不存在这一行：%s / %s" % (name, row_key))
                target_data = effective.get("data") or {}
            else:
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
            effective_tables = {}

            def find_rows(table, conditions):
                if not table or not conditions:
                    return []
                if overlay is not None and table in view["touched_tables"]:
                    rows_map = effective_tables.get(table)
                    if rows_map is None:
                        rows_map, _warnings = overlay.effective_table(table)
                        effective_tables[table] = rows_map
                    found = []
                    for key, data in rows_map.items():
                        if not isinstance(data, dict):
                            continue
                        if all(data.get(column) == value for column, value in conditions):
                            effective = overlay.effective_row(table, key)
                            source = self._normalize_source(effective.get("source"), layers)
                            found.append({"row_key": key, "data": data, "source": source or {}})
                    return found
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

    def column_values(self, name: str, column: str, limit: int = 200) -> dict:
        with self._data_view() as view:
            sid, conn, overlay = view["sid"], view["conn"], view["overlay"]
            t = conn.execute(
                "SELECT name,schema_known,definition_json FROM tables WHERE name=?", (name,)
            ).fetchone()
            if t is None:
                curated = self.dictionary.load_curated(name)
                entry = (curated.get("columns") or {}).get(column) or {}
                fallback = []
                for item in entry.get("values") or []:
                    if not isinstance(item, dict):
                        continue
                    value = key_text(item.get("value")) if item.get("value") is not None else ""
                    label = ((item.get("zh") or {}).get("text") or "").strip()
                    fallback.append({"value": value, "label": label or value, "count": 0})
                if fallback:
                    return {
                        "snapshot": sid, "table": name, "column": column,
                        "field_type": "", "values": fallback, "source": "dictionary",
                    }
                raise KeyError("表不存在：%s" % name)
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
            limit = max(1, min(int(limit), 2000))
            counts = {}
            if overlay is not None and name in view["touched_tables"]:
                effective_rows, _warnings = overlay.effective_table(name)
                for data in effective_rows.values():
                    v = data.get(column)
                    if v is None:
                        continue
                    counts[v] = counts.get(v, 0) + 1
            else:
                path = _json_path_for(column)
                for r in conn.execute(
                    "SELECT json_extract(data_json,?) AS v, COUNT(*) AS n FROM effective_rows "
                    "WHERE table_name=? AND json_extract(data_json,?) IS NOT NULL GROUP BY v",
                    (path, name, path),
                ):
                    counts[r["v"]] = r["n"]
            ordered = sorted(counts.items(), key=lambda item: (-int(item[1]), key_text(item[0])))[:limit]
            curated = self.dictionary.load_curated(name)
            value_labels = {}
            for item in ((curated.get("columns") or {}).get(column) or {}).get("values") or []:
                if not isinstance(item, dict):
                    continue
                zh = ((item.get("zh") or {}).get("text") or "").strip()
                if item.get("value") is not None and zh:
                    value_labels[str(item.get("value"))] = zh
            from .business import BusinessObjectStore, BusinessResolver
            labeler = BusinessResolver(conn, overlay=overlay)
            labeler.objects = BusinessObjectStore().objects()
            values = []
            for v, count in ordered:
                if field_type == "Boolean":
                    text = "true" if v in (1, True, "true", "True") else "false"
                else:
                    text = key_text(v)
                label = ""
                try:
                    label = labeler._reference_label(name, column, v)
                except Exception:
                    label = ""
                if not label:
                    label = value_labels.get(text, "")
                values.append({
                    "value": text, "label": label or text, "count": count,
                })
            return {"snapshot": sid, "table": name, "column": column, "field_type": field_type, "values": values}

    # ---------- loc ----------

    def _effective_loc_rows(self, conn, overlay) -> dict:
        layers = self._layers_map(conn)
        out = {}
        for r in conn.execute(
            "SELECT e.key,e.text,e.layer_id,e.file_path,l.name AS pack_name,"
            "l.layer_group,l.kind AS pack_kind "
            "FROM loc_effective e LEFT JOIN layers l ON l.id=e.layer_id"
        ):
            out[r["key"]] = {
                "key": r["key"], "text": r["text"],
                "source": {
                    "layer_id": r["layer_id"], "pack": r["pack_name"],
                    "layer_group": r["layer_group"], "kind": r["pack_kind"], "file": r["file_path"],
                },
            }
        for key in overlay.touched_loc_keys():
            effective = overlay.effective_loc(key)
            if not effective.get("present"):
                out.pop(key, None)
            else:
                out[key] = {
                    "key": key, "text": effective.get("text"),
                    "source": self._normalize_source(effective.get("source"), layers),
                }
        return out

    def loc_list(self, q: str = "", limit: int = 100, offset: int = 0, key_exact: str | None = None) -> dict:
        limit = max(1, min(int(limit), 500))
        offset = max(0, int(offset))
        if not self._open_project_id() and not self.registry.active_id():
            return {
                "snapshot": None, "total": 0, "items": [], "limit": limit, "offset": offset,
                "coverage": None,
            }
        with self._data_view() as view:
            sid, conn, overlay = view["sid"], view["conn"], view["overlay"]
            if overlay is not None and view["touched_loc_keys"]:
                effective = self._effective_loc_rows(conn, overlay)
                keys = sorted(effective)
                if key_exact is not None:
                    keys = [key for key in keys if key == key_exact]
                elif q:
                    qq = q.casefold()
                    keys = [
                        key for key in keys
                        if qq in key.casefold() or qq in (effective[key].get("text") or "").casefold()
                    ]
                total = len(keys)
                items = [{
                    "key": key, "text": effective[key]["text"], "source": effective[key]["source"],
                } for key in keys[offset:offset + limit]]
                return {"snapshot": sid, "total": total, "limit": limit, "offset": offset, "items": items}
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

    def loc_history(self, key: str) -> dict:
        with self._data_view() as view:
            sid, conn, overlay = view["sid"], view["conn"], view["overlay"]
            versions = []
            for r in conn.execute(
                """SELECT v.id,v.text,v.layer_id,v.file_path,l.name AS pack_name,
                          l.layer_group,l.kind AS pack_kind
                   FROM loc_versions v LEFT JOIN layers l ON l.id=v.layer_id
                   WHERE v.key=? ORDER BY v.id""", (key,)
            ):
                versions.append(dict(r))
            baseline = conn.execute("SELECT text FROM loc_effective WHERE key=?", (key,)).fetchone()
            if overlay is not None:
                effective = overlay.effective_loc(key)
                present = bool(effective.get("present"))
                effective_text = effective.get("text") if present else None
                effective_source = self._normalize_source(effective.get("source"), self._layers_map(conn))
                project_changed = (present != (baseline is not None)) or (
                    present and (effective_source or {}).get("kind") == "project"
                )
                current = {"text": effective_text, "source": effective_source} if present else None
                project_current = (
                    {"present": present, "text": effective_text, "source": effective_source}
                    if project_changed else None
                )
            else:
                current = {"text": baseline["text"]} if baseline is not None else None
                project_current = None
            return {
                "snapshot": sid, "key": key, "versions": versions,
                "current": current, "project_current": project_current,
            }

    # ---------- 模型资源 ----------

    @staticmethod
    def _model_decode_text(content: bytes) -> tuple[str, str]:
        for encoding in ("utf-8-sig", "utf-16", "gb18030"):
            try:
                return content.decode(encoding), encoding
            except UnicodeDecodeError:
                continue
        return content.decode("latin-1"), "latin-1"

    def _model_bindings(self) -> dict:
        return model_tools.load_model_bindings(cfgmod.WORKBENCH_DIR)

    def _view_table_rows(self, view, table: str) -> dict:
        """当前快照/工程视角下某张表的有效行（row_key -> data）。"""
        overlay = view.get("overlay")
        try:
            if overlay is not None:
                rows, _warnings = overlay.effective_table(table)
                return rows
            conn = view["conn"]
            rows = {}
            for record in conn.execute(
                "SELECT row_key,data_json FROM effective_rows WHERE table_name=?", (table,)
            ):
                try:
                    rows[str(record["row_key"])] = json.loads(record["data_json"])
                except Exception:
                    rows[str(record["row_key"])] = {}
            return rows
        except Exception:
            return {}

    def _view_row(self, view, table: str, row_key: str) -> dict:
        overlay = view.get("overlay")
        try:
            if overlay is not None:
                return overlay.effective_row(table, str(row_key))
            conn = view["conn"]
            record = conn.execute(
                "SELECT data_json,layer_id,file_path,is_datacore FROM effective_rows "
                "WHERE table_name=? AND row_key=?", (table, str(row_key))
            ).fetchone()
            if not record:
                return {"present": False, "data": None, "source": None}
            try:
                data = json.loads(record["data_json"])
            except Exception:
                data = {}
            layer = conn.execute(
                "SELECT id,name,layer_group,kind FROM layers WHERE id=?", (record["layer_id"],)
            ).fetchone()
            source = {
                "layer_id": record["layer_id"],
                "pack": layer["name"] if layer else "",
                "pack_kind": layer["kind"] if layer else "",
                "layer_group": layer["layer_group"] if layer else "",
                "kind": "base",
                "file": record["file_path"],
                "is_datacore": bool(record["is_datacore"]),
            }
            return {"present": True, "data": data, "source": source}
        except Exception:
            return {"present": False, "data": None, "source": None}

    def _view_resource_entries(self, view) -> dict:
        entries = {}
        for key, record in self.resources.base_files(view["sid"]).items():
            entries[key] = {
                "path": record["path"], "size": record["size"],
                "source": self._base_resource_source(record), "operation": None,
            }
        overlay = view.get("overlay")
        if overlay is not None:
            for change in overlay.effective_file_changes(include_deleted=True):
                key = model_tools.norm_path(change.get("path"))
                if change.get("operation") == "delete":
                    entries.pop(key, None)
                else:
                    entries[key] = {
                        "path": change.get("path"), "size": change.get("size") or 0,
                        "source": change.get("source"), "operation": change.get("operation"),
                    }
        return entries

    def _view_resource_content(self, view, path: str):
        key = model_tools.norm_path(path)
        overlay = view.get("overlay")
        change = None
        if overlay is not None:
            final = {
                model_tools.norm_path(ch.get("path")): ch
                for ch in overlay.effective_file_changes(include_deleted=True)
            }
            change = final.get(key)
            if change and change.get("operation") != "delete":
                content = overlay.effective_file_content(change.get("path"))
                if content is not None:
                    return content, change.get("source"), change
            if change and change.get("operation") == "delete":
                return None, change.get("source"), change
        record = self.resources.base_file(view["sid"], key)
        if record:
            return (
                self.resources.read_base_file(view["sid"], key),
                self._base_resource_source(record), None,
            )
        return None, None, change

    def _model_vmd_info_from_content(self, path: str, content: bytes | None) -> dict | None:
        if content is None:
            return None
        text, _encoding = self._model_decode_text(content)
        root, error = model_tools.parse_vmd_text(text)
        if error:
            return None
        refs = []
        for ref in root.iter("VARIANT_MESH_REFERENCE"):
            target = model_tools.norm_path(ref.get("definition"))
            if target and target not in refs:
                refs.append(target)
        rigid_refs = []
        for node in root.iter():
            if not isinstance(node.tag, str) or node.tag.upper() != "VARIANT_MESH":
                continue
            for attr in ("model", "imposter_model"):
                target = model_tools.norm_path(node.get(attr))
                if target.endswith(model_tools.RIGID_EXT) and target not in rigid_refs:
                    rigid_refs.append(target)
        kind = model_tools.model_asset_kind(path)
        return {
            "kind": kind,
            "variant": model_tools.variant_name_from_vmd_path(path) if kind == "variant" else "",
            "signature": model_tools.vmd_signature_root(root),
            "refs": refs,
            "rigid_refs": rigid_refs,
        }

    def _model_vmd_base_index(self, view) -> dict:
        snapshot = str(view.get("sid") or "")
        key = ("vmd-base", snapshot)
        with self._model_cache_lock:
            cached = self._model_index_cache.get(key)
            if cached is not None:
                return cached
        files = {}
        for path_key, record in self.resources.base_files(snapshot).items():
            path = model_tools.norm_path(record.get("path"))
            if not path.endswith(model_tools.VMD_EXT):
                continue
            try:
                content = self.resources.read_base_file(snapshot, path)
            except Exception:
                content = None
            info = self._model_vmd_info_from_content(path, content)
            if info is not None:
                files[path] = info
        with self._model_cache_lock:
            self._model_index_cache[key] = files
        return files

    def _model_vmd_index(self, view) -> dict:
        snapshot = str(view.get("sid") or "")
        project_id = str(view.get("project_id") or "")
        revision = str((view.get("meta") or {}).get("revision") or "")
        cache_key = ("vmd-current", snapshot, project_id, revision)
        with self._model_cache_lock:
            cached = self._model_index_cache.get(cache_key)
            if cached is not None:
                return cached
        files = {
            path: dict(info) for path, info in self._model_vmd_base_index(view).items()
        }
        overlay = view.get("overlay")
        if overlay is not None:
            for change in overlay.effective_file_changes(include_deleted=True):
                path = model_tools.norm_path(change.get("path"))
                if not path.endswith(model_tools.VMD_EXT):
                    continue
                if change.get("operation") == "delete":
                    files.pop(path, None)
                    continue
                content = overlay.effective_file_content(change.get("path"))
                info = self._model_vmd_info_from_content(path, content)
                if info is None:
                    files.pop(path, None)
                else:
                    files[path] = info
        signatures = {}
        parents = {}
        rigid_parents = {}
        for path, info in files.items():
            if info.get("kind") == "variant":
                signatures.setdefault(info.get("signature") or "", []).append({
                    "variant": info.get("variant") or "",
                    "path": path,
                })
            for target in info.get("refs") or []:
                bucket = parents.setdefault(target, [])
                if path not in bucket:
                    bucket.append(path)
            for target in info.get("rigid_refs") or []:
                bucket = rigid_parents.setdefault(target, [])
                if path not in bucket:
                    bucket.append(path)
        index = {
            "files": files, "signatures": signatures, "parents": parents,
            "rigid_parents": rigid_parents,
        }
        with self._model_cache_lock:
            self._model_index_cache[cache_key] = index
            if len(self._model_index_cache) > 24:
                for old_key in list(self._model_index_cache.keys())[:8]:
                    self._model_index_cache.pop(old_key, None)
        return index

    def _model_asset_entries(self, view) -> list[dict]:
        entries = []
        for key, item in self._view_resource_entries(view).items():
            path = item.get("path") or ""
            kind = model_tools.model_asset_kind(path)
            if not kind:
                continue
            variant = model_tools.variant_name_from_vmd_path(path) if kind == "variant" else ""
            entries.append({
                "path": path,
                "name": variant or model_tools.component_name(path),
                "kind": kind,
                "variant": variant,
                "size": item.get("size") or 0,
                "source": item.get("source"),
                "operation": item.get("operation"),
            })
        rank = {"variant": 0, "component": 1, "rigid": 2}
        entries.sort(key=lambda item: (
            rank.get(item.get("kind"), 9), str(item.get("path") or "").casefold()
        ))
        return entries

    def model_asset_list(self, q: str = "", kind: str = "", limit: int = 100,
                         offset: int = 0) -> dict:
        limit = max(1, min(int(limit or 100), 200))
        offset = max(0, int(offset or 0))
        q_lower = str(q or "").strip().casefold()
        kind = str(kind or "").strip().lower()
        with self._data_view() as view:
            entries = self._model_asset_entries(view)
            counts = {}
            filtered = []
            for entry in entries:
                counts[entry["kind"]] = counts.get(entry["kind"], 0) + 1
                if kind and kind != "all" and entry["kind"] != kind:
                    continue
                if q_lower and q_lower not in str(entry.get("path") or "").casefold():
                    continue
                filtered.append(entry)
            total = len(filtered)
            return {
                "snapshot": view["sid"], "project_id": view.get("project_id"),
                "total": total, "limit": limit, "offset": offset,
                "kind_counts": counts, "items": filtered[offset:offset + limit],
            }

    def _model_unit_object_key(self, view, unit_key: str) -> str:
        rows = self._view_table_rows(view, "main_units")
        for row_key, data in rows.items():
            if str(data.get("unit") or "") == str(unit_key) or str(data.get("land_unit") or "") == str(unit_key):
                return str(data.get("unit") or row_key)
        return ""

    def _model_db_references(self, view, variant: str, limit: int | None = 500) -> dict:
        variant = str(variant or "")
        if not variant:
            return {"items": [], "total": 0, "truncated": False}
        relation_rows = []
        try:
            relation_rows = list(view["conn"].execute(
                "SELECT from_table,from_column FROM relations "
                "WHERE to_table='variants' AND to_column='variant_name' AND source='rpfm_schema'"
            ))
        except Exception:
            relation_rows = []
        pairs = [(str(r["from_table"]), str(r["from_column"])) for r in relation_rows]
        if ("unit_variants_ships", "variant") not in pairs:
            pairs.append(("unit_variants_ships", "variant"))
        items = []
        total = 0
        for table, column in pairs:
            rows = self._view_table_rows(view, table)
            for row_key, data in rows.items():
                if str(data.get(column) or "") != variant:
                    continue
                total += 1
                if limit is not None and len(items) >= limit:
                    continue
                object_type = ""
                object_key = ""
                label = row_key
                if table == "unit_variants":
                    object_type = "units"
                    object_key = self._model_unit_object_key(view, str(data.get("unit") or ""))
                    label = "兵种 %s / 派系 %s" % (data.get("unit") or "", data.get("faction") or "—")
                elif table == "unit_variants_ships":
                    object_type = "naval_units"
                    object_key = str(data.get("unit") or "")
                    label = "海军单位 %s / 派系 %s" % (data.get("unit") or "", data.get("faction") or "—")
                elif table == "mounts":
                    object_type = "mounts"
                    object_key = row_key
                    label = "坐骑 %s" % row_key
                items.append({
                    "table": table, "column": column, "row_key": row_key,
                    "object_type": object_type, "object_key": object_key,
                    "label": label, "faction": data.get("faction") or "",
                })
        return {"items": items, "total": total, "truncated": total > len(items)}

    def _model_asset_detail(self, view, path: str, include_raw: bool = True) -> dict:
        key = model_tools.norm_path(path)
        content, source, change = self._view_resource_content(view, key)
        kind = model_tools.model_asset_kind(key)
        base = {
            "path": key, "kind": kind, "source": source,
            "operation": change.get("operation") if change else None,
            "size": len(content) if content is not None else 0,
            "exists": content is not None,
        }
        if kind in ("variant", "component") and content is not None:
            text, encoding = self._model_decode_text(content)
            classifier = self._model_weapon_classifier(view)
            analysis = self._model_analyze_vmd(text, classifier, include_raw=include_raw)
            base.update(analysis)
            base.update({
                "name": model_tools.variant_name_from_vmd_path(key) if kind == "variant" else model_tools.component_name(key),
                "variant": model_tools.variant_name_from_vmd_path(key) if kind == "variant" else "",
                "encoding": encoding,
            })
            index = self._model_vmd_index(view)
            base["parents"] = index.get("parents", {}).get(key, [])
            if kind == "variant":
                base["used_by"] = self._model_db_references(view, base.get("variant") or "")
            else:
                base["used_by"] = {"items": [], "total": 0, "truncated": False}
        elif kind == "rigid" and content is not None:
            base["name"] = model_tools.component_name(key)
            base["raw_xml"] = ""
            base["slots"] = []
            base["weapons"] = []
            base["weapon_types"] = []
            base["weapon_summary"] = []
            base["parents"] = self._model_vmd_index(view).get("rigid_parents", {}).get(key, [])
            base["used_by"] = {"items": [], "total": 0, "truncated": False}
        else:
            base["name"] = model_tools.component_name(key)
            base["slots"] = []
            base["weapons"] = []
            base["weapon_types"] = []
            base["weapon_summary"] = []
        return base

    def model_asset_detail(self, path: str) -> dict:
        with self._data_view() as view:
            data = self._model_asset_detail(view, path, include_raw=True)
            data["snapshot"] = view["sid"]
            data["project_id"] = view.get("project_id")
            return data

    def model_component_options(self, slot: str = "", kind: str = "", current: str = "",
                                q: str = "", limit: int = 200, show_all: bool = False) -> dict:
        limit = max(1, min(int(limit or 200), 500))
        q_lower = str(q or "").strip().casefold()
        kind = str(kind or "").strip().lower()
        if kind not in ("vmd", "rigid"):
            kind = "vmd"
        current_path = model_tools.norm_path(current)
        folder = ""
        if current_path:
            folder = current_path.rsplit("/", 1)[0] + "/" if "/" in current_path else ""
        with self._data_view() as view:
            if kind == "rigid":
                entries = [e for e in self._model_asset_entries(view) if e["kind"] == "rigid"]
            else:
                entries = [e for e in self._model_asset_entries(view) if e["kind"] == "component"]
            if folder and not show_all:
                entries = [e for e in entries if str(e.get("path") or "").startswith(folder)]
            if q_lower:
                entries = [e for e in entries if q_lower in str(e.get("path") or "").casefold()]
            total = len(entries)
            entries = entries[:limit]
            if kind == "vmd":
                classifier = self._model_weapon_classifier(view)
                for entry in entries:
                    entry["weapon"] = classifier.classify(entry.get("name") or "")
            return {
                "snapshot": view["sid"], "project_id": view.get("project_id"),
                "folder": folder, "show_all": bool(show_all), "kind": kind,
                "total": total, "limit": limit, "name": slot, "items": entries,
                "current": current_path,
            }

    def _model_collect_rigid_models(self, view, path: str, visited: set[str] | None = None,
                                    limit: int = 100) -> list[str]:
        key = model_tools.norm_path(path)
        visited = visited if isinstance(visited, set) else set()
        if not key or key in visited:
            return []
        visited.add(key)
        if key.endswith(model_tools.RIGID_EXT):
            return [key]
        if not key.endswith(model_tools.VMD_EXT):
            return []
        content, _source, _change = self._view_resource_content(view, key)
        if content is None:
            return []
        text, _encoding = self._model_decode_text(content)
        root, error = model_tools.parse_vmd_text(text)
        if error:
            return []
        found = []
        for node in root.iter():
            if not isinstance(node.tag, str):
                continue
            tag = node.tag.upper()
            if tag == "VARIANT_MESH":
                model = model_tools.norm_path(node.get("model"))
                if model.endswith(model_tools.RIGID_EXT) and model not in found:
                    found.append(model)
                    if len(found) >= limit:
                        break
            elif tag == "VARIANT_MESH_REFERENCE":
                child = model_tools.norm_path(node.get("definition"))
                if child.endswith(model_tools.VMD_EXT):
                    for model in self._model_collect_rigid_models(view, child, visited, limit):
                        if model not in found:
                            found.append(model)
                        if len(found) >= limit:
                            break
                    if len(found) >= limit:
                        break
        return found

    def _model_export_gltf(self, rigid_path: str, pack_path: str = "",
                           official: bool = False) -> dict:
        preview_dir = cfgmod.CACHE_DIR / "model_preview"
        preview_dir.mkdir(parents=True, exist_ok=True)
        temp_path = preview_dir / ("export_" + os.urandom(8).hex() + ".gltf")
        raw_result = None
        with self.rpfm.op_lock:
            self.rpfm.ensure_running()
            session = self.rpfm.session()
            ok, status = session.call_tool("session_status", {}, timeout=60)
            if not ok:
                raise RpfmError("RPFM session_status 失败：%s" % status)
            game = str((status or {}).get("game") or "")
            if game != "attila":
                ok, result = session.call_tool("set_game", {"game": "attila"}, timeout=900)
                if not ok:
                    raise RpfmError("RPFM set_game attila 失败：%s" % result)
            pack_key = ""
            try:
                if official or not pack_path:
                    source = "game_files"
                else:
                    ok, opened = session.call_tool("open_pack", {"paths": [str(pack_path)]}, timeout=900)
                    if not ok:
                        raise RpfmError("RPFM 打开 pack 失败：%s" % opened)
                    pack_key = str((opened or {}).get("key") or "")
                    if not pack_key:
                        raise RpfmError("RPFM open_pack 没有返回 pack key")
                    source = {"pack": pack_key}
                ok, result = session.call_tool("export_gltf", {
                    "file": {"source": source, "path": rigid_path},
                    "destination": str(temp_path),
                }, timeout=900)
                if not ok:
                    raise RpfmError("RPFM export_gltf 失败：%s" % result)
                # RPFM export_gltf currently mis-maps Attila vertex attributes:
                # UVs receive normals, NORMAL receives a tangent, etc.  Read the
                # decoded RigidModel and repair the generated glTF from it.
                ok, raw_result = session.call_tool("read_file", {
                    "file": {"source": source, "path": rigid_path},
                    "format": "decoded",
                }, timeout=900)
                if not ok:
                    raw_result = None
            finally:
                if pack_key:
                    try:
                        session.call_tool("close_pack", {"pack": pack_key}, timeout=120)
                    except Exception:
                        pass
        try:
            if not temp_path.is_file():
                raise RpfmError("RPFM 没有生成 glTF 文件：%s" % temp_path)
            gltf = json.loads(temp_path.read_text(encoding="utf-8"))
        except RpfmError:
            raise
        except Exception as exc:
            raise RpfmError("读取 glTF 输出失败：%s" % exc)
        finally:
            try:
                temp_path.unlink()
            except Exception:
                pass
        if raw_result is not None:
            rigid = model_gltf_fix.extract_rigid(raw_result)
            if rigid is not None:
                try:
                    stats = model_gltf_fix.fix_gltf_attributes(gltf, rigid)
                    gltf.setdefault("extras", {})["wbAttributeFix"] = stats
                    gltf.setdefault("extras", {})["wbAttachmentPoints"] = (
                        model_gltf_fix.extract_attachment_points(rigid)
                    )
                except Exception:
                    gltf.setdefault("extras", {})["wbAttributeFix"] = {
                        "patched": 0, "skipped": 0,
                    }
        return gltf

    def _model_rigid_skin_data(self, rigid_path: str, pack_path: str = "",
                               official: bool = False) -> dict | None:
        """读取 RigidModel 的 LOD0 顶点骨骼索引/权重，供单位卡静态摆姿使用。"""
        cache_key = model_tools.sha256_text("|".join([
            "v3", pack_path, rigid_path, "official" if official else "pack",
        ]))
        cache_dir = cfgmod.CACHE_DIR / "model_skin"
        cache_dir.mkdir(parents=True, exist_ok=True)
        cache_file = cache_dir / (cache_key + ".json")
        if cache_file.is_file():
            try:
                return json.loads(cache_file.read_text(encoding="utf-8"))
            except Exception:
                pass
        pack_key = ""
        try:
            with self.rpfm.op_lock:
                self.rpfm.ensure_running()
                session = self.rpfm.session()
                ok, status = session.call_tool("session_status", {}, timeout=60)
                if not ok:
                    raise RpfmError("RPFM session_status 失败：%s" % status)
                game = str((status or {}).get("game") or "")
                if game != "attila":
                    ok, result = session.call_tool("set_game", {"game": "attila"}, timeout=900)
                    if not ok:
                        raise RpfmError("RPFM set_game attila 失败：%s" % result)
                if official or not pack_path:
                    source = "game_files"
                else:
                    ok, opened = session.call_tool("open_pack", {"paths": [str(pack_path)]}, timeout=900)
                    if not ok:
                        raise RpfmError("RPFM 打开 pack 失败：%s" % opened)
                    pack_key = str((opened or {}).get("key") or "")
                    if not pack_key:
                        raise RpfmError("RPFM open_pack 没有返回 pack key")
                    source = {"pack": pack_key}
                ok, result = session.call_tool("read_file", {
                    "file": {"source": source, "path": rigid_path},
                    "format": "decoded",
                }, timeout=900)
                if not ok:
                    raise RpfmError("RPFM read_file decoded 失败：%s" % result)
        finally:
            if pack_key:
                try:
                    session.call_tool("close_pack", {"pack": pack_key}, timeout=120)
                except Exception:
                    pass
        contents = result.get("contents") if isinstance(result, dict) else None
        data = contents.get("data") if isinstance(contents, dict) else None
        if isinstance(data, str):
            try:
                data = json.loads(data)
            except Exception:
                data = None
        rigid = data.get("RigidModel") if isinstance(data, dict) else None
        if not isinstance(rigid, dict):
            return None
        lods = rigid.get("lods") or []
        if not lods:
            return None
        blocks = []
        for mesh_block in (lods[0].get("mesh_blocks") or []):
            vertices = (mesh_block.get("mesh") or {}).get("vertices") or []
            material = mesh_block.get("material") or {}
            joints = []
            weights = []
            for vertex in vertices:
                indices = list(vertex.get("bone_indices") or [0, 0, 0, 0])
                values = list(vertex.get("weights") or [1.0, 0.0, 0.0, 0.0])
                indices = (indices + [0, 0, 0, 0])[:4]
                values = (values + [0.0, 0.0, 0.0, 0.0])[:4]
                joints.extend(int(item) for item in indices)
                weights.extend(float(item) for item in values)
            blocks.append({
                "vertex_count": len(vertices),
                "joints": joints,
                "weights": weights,
                "material_name": str(material.get("name") or ""),
                "texture_types": [
                    str(item.get("tex_type") or "")
                    for item in (material.get("textures") or [])
                ],
                "textures": [
                    {
                        "tex_type": str(item.get("tex_type") or ""),
                        "path": str(item.get("path") or ""),
                    }
                    for item in (material.get("textures") or [])
                ],
            })
        result_data = {
            "path": rigid_path,
            "lod_count": len(lods),
            "lod0_mesh_count": len(blocks),
            "mesh_blocks": blocks,
        }
        try:
            cache_file.write_text(json.dumps(result_data, ensure_ascii=False), encoding="utf-8")
        except Exception:
            pass
        return result_data

    def model_preview(self, path: str, kind: str = "",
                      include_skin: bool = False) -> dict:
        key = model_tools.norm_path(path)
        kind = str(kind or "").strip().lower()
        if not key:
            raise ValueError("缺少模型路径")
        with self._data_view() as view:
            rigid_paths = self._model_collect_rigid_models(view, key)
            if not rigid_paths:
                raise ValueError("当前模型没有找到可预览的 RigidModel")
            rigid_path = rigid_paths[0]
            overlay = view.get("overlay")
            if overlay is not None:
                changes = {
                    model_tools.norm_path(change.get("path")): change
                    for change in overlay.effective_file_changes(include_deleted=True)
                }
                change = changes.get(rigid_path)
                if change:
                    raise ValueError("当前工程新增或修改的 RigidModel 暂不支持部件级 3D 预览；请先导出工程")
            record = self.resources.base_file(view["sid"], rigid_path)
            if not record:
                raise ValueError("RigidModel 不在当前快照/加载层中：%s" % rigid_path)
            layer = record.get("layer") or {}
            layer_kind = str(layer.get("kind") or "").lower()
            layer_group = str(layer.get("layer_group") or "").lower()
            official = layer_kind == "official" or layer_group == "official"
            pack_path = str(record.get("pack_path") or "")
            skin_data = None
            if include_skin:
                try:
                    skin_data = self._model_rigid_skin_data(rigid_path, pack_path=pack_path, official=official)
                except Exception:
                    skin_data = None
            cache_key = model_tools.sha256_text("|".join([
                "gltf_attr_fix_2",
                str(view["sid"]), pack_path, rigid_path, str(record.get("size") or 0),
            ]))
            cache_dir = cfgmod.CACHE_DIR / "model_preview"
            cache_dir.mkdir(parents=True, exist_ok=True)
            cache_file = cache_dir / (cache_key + ".json")
            if cache_file.is_file():
                try:
                    gltf = json.loads(cache_file.read_text(encoding="utf-8"))
                except Exception:
                    gltf = None
                if gltf is not None:
                    result = {
                        "path": key, "kind": kind, "rigid_path": rigid_path,
                        "rigid_count": len(rigid_paths), "gltf": gltf,
                        "snapshot": view["sid"], "project_id": view.get("project_id"),
                        "cached": True,
                        "attachments": (
                            (gltf.get("extras") or {}).get("wbAttachmentPoints") or []
                        ),
                    }
                    if skin_data is not None:
                        result["skin"] = skin_data
                    return result
            gltf = self._model_export_gltf(rigid_path, pack_path=pack_path, official=official)
            gltf = model_preview_tools.convert_dds_images(gltf)
            try:
                cache_file.write_text(json.dumps(gltf, ensure_ascii=False), encoding="utf-8")
            except Exception:
                pass
            result = {
                "path": key, "kind": kind, "rigid_path": rigid_path,
                "rigid_count": len(rigid_paths), "gltf": gltf,
                "snapshot": view["sid"], "project_id": view.get("project_id"),
                "cached": False,
                "attachments": (
                    (gltf.get("extras") or {}).get("wbAttachmentPoints") or []
                ),
            }
            if skin_data is not None:
                result["skin"] = skin_data
            return result

    # ---------- 动作表 ----------

    def _animation_tables_in_view(self, view):
        content, source, change = self._view_resource_content(view, ANIMATION_TABLES_PATH)
        if content is None:
            raise ValueError("当前快照/工程缺少动作表文件：%s" % ANIMATION_TABLES_PATH)
        try:
            text = content.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = content.decode("utf-8", errors="replace")
        tables = action_tools.parse_animation_tables(text)
        if not tables:
            raise ValueError("动作表文件没有解析到 animation_table：%s" % ANIMATION_TABLES_PATH)
        return tables, source, change

    def _animation_tables_payload(self, view, q: str = ""):
        tables, source, change = self._animation_tables_in_view(view)
        land_rows = self._view_table_rows(view, "land_units")
        main_rows = self._view_table_rows(view, "main_units")
        usage = action_tools.group_usage(land_rows, main_rows)
        query = str(q or "").strip().casefold()
        items = []
        for table in tables:
            name = str(table.get("name") or "")
            fragments = table.get("fragments") or []
            units = usage.get(name, [])
            unit_keys = []
            for unit in units:
                unit_keys.append(str(unit.get("land_unit") or ""))
                if unit.get("unit_key"):
                    unit_keys.append(str(unit.get("unit_key") or ""))
            haystack = " ".join([
                name, str(table.get("skeleton_type") or ""),
                str(table.get("skeleton_type_cinematic") or ""),
                str(table.get("mount_table") or ""),
                " ".join(str(fragment) for fragment in fragments),
                " ".join(unit_keys),
            ]).casefold()
            if query and query not in haystack:
                continue
            items.append({
                "name": name,
                "skeleton_type": str(table.get("skeleton_type") or ""),
                "skeleton_type_cinematic": str(table.get("skeleton_type_cinematic") or ""),
                "mount_table": str(table.get("mount_table") or ""),
                "fragments": [str(fragment) for fragment in fragments],
                "fragment_count": len(fragments),
                "fragment_tags": action_tools.fragment_tags(fragments),
                "unit_count": len(units),
            })
        items.sort(key=lambda item: (-int(item.get("unit_count") or 0), item.get("name") or ""))
        return {
            "path": ANIMATION_TABLES_PATH,
            "source": source,
            "operation": change.get("operation") if isinstance(change, dict) else None,
            "items": items,
        }

    def action_list(self, q: str = "", limit: int = 100, offset: int = 0) -> dict:
        limit = max(1, min(int(limit or 100), 500))
        offset = max(0, int(offset or 0))
        with self._data_view() as view:
            payload = self._animation_tables_payload(view, q)
            snapshot = view.get("sid")
            project_id = view.get("project_id")
        items = payload.pop("items")
        total = len(items)
        payload.update({
            "snapshot": snapshot, "project_id": project_id,
            "total": total, "limit": limit, "offset": offset,
            "items": items[offset:offset + limit],
        })
        return payload

    def action_detail(self, name: str) -> dict:
        name = str(name or "").strip()
        if not name:
            raise ValueError("缺少动作 key")
        with self._data_view() as view:
            tables, source, change = self._animation_tables_in_view(view)
            table = next((
                item for item in tables
                if str(item.get("name") or "").casefold() == name.casefold()
            ), None)
            if table is None:
                raise ValueError("动作表不存在：%s" % name)
            land_rows = self._view_table_rows(view, "land_units")
            main_rows = self._view_table_rows(view, "main_units")
            usage = action_tools.group_usage(land_rows, main_rows)
            classifier = self._model_weapon_classifier(view)
            fragments = [str(fragment) for fragment in (table.get("fragments") or [])]
            units = []
            for unit in usage.get(str(table.get("name") or ""), []):
                melee_key = str(unit.get("primary_melee_weapon") or "")
                missile_key = str(unit.get("primary_missile_weapon") or "")
                melee = classifier.classify_weapon_key(melee_key) if melee_key else {}
                missile = classifier.classify_weapon_key(missile_key) if missile_key else {}
                units.append({
                    **unit,
                    "melee_type_key": melee.get("type_key") or "",
                    "melee_type_label": melee.get("type_label") or "",
                    "missile_type_key": missile.get("type_key") or "",
                    "missile_type_label": missile.get("type_label") or "",
                })
            units.sort(key=lambda item: (
                str(item.get("unit_key") or item.get("land_unit") or "").casefold(),
                str(item.get("land_unit") or "").casefold(),
            ))
            return {
                "snapshot": view.get("sid"),
                "project_id": view.get("project_id"),
                "path": ANIMATION_TABLES_PATH,
                "name": str(table.get("name") or ""),
                "skeleton_type": str(table.get("skeleton_type") or ""),
                "skeleton_type_cinematic": str(table.get("skeleton_type_cinematic") or ""),
                "mount_table": str(table.get("mount_table") or ""),
                "fragments": fragments,
                "fragment_count": len(fragments),
                "fragment_tags": action_tools.fragment_tags(fragments),
                "units": units,
                "unit_count": len(units),
                "source": source,
                "operation": change.get("operation") if isinstance(change, dict) else None,
            }

    def _action_mount_type(self, view, mount_key: str) -> str:
        mount_key = str(mount_key or "").strip()
        if not mount_key:
            return ""
        rows = self._view_table_rows(view, "mounts")
        row = rows.get(mount_key) or {}
        text = " ".join([
            mount_key, str(row.get("animation") or ""),
            str(row.get("entity") or ""), str(row.get("variant") or ""),
        ]).casefold()
        for mount_type in ("elephant", "camel", "horse"):
            if mount_type in text:
                return mount_type
        return ""

    def _action_unit_context(self, view, land_unit: str) -> dict:
        land_unit = str(land_unit or "").strip()
        if not land_unit:
            raise ValueError("缺少 land_unit")
        row = self._view_row(view, "land_units", land_unit)
        if not row.get("present"):
            raise ValueError("陆地单位不存在：%s" % land_unit)
        data = row.get("data") or {}
        tables, source, change = self._animation_tables_in_view(view)
        current_animation = str(data.get("man_animation") or "")
        table = next((
            item for item in tables
            if str(item.get("name") or "").casefold() == current_animation.casefold()
        ), None)
        fragments = [str(fragment) for fragment in ((table or {}).get("fragments") or [])]
        mount_key = str(data.get("mount") or "")
        mount_type = self._action_mount_type(view, mount_key)
        if mount_key and not mount_type:
            mount_type = action_tools.mount_type_from_fragments(fragments)
        mount_table = str((table or {}).get("mount_table") or "")
        if mount_key and not mount_table:
            mount_row = self._view_table_rows(view, "mounts").get(mount_key) or {}
            mount_table = str(mount_row.get("animation") or "")
        main_rows = self._view_table_rows(view, "main_units")
        unit_keys = sorted(
            str(unit_key) for unit_key, main in main_rows.items()
            if str(main.get("land_unit") or "") == land_unit
        )
        return {
            "land_unit": land_unit,
            "current_animation": current_animation,
            "fragments": fragments,
            "fragment_tags": action_tools.fragment_tags(fragments),
            "skeleton_type": str((table or {}).get("skeleton_type") or ""),
            "skeleton_type_cinematic": str((table or {}).get("skeleton_type_cinematic") or ""),
            "mount_table": mount_table,
            "mount_key": mount_key,
            "mount_type": mount_type,
            "unit_keys": unit_keys,
            "current_recipe": action_tools.current_recipe(fragments, mount_type),
            "composer": action_tools.composer_groups(mount_type),
            "source": source,
            "operation": change.get("operation") if isinstance(change, dict) else None,
        }

    def _unit_action_info(self, view, land_unit: str, context_data: dict,
                          classifier: model_tools.WeaponClassifier) -> dict:
        context = self._action_unit_context(view, land_unit)
        data = context_data or {}
        melee_key = str(data.get("primary_melee_weapon") or "")
        missile_key = str(data.get("primary_missile_weapon") or "")
        melee = classifier.classify_weapon_key(melee_key) if melee_key else {}
        missile = classifier.classify_weapon_key(missile_key) if missile_key else {}
        context.update({
            "primary_melee_weapon": melee_key,
            "primary_missile_weapon": missile_key,
            "melee_type_key": melee.get("type_key") or "",
            "melee_type_label": melee.get("type_label") or "",
            "missile_type_key": missile.get("type_key") or "",
            "missile_type_label": missile.get("type_label") or "",
        })
        return context

    def action_assign(self, land_unit: str, new_animation: str, note: str | None = None) -> dict:
        session = self._edit_session()
        land_unit = str(land_unit or "").strip()
        target = str(new_animation or "").strip()
        if not land_unit or not target:
            raise ValueError("缺少 land_unit 或目标动作")
        with self._data_view() as view:
            context = self._action_unit_context(view, land_unit)
            tables, _source, _change = self._animation_tables_in_view(view)
            if not any(str(item.get("name") or "").casefold() == target.casefold() for item in tables):
                raise ValueError("目标动作表不存在：%s" % target)
            current = context.get("current_animation") or ""
            if current.casefold() == target.casefold():
                raise ValueError("兵种动作没有变化")
            unit_keys = context.get("unit_keys") or []
        layer = next(
            (item for item in (session.get("layers") or [])
             if item.get("id") == session.get("current_layer_id")),
            {},
        )
        operation = {
            "kind": "unit_action_edit",
            "name": "更换兵种动作：%s → %s" % (current, target),
            "source_type": layer.get("source_type") or "manual",
            "source_detail": "land_units / %s" % land_unit,
            "target": {
                "type": "unit_action", "land_unit": land_unit,
                "previous_animation": current, "target_animation": target,
                "unit_keys": unit_keys,
            },
            "note": str(note or "").strip(),
        }
        result = self.projects.add_changes(
            session["open_project_id"], int(session["current_layer_id"]),
            [{
                "kind": "db", "operation": "update", "table_name": "land_units",
                "row_key": land_unit, "column": "man_animation", "new_value": target,
            }],
            operation=operation,
        )
        return {
            "applied": True, "land_unit": land_unit,
            "previous_animation": current, "target_animation": target,
            "unit_keys": unit_keys,
            "operation_id": result.get("operation_id"),
            "revision": result.get("revision"),
        }

    def action_create_table(self, name: str, mount_type: str, recipe: dict,
                            mount_table: str = "", land_unit: str = "",
                            assign: bool = False, note: str | None = None) -> dict:
        session = self._edit_session()
        name = str(name or "").strip()
        if not name:
            raise ValueError("请输入新动作表名称")
        ok, reason = model_tools.valid_model_name(name)
        if not ok:
            raise ValueError(reason)
        land_unit = str(land_unit or "").strip()
        with self._data_view() as view:
            tables, _source, _change = self._animation_tables_in_view(view)
            if any(str(item.get("name") or "").casefold() == name.casefold() for item in tables):
                raise ValueError("动作表名称已存在：%s" % name)
            context = None
            if land_unit:
                context = self._action_unit_context(view, land_unit)
            actual_mount = (context or {}).get("mount_type") or ""
            requested_mount = str(mount_type or "").strip().casefold()
            if land_unit and requested_mount and requested_mount != actual_mount:
                raise ValueError("骑乘类型不一致：当前兵种是 %s" % (actual_mount or "步兵"))
            resolved_mount = actual_mount or requested_mount
            if resolved_mount and resolved_mount not in ("horse", "camel", "elephant"):
                raise ValueError("不支持的坐骑类型：%s" % resolved_mount)
            fragments = action_tools.compose_fragments(recipe or {}, resolved_mount)
            entries = self._view_resource_entries(view)
            for fragment in fragments:
                fragment_path = "animations/animation_fragments/%s.txt" % fragment
                if model_tools.norm_path(fragment_path) not in entries:
                    raise ValueError("动画片段文件不存在：%s" % fragment_path)
            resolved_mount_table = str(mount_table or "").strip()
            if not resolved_mount_table and context:
                resolved_mount_table = str(context.get("mount_table") or "")
            if resolved_mount:
                if not resolved_mount_table:
                    raise ValueError("骑乘兵的动作表需要 mount_table")
                if not any(
                    str(item.get("name") or "").casefold() == resolved_mount_table.casefold()
                    for item in tables
                ):
                    raise ValueError("mount_table 不存在：%s" % resolved_mount_table)
            else:
                resolved_mount_table = ""
            content, _source, _change = self._view_resource_content(view, ANIMATION_TABLES_PATH)
            if content is None:
                raise ValueError("缺少动作表文件：%s" % ANIMATION_TABLES_PATH)
            try:
                original = content.decode("utf-8-sig")
            except UnicodeDecodeError:
                original = content.decode("utf-8", errors="replace")
            newline = "\r\n" if "\r\n" in original else "\n"
            skeleton_type = str((context or {}).get("skeleton_type") or "rome_man_game")
            skeleton_cinematic = str((context or {}).get("skeleton_type_cinematic") or "rome_man")
            block = action_tools.render_animation_table(
                name, fragments, resolved_mount_table,
                skeleton_type, skeleton_cinematic,
            )
            new_text = original.rstrip("\r\n") + newline + newline + block.replace("\n", newline) + newline
            file_content = new_text.encode("utf-8")
            changes = []
            if land_unit:
                if not assign:
                    changes = []
                else:
                    previous = str((context or {}).get("current_animation") or "")
                    changes = [{
                        "kind": "db", "operation": "update", "table_name": "land_units",
                        "row_key": land_unit, "column": "man_animation", "new_value": name,
                    }]
            elif assign:
                raise ValueError("缺少要切换动作的 land_unit")
        layer = next(
            (item for item in (session.get("layers") or [])
             if item.get("id") == session.get("current_layer_id")),
            {},
        )
        operation = {
            "kind": "animation_table_create",
            "name": "组合动作表：%s" % name,
            "source_type": layer.get("source_type") or "manual",
            "source_detail": "动画表 / %s" % name,
            "target": {
                "type": "animation_table", "name": name,
                "fragments": fragments, "mount_type": resolved_mount,
                "mount_table": resolved_mount_table,
                "land_unit": land_unit, "assign": bool(assign),
            },
            "note": str(note or "").strip(),
        }
        result = self.projects.add_changes_and_files(
            session["open_project_id"], int(session["current_layer_id"]),
            changes=changes,
            files=[{
                "path": ANIMATION_TABLES_PATH, "operation": "replace",
                "content": file_content,
            }],
            operation=operation,
        )
        return {
            "created": True, "name": name, "fragments": fragments,
            "mount_type": resolved_mount, "mount_table": resolved_mount_table,
            "land_unit": land_unit, "assigned": bool(assign and land_unit),
            "operation_id": result.get("operation_id"),
            "revision": result.get("revision"),
        }

    # ---------- Startpos 生成 ----------

    def _startpos_paths(self, campaign: str) -> dict:
        cfg = cfgmod.load_config()
        game_root_text = str(cfg.get("game_root") or "")
        game_root = Path(game_root_text) if game_root_text else None
        game_data = (game_root / "data") if game_root else None
        appdata_text = os.environ.get("APPDATA") or ""
        app_root = (Path(appdata_text) / "The Creative Assembly" / "Attila") if appdata_text else None
        cache_dir = cfgmod.CACHE_DIR / "startpos"
        return {
            "game_root": game_root,
            "game_data": game_data,
            "app_root": app_root,
            "user_script": (app_root / "scripts" / "user.script.txt") if app_root else None,
            "victory_objectives": (game_data / campaign / "victory_objectives.txt") if game_data else None,
            "appdata_startpos": (app_root / "maps" / "campaigns" / campaign / "startpos.esf") if app_root else None,
            "cache_dir": cache_dir,
        }

    def _startpos_require_campaign(self, campaign: str) -> str:
        value = str(campaign or "main_attila").strip()
        if not value or not re.fullmatch(r"[A-Za-z0-9_]+", value):
            raise ValueError("战役 key 无效：%s" % value)
        return value

    def _startpos_require_pack(self, path: str) -> Path:
        text = str(path or "").strip()
        if not text:
            raise ValueError("请选择 startpos 生成源包")
        pack = Path(text).expanduser()
        if not pack.is_file():
            raise ValueError("生成源包不存在：%s" % pack)
        if pack.suffix.lower() != ".pack":
            raise ValueError("生成源包必须是 .pack 文件：%s" % pack)
        return pack.resolve()

    def _startpos_pack_in_game_data(self, pack: Path) -> bool:
        paths = self._startpos_paths("main_attila")
        game_data = paths.get("game_data")
        if not game_data:
            return False
        try:
            pack.resolve().relative_to(Path(game_data).resolve())
            return True
        except Exception:
            return False

    def _startpos_guard_idle(self) -> None:
        if self._startpos_state:
            raise ValueError("已有 startpos 生成任务在等待收集，请先收集结果或取消")

    def _startpos_public_state(self) -> dict | None:
        if not self._startpos_state:
            return None
        state = self._startpos_state
        return {
            "pack_path": state.get("pack_path") or "",
            "campaign": state.get("campaign") or "",
            "started_at": state.get("started_at") or "",
            "job": state.get("job"),
            "appdata_startpos": state.get("appdata_startpos") or "",
        }

    def _startpos_public_result(self) -> dict | None:
        return dict(self._startpos_result) if self._startpos_result else None

    def _startpos_wait_job(self, session, job, timeout: int = 300) -> dict | None:
        if job is None:
            return None
        ok, result = session.call_tool(
            "wait_for_job", {"job": job, "timeout_secs": timeout}, timeout=timeout + 60
        )
        if not ok:
            raise ValueError("RPFM startpos 作业失败：%s" % result)
        return result

    def _startpos_game_running(self) -> bool:
        try:
            result = subprocess.run(
                ["tasklist", "/FI", "IMAGENAME eq Attila.exe"],
                capture_output=True, text=True, timeout=10,
            )
            return "Attila.exe" in (result.stdout or "")
        except Exception:
            return False

    def _startpos_close_packs(self, session, pack_key: str = "") -> None:
        try:
            if pack_key:
                session.call_tool("close_pack", {"pack": pack_key}, timeout=120)
            else:
                session.call_tool("close_all_packs", {}, timeout=120)
        except Exception:
            pass

    def startpos_status(self, campaign: str = "main_attila") -> dict:
        campaign = self._startpos_require_campaign(campaign)
        paths = self._startpos_paths(campaign)
        startpos_files = []
        try:
            with self._data_view() as view:
                for key, entry in self._view_resource_entries(view).items():
                    match = re.match(r"^campaigns/([^/]+)/startpos\.esf$", key)
                    if not match:
                        continue
                    startpos_files.append({
                        "campaign": match.group(1),
                        "path": entry.get("path") or key,
                        "size": int(entry.get("size") or 0),
                        "source": entry.get("source"),
                        "operation": entry.get("operation"),
                    })
        except Exception:
            startpos_files = []
        startpos_files.sort(key=lambda item: item.get("path") or "")
        cleanup = []
        for label, path in (
            ("准备脚本 user.script.txt", paths.get("user_script")),
            ("生成用 victory_objectives.txt", paths.get("victory_objectives")),
            ("AppData 生成的 startpos.esf", paths.get("appdata_startpos")),
        ):
            if path is None:
                continue
            exists = path.is_file()
            cleanup.append({
                "label": label, "path": str(path), "exists": exists,
                "size": path.stat().st_size if exists else 0,
            })
        source_result = self._startpos_source_result
        if not source_result:
            cache_dir = paths.get("cache_dir")
            try:
                candidates = sorted(
                    cache_dir.glob("startpos_source_%s_*.pack" % campaign),
                    key=lambda item: item.stat().st_mtime,
                    reverse=True,
                ) if cache_dir else []
            except OSError:
                candidates = []
            if candidates:
                latest = candidates[0]
                source_result = {
                    "campaign": campaign, "path": str(latest),
                    "file_count": None, "files": [], "size": latest.stat().st_size,
                    "extracted_at": "",
                    "warning": "从工作台缓存恢复的最近 startpos 源表包；可重新抽取以刷新文件清单。",
                }
        return {
            "campaign": campaign,
            "campaigns": list(STARTPOS_CAMPAIGNS),
            "startpos_files": startpos_files,
            "game_root": str(paths.get("game_root") or ""),
            "game_data_path": str(paths.get("game_data") or ""),
            "appdata_startpos": str(paths.get("appdata_startpos") or ""),
            "cleanup": cleanup,
            "cache_dir": str(paths.get("cache_dir") or ""),
            "game_running": self._startpos_game_running(),
            "state": self._startpos_public_state(),
            "result": self._startpos_public_result(),
            "source_template": dict(source_result) if source_result else None,
            "derived_faction": dict(self._startpos_clone_result) if self._startpos_clone_result else None,
        }

    def startpos_extract_source(self, campaign: str = "main_attila") -> dict:
        """把游戏当前 startpos 的源表抽到一个新的 pack，供模板派生使用。"""
        self._startpos_guard_idle()
        campaign = self._startpos_require_campaign(campaign)
        paths = self._startpos_paths(campaign)
        cache_dir = paths.get("cache_dir")
        if cache_dir is None:
            raise ValueError("缺少 startpos 缓存目录")
        cache_dir.mkdir(parents=True, exist_ok=True)
        out_path = cache_dir / (
            "startpos_source_%s_%s_%s.pack"
            % (campaign, time.strftime("%Y%m%d_%H%M%S"), os.urandom(3).hex())
        )
        with self.rpfm.op_lock:
            self.rpfm.ensure_running()
            session = self.rpfm.session()
            pack_key = ""
            try:
                session.call_tool("set_game", {"game": "attila"}, timeout=300)
                session.call_tool("close_all_packs", {}, timeout=120)
                ok, pack = session.call_tool("new_pack", {"name": out_path.name}, timeout=120)
                if not ok:
                    raise ValueError("创建 startpos 源表包失败：%s" % pack)
                pack_key = str((pack or {}).get("key") or "")
                if not pack_key:
                    raise ValueError("RPFM 没有返回新建源表包 key")
                ok, extracted = session.call_tool(
                    "extract_startpos_tables",
                    {"campaign": campaign, "pack": pack_key}, timeout=600,
                )
                if not ok:
                    raise ValueError("抽取 startpos 源表失败：%s" % extracted)
                job = extracted.get("job") if isinstance(extracted, dict) else None
                job_result = self._startpos_wait_job(session, job, 300)
                files = []
                if isinstance(job_result, dict):
                    inner = job_result.get("result")
                    if isinstance(inner, dict):
                        files = list(inner.get("edited") or [])
                ok, saved = session.call_tool(
                    "save_pack", {"pack": pack_key, "path": str(out_path)}, timeout=300,
                )
                if not ok:
                    raise ValueError("保存 startpos 源表包失败：%s" % saved)
                file_count = int((saved or {}).get("file_count") or len(files))
                result = {
                    "campaign": campaign,
                    "path": str(out_path),
                    "file_count": file_count,
                    "files": files,
                    "size": out_path.stat().st_size if out_path.is_file() else 0,
                    "extracted_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                    "contains_current_project_changes": False,
                    "warning": (
                        "源表包来自游戏当前 startpos（受当前加载 mod/startpos 影响），不包含当前工程尚未生成的新派系；"
                        "请先核对它确实包含需要作为模板的派系。使用前需手动复制到游戏 data。"
                    ),
                }
                self._startpos_source_result = result
                return dict(result)
            finally:
                self._startpos_close_packs(session, pack_key)

    def startpos_validate(self, pack_path: str, campaign: str = "main_attila") -> dict:
        self._startpos_guard_idle()
        pack = self._startpos_require_pack(pack_path)
        campaign = self._startpos_require_campaign(campaign)
        pack_key = ""
        with self.rpfm.op_lock:
            self.rpfm.ensure_running()
            session = self.rpfm.session()
            try:
                session.call_tool("set_game", {"game": "attila"}, timeout=300)
                session.call_tool("close_all_packs", {}, timeout=120)
                ok, opened = session.call_tool("open_pack", {"paths": [str(pack)]}, timeout=300)
                if not ok:
                    raise ValueError("打开生成源包失败：%s" % opened)
                pack_key = opened.get("key") if isinstance(opened, dict) else ""
                if not pack_key:
                    raise ValueError("RPFM 没有返回生成源包 key")
                ok, started = session.call_tool(
                    "validate_startpos", {"campaign": campaign, "pack": pack_key}, timeout=600
                )
                if not ok:
                    raise ValueError("startpos 校验启动失败：%s" % started)
                job = started.get("job") if isinstance(started, dict) else None
                job_result = self._startpos_wait_job(session, job, 300)
                issues = []
                job_state = ""
                if isinstance(job_result, dict):
                    job_state = str(job_result.get("state") or "")
                    inner = job_result.get("result")
                    if isinstance(inner, dict):
                        issues = inner.get("issues") or []
                return {
                    "ok": bool(not issues),
                    "campaign": campaign,
                    "pack_path": str(pack),
                    "issues": issues,
                    "job": job,
                    "state": job_state,
                }
            finally:
                self._startpos_close_packs(session, pack_key)

    def startpos_source_inspect(self, pack_path: str, campaign: str = "main_attila") -> dict:
        """读取 startpos 源表包，列出可选模板派系与无主地区。"""
        pack = self._startpos_require_pack(pack_path)
        campaign = self._startpos_require_campaign(campaign)
        base = "db/start_pos_%s_tables/" + campaign + "_startpos"
        with self.rpfm.op_lock:
            self.rpfm.ensure_running()
            session = self.rpfm.session()
            pack_key = ""
            try:
                session.call_tool("set_game", {"game": "attila"}, timeout=300)
                session.call_tool("close_all_packs", {}, timeout=120)
                ok, opened = session.call_tool("open_pack", {"paths": [str(pack)]}, timeout=300)
                if not ok:
                    raise ValueError("打开 startpos 源表包失败：%s" % opened)
                pack_key = str((opened or {}).get("key") or "")
                if not pack_key:
                    raise ValueError("RPFM 没有返回 startpos 源表包 key")

                def read_rows(table):
                    path = base % table
                    rows, offset = [], 0
                    columns = []
                    while True:
                        ok, data = session.call_tool(
                            "table_rows",
                            {"file": {"source": {"pack": pack_key}, "path": path},
                             "offset": offset, "limit": 2000},
                            timeout=300,
                        )
                        if not ok:
                            raise ValueError("读取 startpos 源表失败（%s）：%s" % (table, data))
                        if not columns:
                            columns = list(data.get("columns") or [])
                        page_rows = data.get("rows") or []
                        for item in page_rows:
                            rows.append(dict(zip(columns, item.get("values") or [])))
                        if len(page_rows) < 2000:
                            break
                        offset += 2000
                    return rows

                factions = read_rows("factions")
                characters = read_rows("characters")
                regions = read_rows("regions")
                settlements = read_rows("settlements")
                land_units = read_rows("land_units")
            finally:
                self._startpos_close_packs(session, pack_key)
        character_ids_by_faction = {}
        leader_by_faction = {}
        general_ids = set()
        for character in characters:
            faction_id = str(character.get("faction") or "")
            character_id = str(character.get("ID") or "")
            character_ids_by_faction.setdefault(faction_id, set()).add(character_id)
            general_ids.add(character_id)
            if str(character.get("ministerial_position") or "") == "faction_leader":
                leader_by_faction.setdefault(faction_id, character_id)
        unit_count_by_general = {}
        for unit in land_units:
            general = str(unit.get("general") or "")
            unit_count_by_general[general] = unit_count_by_general.get(general, 0) + 1
        region_count_by_faction = {}
        for region in regions:
            owner = str(region.get("owning_faction") or "")
            if owner:
                region_count_by_faction[owner] = region_count_by_faction.get(owner, 0) + 1
        faction_items = []
        for faction in factions:
            faction_id = str(faction.get("ID") or "")
            faction_key = str(faction.get("faction") or "")
            chars = character_ids_by_faction.get(faction_id, set())
            army = sum(unit_count_by_general.get(cid, 0) for cid in chars)
            faction_items.append({
                "id": faction_id,
                "key": faction_key,
                "playable": bool(faction.get("playable")),
                "leader_id": leader_by_faction.get(faction_id, ""),
                "character_count": len(chars),
                "region_count": region_count_by_faction.get(faction_id, 0),
                "army_unit_count": army,
                "campaign": str(faction.get("campaign") or ""),
            })
        faction_items.sort(key=lambda x: (not x["playable"], x["key"].casefold()))
        settlement_by_region = {}
        for settlement in settlements:
            key = str(settlement.get("region") or "")
            settlement_by_region.setdefault(key, settlement)
        unowned = []
        for region in regions:
            owner = str(region.get("owning_faction") or "").strip()
            if owner not in ("", "0"):
                continue
            region_id = str(region.get("id") or "")
            settlement = settlement_by_region.get(region_id) or {}
            unowned.append({
                "region": str(region.get("region") or ""),
                "id": region_id,
                "settlement_id": str(settlement.get("id") or ""),
                "settlement_key": str(settlement.get("settlement_id") or ""),
                "cultural_originator": str(region.get("cultural_originator") or ""),
                "rebel_faction": str(region.get("rebel_faction") or ""),
                "starting_population": region.get("population"),
            })
        unowned.sort(key=lambda x: x["region"].casefold())
        return {
            "pack_path": str(pack),
            "campaign": campaign,
            "factions": faction_items,
            "unowned_regions": unowned,
            "counts": {
                "factions": len(faction_items),
                "characters": len(characters),
                "regions": len(regions),
                "unowned_regions": len(unowned),
            },
        }

    def startpos_clone_faction(self, pack_path: str, campaign: str = "main_attila",
                               source_faction: str = "", new_faction: str = "",
                               target_region: str = "", new_faction_id: str = "") -> dict:
        """在 startpos 源表包里为已克隆的派系数据生成一套可玩新派系 source 行。"""
        self._startpos_guard_idle()
        pack = self._startpos_require_pack(pack_path)
        campaign = self._startpos_require_campaign(campaign)
        source_faction = str(source_faction or "").strip()
        new_faction = str(new_faction or "").strip()
        target_region = str(target_region or "").strip()
        new_faction_id = str(new_faction_id or "").strip()
        if not source_faction or not new_faction:
            raise ValueError("缺少源派系或新派系 key")
        if not target_region:
            raise ValueError("缺少目标开局地区")
        session = self._edit_session()
        active_id = session.get("open_project_id") or ""
        layer_id = session.get("current_layer_id")
        _pid, _sid, conns, svc, _meta = self._business_context(active_id)
        try:
            if not svc.resolver._row("factions", source_faction):
                raise KeyError("源派系数据库行不存在：%s" % source_faction)
            new_db = svc.resolver._row("factions", new_faction)
            if not new_db:
                raise ValueError("新派系数据库行不存在，请先在派系详情执行「克隆派系数据」：%s" % new_faction)
            new_db_row = dict(new_db.get("data") or {})

            def db_rows(table, predicate):
                return [
                    dict(row.get("data") or {})
                    for row in svc.resolver._rows(table)
                    if predicate(row.get("data") or {})
                ]

            db_nodes = db_rows(
                "technology_nodes",
                lambda d: str(d.get("faction_key") or "") == new_faction,
            )
            node_keys = {str(d.get("key") or "") for d in db_nodes}
            db_links = []
            if node_keys:
                db_links = db_rows(
                    "technology_node_links",
                    lambda d: (str(d.get("child_key") or "") in node_keys
                               or str(d.get("parent_key") or "") in node_keys),
                )
            db_tables = [
                ("factions_tables", "factions", "db/factions_tables/" + new_faction,
                 [new_db_row]),
                ("faction_to_faction_groups_junctions_tables", "faction_to_faction_groups_junctions",
                 "db/faction_to_faction_groups_junctions_tables/" + new_faction + "_groups",
                 db_rows("faction_to_faction_groups_junctions",
                         lambda d: str(d.get("faction_key") or "") == new_faction)),
                ("faction_political_parties_junctions_tables", "faction_political_parties_junctions",
                 "db/faction_political_parties_junctions_tables/" + new_faction + "_parties",
                 db_rows("faction_political_parties_junctions",
                         lambda d: str(d.get("faction_key") or "") == new_faction)),
                ("faction_banners_tables", "faction_banners",
                 "db/faction_banners_tables/" + new_faction + "_banner",
                 db_rows("faction_banners",
                         lambda d: str(d.get("key") or "") == new_faction)),
                ("faction_uniform_colours_tables", "faction_uniform_colours",
                 "db/faction_uniform_colours_tables/" + new_faction + "_colours",
                 db_rows("faction_uniform_colours",
                         lambda d: str(d.get("faction_name") or "") == new_faction)),
                ("cai_personality_group_overrides_tables", "cai_personality_group_overrides",
                 "db/cai_personality_group_overrides_tables/" + new_faction + "_cai",
                 db_rows("cai_personality_group_overrides",
                         lambda d: str(d.get("faction_key") or "") == new_faction)),
                ("campaigns_tables", "campaigns",
                 "db/campaigns_tables/" + new_faction + "_campaigns",
                 db_rows("campaigns",
                         lambda d: str(d.get("campaign_name") or "") == campaign)),
                ("technology_nodes_tables", "technology_nodes",
                 "db/technology_nodes_tables/" + new_faction + "_nodes",
                 db_nodes),
                ("technology_node_links_tables", "technology_node_links",
                 "db/technology_node_links_tables/" + new_faction + "_links",
                 db_links),
            ]
        finally:
            for conn in conns:
                conn.close()

        cache_dir = self._startpos_paths(campaign).get("cache_dir")
        if cache_dir is None:
            raise ValueError("缺少 startpos 缓存目录")
        cache_dir.mkdir(parents=True, exist_ok=True)
        out_path = cache_dir / (
            "startpos_new_faction_%s_%s_%s.pack"
            % (new_faction, campaign, time.strftime("%Y%m%d_%H%M%S"))
        )
        shutil.copy2(pack, out_path)
        base = "db/start_pos_%s_tables/" + campaign + "_startpos"
        result = None
        with self.rpfm.op_lock:
            self.rpfm.ensure_running()
            rpfm_session = self.rpfm.session()
            pack_key = ""
            try:
                rpfm_session.call_tool("set_game", {"game": "attila"}, timeout=300)
                rpfm_session.call_tool("close_all_packs", {}, timeout=120)
                ok, opened = rpfm_session.call_tool(
                    "open_pack", {"paths": [str(out_path)]}, timeout=300,
                )
                if not ok:
                    raise ValueError("打开 startpos 源表包失败：%s" % opened)
                pack_key = str((opened or {}).get("key") or "")
                if not pack_key:
                    raise ValueError("RPFM 没有返回 startpos 源表包 key")

                def read_rows(table):
                    rows, offset, columns = [], 0, []
                    while True:
                        ok, data = rpfm_session.call_tool(
                            "table_rows",
                            {"file": {"source": {"pack": pack_key}, "path": base % table},
                             "offset": offset, "limit": 2000},
                            timeout=300,
                        )
                        if not ok:
                            raise ValueError("读取 startpos 源表失败（%s）：%s" % (table, data))
                        if not columns:
                            columns = list(data.get("columns") or [])
                        page = data.get("rows") or []
                        for item in page:
                            row = dict(zip(columns, item.get("values") or []))
                            row["_index"] = item.get("index")
                            rows.append(row)
                        if len(page) < 2000:
                            break
                        offset += 2000
                    return rows

                def max_int(rows, field):
                    maximum = 0
                    for row in rows:
                        try:
                            maximum = max(maximum, int(row.get(field) or 0))
                        except (TypeError, ValueError):
                            continue
                    return maximum

                def clean(row):
                    return {key: value for key, value in row.items() if key != "_index"}

                factions = read_rows("factions")
                characters = read_rows("characters")
                traits = read_rows("character_traits")
                lands = read_rows("land_units")
                navals = read_rows("naval_units")
                family = read_rows("family_relationships")
                regions = read_rows("regions")
                settlements = read_rows("settlements")
                religions = read_rows("region_religions")
                techs = read_rows("technologies")
                victory_conditions = read_rows("victory_conditions")
                hordes = read_rows("horde_details")
                source_row = next((row for row in factions if row.get("faction") == source_faction), None)
                if not source_row:
                    raise KeyError("startpos 源表包中没有源派系：%s" % source_faction)
                if any(row.get("faction") == new_faction for row in factions):
                    raise ValueError("startpos 源表包中已有新派系：%s" % new_faction)
                if new_faction_id and any(str(row.get("ID") or "") == new_faction_id for row in factions):
                    raise ValueError("startpos 派系 ID 已存在：%s" % new_faction_id)
                source_id = str(source_row.get("ID") or "")
                if not new_faction_id:
                    new_faction_id = str(max_int(factions, "ID") + 1)
                source_chars = [
                    row for row in characters if str(row.get("faction") or "") == source_id
                ]
                leader = next(
                    (row for row in source_chars
                     if str(row.get("ministerial_position") or "") == "faction_leader"),
                    None,
                )
                if not leader:
                    raise ValueError("源派系没有 startpos 领袖角色：%s" % source_faction)
                char_by_id = {str(row.get("ID") or ""): row for row in characters}
                source_char_ids = {str(row.get("ID") or "") for row in source_chars}
                adjacency = {}
                for row in family:
                    a = str(row.get("character") or "")
                    b = str(row.get("related_to") or "")
                    adjacency.setdefault(a, []).append(b)
                    adjacency.setdefault(b, []).append(a)
                selected = {str(leader.get("ID") or "")}
                stack = [str(leader.get("ID") or "")]
                while stack:
                    current = stack.pop()
                    for neighbor in adjacency.get(current, []):
                        if neighbor in source_char_ids and neighbor not in selected:
                            selected.add(neighbor)
                            stack.append(neighbor)
                unit_counts = {}
                for row in lands:
                    general = str(row.get("general") or "")
                    unit_counts[general] = unit_counts.get(general, 0) + 1
                if sum(unit_counts.get(cid, 0) for cid in selected) == 0:
                    candidate = max(
                        source_chars,
                        key=lambda row: unit_counts.get(str(row.get("ID") or ""), 0),
                        default=None,
                    )
                    if candidate and unit_counts.get(str(candidate.get("ID") or ""), 0):
                        selected.add(str(candidate.get("ID") or ""))
                if not selected:
                    raise ValueError("源派系没有可克隆的 startpos 角色")
                target_row = next(
                    (row for row in regions if str(row.get("region") or "") == target_region), None,
                )
                if not target_row:
                    raise KeyError("startpos 中没有目标地区：%s" % target_region)
                if str(target_row.get("owning_faction") or "").strip() not in ("", "0"):
                    raise ValueError("目标地区不是无主地区：%s" % target_region)
                source_regions = [
                    row for row in regions if str(row.get("owning_faction") or "") == source_id
                ]
                if not source_regions:
                    raise ValueError("源派系在 startpos 中没有控制地区")
                source_capital = next(
                    (row for row in source_regions if row.get("faction_capital")), source_regions[0],
                )
                target_settlement = next(
                    (row for row in settlements
                     if str(row.get("region") or "") == str(target_row.get("id") or "")),
                    None,
                )
                if not target_settlement:
                    raise ValueError("目标地区在 startpos 中没有定居点：%s" % target_region)
                source_capital_settlement = next(
                    (row for row in settlements
                     if str(row.get("region") or "") == str(source_capital.get("id") or "")),
                    None,
                )
                char_map = {}
                next_char = max_int(characters, "ID") + 1
                for source_char in sorted(selected, key=lambda item: int(item)):
                    char_map[source_char] = str(next_char)
                    next_char += 1
                unit_map, next_unit = {}, max_int(lands, "id") + 1
                for row in lands:
                    if str(row.get("general") or "") in char_map:
                        unit_map[str(row.get("id") or "")] = str(next_unit)
                        next_unit += 1
                naval_map, next_naval = {}, max_int(navals, "ID") + 1
                for row in navals:
                    if str(row.get("admiral") or "") in char_map:
                        naval_map[str(row.get("ID") or "")] = str(next_naval)
                        next_naval += 1
                trait_map, next_trait = {}, max_int(traits, "id") + 1
                for row in traits:
                    if str(row.get("character_id") or "") in char_map:
                        trait_map[str(row.get("id") or "")] = str(next_trait)
                        next_trait += 1

                edits = {}
                faction_row = clean(source_row)
                faction_row.update({
                    "ID": new_faction_id, "faction": new_faction, "playable": True,
                    "starting_order": max_int(factions, "starting_order") + 1,
                })
                edits["factions"] = [{"op": "insert", "values": faction_row}]
                region_values = {
                    "owning_faction": new_faction_id, "faction_capital": True,
                    "cultural_originator": source_capital.get("cultural_originator", ""),
                    "rebel_faction": source_capital.get("alternative_rebel_faction")
                    or source_capital.get("rebel_faction", ""),
                    "alternative_rebel_faction": source_capital.get("alternative_rebel_faction", ""),
                }
                edits["regions"] = [{
                    "op": "update", "index": target_row["_index"], "values": region_values,
                }]
                if source_capital_settlement:
                    edits["settlements"] = [{
                        "op": "update", "index": target_settlement["_index"],
                        "values": {
                            field: source_capital_settlement.get(field, "")
                            for field in ("primary_building", "building1", "building2",
                                          "building3", "building4", "building5")
                        },
                    }]
                target_religions = [
                    row for row in religions
                    if str(row.get("region") or "") == str(target_row.get("id") or "")
                ]
                if target_religions:
                    edits["region_religions"] = [
                        {
                            "op": "update", "index": row["_index"],
                            "values": {
                                "religion": source_row.get("state_religion", ""),
                                "percentage": 100.0 if index == 0 else 0.0,
                            },
                        }
                        for index, row in enumerate(target_religions)
                    ]
                else:
                    edits["region_religions"] = [{
                        "op": "insert",
                        "values": {
                            "region": int(target_row.get("id") or 0),
                            "religion": source_row.get("state_religion", ""),
                            "percentage": 100.0,
                        },
                    }]
                character_edits = []
                for source_char, new_char in char_map.items():
                    data = clean(char_by_id[source_char])
                    data["ID"] = new_char
                    data["faction"] = new_faction_id
                    character_edits.append({"op": "insert", "values": data})
                edits["characters"] = character_edits
                edits["character_traits"] = [
                    {"op": "insert", "values": dict(
                        clean(row), id=trait_map[str(row.get("id") or "")],
                        character_id=char_map[str(row.get("character_id") or "")],
                    )}
                    for row in traits if str(row.get("character_id") or "") in char_map
                ]
                edits["land_units"] = [
                    {"op": "insert", "values": dict(
                        clean(row), id=unit_map[str(row.get("id") or "")],
                        general=char_map[str(row.get("general") or "")],
                    )}
                    for row in lands if str(row.get("general") or "") in char_map
                ]
                naval_edits = [
                    {"op": "insert", "values": dict(
                        clean(row), ID=naval_map[str(row.get("ID") or "")],
                        admiral=char_map[str(row.get("admiral") or "")],
                    )}
                    for row in navals if str(row.get("admiral") or "") in char_map
                ]
                if naval_edits:
                    edits["naval_units"] = naval_edits
                edits["character_to_settlements"] = [
                    {"op": "insert", "values": {
                        "character": new_char, "settlement": str(target_settlement.get("id") or ""),
                    }}
                    for new_char in char_map.values()
                ]
                edits["family_relationships"] = [
                    {"op": "insert", "values": dict(
                        clean(row),
                        character=char_map[str(row.get("character") or "")],
                        related_to=char_map[str(row.get("related_to") or "")],
                    )}
                    for row in family
                    if str(row.get("character") or "") in char_map
                    and str(row.get("related_to") or "") in char_map
                ]
                horde_edits = [
                    {"op": "insert", "values": dict(
                        clean(row), general=char_map[str(row.get("general") or "")],
                    )}
                    for row in hordes if str(row.get("general") or "") in char_map
                ]
                if horde_edits:
                    edits["horde_details"] = horde_edits
                edits["technologies"] = [
                    {"op": "insert", "values": dict(clean(row), faction=new_faction_id)}
                    for row in techs if str(row.get("faction") or "") == source_id
                ]
                victory_edits = []
                for row in victory_conditions:
                    if str(row.get("start_pos_faction") or "") == source_id:
                        victory_edits.append({
                            "op": "insert",
                            "values": dict(clean(row), start_pos_faction=new_faction_id),
                        })
                if victory_edits:
                    edits["victory_conditions"] = victory_edits
                for table, table_edits in edits.items():
                    if not table_edits:
                        continue
                    ok, edited = rpfm_session.call_tool(
                        "edit_table",
                        {"pack": pack_key, "path": base % table, "edits": table_edits},
                        timeout=300,
                    )
                    if not ok:
                        raise ValueError("写入 startpos 源表失败（%s）：%s" % (table, edited))

                db_files = []
                for table_name, source_table, file_path, rows in db_tables:
                    if not rows:
                        continue
                    ok, created = rpfm_session.call_tool(
                        "create_file",
                        {"pack": pack_key, "path": file_path,
                         "kind": {"type": "db", "table_name": table_name}},
                        timeout=120,
                    )
                    if not ok:
                        raise ValueError("创建 DB 源文件失败（%s）：%s" % (file_path, created))
                    ok, inserted = rpfm_session.call_tool(
                        "edit_table",
                        {"pack": pack_key, "path": file_path,
                         "edits": [{"op": "insert", "values": clean(row)} for row in rows]},
                        timeout=300,
                    )
                    if not ok:
                        raise ValueError("写入 DB 源文件失败（%s）：%s" % (file_path, inserted))
                    db_files.append({"path": file_path, "table": source_table,
                                     "rows": len(rows), "table_name": table_name})

                victory_warning = ""
                try:
                    ok, text_result = rpfm_session.call_tool(
                        "read_file",
                        {"file": {"source": {"pack": pack_key}, "path": "db/victory_objectives.txt"},
                         "format": "text"},
                        timeout=120,
                    )
                    if ok:
                        text = str(((text_result or {}).get("contents") or {}).get("text") or "")
                        if ("faction " + new_faction + ";") not in text:
                            new_blocks = []
                            index = 0
                            while True:
                                match = re.search(r"\bvictory_objective\b", text[index:])
                                if not match:
                                    break
                                start = index + match.start()
                                brace = text.find("{", start)
                                if brace < 0:
                                    break
                                depth = 0
                                end = None
                                for pos in range(brace, len(text)):
                                    if text[pos] == "{":
                                        depth += 1
                                    elif text[pos] == "}":
                                        depth -= 1
                                        if depth == 0:
                                            end = pos
                                            break
                                if end is None:
                                    break
                                block = text[start:end + 1]
                                if re.search(
                                    r"\bfaction\s+" + re.escape(source_faction) + r"\s*;", block,
                                ):
                                    new_blocks.append(re.sub(
                                        r"(\bfaction\s+)" + re.escape(source_faction) + r"(\s*;)",
                                        lambda m: m.group(1) + new_faction + m.group(2),
                                        block,
                                    ))
                                index = end + 1
                            if new_blocks:
                                text = text.rstrip() + "\n\n" + "\n\n".join(new_blocks) + "\n"
                                ok, written = rpfm_session.call_tool(
                                    "write_file",
                                    {"pack": pack_key, "path": "db/victory_objectives.txt",
                                     "contents": {"kind": "text", "text": text}},
                                    timeout=120,
                                )
                                if not ok:
                                    victory_warning = "写入胜利条件失败：%s" % written
                            else:
                                victory_warning = "源派系在 victory_objectives.txt 中没有可复制的胜利条件块"
                        else:
                            victory_warning = "victory_objectives.txt 已包含新派系"
                    else:
                        victory_warning = "读取 victory_objectives.txt 失败：%s" % text_result
                except Exception as exc:
                    victory_warning = "复制胜利条件时出错：%s" % exc

                ok, saved = rpfm_session.call_tool(
                    "save_pack", {"pack": pack_key, "path": str(out_path)}, timeout=300,
                )
                if not ok:
                    raise ValueError("保存新派系 startpos 源表包失败：%s" % saved)
                issues = []
                ok, validation = rpfm_session.call_tool(
                    "validate_startpos", {"campaign": campaign, "pack": pack_key}, timeout=600,
                )
                if ok:
                    job = validation.get("job") if isinstance(validation, dict) else None
                    job_result = self._startpos_wait_job(rpfm_session, job, 300)
                    if isinstance(job_result, dict):
                        inner = job_result.get("result")
                        if isinstance(inner, dict):
                            issues = list(inner.get("issues") or [])
                result = {
                    "pack_path": str(out_path),
                    "source_pack_path": str(pack),
                    "campaign": campaign,
                    "source_faction": source_faction,
                    "faction": new_faction,
                    "faction_id": new_faction_id,
                    "target_region": target_region,
                    "target_settlement": str(target_settlement.get("id") or ""),
                    "characters": len(char_map),
                    "land_units": len(unit_map),
                    "technologies": len(edits.get("technologies") or []),
                    "db_files": db_files,
                    "validation_issues": issues,
                    "victory_warning": victory_warning,
                    "file_count": int((saved or {}).get("file_count") or 0),
                    "size": out_path.stat().st_size if out_path.is_file() else 0,
                    "warnings": [
                        "本工具生成 startpos 源表包，并把章节任务定义和派系 Lua 脚本写入当前工程；"
                        "startpos 生成需要把源表包复制到游戏 data 并启动一次游戏。",
                        "新派系数据库数据来自当前工程中已克隆的派系；startpos 源包内附带派系/科技等必要的 DB 源文件。",
                    ],
                }
                campaign_plan = self._faction_campaign_plan(
                    active_id, source_faction, new_faction,
                )
                result["campaign_files"] = campaign_plan["files"]
                result["chapter_missions"] = campaign_plan["mission_keys"]
                result["campaign_warnings"] = campaign_plan["warnings"]
                result["warnings"].extend(campaign_plan["warnings"])
                if campaign_plan["mission_changes"]:
                    added = self.projects.add_changes(
                        active_id, int(layer_id), campaign_plan["mission_changes"],
                        operation={
                            "kind": "faction_campaign_missions",
                            "name": "新派系章节任务数据：%s" % new_faction,
                            "source_type": "manual",
                            "source_detail": "campaigns / missions / %s" % new_faction,
                            "target": {"type": "faction", "faction": new_faction},
                        },
                    )
                    result["campaign_revision"] = added.get("revision")
                if campaign_plan["file_changes"]:
                    added = self.projects.add_file_changes(
                        active_id, int(layer_id), campaign_plan["file_changes"],
                        operation={
                            "kind": "faction_campaign_files",
                            "name": "新派系章节任务与派系脚本：%s" % new_faction,
                            "source_type": "manual",
                            "source_detail": "campaigns / main_attila / %s" % new_faction,
                            "target": {"type": "faction", "faction": new_faction},
                        },
                    )
                    result["campaign_revision"] = added.get("revision")
            finally:
                self._startpos_close_packs(rpfm_session, pack_key)
        self._startpos_clone_result = result
        return dict(result)

    def _faction_campaign_plan(self, active_id: str, source_faction: str,
                               new_faction: str) -> dict:
        """为克隆派系准备章节任务和派系脚本；返回待写入工程的 DB/文件改动。"""
        _pid, _sid, conns, svc, _meta = self._business_context(active_id)
        plan = {
            "mission_changes": [], "file_changes": [], "warnings": [],
            "mission_keys": [], "files": [],
        }
        try:
            with self._data_view() as view:
                def read_text(path):
                    content, _source, _change = self._view_resource_content(view, path)
                    if content is None:
                        return None
                    if isinstance(content, (bytes, bytearray)):
                        return content.decode("utf-8-sig", "replace")
                    return str(content)

                missions_text = read_text("campaigns/main_attila/missions.txt")
                source_lua = read_text(
                    "campaigns/main_attila/factions/%s.lua" % source_faction
                )
                intro_lua = read_text(
                    "campaigns/main_attila/factions/%s_intro.lua" % source_faction
                )
            mission_rows = {
                str((row.get("data") or {}).get("key") or ""): dict(row.get("data") or {})
                for row in svc.resolver._rows("missions")
            }
        finally:
            for conn in conns:
                conn.close()
        if not source_lua:
            plan["warnings"].append("源派系没有 faction Lua 文件，章节任务和派系脚本未克隆")
            return plan
        mission_blocks = {}
        if missions_text:
            normalized = missions_text.replace("\r\n", "\n").replace("\r", "\n")
            cursor = 0
            while True:
                match = re.search(r"(?m)^\s*mission\b[^\n]*$", normalized[cursor:])
                if not match:
                    break
                start = cursor + match.start()
                brace = normalized.find("{", cursor + match.end())
                if brace < 0:
                    break
                depth = 0
                end = None
                for pos in range(brace, len(normalized)):
                    if normalized[pos] == "{":
                        depth += 1
                    elif normalized[pos] == "}":
                        depth -= 1
                        if depth == 0:
                            end = pos
                            break
                if end is None:
                    break
                block = normalized[start:end + 1]
                key_match = re.search(r"(?m)^\s*key\s+([A-Za-z0-9_]+)\s*;", block)
                if key_match:
                    mission_blocks[key_match.group(1)] = block
                cursor = end + 1
        trigger_keys = []
        for match in re.finditer(
            r"trigger_custom_mission\s*\(\s*[\"']([^\"']+)[\"']\s*,\s*[\"']([^\"']+)[\"']\s*\)",
            source_lua, re.S,
        ):
            trigger_keys.append(match.group(2))
        trigger_keys = list(dict.fromkeys(trigger_keys))
        mission_keys = []
        if trigger_keys and mission_blocks:
            seen = set()
            stack = list(trigger_keys)
            while stack:
                current = stack.pop()
                if current in seen:
                    continue
                seen.add(current)
                block = mission_blocks.get(current)
                if block is None:
                    plan["warnings"].append("找不到源章节任务定义：%s" % current)
                    continue
                for next_key in re.findall(r"issue_mission\s+([A-Za-z0-9_]+)\s*;", block):
                    if next_key not in seen:
                        stack.append(next_key)
            mission_keys = sorted(seen)
            missing_rows = [key for key in mission_keys if key not in mission_rows]
            if missing_rows:
                plan["warnings"].append(
                    "以下源章节任务缺少 missions 表行：" + "、".join(missing_rows)
                )
            mission_map = {
                key: key + "_" + new_faction
                for key in mission_keys
            }
            existing_keys = set(mission_blocks) | set(mission_rows)
            collisions = [value for value in mission_map.values() if value in existing_keys]
            if collisions:
                plan["warnings"].append(
                    "新章节任务 key 已存在，跳过重复任务：" + "、".join(collisions)
                )
                mission_map = {key: value for key, value in mission_map.items()
                               if value not in existing_keys}
                mission_keys = [key for key in mission_keys if key in mission_map]
            if mission_map:
                for old_key, new_key in mission_map.items():
                    row = mission_rows.get(old_key)
                    if row:
                        new_row = dict(row)
                        new_row["key"] = new_key
                        plan["mission_changes"].append({
                            "kind": "db", "operation": "insert",
                            "table_name": "missions", "values": new_row,
                        })
                new_blocks = []
                ordered_keys = sorted(mission_map, key=len, reverse=True)
                for old_key in mission_keys:
                    block = mission_blocks.get(old_key)
                    if block is None:
                        continue
                    new_block = block
                    for key in ordered_keys:
                        new_block = new_block.replace(key, mission_map[key])
                    new_block = new_block.replace(source_faction, new_faction)
                    new_blocks.append(new_block)
                if missions_text and new_blocks:
                    newline = "\r\n" if "\r\n" in missions_text else "\n"
                    text = missions_text.replace("\r\n", "\n").replace("\r", "\n")
                    text = text.rstrip()
                    if not text.endswith("}"):
                        plan["warnings"].append("missions.txt 末尾不是 }，未写入章节任务定义")
                    else:
                        text = text[:-1].rstrip() + "\n\n" + "\n\n".join(new_blocks) + "\n}\n"
                        if newline == "\r\n":
                            text = text.replace("\n", "\r\n")
                        plan["file_changes"].append({
                            "path": "campaigns/main_attila/missions.txt",
                            "operation": "replace", "content": text.encode("utf-8"),
                        })
                        plan["files"].append("campaigns/main_attila/missions.txt")
                plan["mission_keys"] = [mission_map[key] for key in mission_keys if key in mission_map]
        elif not trigger_keys:
            plan["warnings"].append("源派系 Lua 没有 trigger_custom_mission 调用，章节任务未克隆")
        elif missions_text is None:
            plan["warnings"].append("找不到当前工程的 missions.txt，章节任务定义未克隆")
        else:
            plan["warnings"].append("源派系的章节任务没有找到可克隆的定义")
        new_lua = source_lua
        for old_key in sorted(mission_map if trigger_keys and mission_blocks else {}, key=len, reverse=True):
            new_lua = new_lua.replace(old_key, mission_map[old_key])
        new_lua = new_lua.replace(source_faction, new_faction)
        lua_path = "campaigns/main_attila/factions/%s.lua" % new_faction
        plan["file_changes"].append({
            "path": lua_path, "operation": "replace", "content": new_lua.encode("utf-8"),
        })
        plan["files"].append(lua_path)
        if intro_lua is not None:
            intro_path = "campaigns/main_attila/factions/%s_intro.lua" % new_faction
            plan["file_changes"].append({
                "path": intro_path, "operation": "replace",
                "content": intro_lua.replace(source_faction, new_faction).encode("utf-8"),
            })
            plan["files"].append(intro_path)
        else:
            plan["warnings"].append("源派系没有 intro Lua 文件，未克隆开场脚本")
        return plan

    def startpos_start(self, pack_path: str, campaign: str = "main_attila") -> dict:
        self._startpos_guard_idle()
        pack = self._startpos_require_pack(pack_path)
        campaign = self._startpos_require_campaign(campaign)
        if not self._startpos_pack_in_game_data(pack):
            raise ValueError(
                "生成源包必须先手动复制到游戏 data 目录并确认已启用；"
                "工作台不会写游戏目录。请选择游戏 data 下的那份 .pack。"
            )
        if self._startpos_game_running():
            raise ValueError("Attila 正在运行，请先退出游戏再开始生成，避免回调文件冲突")
        paths = self._startpos_paths(campaign)
        appdata_startpos = paths.get("appdata_startpos")
        before_mtime_ns = appdata_startpos.stat().st_mtime_ns if appdata_startpos and appdata_startpos.is_file() else 0
        pack_key = ""
        with self.rpfm.op_lock:
            self.rpfm.ensure_running()
            session = self.rpfm.session()
            try:
                session.call_tool("set_game", {"game": "attila"}, timeout=300)
                session.call_tool("close_all_packs", {}, timeout=120)
                ok, opened = session.call_tool("open_pack", {"paths": [str(pack)]}, timeout=300)
                if not ok:
                    raise ValueError("打开生成源包失败：%s" % opened)
                pack_key = opened.get("key") if isinstance(opened, dict) else ""
                if not pack_key:
                    raise ValueError("RPFM 没有返回生成源包 key")
                ok, started = session.call_tool(
                    "start_startpos", {"campaign": campaign, "pack": pack_key}, timeout=600
                )
                if not ok:
                    raise ValueError("启动 startpos 生成失败：%s" % started)
                job = started.get("job") if isinstance(started, dict) else None
                self._startpos_state = {
                    "pack_key": pack_key, "pack_path": str(pack),
                    "campaign": campaign,
                    "started_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                    "job": job,
                    "before_mtime_ns": before_mtime_ns,
                    "appdata_startpos": str(appdata_startpos or ""),
                }
                self._startpos_result = None
                return {
                    "started": True,
                    "campaign": campaign,
                    "pack_path": str(pack),
                    "job": job,
                    "state": self._startpos_public_state(),
                    "appdata_startpos": str(appdata_startpos or ""),
                }
            except Exception:
                if pack_key:
                    self._startpos_close_packs(session, pack_key)
                self._startpos_state = None
                raise

    def startpos_collect(self, campaign: str = "") -> dict:
        state = self._startpos_state
        if not state:
            raise ValueError("没有待收集的 startpos 生成任务")
        active_campaign = self._startpos_require_campaign(campaign or state.get("campaign") or "main_attila")
        if active_campaign != state.get("campaign"):
            raise ValueError("当前生成任务的战役是 %s，不能按 %s 收集" % (state.get("campaign"), active_campaign))
        if self._startpos_game_running():
            raise ValueError("Attila 仍在运行，请等生成结束并完全退出游戏后再收集")
        paths = self._startpos_paths(active_campaign)
        appdata_startpos = paths.get("appdata_startpos")
        if appdata_startpos is None or not appdata_startpos.is_file():
            raise ValueError("还没有找到游戏生成的 startpos.esf：%s" % (appdata_startpos or ""))
        current_mtime_ns = appdata_startpos.stat().st_mtime_ns
        before_mtime_ns = int(state.get("before_mtime_ns") or 0)
        if before_mtime_ns and current_mtime_ns == before_mtime_ns:
            raise ValueError("startpos.esf 还没有更新；请确认游戏已经运行并完成生成后再收集")
        pack_key = str(state.get("pack_key") or "")
        finish_info = None
        with self.rpfm.op_lock:
            try:
                self.rpfm.ensure_running()
                session = self.rpfm.session()
                try:
                    session.call_tool("set_game", {"game": "attila"}, timeout=300)
                    ok, finished = session.call_tool("finish_startpos", {}, timeout=600)
                    if ok:
                        job = finished.get("job") if isinstance(finished, dict) else None
                        finish_info = self._startpos_wait_job(session, job, 180)
                    else:
                        finish_info = {"ok": False, "error": finished}
                except Exception as exc:
                    finish_info = {"ok": False, "error": str(exc)}
            finally:
                try:
                    session = self.rpfm.session()
                    self._startpos_close_packs(session, pack_key)
                except Exception:
                    pass
        content = appdata_startpos.read_bytes()
        if not content:
            raise ValueError("生成的 startpos.esf 为空：%s" % appdata_startpos)
        cache_dir = paths.get("cache_dir")
        cache_dir.mkdir(parents=True, exist_ok=True)
        cache_name = "startpos_%s_%s_%s.esf" % (
            active_campaign, time.strftime("%Y%m%d_%H%M%S"), os.urandom(3).hex()
        )
        cache_path = cache_dir / cache_name
        cache_path.write_bytes(content)
        sha256 = hashlib.sha256(content).hexdigest()
        size = len(content)
        warning = ""
        if active_campaign == "main_attila" and size < STARTPOS_MIN_MAIN_BYTES:
            warning = "生成文件只有 %d 字节，明显小于 main_attila 常见体积（约 5MB 以上），请先在游戏里验证新战役。" % size
        result = {
            "campaign": active_campaign,
            "cache_path": str(cache_path),
            "source_path": str(appdata_startpos),
            "size": size,
            "sha256": sha256,
            "created_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "imported": False,
            "warning": warning,
            "finish": finish_info,
        }
        self._startpos_result = result
        self._startpos_state = None
        return result

    def startpos_cancel(self) -> dict:
        state = self._startpos_state
        if not state:
            return {"cancelled": False, "message": "没有待取消的 startpos 生成任务"}
        pack_key = str(state.get("pack_key") or "")
        message = ""
        with self.rpfm.op_lock:
            try:
                self.rpfm.ensure_running()
                session = self.rpfm.session()
                try:
                    ok, finished = session.call_tool(
                        "finish_startpos", {"cancel": True}, timeout=300
                    )
                    if ok and isinstance(finished, dict) and finished.get("job") is not None:
                        self._startpos_wait_job(session, finished.get("job"), 60)
                    elif not ok:
                        message = str(finished)
                except Exception as exc:
                    message = str(exc)
                finally:
                    self._startpos_close_packs(session, pack_key)
            finally:
                self._startpos_state = None
        return {"cancelled": True, "message": message}

    def startpos_import(self, campaign: str = "", note: str | None = None) -> dict:
        result = self._startpos_result
        if not result:
            raise ValueError("还没有可加入工程的 startpos 生成结果")
        if result.get("imported"):
            raise ValueError("这个 startpos 结果已经加入过工程；如需重复加入，请重新生成")
        active_campaign = self._startpos_require_campaign(campaign or result.get("campaign") or "main_attila")
        if active_campaign != result.get("campaign"):
            raise ValueError("生成结果属于 %s，不是 %s" % (result.get("campaign"), active_campaign))
        cache_path = Path(str(result.get("cache_path") or ""))
        if not cache_path.is_file():
            raise ValueError("生成结果缓存文件不存在：%s" % cache_path)
        session = self._edit_session()
        content = cache_path.read_bytes()
        target_path = "campaigns/%s/startpos.esf" % active_campaign
        layer = next(
            (item for item in (session.get("layers") or [])
             if item.get("id") == session.get("current_layer_id")),
            {},
        )
        operation = {
            "kind": "startpos_import",
            "name": "写入生成的 startpos：%s" % active_campaign,
            "source_type": layer.get("source_type") or "manual",
            "source_detail": "Startpos 生成 / %s" % active_campaign,
            "target": {
                "type": "startpos", "campaign": active_campaign,
                "path": target_path, "source_path": result.get("source_path"),
                "cache_path": result.get("cache_path"), "size": result.get("size"),
                "sha256": result.get("sha256"),
            },
            "note": str(note or "").strip(),
        }
        added = self.projects.add_file_changes(
            session["open_project_id"], int(session["current_layer_id"]),
            [{"path": target_path, "operation": "replace", "content": content}],
            operation=operation,
        )
        result["imported"] = True
        result["imported_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
        result["imported_layer_id"] = int(session["current_layer_id"])
        result["imported_project_id"] = session["open_project_id"]
        return {
            "imported": True,
            "campaign": active_campaign,
            "path": target_path,
            "size": result.get("size"),
            "sha256": result.get("sha256"),
            "layer_id": int(session["current_layer_id"]),
            "operation_id": added.get("operation_id"),
            "revision": added.get("revision"),
            "result": self._startpos_public_result(),
        }

    def model_slot_apply(self, object_type: str, key: str, row_key: str,
                         slot_path, kind: str, old_path: str, new_path: str,
                         apply_all: bool = False, new_variant_name: str = "",
                         note: str | None = None, plan_only: bool = False) -> dict:
        session = self._edit_session()
        object_type = str(object_type or "")
        key = str(key or "")
        row_key = str(row_key or "")
        slot_list = slot_path if isinstance(slot_path, list) else [
            part for part in str(slot_path or "").split("/") if part
        ]
        slot_list = [str(part) for part in slot_list]
        kind = "rigid" if str(kind or "").lower() == "rigid" else "vmd"
        old_norm = model_tools.norm_path(old_path)
        new_norm = model_tools.norm_path(new_path)
        if not object_type or not key:
            raise ValueError("缺少业务对象类型或 key")
        if not slot_list or not old_norm or not new_norm:
            raise ValueError("缺少槽位或部件路径")
        if old_norm == new_norm:
            raise ValueError("新旧部件相同，没有发生变化")
        info = self.object_model_info(object_type, key, row_key or None)
        if info.get("system") != "vmd_variants":
            raise ValueError("该对象没有可编辑的 VMD 变体")
        rows = info.get("variant_rows") or []
        selected = next((row for row in rows if row.get("row_key") == row_key), None)
        if selected is None:
            raise ValueError("当前选中的变体行不存在")
        if object_type == "mounts":
            apply_all = False
        current_variant = str(selected.get("variant") or "")
        if not current_variant:
            raise ValueError("当前变体行没有 variant")
        current_model = info.get("model") or {}
        selected_group = next((
            group for group in (current_model.get("slots") or [])
            if (group.get("slot_path") or []) == slot_list
            and group.get("kind") == kind
            and model_tools.norm_path(group.get("path")) == old_norm
        ), None)
        if selected_group is None:
            raise ValueError("当前 VMD 的该槽位里没有这个部件")
        bindings = self._model_bindings().get("vmd_objects") or {}
        binding = bindings.get(object_type) if isinstance(bindings.get(object_type), dict) else {}
        variant_table = str(binding.get("variant_table") or "")
        variant_column = str(binding.get("variant_column") or "variant")
        variant_field = str(binding.get("variant_field") or "")
        with self._data_view() as view:
            entries = self._view_resource_entries(view)
            if new_norm not in entries:
                raise ValueError("目标部件不存在：%s" % new_path)
            expected_kind = "component" if kind == "vmd" else "rigid"
            if model_tools.model_asset_kind(new_norm) != expected_kind:
                raise ValueError("目标部件类型不匹配：需要%s部件" % ("VMD " if kind == "vmd" else "RigidModel "))
            content, _source, _change = self._view_resource_content(view, current_model.get("path") or "")
            if content is None:
                raise ValueError("当前 VMD 文件不存在")
            text, _encoding = self._model_decode_text(content)
            root, error = model_tools.parse_vmd_text(text)
            if error:
                raise ValueError(error)
            new_reference = model_tools.reference_text_from_path(new_norm)
            replaced = model_tools.replace_component_reference(
                root, slot_list, kind, old_norm, new_reference
            )
            if not replaced:
                raise ValueError("没有找到要替换的部件引用")
            new_text = model_tools.vmd_to_text(root)
            new_signature = model_tools.vmd_signature_root(root)
            index = self._model_vmd_index(view)
            matches = [
                item for item in (index.get("signatures") or {}).get(new_signature, [])
                if item.get("variant") != current_variant
            ]
            created = False
            matched = False
            target_variant = ""
            new_file_path = ""
            file_content = None
            variants_rows = self._view_table_rows(view, "variants")
            variant_names = {
                str(row.get("variant_name") or "")
                for row in variants_rows.values()
            }
            if plan_only:
                if matches:
                    matched_names = sorted(item.get("variant") or "" for item in matches)
                    return {
                        "applied": False, "plan_only": True, "needs_name": False,
                        "matched": matched_names, "target_variant": matched_names[0],
                        "default_name": "", "signature": new_signature,
                        "message": "已找到相同组合的现有 VMD",
                    }
                existing_names = set(variant_names)
                for items in (index.get("signatures") or {}).values():
                    for item in items:
                        existing_names.add(str(item.get("variant") or ""))
                default_name = model_tools.default_variant_name(
                    key, slot_list[-1] if slot_list else "part", existing_names
                )
                return {
                    "applied": False, "plan_only": True, "needs_name": True,
                    "matched": [], "target_variant": "",
                    "default_name": default_name, "signature": new_signature,
                    "message": "没有找到相同组合的 VMD，需要新建变体",
                }
            if matches:
                target_variant = sorted(item.get("variant") or "" for item in matches)[0]
                matched = True
            else:
                requested = str(new_variant_name or "").strip().casefold()
                if not requested:
                    existing_names = set(variant_names)
                    for items in (index.get("signatures") or {}).values():
                        for item in items:
                            existing_names.add(str(item.get("variant") or ""))
                    default_name = model_tools.default_variant_name(
                        key, slot_list[-1] if slot_list else "part", existing_names
                    )
                    return {
                        "applied": False, "needs_name": True,
                        "default_name": default_name,
                        "matched": [], "target_variant": "",
                        "signature": new_signature,
                        "message": "没有找到相同组合的 VMD，请输入新变体名称",
                    }
                ok, reason = model_tools.valid_model_name(requested)
                if not ok:
                    raise ValueError(reason)
                if requested in variant_names:
                    raise ValueError("变体名称已存在：%s" % requested)
                target_variant = requested
                new_file_path = model_tools.vmd_path_for_variant(requested)
                if new_file_path in entries:
                    raise ValueError("VMD 文件已存在：%s" % new_file_path)
                file_content = new_text.encode("utf-8")
                created = True
            target_rows = rows if (apply_all and variant_table) else [selected]
            changes = []
            if object_type == "mounts":
                if str((selected or {}).get("variant") or "") != target_variant:
                    if not variant_field:
                        raise ValueError("坐骑模型字段未配置")
                    changes.append({
                        "kind": "db", "operation": "update", "table_name": "mounts",
                        "row_key": key, "column": variant_field, "new_value": target_variant,
                    })
            else:
                if not variant_table:
                    raise ValueError("当前对象没有变体表配置")
                for row in target_rows:
                    if str(row.get("variant") or "") == target_variant:
                        continue
                    changes.append({
                        "kind": "db", "operation": "update", "table_name": variant_table,
                        "row_key": row.get("row_key"), "column": variant_column,
                        "new_value": target_variant,
                    })
            if target_variant not in variant_names:
                changes.append({
                    "kind": "db", "operation": "insert", "table_name": "variants",
                    "values": {"variant_name": target_variant},
                })
            files = []
            if created:
                files.append({
                    "path": new_file_path, "operation": "add", "content": file_content,
                })
            if not changes and not files:
                raise ValueError("没有发生变化")
            current_layer = next(
                (layer for layer in (session.get("layers") or [])
                 if layer.get("id") == session.get("current_layer_id")),
                {},
            )
            operation = {
                "kind": "model_edit",
                "name": "替换模型部件：%s" % (
                    selected_group.get("part_type") or " / ".join(slot_list)
                ),
                "source_type": current_layer.get("source_type") or "manual",
                "source_detail": "%s / %s / %s" % (object_type, key, " / ".join(slot_list)),
                "target": {
                    "type": "model", "object_id": object_type, "object_key": key,
                    "row_key": selected.get("row_key") or "", "slot_path": slot_list,
                    "old_path": old_norm, "new_path": new_norm,
                    "target_variant": target_variant, "matched": matched,
                    "created": created, "apply_all": bool(apply_all and variant_table),
                },
                "note": str(note or "").strip(),
            }
            result = self.projects.add_changes_and_files(
                session["open_project_id"], int(session["current_layer_id"]),
                changes=changes, files=files, operation=operation,
            )
            return {
                "applied": True, "needs_name": False, "matched": matched,
                "created": created, "target_variant": target_variant,
                "new_file_path": new_file_path if created else "",
                "target_rows": len(target_rows), "updated_rows": sum(
                    1 for change in changes
                    if change.get("operation") == "update" and change.get("table_name") != "variants"
                ),
                "operation_id": result.get("operation_id"),
                "revision": result.get("revision"),
                "signature": new_signature,
            }

    def model_slots_apply(self, object_type: str, key: str, row_key: str,
                          changes, apply_all: bool = False,
                          new_variant_name: str = "", note: str | None = None,
                          plan_only: bool = False) -> dict:
        """一次性把一个 VMD 里的多个部件替换合并成一次 VMD 变更。"""
        session = self._edit_session()
        object_type = str(object_type or "")
        key = str(key or "")
        row_key = str(row_key or "")
        if not object_type or not key:
            raise ValueError("缺少业务对象类型或 key")
        if not isinstance(changes, list) or not changes:
            raise ValueError("缺少模型部件改动")
        normalized = []
        seen = {}
        for raw in changes:
            if not isinstance(raw, dict):
                raise ValueError("模型部件改动格式无效")
            slot_list = raw.get("slot_path") if isinstance(raw.get("slot_path"), list) else [
                part for part in str(raw.get("slot_path") or "").split("/") if part
            ]
            slot_list = [str(part) for part in slot_list]
            kind = "rigid" if str(raw.get("kind") or "").lower() == "rigid" else "vmd"
            old_norm = model_tools.norm_path(raw.get("old_path") or "")
            new_norm = model_tools.norm_path(raw.get("new_path") or "")
            if not slot_list or not old_norm or not new_norm:
                raise ValueError("缺少槽位或部件路径")
            if old_norm == new_norm:
                raise ValueError("新旧部件相同，没有发生变化")
            change_key = (tuple(slot_list), kind, old_norm)
            if change_key in seen:
                if seen[change_key] != new_norm:
                    raise ValueError("同一槽位部件存在多个不同的新部件")
                continue
            seen[change_key] = new_norm
            normalized.append({
                "slot_path": slot_list, "kind": kind,
                "old_path": old_norm, "new_path": new_norm,
            })
        info = self.object_model_info(object_type, key, row_key or None)
        if info.get("system") != "vmd_variants":
            raise ValueError("该对象没有可编辑的 VMD 变体")
        rows = info.get("variant_rows") or []
        selected = next((row for row in rows if row.get("row_key") == row_key), None)
        if selected is None:
            raise ValueError("当前选中的变体行不存在")
        if object_type == "mounts":
            apply_all = False
        current_variant = str(selected.get("variant") or "")
        if not current_variant:
            raise ValueError("当前变体行没有 variant")
        current_model = info.get("model") or {}
        slots = current_model.get("slots") or []
        selected_groups = []
        for item in normalized:
            group = next((
                slot for slot in slots
                if (slot.get("slot_path") or []) == item["slot_path"]
                and slot.get("kind") == item["kind"]
                and model_tools.norm_path(slot.get("path")) == item["old_path"]
            ), None)
            if group is None:
                raise ValueError("当前 VMD 的该槽位里没有这个部件：%s" % " / ".join(item["slot_path"]))
            selected_groups.append(group)
        bindings = self._model_bindings().get("vmd_objects") or {}
        binding = bindings.get(object_type) if isinstance(bindings.get(object_type), dict) else {}
        variant_table = str(binding.get("variant_table") or "")
        variant_column = str(binding.get("variant_column") or "variant")
        variant_field = str(binding.get("variant_field") or "")
        with self._data_view() as view:
            entries = self._view_resource_entries(view)
            for item in normalized:
                new_norm = item["new_path"]
                if new_norm not in entries:
                    raise ValueError("目标部件不存在：%s" % new_norm)
                expected_kind = "component" if item["kind"] == "vmd" else "rigid"
                if model_tools.model_asset_kind(new_norm) != expected_kind:
                    raise ValueError("目标部件类型不匹配：需要%s部件" % (
                        "VMD " if item["kind"] == "vmd" else "RigidModel "
                    ))
            content, _source, _change = self._view_resource_content(view, current_model.get("path") or "")
            if content is None:
                raise ValueError("当前 VMD 文件不存在")
            text, _encoding = self._model_decode_text(content)
            root, error = model_tools.parse_vmd_text(text)
            if error:
                raise ValueError(error)
            for item in normalized:
                new_reference = model_tools.reference_text_from_path(item["new_path"])
                replaced = model_tools.replace_component_reference(
                    root, item["slot_path"], item["kind"], item["old_path"], new_reference
                )
                if not replaced:
                    raise ValueError("没有找到要替换的部件引用：%s" % " / ".join(item["slot_path"]))
            new_text = model_tools.vmd_to_text(root)
            new_signature = model_tools.vmd_signature_root(root)
            index = self._model_vmd_index(view)
            matches = [
                item for item in (index.get("signatures") or {}).get(new_signature, [])
                if item.get("variant") != current_variant
            ]
            created = False
            matched = False
            target_variant = ""
            new_file_path = ""
            file_content = None
            variants_rows = self._view_table_rows(view, "variants")
            variant_names = {
                str(row.get("variant_name") or "")
                for row in variants_rows.values()
            }
            name_slot = normalized[-1]["slot_path"][-1] if normalized[-1]["slot_path"] else "part"

            def existing_variant_names():
                names = set(variant_names)
                for items in (index.get("signatures") or {}).values():
                    for item in items:
                        names.add(str(item.get("variant") or ""))
                return names

            if plan_only:
                if matches:
                    matched_names = sorted({item.get("variant") or "" for item in matches if item.get("variant")})
                    return {
                        "applied": False, "plan_only": True, "needs_name": False,
                        "matched": matched_names, "target_variant": matched_names[0],
                        "default_name": "", "signature": new_signature,
                        "changes": normalized,
                        "message": "已找到相同组合的现有 VMD",
                    }
                default_name = model_tools.default_variant_name(
                    key, name_slot, existing_variant_names()
                )
                return {
                    "applied": False, "plan_only": True, "needs_name": True,
                    "matched": [], "target_variant": "",
                    "default_name": default_name, "signature": new_signature,
                    "changes": normalized,
                    "message": "没有找到相同组合的 VMD，需要新建变体",
                }
            if matches:
                target_variant = sorted({item.get("variant") or "" for item in matches if item.get("variant")})[0]
                matched = True
            else:
                requested = str(new_variant_name or "").strip().casefold()
                if not requested:
                    return {
                        "applied": False, "needs_name": True,
                        "default_name": model_tools.default_variant_name(
                            key, name_slot, existing_variant_names()
                        ),
                        "matched": [], "target_variant": "",
                        "signature": new_signature, "changes": normalized,
                        "message": "没有找到相同组合的 VMD，请输入新变体名称",
                    }
                ok, reason = model_tools.valid_model_name(requested)
                if not ok:
                    raise ValueError(reason)
                if requested in variant_names:
                    raise ValueError("变体名称已存在：%s" % requested)
                target_variant = requested
                new_file_path = model_tools.vmd_path_for_variant(requested)
                if new_file_path in entries:
                    raise ValueError("VMD 文件已存在：%s" % new_file_path)
                file_content = new_text.encode("utf-8")
                created = True
            target_rows = rows if (apply_all and variant_table) else [selected]
            changes_db = []
            if object_type == "mounts":
                if str((selected or {}).get("variant") or "") != target_variant:
                    if not variant_field:
                        raise ValueError("坐骑模型字段未配置")
                    changes_db.append({
                        "kind": "db", "operation": "update", "table_name": "mounts",
                        "row_key": key, "column": variant_field, "new_value": target_variant,
                    })
            else:
                if not variant_table:
                    raise ValueError("当前对象没有变体表配置")
                for row in target_rows:
                    if str(row.get("variant") or "") == target_variant:
                        continue
                    changes_db.append({
                        "kind": "db", "operation": "update", "table_name": variant_table,
                        "row_key": row.get("row_key"), "column": variant_column,
                        "new_value": target_variant,
                    })
            if target_variant not in variant_names:
                changes_db.append({
                    "kind": "db", "operation": "insert", "table_name": "variants",
                    "values": {"variant_name": target_variant},
                })
            files = []
            if created:
                files.append({
                    "path": new_file_path, "operation": "add", "content": file_content,
                })
            if not changes_db and not files:
                raise ValueError("没有发生变化")
            current_layer = next(
                (layer for layer in (session.get("layers") or [])
                 if layer.get("id") == session.get("current_layer_id")),
                {},
            )
            part_types = []
            for group in selected_groups:
                label = str(group.get("part_type") or "").strip()
                if label and label not in part_types:
                    part_types.append(label)
            if len(normalized) == 1:
                op_name = "替换模型部件：%s" % (
                    part_types[0] if part_types else " / ".join(normalized[-1]["slot_path"])
                )
            else:
                suffix = "（%s）" % "、".join(part_types[:3]) if part_types else ""
                op_name = "替换模型部件：%d 项%s" % (len(normalized), suffix)
            revision_target = {
                "type": "model", "object_id": object_type, "object_key": key,
                "row_key": selected.get("row_key") or "",
                "slot_path": normalized[-1]["slot_path"] if len(normalized) == 1 else [],
                "old_path": normalized[-1]["old_path"] if len(normalized) == 1 else "",
                "new_path": normalized[-1]["new_path"] if len(normalized) == 1 else "",
                "changes": [
                    {
                        "slot_path": item["slot_path"], "kind": item["kind"],
                        "old_path": item["old_path"], "new_path": item["new_path"],
                    }
                    for item in normalized
                ],
                "target_variant": target_variant, "matched": matched,
                "created": created, "apply_all": bool(apply_all and variant_table),
            }
            operation = {
                "kind": "model_edit", "name": op_name,
                "source_type": current_layer.get("source_type") or "manual",
                "source_detail": "%s / %s / %d 个部件" % (object_type, key, len(normalized)),
                "target": revision_target,
                "note": str(note or "").strip(),
            }
            result = self.projects.add_changes_and_files(
                session["open_project_id"], int(session["current_layer_id"]),
                changes=changes_db, files=files, operation=operation,
            )
            return {
                "applied": True, "needs_name": False, "matched": matched,
                "created": created, "target_variant": target_variant,
                "new_file_path": new_file_path if created else "",
                "target_rows": len(target_rows), "updated_rows": sum(
                    1 for change in changes_db
                    if change.get("operation") == "update" and change.get("table_name") != "variants"
                ),
                "changes": normalized,
                "operation_id": result.get("operation_id"),
                "revision": result.get("revision"),
                "signature": new_signature,
            }

    def model_variant_apply(self, object_type: str, key: str, row_key: str,
                            new_variant: str, apply_all: bool = False,
                            note: str | None = None) -> dict:
        """把兵种/海军/坐骑的 variant key 直接改为另一个现有 VMD。"""
        session = self._edit_session()
        object_type = str(object_type or "")
        key = str(key or "")
        row_key = str(row_key or "")
        target_variant = str(new_variant or "").strip().casefold()
        if not object_type or not key:
            raise ValueError("缺少业务对象类型或 key")
        if not target_variant:
            raise ValueError("缺少目标模型 key")
        info = self.object_model_info(object_type, key, row_key or None)
        if info.get("system") != "vmd_variants":
            raise ValueError("该对象没有可更换的模型 key")
        rows = info.get("variant_rows") or []
        selected = next((row for row in rows if row.get("row_key") == row_key), None)
        if selected is None:
            raise ValueError("当前选中的变体行不存在")
        if object_type == "mounts":
            apply_all = False
        bindings = self._model_bindings().get("vmd_objects") or {}
        binding = bindings.get(object_type) if isinstance(bindings.get(object_type), dict) else {}
        variant_table = str(binding.get("variant_table") or "")
        variant_column = str(binding.get("variant_column") or "variant")
        variant_field = str(binding.get("variant_field") or "")
        with self._data_view() as view:
            entries = self._view_resource_entries(view)
            target_path = model_tools.vmd_path_for_variant(target_variant)
            if target_path not in entries:
                raise ValueError("目标模型 VMD 不存在：%s" % target_variant)
            if model_tools.model_asset_kind(target_path) != "variant":
                raise ValueError("目标模型不是顶层 VMD 变体：%s" % target_variant)
            changes = []
            target_rows = rows if (apply_all and variant_table) else [selected]
            if object_type == "mounts":
                if str(selected.get("variant") or "") != target_variant:
                    if not variant_field:
                        raise ValueError("坐骑模型字段未配置")
                    changes.append({
                        "kind": "db", "operation": "update", "table_name": "mounts",
                        "row_key": key, "column": variant_field, "new_value": target_variant,
                    })
            else:
                if not variant_table:
                    raise ValueError("当前对象没有变体表配置")
                for row in target_rows:
                    if str(row.get("variant") or "") == target_variant:
                        continue
                    changes.append({
                        "kind": "db", "operation": "update", "table_name": variant_table,
                        "row_key": row.get("row_key"), "column": variant_column,
                        "new_value": target_variant,
                    })
            variants_rows = self._view_table_rows(view, "variants")
            variant_names = {
                str(row.get("variant_name") or "")
                for row in variants_rows.values()
            }
            if target_variant not in variant_names:
                changes.append({
                    "kind": "db", "operation": "insert", "table_name": "variants",
                    "values": {"variant_name": target_variant},
                })
            if not changes:
                raise ValueError("模型 key 没有变化")
            current_layer = next(
                (layer for layer in (session.get("layers") or [])
                 if layer.get("id") == session.get("current_layer_id")),
                {},
            )
            previous_variant = str(selected.get("variant") or "")
            operation = {
                "kind": "model_key_change",
                "name": "更换模型 key：%s → %s" % (previous_variant, target_variant),
                "source_type": current_layer.get("source_type") or "manual",
                "source_detail": "%s / %s" % (object_type, key),
                "target": {
                    "type": "model", "object_id": object_type, "object_key": key,
                    "row_key": selected.get("row_key") or "",
                    "previous_variant": previous_variant,
                    "target_variant": target_variant,
                    "apply_all": bool(apply_all and variant_table),
                    "matched": False, "created": False, "method": "variant_key",
                },
                "note": str(note or "").strip(),
            }
            result = self.projects.add_changes_and_files(
                session["open_project_id"], int(session["current_layer_id"]),
                changes=changes, files=[], operation=operation,
            )
            return {
                "applied": True, "target_variant": target_variant,
                "previous_variant": previous_variant,
                "target_rows": len(target_rows), "updated_rows": sum(
                    1 for change in changes
                    if change.get("operation") == "update" and change.get("table_name") != "variants"
                ),
                "operation_id": result.get("operation_id"),
                "revision": result.get("revision"),
            }

    def model_card_list(self, q: str = "", limit: int = 500) -> dict:
        limit = max(1, min(int(limit or 500), 1000))
        query = str(q or "").strip().casefold()
        prefix = "ui/units/icons/"
        with self._data_view() as view:
            entries = self._view_resource_entries(view)
            items = []
            for key, entry in entries.items():
                if not key.startswith(prefix) or not key.endswith(".png"):
                    continue
                card_key = key[len(prefix):-4]
                if query and query not in key and query not in card_key:
                    continue
                items.append({
                    "key": card_key,
                    "path": entry.get("path") or key,
                    "size": int(entry.get("size") or 0),
                    "source": entry.get("source"),
                    "operation": entry.get("operation"),
                })
            items.sort(key=lambda item: item.get("key") or "")
            return {
                "snapshot": view.get("sid"),
                "project_id": view.get("project_id"),
                "path": prefix,
                "total": len(items),
                "items": items[:limit],
            }

    def model_card_apply(self, object_type: str, key: str, row_key: str,
                         new_card: str, apply_all: bool = False,
                         note: str | None = None) -> dict:
        session = self._edit_session()
        object_type = str(object_type or "")
        key = str(key or "")
        target_card = str(new_card or "").strip()
        if object_type not in ("units", "naval_units"):
            raise ValueError("只有兵种和海军单位可以更换单位卡")
        if not target_card:
            raise ValueError("缺少目标单位卡")
        ok, reason = model_tools.valid_model_name(target_card)
        if not ok:
            raise ValueError(reason)
        info = self.object_model_info(object_type, key, row_key or None)
        if info.get("system") != "vmd_variants":
            raise ValueError("该对象没有可编辑的单位卡")
        rows = info.get("variant_rows") or []
        selected = next((row for row in rows if row.get("row_key") == row_key), None)
        if selected is None:
            raise ValueError("当前选中的变体行不存在")
        if object_type == "mounts":
            raise ValueError("坐骑没有单位卡")
        bindings = self._model_bindings().get("vmd_objects") or {}
        binding = bindings.get(object_type) if isinstance(bindings.get(object_type), dict) else {}
        variant_table = str(binding.get("variant_table") or "unit_variants")
        with self._data_view() as view:
            target_path = "ui/units/icons/%s.png" % target_card.casefold()
            if target_path not in self._view_resource_entries(view):
                raise ValueError("单位卡图片不存在：%s" % target_path)
        target_rows = rows if apply_all else [selected]
        changes = []
        for row in target_rows:
            if str(row.get("unit_card") or "") == target_card:
                continue
            changes.append({
                "kind": "db", "operation": "update", "table_name": variant_table,
                "row_key": row.get("row_key"), "column": "unit_card", "new_value": target_card,
            })
        if not changes:
            raise ValueError("单位卡没有变化")
        layer = next(
            (item for item in (session.get("layers") or [])
             if item.get("id") == session.get("current_layer_id")),
            {},
        )
        previous = str(selected.get("unit_card") or "")
        operation = {
            "kind": "unit_card_edit",
            "name": "更换单位卡：%s → %s" % (previous, target_card),
            "source_type": layer.get("source_type") or "manual",
            "source_detail": "%s / %s" % (object_type, key),
            "target": {
                "type": "model", "object_id": object_type, "object_key": key,
                "row_key": selected.get("row_key") or "",
                "previous_unit_card": previous, "target_unit_card": target_card,
                "apply_all": bool(apply_all), "method": "unit_card",
            },
            "note": str(note or "").strip(),
        }
        result = self.projects.add_changes(
            session["open_project_id"], int(session["current_layer_id"]),
            changes, operation=operation,
        )
        return {
            "applied": True, "target_unit_card": target_card,
            "previous_unit_card": previous, "target_rows": len(target_rows),
            "updated_rows": len(changes), "apply_all": bool(apply_all),
            "operation_id": result.get("operation_id"),
            "revision": result.get("revision"),
        }

    def _unit_card_resolve_parts(self, view, vmd_path: str) -> list[dict]:
        parts = []
        seen = set()
        stack = []

        def read_vmd(path: str):
            key = model_tools.norm_path(path)
            if not key.endswith(model_tools.VMD_EXT):
                return None
            content, _source, _change = self._view_resource_content(view, key)
            if content is None:
                return None
            text, _encoding = self._model_decode_text(content)
            root, error = model_tools.parse_vmd_text(text)
            if error:
                return None
            return root

        def add_part(path: str, slot_path: list[str], attach_point: str, node=None):
            key = model_tools.norm_path(path)
            if not key.endswith(model_tools.RIGID_EXT):
                return
            attrs = {}
            tint = None
            if node is not None:
                attrs = {
                    "mask0": str(node.get("mask0") or "0"),
                    "mask1": str(node.get("mask1") or "1"),
                    "mask2": str(node.get("mask2") or "2"),
                    "decal_diffuse": str(node.get("decal_diffuse") or ""),
                    "decal_normal": str(node.get("decal_normal") or ""),
                }
                tint_node = node.find("TINT")
                if tint_node is not None:
                    tint = {
                        "red": tint_node.get("red") or "",
                        "green": tint_node.get("green") or "",
                        "blue": tint_node.get("blue") or "",
                        "random_range": tint_node.get("random_range") or "",
                    }
            signature = (
                key, attach_point or "", tuple(slot_path),
                attrs.get("mask0", ""), attrs.get("mask1", ""), attrs.get("mask2", ""),
                attrs.get("decal_diffuse", ""), attrs.get("decal_normal", ""),
                json.dumps(tint, sort_keys=True) if tint else "",
            )
            if signature in seen:
                return
            seen.add(signature)
            parts.append({
                "path": key,
                "name": key.rsplit("/", 1)[-1],
                "slot_path": list(slot_path),
                "attach_point": attach_point or "",
                "mask0": attrs.get("mask0", "0"),
                "mask1": attrs.get("mask1", "1"),
                "mask2": attrs.get("mask2", "2"),
                "decal_diffuse": attrs.get("decal_diffuse", ""),
                "decal_normal": attrs.get("decal_normal", ""),
                "tint": tint,
            })

        def process_slots(node, prefix: list[str], attach_point: str):
            for child in list(node):
                if not isinstance(child.tag, str) or child.tag.upper() != "SLOT":
                    continue
                slot_name = str(child.get("name") or "")
                slot_attach = str(child.get("attach_point") or attach_point or "")
                candidate = None
                for item in list(child):
                    if not isinstance(item.tag, str):
                        continue
                    if item.tag.upper() in ("VARIANT_MESH", "VARIANT_MESH_REFERENCE"):
                        candidate = item
                        break
                if candidate is None:
                    continue
                process_candidate(candidate, prefix + [slot_name], slot_attach)
                if len(parts) >= 200:
                    return

        def process_candidate(node, prefix: list[str], attach_point: str):
            if len(parts) >= 200:
                return
            tag = node.tag.upper()
            if tag == "VARIANT_MESH_REFERENCE":
                target = node.get("definition")
                if target:
                    process_vmd(target, prefix, attach_point)
                return
            if tag != "VARIANT_MESH":
                return
            model_path = node.get("model")
            if model_path:
                lower = str(model_path).casefold()
                if lower.endswith(model_tools.RIGID_EXT):
                    add_part(model_path, prefix, attach_point, node)
                elif lower.endswith(model_tools.VMD_EXT):
                    process_vmd(model_path, prefix, attach_point)
            process_slots(node, prefix, attach_point)

        def process_vmd(path: str, prefix: list[str], attach_point: str):
            if len(parts) >= 200:
                return
            key = model_tools.norm_path(path)
            if key in stack:
                return
            root = read_vmd(key)
            if root is None:
                return
            stack.append(key)
            try:
                process_slots(root, prefix, attach_point)
            finally:
                stack.pop()

        process_vmd(vmd_path, [], "")
        return parts

    def _unit_card_colors(self, view, faction: str, variant: str,
                          unit_key: str) -> dict:
        faction = str(faction or "").strip()
        variant = str(variant or "").strip()
        unit_key = str(unit_key or "").strip()

        def clean(value):
            text = str(value or "").strip().lstrip("#").upper()
            return text if len(text) == 6 else ""

        def row_colors(data):
            data = data if isinstance(data, dict) else {}
            return {
                "primary": clean(data.get("primary_colour_hex")),
                "secondary": clean(data.get("secondary_colour_hex")),
                "tertiary": clean(data.get("tertiary_colour_hex")),
            }

        if faction:
            for row in (self._view_table_rows(view, "unit_variants_colours") or {}).values():
                data = row if isinstance(row, dict) else {}
                if str(data.get("faction") or "") != faction:
                    continue
                if str(data.get("soldier_type") or "soldier").casefold() not in ("soldier", ""):
                    continue
                if str(data.get("unit_variant") or "") not in (variant, unit_key):
                    continue
                colors = row_colors(data)
                if colors["primary"]:
                    colors["source"] = "unit_variants_colours"
                    return colors
            for row in (self._view_table_rows(view, "faction_uniform_colours") or {}).values():
                data = row if isinstance(row, dict) else {}
                if str(data.get("faction_name") or "") != faction:
                    continue
                colors = row_colors(data)
                if colors["primary"]:
                    colors["source"] = "faction_uniform_colours"
                    return colors
            faction_row = (self._view_table_rows(view, "factions") or {}).get(faction) or {}
            colors = row_colors(faction_row)
            if colors["primary"]:
                if not colors["tertiary"]:
                    colors["tertiary"] = colors["secondary"] or colors["primary"]
                colors["source"] = "factions"
                return colors
        return {}

    def _unit_card_unit_profile(self, land_row: dict) -> dict:
        row = land_row if isinstance(land_row, dict) else {}
        category = str(row.get("category") or "").strip().casefold()
        land_class = str(row.get("class") or "").strip().casefold()
        melee_weapon = str(row.get("primary_melee_weapon") or "").strip().casefold()
        missile_weapon = str(row.get("primary_missile_weapon") or "").strip().casefold()
        ranged = (
            "ranged" in category
            or "mis" in land_class
            or (bool(missile_weapon) and category not in ("inf_melee", "inf_pik", "cav_melee"))
        )
        pike = "pik" in land_class or "pike" in melee_weapon
        return {"ranged": ranged, "pike": pike}

    def _unit_card_assign_roles(self, parts: list[dict], info: dict,
                                land_row: dict | None = None) -> list[dict]:
        """给 VMD 部件标注主武器/盾牌/背后，供 UI 分类和缺省插槽回退使用。

        判定规则：远程单位优先取 missile 部件作主武器，否则取 melee 主武器；
        盾牌单独走左手；其余武器、弹药和副武器放背后。分类来自当前 VMD
        顶层槽位的武器分类（model.slots[].weapon）。游戏姿势下武器优先按
        VMD attach_point 的原生骨骼插槽摆放，这里的角色映射只作回退。
        """
        slots = (info.get("model") or {}).get("slots") or []
        action = info.get("action") or {}
        for part in parts:
            path = [str(item) for item in (part.get("slot_path") or [])]
            matched = {}
            for slot in slots:
                candidate = [str(item) for item in (slot.get("slot_path") or [])]
                if candidate and len(candidate) <= len(path) and path[:len(candidate)] == candidate:
                    matched = slot
                    break
            weapon = matched.get("weapon") or {}
            part["weapon_type"] = str(weapon.get("type_key") or "")
            part["weapon_kind"] = str(weapon.get("weapon_kind") or "")
            part["weapon_key"] = str(weapon.get("weapon_key") or "")
            part["weapon_name"] = str(weapon.get("weapon_name") or "")
            part["weapon_label"] = str(
                weapon.get("type_label") or weapon.get("weapon_name") or ""
            )

        def path_text(part):
            return " ".join(str(item) for item in (part.get("slot_path") or [])).casefold()

        def is_missile_part(part):
            return (
                str(part.get("weapon_kind") or "").casefold() == "missile"
                or str(part.get("weapon_type") or "").casefold() in model_tools.MISSILE_WEAPON_TYPES
            )

        def is_melee_part(part):
            return (
                str(part.get("weapon_kind") or "").casefold() == "melee"
                or str(part.get("weapon_type") or "").casefold() in model_tools.MELEE_WEAPON_TYPES
            )

        weapon_parts = [
            part for part in parts
            if "shield" not in path_text(part) and (
                part.get("weapon_kind") or part.get("weapon_type") or "weapons" in path_text(part)
            )
        ]
        profile = self._unit_card_unit_profile(land_row or {})
        main = None
        if profile.get("ranged") and str(action.get("primary_missile_weapon") or ""):
            main = next(
                (part for part in weapon_parts if is_missile_part(part) and part.get("weapon_type") != "ammo"),
                None,
            )
        if main is None:
            main = next(
                (part for part in weapon_parts if is_melee_part(part)),
                None,
            )
        if main is None:
            main = next(
                (part for part in weapon_parts if is_missile_part(part) and part.get("weapon_type") != "ammo"),
                None,
            )
        if main is None:
            main = next(
                (part for part in weapon_parts if part.get("weapon_type") != "ammo"),
                None,
            )
        if main is None:
            main = next(iter(weapon_parts), None)
        back_index = 0
        for part in parts:
            if "shield" in path_text(part):
                part["role"] = "shield"
                part["role_label"] = "盾牌"
            elif part is main:
                part["role"] = "main"
                part["role_label"] = "主武器"
            elif part in weapon_parts:
                part["role"] = "back"
                part["role_label"] = "背后"
                part["back_index"] = back_index
                back_index += 1
            else:
                part["role"] = ""
                part["role_label"] = ""
        return parts

    def _unit_card_mount_pose_offset(self, view, mount_type: str) -> dict:
        """读取坐骑自身站立动画的根骨位移。

        骑手 RIDER_STAND 的根骨已经在坐骑站立坐标系中；如果坐骑仍用绑定
        姿势，马根骨比站立姿势落后 0.724 米，骑手视觉上就会落到马颈上。
        目前只补马：骆驼/象的 stand 根位移会改变当前已确认的卡面构图，
        等单独确认后再接入。
        """
        entry = {
            "horse": (
                "horse_r2",
                "animations/rome2/riders/horse_rider/cycles/horse/horse_stand.anim",
            ),
        }.get(str(mount_type or "").strip().casefold())
        if not entry:
            return {}
        skeleton_name, anim_path = entry
        try:
            skeleton_content, _source, _change = self._view_resource_content(
                view, "animations/skeletons/%s.anim" % skeleton_name,
            )
            anim_content, _source, _change = self._view_resource_content(
                view, anim_path,
            )
            if not skeleton_content or not anim_content:
                return {}
            skeleton = skeleton_tools.parse_skeleton_anim(skeleton_content)
            clip = skeleton_tools.parse_animation_anim(anim_content, 0, skeleton)
            bones = skeleton.get("bones") or []
            root_index = next(
                (index for index, bone in enumerate(bones) if bone.get("parent") == -1),
                0,
            )
            rest_world = bones[root_index].get("world") if bones else None
            pose_bones = clip.get("bones") or []
            pose_world = pose_bones[root_index].get("world") if len(pose_bones) > root_index else None
            if not rest_world or not pose_world:
                return {}
            return {
                "x": round(float(pose_world[0][3]) - float(rest_world[0][3]), 6),
                "y": round(float(pose_world[1][3]) - float(rest_world[1][3]), 6),
                "z": round(float(pose_world[2][3]) - float(rest_world[2][3]), 6),
                "source": anim_path,
            }
        except Exception:
            return {}

    def _unit_card_companions(self, view, info: dict) -> list[dict]:
        """解析会随单位卡一起出现的坐骑和动物（只用于卡面拼装）。

        单位顶层 VMD 只描述骑手；坐骑外观来自 mounts.variant，动物（战犬）
        来自 land_units.animal 对应的 animal_<animal>.variantmeshdefinition。
        这些部件在卡面里保持模型的静止站姿，不参与骑手骨架蒙皮；骑乘姿势
        放在骑手下方，非骑乘姿势和动物放在人物旁边。
        """
        action = info.get("action") or {}
        companions = []
        mount_key = str(action.get("mount_key") or "").strip()
        if mount_key:
            mount_row = (self._view_table_rows(view, "mounts") or {}).get(mount_key) or {}
            mount_variant = str(mount_row.get("variant") or "").strip()
            if mount_variant:
                mount_path = model_tools.vmd_path_for_variant(mount_variant)
                mount_parts = self._unit_card_resolve_parts(view, mount_path)
                if mount_parts:
                    mount_type = str(action.get("mount_type") or "").strip().casefold()
                    names = {"horse": "战马", "camel": "骆驼", "elephant": "战象"}
                    companion = {
                        "kind": "mount",
                        "name": names.get(mount_type, "坐骑"),
                        "key": mount_key,
                        "type": mount_type,
                        "variant": mount_variant,
                        "variant_path": mount_path,
                        "parts": mount_parts,
                    }
                    root_offset = self._unit_card_mount_pose_offset(view, mount_type)
                    if root_offset:
                        companion["pose_root_offset"] = root_offset
                    companions.append(companion)
        land_unit = str(action.get("land_unit") or "").strip()
        if land_unit:
            land_row = (self._view_table_rows(view, "land_units") or {}).get(land_unit) or {}
            animal = str(land_row.get("animal") or "").strip()
            try:
                animal_count = int(float(land_row.get("num_animals") or 0))
            except (TypeError, ValueError):
                animal_count = 0
            if animal and animal_count > 0:
                animal_variant = "animal_%s" % animal.casefold()
                animal_path = model_tools.vmd_path_for_variant(animal_variant)
                animal_parts = self._unit_card_resolve_parts(view, animal_path)
                if animal_parts:
                    companions.append({
                        "kind": "animal",
                        "name": "战犬" if animal.casefold() == "wardog" else animal,
                        "key": animal,
                        "type": "animal",
                        "variant": animal_variant,
                        "variant_path": animal_path,
                        "parts": animal_parts,
                        "count": animal_count,
                    })
        return companions

    def _unit_card_fragment_entries(self, view, fragment: str) -> list[tuple[str, str]]:
        name = str(fragment or "").strip()
        if not name:
            return []
        if not name.casefold().endswith(".txt"):
            name += ".txt"
        content, _source, _change = self._view_resource_content(
            view, "animations/animation_fragments/" + name,
        )
        if not content:
            return []
        text = content.decode("utf-8-sig", errors="replace")
        entries = []
        for line in text.splitlines():
            if "filename" not in line:
                continue
            match = re.search(r'filename\s*=\s*"([^"]+)"', line)
            if not match:
                continue
            label = line.split("\t", 1)[0].strip()
            if label and match.group(1):
                entries.append((label, match.group(1)))
        return entries

    def _unit_card_pose_context(self, view, action: dict, land_row: dict) -> dict:
        fragments = [str(item) for item in (action.get("fragments") or []) if item]
        preferred_fragments = []
        fallback_fragments = []
        for fragment in reversed(fragments):
            lower = fragment.casefold()
            if "matched_combat" in lower or "cinematic" in lower:
                fallback_fragments.append(fragment)
            else:
                preferred_fragments.append(fragment)
        labels = {}
        for fragment in preferred_fragments + fallback_fragments:
            for label, filename in self._unit_card_fragment_entries(view, fragment):
                if label and filename and label not in labels:
                    labels[label] = {
                        "label": label, "fragment": fragment, "anim": filename,
                    }

        mount_type = str(action.get("mount_type") or "").strip().casefold()
        mounted = bool(mount_type)
        profile = self._unit_card_unit_profile(land_row or {})
        ranged = bool(profile.get("ranged"))
        pike = bool(profile.get("pike"))

        if mounted:
            if ranged:
                preferred = (
                    "RIDER_SHOOT_READY", "RIDER_FIRE_FORWARD_LEVEL",
                    "RIDER_ATTACK_1", "RIDER_COMBAT_READY",
                    "STAND", "RIDER_STAND",
                )
            else:
                preferred = (
                    "RIDER_ATTACK_1", "RIDER_COMBAT_READY", "RIDER_CHARGE",
                    "RIDER_ATTACK_2", "STAND", "RIDER_STAND",
                )
        elif ranged:
            preferred = (
                "AIM", "SHOOT_READY", "FIRE",
                "ATTACK_1", "COMBAT_READY", "STAND",
            )
        elif pike:
            preferred = (
                "PIKE_FRONT_ATTACK_1", "PIKE_FRONT_ATTACK_2",
                "ATTACK_1", "COMBAT_READY", "STAND",
            )
        else:
            preferred = ("ATTACK_1", "COMBAT_READY", "ATTACK_2", "STAND")

        allowed_options = []
        for label in CARD_POSE_LABEL_ORDER:
            if label not in labels:
                continue
            if mounted:
                if label.startswith("RIDER_") or label == "STAND":
                    allowed_options.append(label)
            elif not label.startswith("RIDER_"):
                allowed_options.append(label)
        if not allowed_options:
            allowed_options = [label for label in CARD_POSE_LABEL_ORDER if label in labels]
        options = []
        for label in list(preferred) + allowed_options:
            if label in allowed_options and label not in options:
                options.append(label)
        return {
            "labels": labels,
            "preferred": list(preferred),
            "options": options,
            "mounted": mounted,
            "ranged": ranged,
        }

    def _unit_card_select_pose(self, view, pose_context: dict, skeleton: dict,
                               requested_label: str = "",
                               requested_frame=None) -> dict:
        labels = pose_context.get("labels") or {}
        candidates = []
        requested_label = str(requested_label or "").strip()
        if requested_label and requested_label in labels:
            candidates.append(requested_label)
        for label in candidates:
            entry = labels.get(label) or {}
            anim_path = str(entry.get("anim") or "")
            if not anim_path:
                continue
            content, _source, _change = self._view_resource_content(view, anim_path)
            if not content:
                continue
            try:
                header = skeleton_tools.parse_animation_anim(content, 0, skeleton)
            except Exception:
                continue
            frame_count = int(header.get("frame_count") or 0)
            if frame_count <= 0:
                continue
            frame = None
            if label == requested_label and requested_frame is not None:
                try:
                    frame = max(0, min(int(requested_frame), frame_count - 1))
                except (TypeError, ValueError):
                    frame = None
            if frame is None:
                frame = 0 if label in ("STAND", "RIDER_STAND") else int(round((frame_count - 1) * 0.5))
            try:
                clip = header if frame == 0 else skeleton_tools.parse_animation_anim(content, frame, skeleton)
            except Exception:
                clip = header
                frame = 0
            clip_by_name = {
                str(bone.get("name") or ""): bone
                for bone in (clip.get("bones") or [])
            }
            pose_local = []
            pose_world = []
            world_by_name = {}
            valid = True
            for bone in (skeleton.get("bones") or []):
                name = str(bone.get("name") or "")
                clip_bone = clip_by_name.get(name)
                if not clip_bone or not clip_bone.get("local") or not clip_bone.get("world"):
                    valid = False
                    break
                pose_local.append(clip_bone["local"])
                pose_world.append(clip_bone["world"])
                world_by_name[name] = clip_bone["world"]
            if not valid:
                continue
            return {
                "pose": {
                    "local": pose_local,
                    "world": pose_world,
                    "world_by_name": world_by_name,
                },
                "selected": {
                    "label": label,
                    "name": CARD_POSE_LABEL_NAMES.get(label, label),
                    "frame": frame,
                    "frame_count": frame_count,
                    "fps": float(clip.get("frame_rate") or 0),
                    "play_time": float(clip.get("play_time") or 0),
                    "anim": anim_path,
                    "fragment": entry.get("fragment") or "",
                    "requested": bool(requested_label and label == requested_label),
                    "standing": False,
                },
                "error": "",
            }
        if requested_label:
            return {"pose": None, "selected": None, "error": "没有找到可用的动作姿态：%s" % requested_label}
        return {"pose": None, "selected": None, "error": "没有指定动作姿态"}

    def unit_card_preview(self, object_type: str, key: str,
                          row_key: str | None = None, pose_label: str = "",
                          frame=None) -> dict:
        object_type = str(object_type or "")
        if object_type != "units":
            raise ValueError("单位卡生成只支持单位")
        info = self.object_model_info("units", key, row_key or None)
        if info.get("system") != "vmd_variants":
            raise ValueError("该对象没有可生成的单位卡")
        action = info.get("action") or {}
        model = info.get("model") or {}
        if not model.get("path") or not model.get("exists"):
            raise ValueError("当前 variant 没有可用的 VMD")
        variant = str(model.get("variant") or "")
        skeleton_name = str(action.get("skeleton_type") or "rome_man_game").strip() or "rome_man_game"
        with self._data_view() as view:
            parts = self._unit_card_resolve_parts(view, model.get("path") or "")
            if not parts:
                raise ValueError("没有从 VMD 解析到可渲染的 RigidModel 部件")
            land_rows = self._view_table_rows(view, "land_units") or {}
            land_row = land_rows.get(str(action.get("land_unit") or "")) or {}
            self._unit_card_assign_roles(parts, info, land_row)
            companions = self._unit_card_companions(view, info)
            skeleton_content, _source, _change = self._view_resource_content(
                view, "animations/skeletons/%s.anim" % skeleton_name,
            )
            if skeleton_content is None:
                raise ValueError("缺少骨架文件：animations/skeletons/%s.anim" % skeleton_name)
            try:
                skeleton = skeleton_tools.parse_skeleton_anim(skeleton_content)
            except Exception as exc:
                raise ValueError("解析骨架失败：%s" % exc)
            standing = skeleton_tools.standing_pose(skeleton)
            pose_context = {"labels": {}, "preferred": [], "options": []}
            standing_selected = {
                "label": CARD_POSE_STANDING_LABEL,
                "name": CARD_POSE_STANDING_NAME,
                "frame": 0,
                "frame_count": 0,
                "fps": 0.0,
                "play_time": 0.0,
                "anim": "",
                "fragment": "",
                "requested": False,
                "standing": True,
            }
            pose_selected = standing_selected
            pose_error = ""
            pose = standing
            requested_pose = str(pose_label or "").strip()
            auto_pose = not requested_pose
            try:
                pose_context = self._unit_card_pose_context(view, action, land_row)
                labels = pose_context.get("labels") or {}
                if auto_pose:
                    mounted = bool(pose_context.get("mounted"))
                    game_options = list(pose_context.get("options") or [])
                    default_label = "RIDER_STAND" if mounted else "STAND"
                    if default_label in labels:
                        requested_pose = default_label
                    elif mounted:
                        requested_pose = next(
                            (label for label in game_options if label.startswith("RIDER_")),
                            "",
                        )
                    else:
                        requested_pose = game_options[0] if game_options else ""
                if requested_pose and requested_pose != CARD_POSE_STANDING_LABEL:
                    if requested_pose not in labels:
                        pose_error = "没有这个动作：%s" % requested_pose
                    else:
                        pose_result = self._unit_card_select_pose(
                            view, pose_context, skeleton, requested_pose, frame,
                        )
                        if pose_result.get("pose"):
                            pose = pose_result["pose"]
                            pose_selected = pose_result["selected"]
                            pose_error = ""
                            if auto_pose:
                                pose_selected["requested"] = False
                        else:
                            pose_error = pose_result.get("error") or ""
            except Exception as exc:
                pose = standing
                pose_selected = standing_selected
                pose_error = "读取动作姿态失败：%s" % exc
            if not (pose_context.get("options") or []) and not pose_error:
                pose_error = "当前兵种没有可用的动作片段，使用固定站姿。"
            world = pose.get("world_by_name") or {}
            skeleton_bones = []
            for index, bone in enumerate(skeleton.get("bones") or []):
                rest_world = bone.get("world")
                stand_world = standing["world"][index]
                pose_world = pose["world"][index]
                rest_local = bone.get("local")
                pose_local = pose["local"][index]
                skeleton_bones.append({
                    "name": bone.get("name") or "",
                    "parent": bone.get("parent"),
                    "rest_local": [
                        rest_local[r][c] for r in range(4) for c in range(4)
                    ] if rest_local else [],
                    "pose_local": [
                        pose_local[r][c] for r in range(4) for c in range(4)
                    ] if pose_local else [],
                    "rest_world": [
                        rest_world[r][c] for r in range(4) for c in range(4)
                    ] if rest_world else [],
                    "stand_world": [
                        stand_world[r][c] for r in range(4) for c in range(4)
                    ] if stand_world else [],
                    "pose_world": [
                        pose_world[r][c] for r in range(4) for c in range(4)
                    ] if pose_world else [],
                })
            hand_mapping = {
                "weapon_01": "bn_righthand",
                "weapon_02": "bn_righthand",
                "weapon_03": "bn_lefthand",
                "weapon_04": "bn_lefthand",
                "weapon_05": "bn_righthand",
            }
            back_bone = next((
                name for name in ("bn_spine2", "bn_spine1", "bn_spine", "bn_hips")
                if name in world
            ), "")
            identity = [1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0,
                        0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0]
            for part in parts:
                attach = str(part.get("attach_point") or "")
                original = hand_mapping.get(attach)
                role = str(part.get("role") or "")
                if role == "main":
                    target = "bn_righthand"
                elif role == "shield":
                    target = "bn_lefthand"
                elif role == "back":
                    target = back_bone
                else:
                    target = original
                if target not in world:
                    target = original if original in world else ""
                matrix = world.get(target) if target else None
                part["attach_bone"] = target
                part["hand"] = target
                part["matrix"] = (
                    [matrix[r][c] for r in range(4) for c in range(4)]
                    if matrix else list(identity)
                )
            selected_row = next((
                row for row in (info.get("variant_rows") or [])
                if row.get("row_key") == info.get("selected_row_key")
            ), {})
            colors = self._unit_card_colors(
                view, selected_row.get("faction") or "",
                selected_row.get("variant") or variant, key,
            )
        blender_path = cfgmod.resolve_blender()
        return {
            "object_type": object_type,
            "unit_key": key,
            "row_key": info.get("selected_row_key") or "",
            "variant": variant,
            "variant_path": model.get("path") or "",
            "skeleton": skeleton_name,
            "skeleton_bones": skeleton_bones,
            "pose": (pose_selected or {}).get("label") or "standing",
            "pose_options": ([{
                "label": CARD_POSE_STANDING_LABEL,
                "name": CARD_POSE_STANDING_NAME,
            }] if not (pose_context.get("options") or []) else []) + [
                {
                    "label": label,
                    "name": CARD_POSE_LABEL_NAMES.get(label, label),
                }
                for label in (pose_context.get("options") or [])
            ],
            "pose_selected": pose_selected,
            "pose_error": pose_error,
            "land_unit": action.get("land_unit") or "",
            "mount_key": action.get("mount_key") or "",
            "mount_type": action.get("mount_type") or "",
            "parts": parts,
            "companions": companions,
            "card": info.get("card") or {},
            "card_key": next((
                row.get("unit_card") for row in (info.get("variant_rows") or [])
                if row.get("row_key") == info.get("selected_row_key")
            ), "") or "",
            "warnings": info.get("warnings") or [],
            "variant_rows": info.get("variant_rows") or [],
            "can_generate": True,
            "colors": colors,
            "blender": {
                "available": bool(blender_path and Path(blender_path).is_file()),
                "path": blender_path,
            },
        }

    def unit_card_save(self, object_type: str, key: str, row_key: str,
                       card_key: str, png_base64: str, apply_all: bool = False,
                       note: str | None = None) -> dict:
        session = self._edit_session()
        object_type = str(object_type or "")
        if object_type != "units":
            raise ValueError("单位卡生成只支持单位")
        card_key = str(card_key or "").strip().casefold()
        if not card_key:
            raise ValueError("请输入新单位卡 key")
        ok, reason = model_tools.valid_model_name(card_key)
        if not ok:
            raise ValueError(reason)
        info = self.object_model_info("units", key, row_key or None)
        if info.get("system") != "vmd_variants":
            raise ValueError("该对象没有可写入的单位卡")
        rows = info.get("variant_rows") or []
        selected = next((row for row in rows if row.get("row_key") == row_key), None)
        if selected is None:
            raise ValueError("当前选中的变体行不存在")
        text = str(png_base64 or "").strip()
        if text.startswith("data:") and "," in text:
            text = text.split(",", 1)[1]
        if not text:
            raise ValueError("缺少单位卡 PNG 数据")
        try:
            import base64
            import io
            from PIL import Image
            raw = base64.b64decode(text, validate=True)
            image = Image.open(io.BytesIO(raw)).convert("RGBA")
            if image.size != (64, 152):
                image = image.resize((64, 152), Image.Resampling.LANCZOS)
            output = io.BytesIO()
            image.save(output, format="PNG")
            content = output.getvalue()
        except Exception as exc:
            raise ValueError("单位卡 PNG 无效：%s" % exc)
        bindings = self._model_bindings().get("vmd_objects") or {}
        binding = bindings.get("units") if isinstance(bindings.get("units"), dict) else {}
        variant_table = str(binding.get("variant_table") or "unit_variants")
        with self._data_view() as view:
            target_path = "ui/units/icons/%s.png" % card_key
            exists = target_path in self._view_resource_entries(view)
        target_rows = rows if apply_all else [selected]
        changes = []
        for row in target_rows:
            if str(row.get("unit_card") or "") == card_key:
                continue
            changes.append({
                "kind": "db", "operation": "update", "table_name": variant_table,
                "row_key": row.get("row_key"), "column": "unit_card", "new_value": card_key,
            })
        layer = next(
            (item for item in (session.get("layers") or [])
             if item.get("id") == session.get("current_layer_id")),
            {},
        )
        previous = str(selected.get("unit_card") or "")
        operation = {
            "kind": "unit_card_generate",
            "name": "生成单位卡：%s" % card_key,
            "source_type": layer.get("source_type") or "manual",
            "source_detail": "units / %s" % key,
            "target": {
                "type": "unit_card", "object_type": "units", "object_key": key,
                "row_key": selected.get("row_key") or "",
                "previous_unit_card": previous, "target_unit_card": card_key,
                "apply_all": bool(apply_all), "variant": info.get("model", {}).get("variant") or "",
                "path": target_path,
            },
            "note": str(note or "").strip(),
        }
        result = self.projects.add_changes_and_files(
            session["open_project_id"], int(session["current_layer_id"]),
            changes=changes,
            files=[{
                "path": target_path,
                "operation": "replace" if exists else "add",
                "content": content,
            }],
            operation=operation,
        )
        return {
            "saved": True, "card_key": card_key, "path": target_path,
            "size": len(content), "rows": len(target_rows),
            "updated_rows": len(changes), "apply_all": bool(apply_all),
            "operation_id": result.get("operation_id"),
            "revision": result.get("revision"),
        }

    def _unit_card_mask_allowed(self, part: dict) -> bool:
        path = " ".join(str(item) for item in (part.get("slot_path") or [])).casefold()
        if any(token in path for token in ("skin", "hair", "beard", "eye", "teeth", "tongue")):
            return False
        return any(token in path for token in (
            "clothing", "cloaks", "helmets", "shield", "weapons", "vambraces", "greaves",
        ))

    def _unit_card_team_mask_skipped(self, part: dict) -> bool:
        path = " ".join(str(item) for item in (part.get("slot_path") or [])).casefold()
        return any(token in path for token in (
            "skin", "hair", "beard", "eye", "teeth", "tongue",
        ))

    def _unit_card_gltf_image_bytes(self, gltf: dict, image_index: int) -> bytes | None:
        images = gltf.get("images") or []
        if image_index is None or not (0 <= int(image_index) < len(images)):
            return None
        image = images[int(image_index)]
        view_index = image.get("bufferView")
        if view_index is None:
            return None
        views = gltf.get("bufferViews") or []
        buffers = gltf.get("buffers") or []
        if not (0 <= int(view_index) < len(views)):
            return None
        view = views[int(view_index)]
        buffer_index = view.get("buffer")
        if buffer_index is None or not (0 <= int(buffer_index) < len(buffers)):
            return None
        uri = str((buffers[int(buffer_index)] or {}).get("uri") or "")
        if not uri.startswith("data:"):
            return None
        raw = base64.b64decode(uri.split(",", 1)[1])
        start = int(view.get("byteOffset") or 0)
        length = int(view.get("byteLength") or 0)
        return raw[start:start + length]

    def _unit_card_prepare_masks(self, parts: list[dict], job_dir: Path) -> dict:
        masks = {}
        for part_index, part in enumerate(parts):
            if not self._unit_card_mask_allowed(part):
                continue
            try:
                data = self.model_preview(part.get("path") or "", "rigid", include_skin=True)
            except Exception:
                continue
            gltf = data.get("gltf") if isinstance(data, dict) else None
            skin = data.get("skin") if isinstance(data, dict) else None
            if not isinstance(gltf, dict) or not isinstance(skin, dict):
                continue
            meshes = gltf.get("meshes") or []
            materials = gltf.get("materials") or []
            textures = gltf.get("textures") or []
            blocks = skin.get("mesh_blocks") or []
            for block_index, block in enumerate(blocks):
                types = block.get("texture_types") or []
                if "Mask" not in types:
                    continue
                if block_index >= len(meshes):
                    continue
                primitives = meshes[block_index].get("primitives") or []
                if not primitives:
                    continue
                material_index = primitives[0].get("material")
                if material_index is None or not (0 <= int(material_index) < len(materials)):
                    continue
                material = materials[int(material_index)] or {}
                pbr = material.get("pbrMetallicRoughness") or {}
                base_texture = pbr.get("baseColorTexture") or {}
                texture_index = base_texture.get("index")
                if texture_index is None or not (0 <= int(texture_index) < len(textures)):
                    continue
                base_image = (textures[int(texture_index)] or {}).get("source")
                if base_image is None:
                    continue
                mask_offset = types.index("Mask")
                mask_image = int(base_image) + int(mask_offset)
                content = self._unit_card_gltf_image_bytes(gltf, mask_image)
                if not content:
                    continue
                path = job_dir / ("mask_%s_%s.png" % (part_index, block_index))
                path.write_bytes(content)
                masks["uc_%s_%s" % (part_index, block_index)] = str(path)
        return masks

    def _unit_card_texture_file(self, view, job_dir: Path, cache: dict,
                                path: str, preserve_alpha: bool = True) -> str:
        """Read a material texture from the current view and write it as PNG."""
        key = model_tools.norm_path(path or "")
        if not key:
            return ""
        cache_key = key + ("|alpha" if preserve_alpha else "|rgb")
        if cache_key in cache:
            return cache[cache_key]
        if key.endswith(".texture_array"):
            cache[cache_key] = ""
            return ""
        exts = (".dds", ".png", ".tga", ".jpg", ".jpeg", ".bmp", ".gif", ".webp")
        candidates = [key]
        if not key.casefold().endswith(exts):
            candidates.extend(key + ext for ext in (".dds", ".png", ".tga", ".bmp"))
        content = None
        used = ""
        for candidate in candidates:
            value, _source, _change = self._view_resource_content(view, candidate)
            if value:
                content = value
                used = candidate
                break
        if content is None:
            cache[cache_key] = ""
            return ""
        png = None
        if content.startswith(b"DDS "):
            png = model_preview_tools._dd_to_png(content)
        elif content.startswith(b"\x89PNG"):
            png = content
        else:
            try:
                import io
                from PIL import Image
                image = Image.open(io.BytesIO(content))
                image.load()
                if image.mode not in ("RGB", "RGBA"):
                    image = image.convert("RGBA")
                output = io.BytesIO()
                image.save(output, format="PNG")
                png = output.getvalue()
            except Exception:
                png = None
        if not png:
            cache[cache_key] = ""
            return ""
        if png and not preserve_alpha:
            try:
                import io
                from PIL import Image
                image = Image.open(io.BytesIO(png)).convert("RGB")
                output = io.BytesIO()
                image.save(output, format="PNG")
                png = output.getvalue()
            except Exception:
                pass
        filename = hashlib.sha1((used + "|" + str(preserve_alpha) + "|" + str(len(png))).encode("utf-8")).hexdigest()[:20] + ".png"
        target = job_dir / ("mat_" + filename)
        if not target.is_file():
            target.write_bytes(png)
        cache[cache_key] = str(target)
        return cache[cache_key]

    def _unit_card_prepare_materials(self, view, parts: list[dict],
                                     companions: list[dict], job_dir: Path,
                                     use_masks: bool = True) -> dict:
        """Extract all useful material maps for the current unit-card render.

        RPFM's glTF material exposes base colour and normal only.  The decoded
        RigidModel still lists every texture path, so read those files directly
        from the current snapshot/project and hand them to the Blender worker.
        """
        wanted = (
            "Mask", "SkinMask", "Specular", "GlossMap",
            "DecalDirtmap", "DecalDirtmask", "DecalMask",
        )
        materials = {}
        missing = []
        texture_cache = {}
        loaded = 0

        def add_part(part_index_or_seed, part, model) -> None:
            nonlocal loaded
            skin = (model or {}).get("skin") or {}
            blocks = skin.get("mesh_blocks") or []
            if not blocks:
                return
            for block_index, block in enumerate(blocks):
                name = "uc_%s_%s" % (part_index_or_seed, block_index)
                textures = {}
                for record in block.get("textures") or []:
                    tex_type = str(record.get("tex_type") or "")
                    tex_path = str(record.get("path") or "")
                    if tex_type not in wanted or not tex_path:
                        continue
                    target = self._unit_card_texture_file(
                        view, job_dir, texture_cache, tex_path, preserve_alpha=False,
                    )
                    if target:
                        textures[tex_type] = target
                        loaded += 1
                    else:
                        missing.append({
                            "material": name, "type": tex_type, "path": tex_path,
                        })
                decals = {}
                for tex_type, attr in (
                    ("DecalDiffuse", "decal_diffuse"),
                    ("DecalNormal", "decal_normal"),
                ):
                    decal_path = str(part.get(attr) or "")
                    if not decal_path or "/blank/" in decal_path.casefold():
                        continue
                    target = self._unit_card_texture_file(
                        view, job_dir, texture_cache, decal_path,
                        preserve_alpha=(tex_type == "DecalDiffuse"),
                    )
                    if target:
                        decals[tex_type] = target
                    else:
                        missing.append({
                            "material": name, "type": tex_type, "path": decal_path,
                        })
                entry = {
                    "textures": textures,
                    "decals": decals,
                    "mask0": str(part.get("mask0") or "0"),
                    "mask1": str(part.get("mask1") or "1"),
                    "mask2": str(part.get("mask2") or "2"),
                    "tint": part.get("tint"),
                    "material_name": str(block.get("material_name") or ""),
                    "apply_mask": not self._unit_card_team_mask_skipped(part),
                }
                materials[name] = entry

        for part_index, part in enumerate(parts):
            try:
                model = self.model_preview(part.get("path") or "", "rigid", include_skin=True)
            except Exception:
                continue
            add_part(part_index, part, model)

        # Companion material names mirror views-unitcard.js: the seed starts at
        # 10000 and increments once for each companion part that loads.
        seed = 10000
        for companion in companions or []:
            for part in companion.get("parts") or []:
                try:
                    model = self.model_preview(part.get("path") or "", "rigid", include_skin=True)
                except Exception:
                    seed += 1
                    continue
                add_part(seed, part, model)
                seed += 1
        return {
            "materials": materials,
            "report": {
                "material_count": len(materials),
                "texture_count": loaded,
                "missing": missing[:80],
                "missing_count": len(missing),
                "use_masks": bool(use_masks),
            },
        }

    def unit_card_render(self, glb_base64: str, unit_key: str,
                         row_key: str | None = None, width: int = 512,
                         samples: int = 48, use_masks: bool = True,
                         lighting: str = "official") -> dict:
        blob = str(glb_base64 or "").strip()
        if blob.startswith("data:") and "," in blob:
            blob = blob.split(",", 1)[1]
        if not blob:
            raise ValueError("缺少 GLB 数据")
        try:
            glb = base64.b64decode(blob)
        except Exception as exc:
            raise ValueError("GLB 数据无效：%s" % exc)
        if glb[:4] != b"glTF":
            raise ValueError("不是有效的 GLB 文件")
        # 大型坐骑（如战象）的顶点/部件总量会让 GLB 超过旧的 64MB 上限；
        # 上限只防止误传超大文件，保留足够空间给完整坐骑卡面。
        if len(glb) > 192 * 1024 * 1024:
            raise ValueError("GLB 文件太大，不能执行 Blender 渲染")
        blender_path = cfgmod.resolve_blender()
        if not blender_path or not Path(blender_path).is_file():
            raise ValueError("未找到 Blender，请在设置页配置 blender_path")
        preview = self.unit_card_preview("units", unit_key, row_key or None)
        parts = preview.get("parts") or []
        width = max(64, min(int(width or 512), 1536))
        height = int(round(width * 152 / 64))
        samples = max(8, min(int(samples or 48), 256))
        job_dir = cfgmod.CACHE_DIR / "unitcard_blender" / os.urandom(8).hex()
        job_dir.mkdir(parents=True, exist_ok=True)
        try:
            glb_path = job_dir / "scene.glb"
            glb_path.write_bytes(glb)
            with self._data_view() as view:
                material_data = self._unit_card_prepare_materials(
                    view, parts, preview.get("companions") or [],
                    job_dir, use_masks=use_masks,
                )
            output_path = job_dir / "render.png"
            job_path = job_dir / "job.json"
            job = {
                "glb_path": str(glb_path),
                "output_path": str(output_path),
                "width": width,
                "height": height,
                "samples": samples,
                "colors": preview.get("colors") or {},
                "materials": material_data["materials"],
                "use_masks": bool(use_masks),
                "lighting": str(lighting or "official"),
            }
            job_path.write_text(json.dumps(job, ensure_ascii=False, indent=2), encoding="utf-8")
            worker = cfgmod.WORKBENCH_DIR / "wb" / "blender_unitcard.py"
            command = [
                blender_path, "--background", "--factory-startup",
                "--python-exit-code", "1", "--python", str(worker),
                "--", str(job_path),
            ]
            started = time.time()
            completed = subprocess.run(
                command, cwd=str(cfgmod.WORKBENCH_DIR), capture_output=True,
                text=True, encoding="utf-8", errors="replace", timeout=900,
            )
            elapsed_ms = int((time.time() - started) * 1000)
            if completed.returncode != 0 or not output_path.is_file():
                log = ((completed.stdout or "") + "\n" + (completed.stderr or "")).strip()
                raise ValueError("Blender 渲染失败：%s" % log[-2400:])
            content = output_path.read_bytes()
            return {
                "png_base64": base64.b64encode(content).decode("ascii"),
                "width": width,
                "height": height,
                "elapsed_ms": elapsed_ms,
                "report": material_data["report"],
                "materials": material_data["report"],
            }
        finally:
            shutil.rmtree(job_dir, ignore_errors=True)

    def model_rename(self, path: str, new_name: str, note: str | None = None) -> dict:
        session = self._edit_session()
        old_path = model_tools.norm_path(path)
        new_name = str(new_name or "").strip().casefold()
        if not old_path:
            raise ValueError("缺少模型路径")
        ok, reason = model_tools.valid_model_name(new_name)
        if not ok:
            raise ValueError(reason)
        kind = model_tools.model_asset_kind(old_path)
        if kind not in ("variant", "component", "rigid"):
            raise ValueError("当前模型类型不支持重命名")
        directory = old_path.rsplit("/", 1)[0] if "/" in old_path else ""
        ext = model_tools.RIGID_EXT if kind == "rigid" else model_tools.VMD_EXT
        new_path = (directory + "/" if directory else "") + new_name + ext
        if new_path == old_path:
            raise ValueError("新名称与当前名称相同")
        with self._data_view() as view:
            entries = self._view_resource_entries(view)
            if new_path in entries:
                raise ValueError("模型文件已存在：%s" % new_path)
            content, _source, _change = self._view_resource_content(view, old_path)
            if content is None:
                raise ValueError("模型文件不存在：%s" % old_path)
            old_variant = model_tools.variant_name_from_vmd_path(old_path)
            new_reference = model_tools.reference_text_from_path(new_path)
            index = self._model_vmd_index(view)
            if kind == "rigid":
                parents = list(index.get("rigid_parents", {}).get(old_path, []))
            else:
                parents = list(index.get("parents", {}).get(old_path, []))
            if len(parents) > 200:
                raise ValueError("引用该模型的父模型太多（%d 个），暂不支持批量重命名" % len(parents))
            changes = []
            file_changes = []
            db_refs = {"items": [], "total": 0, "truncated": False}
            variants_rows = self._view_table_rows(view, "variants")
            variant_names = {str(row.get("variant_name") or "") for row in variants_rows.values()}
            if kind == "variant":
                if new_name in variant_names:
                    raise ValueError("变体名称已存在：%s" % new_name)
                db_refs = self._model_db_references(view, old_variant, limit=None)
                if db_refs.get("total", 0) > 200:
                    raise ValueError("引用该变体的数据行太多（%d 行），暂不支持批量重命名" % db_refs.get("total", 0))
                for ref in db_refs.get("items") or []:
                    changes.append({
                        "kind": "db", "operation": "update",
                        "table_name": ref.get("table"), "row_key": ref.get("row_key"),
                        "column": ref.get("column"), "new_value": new_name,
                    })
                if new_name not in variant_names:
                    changes.append({
                        "kind": "db", "operation": "insert", "table_name": "variants",
                        "values": {"variant_name": new_name},
                    })
            for parent_path in parents:
                parent_content, _psource, _pchange = self._view_resource_content(view, parent_path)
                if parent_content is None:
                    continue
                ptext, _pencoding = self._model_decode_text(parent_content)
                proot, perror = model_tools.parse_vmd_text(ptext)
                if perror:
                    continue
                if kind == "rigid":
                    replaced = model_tools.replace_all_rigid_references(proot, old_path, new_reference)
                else:
                    replaced = model_tools.replace_all_definition_references(proot, old_path, new_reference)
                if replaced:
                    file_changes.append({
                        "path": parent_path, "operation": "replace",
                        "content": model_tools.vmd_to_text(proot).encode("utf-8"),
                    })
            file_changes.append({"path": new_path, "operation": "add", "content": content})
            deleted_old = False
            if self.resources.base_file(view["sid"], old_path) is None:
                file_changes.append({"path": old_path, "operation": "delete"})
                deleted_old = True
            if not changes and not file_changes:
                raise ValueError("没有发生变化")
            current_layer = next(
                (layer for layer in (session.get("layers") or [])
                 if layer.get("id") == session.get("current_layer_id")),
                {},
            )
            operation = {
                "kind": "model_rename",
                "name": "重命名模型：%s → %s" % (
                    model_tools.component_name(old_path), new_name),
                "source_type": current_layer.get("source_type") or "manual",
                "source_detail": "模型对象 / %s" % old_path,
                "target": {
                    "type": "model_asset", "path": old_path, "new_path": new_path,
                    "old_name": model_tools.component_name(old_path),
                    "new_name": new_name, "kind": kind,
                    "db_refs": db_refs.get("total", 0), "parent_refs": len(parents),
                },
                "note": str(note or "").strip(),
            }
            result = self.projects.add_changes_and_files(
                session["open_project_id"], int(session["current_layer_id"]),
                changes=changes, files=file_changes, operation=operation,
            )
            return {
                "applied": True, "old_path": old_path, "new_path": new_path,
                "old_name": model_tools.component_name(old_path), "new_name": new_name,
                "kind": kind, "db_refs": db_refs.get("total", 0),
                "parent_refs": len(parents), "deleted_old": deleted_old,
                "operation_id": result.get("operation_id"),
                "revision": result.get("revision"),
            }

    def _model_dictionary_labels(self, table: str) -> dict:
        try:
            curated = self.dictionary.load_curated(table)
        except Exception:
            return {}
        values = {}
        for entry in (curated.get("columns") or {}).values():
            if not isinstance(entry, dict):
                continue
            for item in entry.get("values") or []:
                raw = item.get("value")
                if raw is None:
                    continue
                label = str((item.get("zh") or {}).get("text") or "").strip()
                if label:
                    values[str(raw)] = label
        return values

    def _model_ref_display(self, ref_table: str, value) -> str:
        text = str(value or "")
        if not ref_table or not text:
            return text
        labels = self._model_dictionary_labels(ref_table)
        label = labels.get(text)
        return label or text

    def _model_weapon_classifier(self, view) -> model_tools.WeaponClassifier:
        melee_rows = list(self._view_table_rows(view, "melee_weapons").values())
        missile_rows = list(self._view_table_rows(view, "missile_weapons").values())
        return model_tools.WeaponClassifier(
            melee_rows, missile_rows,
            self._model_dictionary_labels("melee_weapons"),
            self._model_dictionary_labels("missile_weapons"),
            self._model_dictionary_labels("unit_melee_weapons_enum"),
        )

    def _model_analyze_vmd(self, text: str, classifier: model_tools.WeaponClassifier,
                           include_raw: bool = False) -> dict:
        root, error = model_tools.parse_vmd_text(text)
        if error:
            result = {
                "parse_error": error, "signature": "", "slots": [], "weapons": [],
                "weapon_types": [], "weapon_summary": [],
            }
            if include_raw:
                result["raw_xml"] = text
            return result
        groups = model_tools.flatten_slots(root)
        weapons = []
        summary = {}
        for group in groups:
            weapon = classifier.classify(group.get("name") or "")
            group["weapon"] = weapon
            if weapon.get("type_key"):
                item = {
                    "slot_path": group.get("slot_path") or [],
                    "slot": group.get("slot") or "",
                    "name": group.get("name") or "",
                    "path": group.get("path") or "",
                    "occurrences": group.get("occurrences") or 0,
                    **weapon,
                }
                weapons.append(item)
                bucket = summary.setdefault(weapon["type_key"], {
                    "type_key": weapon["type_key"], "type_label": weapon.get("type_label") or "",
                    "names": [], "slots": [],
                })
                display_name = weapon.get("weapon_name") or item["name"]
                if display_name and display_name not in bucket["names"]:
                    bucket["names"].append(display_name)
                slot_label = " / ".join(item["slot_path"]) or item["slot"]
                if slot_label and slot_label not in bucket["slots"]:
                    bucket["slots"].append(slot_label)
        weapon_types = [
            {"type_key": key, "type_label": value.get("type_label") or ""}
            for key, value in summary.items()
        ]
        result = {
            "parse_error": "", "signature": model_tools.vmd_signature_root(root),
            "slots": groups, "weapons": weapons, "weapon_types": weapon_types,
            "weapon_summary": list(summary.values()),
        }
        if include_raw:
            result["raw_xml"] = text
        return result

    def _model_vmd_info(self, view, variant: str, classifier: model_tools.WeaponClassifier,
                        include_raw: bool = False) -> dict:
        path = model_tools.vmd_path_for_variant(variant)
        content, source, change = self._view_resource_content(view, path) if path else (None, None, None)
        info = {
            "variant": str(variant or ""), "path": path, "exists": content is not None,
            "source": source, "operation": change.get("operation") if change else None,
            "size": 0, "encoding": "",
        }
        if content is None:
            info.update({
                "parse_error": "VMD 文件不存在", "signature": "", "slots": [],
                "weapons": [], "weapon_types": [], "weapon_summary": [],
            })
            if include_raw:
                info["raw_xml"] = ""
            return info
        text, encoding = self._model_decode_text(content)
        analysis = self._model_analyze_vmd(text, classifier, include_raw=include_raw)
        info.update(analysis)
        info.update({"size": len(content), "encoding": encoding})
        return info

    def _model_object_value(self, view, object_id: str, key: str, spec: str) -> str:
        value = str(spec or "")
        if value in ("key", ""):
            return str(key or "")
        if value == "land_unit":
            row = self._view_row(view, "main_units", key)
            return str((row.get("data") or {}).get("land_unit") or "")
        if value == "land_units.mount":
            land_key = self._model_object_value(view, object_id, key, "land_unit")
            if not land_key:
                return ""
            row = self._view_row(view, "land_units", land_key)
            return str((row.get("data") or {}).get("mount") or "")
        return ""

    def _model_context(self, view, context: dict, key_value: str):
        context = context if isinstance(context, dict) else {}
        table = str(context.get("table") or "")
        row = self._view_row(view, table, key_value) if table and key_value else {
            "present": False, "data": {}, "source": None,
        }
        data = row.get("data") or {}
        fields = []
        for spec in context.get("fields") or []:
            if not isinstance(spec, dict):
                continue
            column = str(spec.get("column") or "")
            raw = data.get(column)
            if raw is None:
                raw = ""
            ref_table = str(spec.get("ref_table") or "")
            display = self._model_ref_display(ref_table, raw) if ref_table else raw
            fields.append({
                "column": column, "label": spec.get("label") or column,
                "value": raw, "display": display, "ref_table": ref_table,
            })
        return {
            "table": table, "key": str(key_value or ""), "present": bool(row.get("present")),
            "source": row.get("source"), "fields": fields,
        }, data

    def _model_variant_rows(self, view, binding: dict, role_values: dict) -> list[dict]:
        variant_table = str(binding.get("variant_table") or "")
        variant_column = str(binding.get("variant_column") or "variant")
        match_column = str(binding.get("match_column") or "unit")
        if not variant_table or not role_values:
            return []
        role_order = {}
        for index, spec in enumerate(binding.get("unit_key_columns") or []):
            if isinstance(spec, dict):
                role_order[str(spec.get("role") or "")] = index
        rows = self._view_table_rows(view, variant_table)
        out = []
        for row_key, data in rows.items():
            unit_value = str(data.get(match_column) or "")
            role_info = role_values.get(unit_value)
            if role_info is None:
                continue
            role, role_label = role_info
            row = self._view_row(view, variant_table, row_key)
            out.append({
                "row_key": row_key,
                "faction": str(data.get("faction") or ""),
                "unit_key": unit_value,
                "unit_role": role,
                "unit_role_label": role_label,
                "variant": str(data.get(variant_column) or ""),
                "unit_card": str(data.get("unit_card") or ""),
                "source": row.get("source"),
            })
        out.sort(key=lambda item: (
            role_order.get(item.get("unit_role"), 99),
            0 if item.get("faction") else 1,
            item.get("faction") or "",
            item.get("variant") or "",
            item.get("unit_key") or "",
        ))
        return out

    def _model_card_info(self, view, binding: dict, card_key: str) -> dict:
        template = str(binding.get("card_icon_template") or "")
        card_key = str(card_key or "")
        if not template or not card_key:
            return {"key": card_key, "path": "", "exists": False}
        path = model_tools.norm_path(template.format(value=card_key))
        content, source, _change = self._view_resource_content(view, path)
        card = {
            "key": card_key, "path": path, "exists": content is not None,
            "source": source, "size": len(content) if content is not None else 0,
        }
        if content is not None:
            try:
                preview = build_preview(path, content)
                if preview.get("image"):
                    card["image"] = preview["image"]
                    card["width"] = preview.get("width")
                    card["height"] = preview.get("height")
            except Exception:
                pass
        return card

    def _model_related_vmd(self, view, binding: dict, object_id: str, key: str,
                           classifier: model_tools.WeaponClassifier) -> list[dict]:
        out = []
        for spec in binding.get("related_vmd") or []:
            if not isinstance(spec, dict):
                continue
            target_key = self._model_object_value(view, object_id, key, str(spec.get("key_from") or ""))
            if not target_key:
                continue
            table = str(spec.get("table") or "")
            variant_column = str(spec.get("variant_column") or "variant")
            row = self._view_row(view, table, target_key)
            data = row.get("data") or {}
            variant = str(data.get(variant_column) or "")
            fields = []
            for field_spec in spec.get("context_fields") or []:
                if not isinstance(field_spec, dict):
                    continue
                column = str(field_spec.get("column") or "")
                fields.append({
                    "column": column, "label": field_spec.get("label") or column,
                    "value": data.get(column) or "", "display": data.get(column) or "",
                })
            model = self._model_vmd_info(view, variant, classifier) if variant else {
                "variant": "", "path": "", "exists": False, "parse_error": "VMD 文件不存在",
                "slots": [], "weapons": [], "weapon_types": [], "weapon_summary": [],
            }
            out.append({
                "id": spec.get("id") or "related",
                "label": spec.get("label") or "关联模型",
                "object_type": spec.get("object_type") or "",
                "object_key": target_key,
                "variant": variant,
                "variant_exists": model.get("exists"),
                "row_key": "field:%s:%s" % (table, variant_column),
                "model": model,
                "fields": fields,
                "source": row.get("source"),
            })
        return out

    def _model_warnings(self, view, object_id: str, context_data: dict, selected_row: dict | None,
                        model: dict, classifier: model_tools.WeaponClassifier,
                        card: dict | None) -> list[dict]:
        warnings = []
        if not model.get("exists"):
            warnings.append({
                "code": "vmd_missing", "severity": "warning",
                "message": "当前 variant 没有对应的 VMD 文件：%s" % (model.get("path") or ""),
            })
            return warnings
        if model.get("parse_error"):
            warnings.append({
                "code": "vmd_parse_error", "severity": "warning",
                "message": model.get("parse_error") or "VMD 解析失败",
            })
            return warnings
        weapons = model.get("weapons") or []
        weapon_types = {
            item.get("type_key") for item in weapons
            if item.get("type_key") and item.get("type_key") != "ammo"
        }
        if object_id == "units":
            data = context_data or {}
            animation = str(data.get("man_animation") or "")
            animation_types = set(model_tools.animation_types(animation))
            if animation:
                try:
                    tables, _source, _change = self._animation_tables_in_view(view)
                    table = next((
                        item for item in tables
                        if str(item.get("name") or "").casefold() == animation.casefold()
                    ), None)
                    for fragment in (table or {}).get("fragments") or []:
                        animation_types.update(model_tools.animation_types(str(fragment)))
                except Exception:
                    pass
            for column, label in [
                ("primary_melee_weapon", "主近战武器"),
                ("primary_missile_weapon", "主远程武器"),
            ]:
                weapon_key = str(data.get(column) or "")
                if not weapon_key:
                    continue
                info = classifier.classify_weapon_key(weapon_key)
                type_key = info.get("type_key") or ""
                type_label = info.get("type_label") or ""
                if not type_key:
                    continue
                allowed_model_types = model_tools.WEAPON_MODEL_EQUIVALENTS.get(weapon_key, {type_key})
                if (type_key not in weapon_types
                        and not (allowed_model_types & weapon_types)
                        and weapon_key not in model_tools.MOUNT_ATTACK_WEAPONS):
                    warnings.append({
                        "code": "weapon_model_mismatch", "severity": "warning",
                        "message": "数据%s是%s（%s），但当前 VMD 没有识别到%s类部件" % (
                            label, type_label or type_key, weapon_key, type_label or type_key),
                    })
                if animation and not model_tools.animation_allows(type_key, animation_types):
                    warnings.append({
                        "code": "weapon_animation_mismatch", "severity": "warning",
                        "message": "数据%s类型“%s”在 man_animation（%s）中找不到对应动作" % (
                            label, type_label or type_key, animation),
                    })
            card_key = str((selected_row or {}).get("unit_card") or "")
            if card_key:
                hint = model_tools.card_type_hint(card_key)
                if hint and weapon_types and hint not in weapon_types:
                    hint_label = (
                        model_tools.MISSILE_TYPE_LABELS.get(hint)
                        or model_tools.ANIMATION_TYPE_LABELS.get(hint) or hint
                    )
                    warnings.append({
                        "code": "unit_card_type_mismatch", "severity": "warning",
                        "message": "单位卡 key“%s”看起来是%s，但当前 VMD 没有识别到%s类部件；请人工确认卡片" % (
                            card_key, hint_label, hint_label),
                    })
        if card is not None and card.get("key") and not card.get("exists"):
            warnings.append({
                "code": "unit_card_missing", "severity": "warning",
                "message": "单位卡图片不存在：%s" % (card.get("path") or ""),
            })
        return warnings

    def _model_field_asset_index(self, view) -> tuple[list, list[str]]:
        entries = self._model_asset_entries(view)
        ordered = sorted(
            (((entry.get("name") or "").casefold(), entry) for entry in entries),
            key=lambda item: item[0],
        )
        return ordered, [item[0] for item in ordered]

    def _model_field_asset_matches(self, ordered: list, names: list[str],
                                   value, limit: int = 6) -> list[dict]:
        text = str(value or "").strip().casefold()
        if len(text) < 3:
            return []
        index = bisect.bisect_left(names, text)
        matches = []
        seen = set()
        while index < len(names) and names[index].startswith(text):
            entry = ordered[index][1]
            path = str(entry.get("path") or "")
            if path and path not in seen:
                seen.add(path)
                matches.append({
                    "path": path, "name": entry.get("name") or "",
                    "kind": entry.get("kind") or "",
                })
                if len(matches) >= limit:
                    break
            index += 1
        return matches

    def _model_field_groups(self, view, object_id: str, key: str, binding: dict) -> list[dict]:
        groups = []
        asset_ordered, asset_names = self._model_field_asset_index(view)

        def matches_for(data, fields):
            matches = []
            for field in fields:
                column = str(field.get("column") or "")
                raw = data.get(column)
                if raw is None or raw == "":
                    continue
                found = self._model_field_asset_matches(asset_ordered, asset_names, raw)
                if found:
                    matches.append({
                        "column": column, "label": field.get("label") or column,
                        "value": raw, "assets": found,
                    })
            return matches

        for section in binding.get("sections") or []:
            if not isinstance(section, dict):
                continue
            table = str(section.get("table") or "")
            match = section.get("match") if isinstance(section.get("match"), dict) else {}
            match_column = str(match.get("column") or "")
            match_value = self._model_object_value(
                view, object_id, key, str(match.get("key_from") or "key")
            )
            rows = self._view_table_rows(view, table)
            fields = [f for f in (section.get("fields") or []) if isinstance(f, dict)]
            label_columns = [str(x) for x in (section.get("label_columns") or []) if x]
            limit = int(section.get("limit") or 100)
            items = []
            total = 0
            for row_key, data in rows.items():
                if match_column and str(data.get(match_column) or "") != str(match_value):
                    continue
                total += 1
                if len(items) >= limit:
                    continue
                source_row = self._view_row(view, table, row_key)
                values = {}
                for column in label_columns:
                    values[column] = data.get(column) or ""
                for field in fields:
                    column = str(field.get("column") or "")
                    raw = data.get(column)
                    values[column] = raw if raw is not None else ""
                items.append({
                    "row_key": row_key,
                    "values": values,
                    "source": source_row.get("source"),
                    "resource_matches": matches_for(data, fields),
                })
            items.sort(key=lambda item: tuple(str(item["values"].get(c) or "") for c in label_columns))
            groups.append({
                "id": section.get("id") or table,
                "name_zh": section.get("name_zh") or table,
                "table": table,
                "match_column": match_column,
                "match_value": match_value,
                "fields": [
                    {
                        "column": f.get("column") or "",
                        "label": f.get("label") or f.get("column") or "",
                        "ref_table": f.get("ref_table") or "",
                    }
                    for f in fields
                ],
                "label_columns": label_columns,
                "items": items, "total": total, "truncated": total > len(items),
            })
        fields = [f for f in (binding.get("fields") or []) if isinstance(f, dict)]
        if fields:
            table = str(binding.get("table") or "")
            row = self._view_row(view, table, key) if table else {
                "present": False, "data": {}, "source": None,
            }
            data = row.get("data") or {}
            values = {}
            for field in fields:
                column = str(field.get("column") or "")
                raw = data.get(column)
                values[column] = raw if raw is not None else ""
            groups.append({
                "id": "%s_model_fields" % object_id,
                "name_zh": binding.get("name_zh") or "模型字段",
                "table": table,
                "match_column": str(binding.get("key_column") or ""),
                "match_value": key,
                "fields": [
                    {
                        "column": f.get("column") or "",
                        "label": f.get("label") or f.get("column") or "",
                        "ref_table": f.get("ref_table") or "",
                    }
                    for f in fields
                ],
                "label_columns": [],
                "items": ([{
                    "row_key": str(key), "values": values, "source": row.get("source"),
                    "resource_matches": matches_for(data, fields),
                }] if row.get("present") else []),
                "total": 1 if row.get("present") else 0,
                "truncated": False,
            })
        return groups

    def object_model_info(self, object_id: str, key: str, row_key: str | None = None) -> dict:
        bindings = self._model_bindings()
        with self._data_view() as view:
            common = {
                "snapshot": view["sid"], "project_id": view.get("project_id"),
                "object_type": object_id, "object_key": key,
            }
            vmd_binding = (bindings.get("vmd_objects") or {}).get(object_id)
            if isinstance(vmd_binding, dict):
                return self._object_model_info_vmd(view, object_id, key, row_key, vmd_binding, common)
            field_binding = (bindings.get("field_objects") or {}).get(object_id)
            if isinstance(field_binding, dict):
                common.update({
                    "system": "model_fields",
                    "name_zh": field_binding.get("name_zh") or "模型字段",
                    "groups": self._model_field_groups(view, object_id, key, field_binding),
                })
                return common
            common.update({"system": "none", "groups": []})
            return common

    def _object_model_info_vmd(self, view, object_id: str, key: str, row_key: str | None,
                               binding: dict, common: dict) -> dict:
        classifier = self._model_weapon_classifier(view)
        context_spec = binding.get("context") if isinstance(binding.get("context"), dict) else {}
        context_key = self._model_object_value(
            view, object_id, key, str(context_spec.get("key_from") or "key")
        )
        context, context_data = self._model_context(view, context_spec, context_key)
        unit_columns = [c for c in (binding.get("unit_key_columns") or []) if isinstance(c, dict)]
        role_values = {}
        action_land_unit = ""
        if object_id == "units":
            role_by_column = {str(c.get("source_column") or ""): c for c in unit_columns}
            main_spec = role_by_column.get("unit") or {"role": "main", "label": "主单位 key"}
            land_spec = role_by_column.get("land_unit") or {"role": "land", "label": "陆地单位 key"}
            main_key = key
            land_key = self._model_object_value(view, object_id, key, "land_unit")
            action_land_unit = land_key
            role_values[main_key] = (str(main_spec.get("role") or "main"), str(main_spec.get("label") or "主单位 key"))
            if land_key and land_key != main_key:
                role_values[land_key] = (str(land_spec.get("role") or "land"), str(land_spec.get("label") or "陆地单位 key"))
        else:
            spec = unit_columns[0] if unit_columns else {"role": "naval", "label": "单位 key"}
            role_values[str(key)] = (str(spec.get("role") or "naval"), str(spec.get("label") or "单位 key"))
        variant_rows = self._model_variant_rows(view, binding, role_values)
        variant_table = str(binding.get("variant_table") or "")
        if variant_table:
            pass
        elif binding.get("variant_field"):
            variant = str((context_data or {}).get(str(binding.get("variant_field"))) or "")
            variant_rows = [{
                "row_key": "field:%s:%s" % (context.get("table") or object_id, str(binding.get("variant_field"))),
                "faction": "", "unit_key": key, "unit_role": "mount",
                "unit_role_label": "坐骑", "variant": variant,
                "unit_card": "", "source": context.get("source"),
            }]
        selected = None
        if row_key:
            selected = next((r for r in variant_rows if r.get("row_key") == row_key), None)
        if selected is None and variant_rows:
            selected = variant_rows[0]
        variant = str((selected or {}).get("variant") or "")
        model = self._model_vmd_info(view, variant, classifier) if variant else {
            "variant": "", "path": "", "exists": False, "parse_error": "VMD 文件不存在",
            "slots": [], "weapons": [], "weapon_types": [], "weapon_summary": [],
        }
        card = self._model_card_info(view, binding, str((selected or {}).get("unit_card") or ""))
        warnings = self._model_warnings(view, object_id, context_data or {}, selected, model, classifier, card)
        related = self._model_related_vmd(view, binding, object_id, key, classifier)
        action = None
        if object_id == "units" and action_land_unit:
            try:
                action = self._unit_action_info(
                    view, action_land_unit, context_data or {}, classifier,
                )
            except Exception as exc:
                action = {"error": str(exc), "land_unit": action_land_unit}
        common.update({
            "system": "vmd_variants",
            "name_zh": binding.get("name_zh") or "模型",
            "variant_rows": variant_rows,
            "selected_row_key": (selected or {}).get("row_key") or "",
            "context": context,
            "card": card,
            "model": model,
            "warnings": warnings,
            "related": related,
            "apply_all": bool(variant_table),
        })
        if action is not None:
            common["action"] = action
        return common

    # ---------- 资源文件 ----------

    @staticmethod
    def _base_resource_source(record: dict) -> dict:
        layer = record.get("layer") or {}
        return {
            "layer_id": layer.get("id"), "pack": layer.get("name"),
            "pack_kind": layer.get("kind"), "layer_group": layer.get("layer_group"),
            "kind": layer.get("kind"),
            "file": record.get("path"),
        }

    def resource_list(self, q: str = "", kind: str = "", limit: int = 100,
                      offset: int = 0) -> dict:
        limit = max(1, min(int(limit or 100), 500))
        offset = max(0, int(offset or 0))
        q_lower = str(q or "").strip().casefold()
        kind = str(kind or "").strip().lower()
        with self._data_view() as view:
            sid = view["sid"]
            overlay = view["overlay"]
            base = self.resources.base_files(sid)
            entries = {}
            for key, record in base.items():
                entries[key] = {
                    "path": record["path"], "size": record["size"],
                    "source": self._base_resource_source(record),
                    "operation": None,
                }
            if overlay is not None:
                for change in overlay.effective_file_changes(include_deleted=False):
                    entries[str(change["path"]).casefold()] = {
                        "path": change["path"], "size": change.get("size") or 0,
                        "source": change.get("source"),
                        "operation": change.get("operation"),
                    }
            items = []
            type_counts = {}
            for entry in entries.values():
                if q_lower and q_lower not in str(entry["path"]).casefold():
                    continue
                info = resource_type(entry["path"])
                type_counts[info["key"]] = type_counts.get(info["key"], 0) + 1
                if kind and kind != "all" and info["key"] != kind:
                    continue
                items.append({
                    "path": entry["path"], "size": entry["size"],
                    "type": info, "source": entry["source"],
                    "operation": entry.get("operation"),
                })
            items.sort(key=lambda item: str(item["path"]).casefold())
            total = len(items)
            return {
                "snapshot": sid, "project_id": view.get("project_id"),
                "total": total, "limit": limit, "offset": offset,
                "type_counts": type_counts,
                "items": items[offset:offset + limit],
            }

    def resource_preview(self, path: str) -> dict:
        path = str(path or "").replace("\\", "/").lstrip("/")
        if not path:
            raise KeyError("缺少资源路径")
        with self._data_view() as view:
            sid = view["sid"]
            overlay = view["overlay"]
            change = None
            content = None
            if overlay is not None:
                final = {
                    str(item["path"]).casefold(): item
                    for item in overlay.effective_file_changes(include_deleted=True)
                }
                change = final.get(path.casefold())
                if change and change.get("operation") != "delete":
                    content = overlay.effective_file_content(change["path"])
            if content is not None:
                source = change.get("source")
                size = len(content)
            else:
                record = self.resources.base_file(sid, path)
                if not record:
                    raise KeyError("资源不存在：%s" % path)
                content = self.resources.read_base_file(sid, path)
                source = self._base_resource_source(record)
                size = record["size"]
            info = resource_type(path)
            preview = build_preview(path, content)
            preview.update({
                "snapshot": sid, "project_id": view.get("project_id"),
                "path": path, "size": size, "type": info, "source": source,
                "operation": change.get("operation") if change and content is not None else None,
            })
            return preview

    def resource_raw(self, path: str) -> tuple[bytes, str]:
        path = str(path or "").replace("\\", "/").lstrip("/")
        if not path:
            raise KeyError("缺少资源路径")
        with self._data_view() as view:
            sid = view["sid"]
            overlay = view["overlay"]
            if overlay is not None:
                content = overlay.effective_file_content(path)
                if content is not None:
                    return content, Path(path).name
            record = self.resources.base_file(sid, path)
            if record:
                return self.resources.read_base_file(sid, path), Path(path).name
        raise KeyError("资源不存在：%s" % path)

    # ---------- UI 布局（twuiplug） ----------

    def ui_status(self) -> dict:
        return ui_tools.status(cfgmod.load_config())

    def ui_to_xml(self, path: str) -> dict:
        path = str(path or "").replace("\\", "/").lstrip("/")
        if not ui_tools.is_ui_layout(path):
            raise ValueError("只能编辑 UI 布局文件（ui/ 下无扩展名文件或 .ui）：%s" % path)
        content, _name = self.resource_raw(path)
        xml = ui_tools.ui_to_xml(content, cfgmod.load_config())
        return {"path": path, "size": len(content), "xml": xml}

    def ui_save(self, path: str, xml: str, note: str | None = None) -> dict:
        path = str(path or "").replace("\\", "/").lstrip("/")
        if not ui_tools.is_ui_layout(path):
            raise ValueError("只能保存 UI 布局文件（ui/ 下无扩展名文件或 .ui）：%s" % path)
        session = self._edit_session()
        data = ui_tools.xml_to_ui(str(xml or ""), cfgmod.load_config())
        result = self.projects.add_file_changes(
            session["open_project_id"], int(session["current_layer_id"]),
            [{"path": path, "operation": "replace", "content": data}],
            operation={
                "kind": "ui_edit", "name": "保存 UI：%s" % path,
                "source_detail": "twuiplug UI 编辑",
                "note": str(note or "").strip(),
            },
        )
        return {
            "path": path, "size": len(data), "project_id": session["open_project_id"],
            "layer_id": int(session["current_layer_id"]),
            "operation_id": result.get("operation_id"), "revision": result.get("revision"),
        }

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

    def open_export_dir(self) -> dict:
        path = cfgmod.EXPORT_DIR
        path.mkdir(parents=True, exist_ok=True)
        try:
            if os.name == "nt":
                os.startfile(str(path))
            elif sys.platform == "darwin":
                subprocess.Popen(["open", str(path)])
            else:
                subprocess.Popen(["xdg-open", str(path)])
        except Exception as exc:
            raise RuntimeError("无法打开导出目录：%s" % exc)
        return {"opened": True, "path": str(path)}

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
