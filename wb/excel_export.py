"""业务对象导出：列表按当前搜索条件取全部匹配行，详情可附加关联区 sheet。"""

from __future__ import annotations

import io
import json
import re
from datetime import datetime

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter


SECTION_COLUMN_LABELS = {
    "XP": ("经验值", "XP"),
    "ability": ("技能", "Ability"),
    "activated_projectile": ("触发弹药", "Activated projectile"),
    "active_time": ("持续时间", "Active time"),
    "ap_damage": ("穿甲伤害", "AP damage"),
    "building": ("建筑", "Building"),
    "building_superchain": ("建筑超级链", "Building superchain"),
    "category": ("类别", "Category"),
    "chain_category": ("建筑链类别", "Chain category"),
    "character_skill_key": ("角色技能 key", "Character skill key"),
    "class": ("兵种类型", "Class"),
    "cost_per_round": ("每回合花费", "Cost per round"),
    "culture": ("文化", "Culture"),
    "damage": ("伤害", "Damage"),
    "default_projectile": ("默认弹药", "Default projectile"),
    "display_key": ("显示 key", "Display key"),
    "effect": ("效果", "Effect"),
    "effect_bundle_key": ("效果包 key", "Effect bundle key"),
    "effect_key": ("效果 key", "Effect key"),
    "effect_scope": ("效果范围", "Effect scope"),
    "enabled": ("启用", "Enabled"),
    "faction": ("派系", "Faction"),
    "faction_group_key": ("派系组 key", "Faction group key"),
    "from": ("起始", "From"),
    "indent": ("缩进", "Indent"),
    "key": ("行标识", "Key"),
    "land_unit": ("陆地单位 key", "Land unit key"),
    "level": ("等级", "Level"),
    "level_name": ("等级名称", "Level name"),
    "military_group": ("军事组", "Military group"),
    "num_uses": ("使用次数", "Uses"),
    "points_on_creation": ("初始点数", "Points on creation"),
    "political_party_key": ("政党 key", "Political party key"),
    "precursor": ("前置", "Precursor"),
    "projectile": ("弹药", "Projectile"),
    "recharge_time": ("冷却时间", "Recharge time"),
    "research_points_required": ("所需研究点数", "Research points required"),
    "ship": ("舰船", "Ship"),
    "subculture": ("子文化", "Subculture"),
    "technology": ("科技", "Technology"),
    "technology_key": ("科技 key", "Technology key"),
    "technology_node_set": ("科技节点集", "Technology node set"),
    "tier": ("等级", "Tier"),
    "to": ("目标", "To"),
    "type": ("类型", "Type"),
    "unit": ("兵种", "Unit"),
    "unit_card": ("兵种卡片", "Unit card"),
    "value": ("数值", "Value"),
    "variant": ("变体", "Variant"),
    "weight": ("权重", "Weight"),
}

HEADER_FILL = PatternFill("solid", fgColor="2F4A66")
HEADER_FONT = Font(color="FFFFFF", bold=True)


def _clean_text(value) -> str:
    text = str(value if value is not None else "").strip()
    return text or ""


def _bilingual(zh, en) -> str:
    return "%s / %s" % (_clean_text(zh), _clean_text(en))


def _field_header(field: dict) -> str:
    field_id = _clean_text(field.get("id"))
    zh = _clean_text(field.get("name_zh")) or field_id
    en = _clean_text(field.get("name_en")) or field_id
    return _bilingual(zh, en)


def _cell_value(value):
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False)
    return value


def _section_column_labels(service) -> dict:
    labels = dict(SECTION_COLUMN_LABELS)
    for obj in getattr(service, "objects", []) or []:
        for field in obj.get("fields") or []:
            binding = field.get("binding") or {}
            column = binding.get("column")
            if binding.get("kind") != "column" or not column or column in labels:
                continue
            zh = _clean_text(field.get("name_zh"))
            en = _clean_text(field.get("name_en"))
            if zh and en:
                labels[column] = (zh, en)
    return labels


