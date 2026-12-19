"""模型资源辅助：VMD 解析、部件汇总、武器类型识别和模型字段加载。

这里只做纯数据/文本处理；读取工程/快照资源、写工程改动由 service 层负责。
"""
from __future__ import annotations

import hashlib
import json
import re
import xml.etree.ElementTree as ET
from pathlib import Path

TOP_LEVEL_DIR = "variantmeshes/variantmeshdefinitions/"
COMPONENT_DIR = "variantmeshes/_variantmodels/"
VMD_EXT = ".variantmeshdefinition"
RIGID_EXT = ".rigid_model_v2"

# 模型槽位名与部件类别。用于部件列表里的中文说明，不参与数据库字段。
SLOT_PART_TYPES = {
    "weapon_1": "武器",
    "weapon_2": "武器",
    "weapon_3": "武器",
    "weapon_4": "武器",
    "shield": "盾牌",
    "shields": "盾牌",
    "boss": "盾牌凸饰",
    "helmet": "头盔",
    "helmets": "头盔",
    "clothing": "衣服",
    "cloak": "披风",
    "cloaks": "披风",
    "skin": "身体/皮肤",
    "male": "身体/皮肤",
    "female": "身体/皮肤",
    "base": "基础",
    "hair": "头发/胡须",
    "vambraces": "护臂",
    "greaves": "护腿",
    "props": "道具",
    "accessories": "饰品",
    "bodyparts": "坐骑身体",
    "bridle": "马勒/缰绳",
    "saddle": "马鞍",
    "reins": "缰绳",
}

FOLDER_PART_TYPES = {
    "weapons": "武器",
    "shield": "盾牌",
    "shields": "盾牌",
    "helmets": "头盔",
    "clothing": "衣服",
    "cloaks": "披风",
    "skin": "身体/皮肤",
    "hair_beards": "头发/胡须",
    "vambraces": "护臂",
    "greaves": "护腿",
    "bosses": "盾牌凸饰",
}

MISSILE_TYPE_LABELS = {
    "bow": "弓",
    "crossbow": "弩",
    "javelin": "标枪",
    "sling": "投石索",
    "ammo": "弹药",
    "throwing_axe": "飞斧",
    "grenade": "火罐/手雷",
    "ballista": "弩炮",
    "firepot": "火罐",
}

ANIMATION_TYPE_LABELS = {
    "sword": "剑",
    "axe": "斧",
    "spear": "矛",
    "lance": "骑枪",
    "knife": "短刀",
    "pike": "长枪",
    "bow": "弓",
    "crossbow": "弩",
    "javelin": "标枪",
    "sling": "投石索",
    "ammo": "弹药",
}

# 模型部件名的关键词兜底。精确命中武器表时优先使用武器表类型。
WEAPON_TYPE_TOKENS = [
    ("crossbow", "crossbow"),
    ("bow", "bow"),
    ("javelin", "javelin"),
    ("javellin", "javelin"),
    ("pilum", "javelin"),
    ("sling", "sling"),
    ("arrow", "ammo"),
    ("bolt", "ammo"),
    ("pike", "pike"),
    ("spear", "spear"),
    ("lance", "lance"),
    ("sword", "sword"),
    ("spatha", "sword"),
    ("gladius", "sword"),
    ("falx", "sword"),
    ("sica", "sword"),
    ("axe", "axe"),
    ("club", "axe"),
    ("mace", "axe"),
    ("hammer", "axe"),
    ("dagger", "knife"),
    ("knife", "knife"),
    ("grenade", "grenade"),
    ("firepot", "firepot"),
]

# 单位卡固定站姿用：有些 VMD 部件名不在 melee_weapons/missile_weapons 精确表里，
# 分类器会给出 weapon_kind=heuristic；角色判断要同时看 type_key，避免主远程武器
# 被当成背后武器。
MELEE_WEAPON_TYPES = {"sword", "axe", "spear", "lance", "knife", "pike", "club", "mace", "falx", "tusk"}
MISSILE_WEAPON_TYPES = {"bow", "crossbow", "javelin", "sling", "throwing_axe", "grenade", "firepot", "ballista"}

# 动作名可能用 sword 代指 dagger/knife，或用 spear 代指骑枪；只用于动作一致性提示。
# 官方动作族里 falx 同时覆盖 sword/axe 两类武器（att_falx / att_dane_axe），
# att_horse_hewer 用 sword 动作，grenade 用 throwing_axe 动作；这些等价关系
# 只影响一致性提示，不改变数据字段。
ANIMATION_EQUIVALENTS = {
    "knife": {"knife", "sword"},
    "sword": {"sword", "knife", "falx"},
    "lance": {"lance", "spear"},
    "spear": {"spear", "lance"},
    "axe": {"axe", "club", "falx", "sword"},
    "grenade": {"grenade", "throwing_axe", "axe"},
}

# 某些数据字段的武器类型和实际绑定的 VMD 部件类型不同。例如 att_horse_hewer 的
# melee_weapon_type 是 axe，但官方模型是 att_lb_horse_stabber_sword。
WEAPON_MODEL_EQUIVALENTS = {
    "att_horse_hewer": {"axe", "sword"},
}

# 战象的主近战武器是坐骑 VMD 上的象牙，不要求骑手 VMD 里再有 tusk 部件。
MOUNT_ATTACK_WEAPONS = {"att_tusk"}


def norm_path(value) -> str:
    return str(value or "").replace("\\", "/").strip().lstrip("/").casefold()


def resource_path_from_definition(value) -> str:
    """把 VMD 的 definition/model 路径转成资源目录里的规范路径。"""
    return norm_path(value)


def binding_path(value) -> str:
    """工程文件改动路径使用小写斜杠，避免 Windows 大小写差异。"""
    return norm_path(value)


def vmd_path_for_variant(variant: str) -> str:
    variant = str(variant or "").strip()
    if not variant:
        return ""
    return TOP_LEVEL_DIR + variant.casefold() + VMD_EXT


def variant_name_from_vmd_path(path: str) -> str:
    value = norm_path(path)
    if not value.startswith(TOP_LEVEL_DIR) or not value.endswith(VMD_EXT):
        return ""
    return value[len(TOP_LEVEL_DIR):-len(VMD_EXT)]


def is_top_level_vmd(path: str) -> bool:
    value = norm_path(path)
    return value.startswith(TOP_LEVEL_DIR) and value.endswith(VMD_EXT)


def is_component_vmd(path: str) -> bool:
    value = norm_path(path)
    return value.endswith(VMD_EXT) and not is_top_level_vmd(value)


def model_asset_kind(path: str) -> str:
    """模型对象分类：variant（顶层变体）、component（部件 VMD）、rigid（RigidModel）。"""
    value = norm_path(path)
    if is_top_level_vmd(value):
        return "variant"
    if is_component_vmd(value):
        return "component"
    if value.endswith(RIGID_EXT):
        return "rigid"
    return ""


def basename_without_ext(path: str, ext: str = VMD_EXT) -> str:
    value = norm_path(path)
    name = value.rsplit("/", 1)[-1]
    if ext and name.endswith(ext):
        return name[:-len(ext)]
    return name


def component_name(path: str) -> str:
    value = norm_path(path)
    if value.endswith(VMD_EXT):
        return basename_without_ext(value, VMD_EXT)
    if value.endswith(RIGID_EXT):
        return basename_without_ext(value, RIGID_EXT)
    return value.rsplit("/", 1)[-1]