def _safe_sheet_name(raw, used: set[str], fallback: str = "Sheet") -> str:
    name = _clean_text(raw) or fallback
    name = re.sub(r"[\[\]:*?/\\]", "_", name).strip("'")
    name = name[:31] or fallback
    candidate = name
    index = 2
    while candidate.casefold() in used:
        suffix = " (%d)" % index
        candidate = name[:max(1, 31 - len(suffix))] + suffix
        index += 1
    used.add(candidate.casefold())
    return candidate


def _safe_filename_part(value, fallback: str = "export") -> str:
    text = _clean_text(value)
    text = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", text)
    text = text.strip(" ._")
    return text[:80] or fallback


def _write_header(sheet, headers: list[str]) -> None:
    for col, header in enumerate(headers, 1):
        cell = sheet.cell(row=1, column=col, value=header)
        cell.font = HEADER_FONT
        cell.fill = HEADER_FILL
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    sheet.freeze_panes = "A2"
    if headers:
        sheet.auto_filter.ref = "A1:%s1" % get_column_letter(len(headers))
    sheet.row_dimensions[1].height = 28


def _write_rows(sheet, rows: list[list], headers: list[str]) -> None:
    widths = [max(10, min(60, len(str(header)) + 2)) for header in headers]
    for row_idx, values in enumerate(rows, 2):
        for col_idx, value in enumerate(values, 1):
            cell = sheet.cell(row=row_idx, column=col_idx, value=_cell_value(value))
            cell.alignment = Alignment(vertical="top", wrap_text=True)
            text = str(_cell_value(value))
            widths[col_idx - 1] = max(widths[col_idx - 1], min(60, len(text) + 2))
    for col_idx, width in enumerate(widths, 1):
        sheet.column_dimensions[get_column_letter(col_idx)].width = width


def _build_workbook(service, object_id: str, key: str | None, q: str,
                    include_sections: bool, campaign: str | None) -> tuple[str, bytes]:
    obj = service.get_object(object_id)
    workbook = Workbook()
    sheet = workbook.active
    used_names: set[str] = set()

    if key:
        detail = service.object_detail(object_id, key, campaign=campaign)
        fields = detail.get("fields") or []
        sheet.title = _safe_sheet_name("字段 Fields", used_names)
        headers = [_field_header(field) for field in fields]
        rows = [[field.get("value") for field in fields]]
        _write_header(sheet, headers)
        _write_rows(sheet, rows, headers)
        if include_sections:
            labels = _section_column_labels(service)
            for section in detail.get("sections") or []:
                items = section.get("items") or []
                if not items:
                    continue
                section_name = section.get("name_zh") or section.get("name_en") or section.get("id") or "关联区"
                ws = workbook.create_sheet(_safe_sheet_name(section_name, used_names, "关联区"))
                columns = list(section.get("columns") or [])
                section_headers = []
                for column in columns:
                    zh, en = labels.get(column, (column, column))
                    section_headers.append(_bilingual(zh, en))
                if not section_headers:
                    section_headers = ["数据 / Data"]
                _write_header(ws, section_headers)
                section_rows = []
                for item in items:
                    data = item.get("data") or {}
                    if columns:
                        section_rows.append([data.get(column) for column in columns])
                    else:
                        section_rows.append([data])
                _write_rows(ws, section_rows, section_headers)
        filename = "%s_%s.xlsx" % (_safe_filename_part(object_id), _safe_filename_part(key, "object"))
    else:
        fields = obj.get("fields") or []
        sheet.title = _safe_sheet_name(obj.get("name_zh") or object_id, used_names, "Objects")
        headers = [_field_header(field) for field in fields]
        rows = [[value for value in row.get("values") or []] for row in service.export_rows(object_id, q)]
        _write_header(sheet, headers)
        _write_rows(sheet, rows, headers)
        filename = "%s_%s.xlsx" % (
            _safe_filename_part(object_id), datetime.now().strftime("%Y%m%d_%H%M%S"),
        )

    buffer = io.BytesIO()
    workbook.save(buffer)
    return filename, buffer.getvalue()


def build_object_workbook(service, object_id: str, key: str | None = None, q: str = "",
                          include_sections: bool = True, campaign: str | None = None) -> tuple[str, bytes]:
    return _build_workbook(service, object_id, key, q, include_sections, campaign)