def reference_text_from_path(path: str) -> str:
    """把资源路径转成 VMD 里的 definition/model 引用文本风格。"""
    value = norm_path(path)
    if value.startswith("variantmeshes/"):
        value = "VariantMeshes/" + value[len("variantmeshes/"):]
    elif value.startswith("rigidmodels/"):
        value = "RigidModels/" + value[len("rigidmodels/"):]
    value = value.replace("_variantmodels/", "_VariantModels/")
    if value.endswith(VMD_EXT):
        value = value[:-len(VMD_EXT)] + ".VariantMeshDefinition"
    return value


def default_variant_name(object_key: str, slot: str, existing: set[str] | None = None) -> str:
    base = str(object_key or "").strip().casefold()
    if base.startswith("cj_"):
        base = base[3:]
    base = re.sub(r"[^a-z0-9_.-]+", "_", base).strip("_.-") or "unit"
    slot_part = re.sub(r"[^a-z0-9_.-]+", "_", str(slot or "part").casefold()).strip("_.-") or "part"
    prefix = "cj_vmd_%s_%s" % (base, slot_part)
    if len(prefix) > 140:
        prefix = prefix[:140]
    used = {str(value).casefold() for value in (existing or set())}
    candidate = prefix
    index = 2
    while candidate.casefold() in used:
        candidate = "%s_%d" % (prefix, index)
        index += 1
    return candidate


def replace_component_reference(root, slot_path: list[str], kind: str,
                                old_path: str, new_reference: str) -> int:
    """替换 VMD 中指定槽位路径下的一个部件引用，返回替换次数。"""
    target_path = [str(item) for item in (slot_path or [])]
    old_norm = norm_path(old_path)
    kind = "rigid" if str(kind or "").lower() == "rigid" else "vmd"
    count = 0

    def walk(node, current_path):
        nonlocal count
        if not isinstance(node.tag, str):
            return
        tag = node.tag.upper()
        if tag == "SLOT":
            current_path = list(current_path) + [str(node.get("name") or "")]
        if kind == "vmd" and tag == "VARIANT_MESH_REFERENCE":
            if current_path == target_path and norm_path(node.get("definition")) == old_norm:
                node.set("definition", new_reference)
                count += 1
            return
        if kind == "rigid" and tag == "VARIANT_MESH" and node.get("model"):
            if current_path == target_path and norm_path(node.get("model")) == old_norm:
                node.set("model", new_reference)
                if node.get("imposter_model") and norm_path(node.get("imposter_model")) == old_norm:
                    node.set("imposter_model", new_reference)
                count += 1
        for child in list(node):
            walk(child, current_path)

    walk(root, [])
    return count


def replace_all_definition_references(root, old_path: str, new_reference: str) -> int:
    old_norm = norm_path(old_path)
    count = 0
    for node in root.iter("VARIANT_MESH_REFERENCE"):
        if norm_path(node.get("definition")) == old_norm:
            node.set("definition", new_reference)
            count += 1
    return count


def replace_all_rigid_references(root, old_path: str, new_reference: str) -> int:
    old_norm = norm_path(old_path)
    count = 0
    for node in root.iter():
        if not isinstance(node.tag, str):
            continue
        for attr in ("model", "imposter_model"):
            if node.get(attr) and norm_path(node.get(attr)) == old_norm:
                node.set(attr, new_reference)
                count += 1
    return count


def valid_model_name(value: str) -> tuple[bool, str]:
    name = str(value or "").strip()
    if not name:
        return False, "模型名称不能为空"
    if len(name) > 160:
        return False, "模型名称太长"
    if re.search(r"[\\/\s<>:\"|?*]", name):
        return False, "模型名称不能包含路径分隔符、空格或 Windows 文件名禁用字符"
    if name.startswith("."):
        return False, "模型名称不能以点开头"
    if not re.fullmatch(r"[A-Za-z0-9_.-]+", name):
        return False, "模型名称只能包含字母、数字、下划线、点和连字符"
    return True, ""


def parse_vmd_text(text: str):
    """解析 VMD 文本，返回 (root, error)。"""
    value = str(text or "")
    if value.startswith("\ufeff"):
        value = value[1:]
    value = value.strip()
    if not value:
        return None, "VMD 内容为空"
    try:
        root = ET.fromstring(value)
    except ET.ParseError as exc:
        return None, "VMD XML 解析失败：%s" % exc
    if not isinstance(root.tag, str) or root.tag.upper() != "VARIANT_MESH":
        return None, "VMD 根元素不是 VARIANT_MESH"
    return root, ""


def _norm_attr_value(key: str, value) -> str:
    key = str(key or "").casefold()
    if key in ("definition", "model", "imposter_model") or key.startswith("decal_"):
        return norm_path(value)
    return str(value)


def _node_signature(node) -> str:
    if not isinstance(node.tag, str):
        return ""
    tag = node.tag.casefold()
    attrs = tuple(sorted((str(k).casefold(), _norm_attr_value(k, v))
                         for k, v in (node.attrib or {}).items()))
    children = sorted(sig for sig in (_node_signature(child) for child in list(node)) if sig)
    text = (node.text or "").strip()
    return json.dumps([tag, attrs, text, children], ensure_ascii=False, separators=(",", ":"))


def vmd_signature_text(text: str) -> tuple[str, str]:
    root, error = parse_vmd_text(text)
    if error:
        return "", error
    return hashlib.sha256(_node_signature(root).encode("utf-8")).hexdigest(), ""


def vmd_signature_root(root) -> str:
    return hashlib.sha256(_node_signature(root).encode("utf-8")).hexdigest()


def vmd_to_text(root) -> str:
    """把解析后的 VMD 转回带缩进的 XML 文本。"""
    try:
        ET.indent(root, space="\t")
    except Exception:
        pass
    text = ET.tostring(root, encoding="unicode", method="xml")
    return text.replace("\n", "\r\n") + "\r\n"


def _slot_part_type(slot: str, path: str) -> str:
    slot_name = str(slot or "").casefold()
    if slot_name in SLOT_PART_TYPES:
        return SLOT_PART_TYPES[slot_name]
    lower = norm_path(path)
    for folder, label in FOLDER_PART_TYPES.items():
        if "/" + folder + "/" in lower:
            return label
    return ""


def flatten_slots(root) -> list[dict]:
    """展平 VMD 中的槽位部件引用。

    返回按 (槽位路径, 部件类型, 部件路径) 汇总后的列表；occurrences 表示同一
    部件在同一槽位路径下出现多少次（例如多个随机变体分支）。
    """
    occurrences = []

    def walk(node, slot_path, attach_point):
        if not isinstance(node.tag, str):
            return
        tag = node.tag.upper()
        if tag == "SLOT":
            slot_path = list(slot_path) + [str(node.get("name") or "")]
            attach_point = node.get("attach_point") or attach_point
        elif tag == "VARIANT_MESH_REFERENCE":
            definition = node.get("definition") or ""
            if definition:
                occurrences.append({
                    "slot_path": list(slot_path),
                    "attach_point": attach_point or "",
                    "kind": "vmd",
                    "reference": definition,
                    "path": resource_path_from_definition(definition),
                    "name": component_name(definition),
                })
            return
        elif tag == "VARIANT_MESH" and node.get("model"):
            model = node.get("model") or ""
            if model:
                occurrences.append({
                    "slot_path": list(slot_path),
                    "attach_point": attach_point or "",
                    "kind": "rigid",
                    "reference": model,
                    "path": resource_path_from_definition(model),
                    "name": component_name(model),
                })
        for child in list(node):
            walk(child, slot_path, attach_point)

    walk(root, [], "")
    grouped = {}
    for item in occurrences:
        key = (tuple(item["slot_path"]), item["kind"], item["path"])
        bucket = grouped.get(key)
        if bucket is None:
            slot_path = list(item["slot_path"])
            slot = slot_path[-1] if slot_path else ""
            bucket = {
                "slot_path": slot_path,
                "slot": slot,
                "attach_point": item["attach_point"],
                "kind": item["kind"],
                "name": item["name"],
                "reference": item["reference"],
                "path": item["path"],
                "occurrences": 0,
                "part_type": _slot_part_type(slot, item["path"]),
            }
            grouped[key] = bucket
        bucket["occurrences"] += 1
    return list(grouped.values())


def weapon_type_from_name(name: str, kind: str = "") -> tuple[str, str]:
    """从部件/武器 key 的关键词推断类型，返回 (type_key, type_label)。"""
    lower = str(name or "").casefold()
    if kind == "missile":
        # 远程武器里的专业类型优先；bow 放在 crossbow 之后。
        if "crossbow" in lower:
            return "crossbow", MISSILE_TYPE_LABELS["crossbow"]
        if "ballista" in lower or "cheiroballistra" in lower:
            return "ballista", MISSILE_TYPE_LABELS["ballista"]
        if "bow" in lower:
            return "bow", MISSILE_TYPE_LABELS["bow"]
        if "javelin" in lower or "javellin" in lower or "pilum" in lower:
            return "javelin", MISSILE_TYPE_LABELS["javelin"]
        if "sling" in lower:
            return "sling", MISSILE_TYPE_LABELS["sling"]
        if "axe_throw" in lower or "francisca" in lower:
            return "throwing_axe", MISSILE_TYPE_LABELS["throwing_axe"]
        if "grenade" in lower:
            return "grenade", MISSILE_TYPE_LABELS["grenade"]
        if "arrow" in lower or "bolt" in lower:
            return "ammo", MISSILE_TYPE_LABELS["ammo"]
        if "firepot" in lower:
            return "firepot", MISSILE_TYPE_LABELS["firepot"]
    for token, type_key in WEAPON_TYPE_TOKENS:
        if token in lower:
            label = MISSILE_TYPE_LABELS.get(type_key) if type_key in MISSILE_TYPE_LABELS else ANIMATION_TYPE_LABELS.get(type_key, type_key)
            return type_key, label
    return "", ""


class WeaponClassifier:
    """根据当前快照/工程里的武器表给 VMD 部件做类型备注。"""

    def __init__(self, melee_rows, missile_rows, melee_labels=None, missile_labels=None, enum_labels=None):
        self.melee = {}
        self.missile = {}
        self.melee_labels = dict(melee_labels or {})
        self.missile_labels = dict(missile_labels or {})
        self.enum_labels = dict(enum_labels or {})

        def row_iter(rows):
            if isinstance(rows, dict):
                return rows.values()
            return rows or []

        for row in row_iter(melee_rows):
            if not isinstance(row, dict):
                continue
            key = row.get("key")
            if not key:
                continue
            type_key = str(row.get("melee_weapon_type") or "").strip().casefold()
            label = self.enum_labels.get(type_key) or ANIMATION_TYPE_LABELS.get(type_key, type_key)
            self.melee[str(key)] = {
                "type_key": type_key,
                "type_label": label,
                "weapon_name": self.melee_labels.get(str(key)) or str(key),
                "weapon_key": str(key),
                "weapon_kind": "melee",
                "source": "melee_weapons",
                "confidence": "exact",
            }
        for row in row_iter(missile_rows):
            if not isinstance(row, dict):
                continue
            key = row.get("key")
            if not key:
                continue
            type_key, label = weapon_type_from_name(str(key), "missile")
            self.missile[str(key)] = {
                "type_key": type_key,
                "type_label": label,
                "weapon_name": self.missile_labels.get(str(key)) or str(key),
                "weapon_key": str(key),
                "weapon_kind": "missile",
                "source": "missile_weapons",
                "confidence": "exact" if type_key else "none",
            }

    def classify(self, name: str, kind: str = "") -> dict:
        text = str(name or "")
        lower = text.casefold()
        if lower in self.melee:
            return dict(self.melee[lower])
        if lower in self.missile:
            return dict(self.missile[lower])
        type_key, type_label = weapon_type_from_name(lower, "")
        if type_key:
            return {
                "type_key": type_key,
                "type_label": type_label,
                "weapon_name": text,
                "weapon_key": "",
                "weapon_kind": "heuristic",
                "source": "component_name",
                "confidence": "name",
            }
        return {
            "type_key": "",
            "type_label": "",
            "weapon_name": "",
            "weapon_key": "",
            "weapon_kind": "",
            "source": "",
            "confidence": "none",
        }

    def classify_weapon_key(self, key: str) -> dict:
        text = str(key or "").strip()
        if not text:
            return {"type_key": "", "type_label": "", "weapon_name": "", "weapon_kind": "", "confidence": "none"}
        if text in self.melee:
            return dict(self.melee[text])
        if text in self.missile:
            return dict(self.missile[text])
        type_key, type_label = weapon_type_from_name(text)
        return {
            "type_key": type_key,
            "type_label": type_label,
            "weapon_name": text,
            "weapon_key": text,
            "weapon_kind": "",
            "source": "weapon_key",
            "confidence": "name" if type_key else "none",
        }


def animation_types(animation: str) -> list[str]:
    tokens = [part for part in str(animation or "").casefold().replace("-", "_").split("_") if part]
    found = []
    for token in tokens:
        for key, canonical in [
            ("crossbow", "crossbow"),
            ("bow", "bow"),
            ("javelin", "javelin"),
            ("javellin", "javelin"),
            ("pilum", "javelin"),
            ("sling", "sling"),
            ("pike", "pike"),
            ("spear", "spear"),
            ("lance", "lance"),
            ("sword", "sword"),
            ("axe", "axe"),
            ("falx", "falx"),
            ("club", "axe"),
            ("dagger", "knife"),
            ("knife", "knife"),
            ("arrow", "ammo"),
            ("bolt", "ammo"),
        ]:
            if token == key or (key in token and key not in ("bow", "axe")):
                if canonical not in found:
                    found.append(canonical)
                break
    return found


def weapon_types_from_components(components: list[dict]) -> list[dict]:
    """返回部件里可以识别为武器/弹药的条目。"""
    out = []
    for item in components or []:
        weapon = item.get("weapon") or {}
        if weapon.get("type_key"):
            out.append({
                "slot_path": item.get("slot_path") or [],
                "slot": item.get("slot") or "",
                "name": item.get("name") or "",
                "path": item.get("path") or "",
                "occurrences": item.get("occurrences") or 0,
                **weapon,
            })
    return out


def animation_allows(type_key: str, anim_types) -> bool:
    if not type_key:
        return True
    values = set(anim_types or [])
    allowed = ANIMATION_EQUIVALENTS.get(type_key, {type_key})
    return bool(values & allowed)


def card_type_hint(card_key: str) -> str:
    """从单位卡 key 的名称推测武器类型；只用于提示人工确认。"""
    value = str(card_key or "").casefold()
    for token, type_key in [
        ("pikemen", "pike"), ("pike", "pike"),
        ("crossbow", "crossbow"),
        ("archers", "bow"), ("archer", "bow"), ("bow", "bow"),
        ("slingers", "sling"), ("slinger", "sling"),
        ("swordsmen", "sword"), ("sword", "sword"),
        ("axemen", "axe"), ("axe", "axe"),
        ("spearmen", "spear"), ("spear", "spear"),
    ]:
        if token in value:
            return type_key
    return ""


def sha256_text(text: str) -> str:
    return hashlib.sha256(str(text or "").encode("utf-8")).hexdigest()


def load_model_bindings(workbench_dir: Path) -> dict:
    path = Path(workbench_dir) / "meta" / "model_bindings.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    data.setdefault("vmd_objects", {})
    data.setdefault("field_objects", {})
    return data
