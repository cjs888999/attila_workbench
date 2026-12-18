from __future__ import annotations

_WEAPON_SEQUENCE = (
    ("longbow", "longbow"),
    ("reflex_bow", "reflex_bow"),
    ("composite_bow", "composite_bow"),
    ("crossbow", "crossbow"),
    ("spear", "spear"),
    ("sword", "sword"),
    ("axe", "axe"),
    ("lance", "lance"),
    ("pike", "pike"),
    ("falx", "falx"),
    ("javelin", "javelin"),
    ("sling", "sling"),
    ("shield", "shield"),
    ("elephant", "elephant"),
    ("camel", "camel"),
    ("horse", "horse"),
    ("unarmed", "unarmed"),
    ("bow", "bow"),
)


def parse_animation_tables(text: str) -> list[dict]:
    """解析 data.pack 的 animations/animation_tables/animation_tables.txt。"""
    tables = []
    current = None
    for raw in str(text or "").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("animation_table "):
            if current:
                tables.append(current)
            current = {
                "name": line.split(None, 1)[1].strip(),
                "skeleton_type": "",
                "skeleton_type_cinematic": "",
                "mount_table": "",
                "fragments": [],
            }
            continue
        if current is None:
            continue
        if line == "}":
            tables.append(current)
            current = None
            continue
        parts = line.split(None, 1)
        if len(parts) != 2:
            continue
        key, value = parts[0], parts[1].strip()
        if key == "fragment":
            current["fragments"].append(value)
        elif key in ("skeleton_type", "skeleton_type_cinematic", "mount_table"):
            current[key] = value
    if current:
        tables.append(current)
    return tables


def fragment_tags(fragments) -> list[str]:
    """把片段名压成容易比较的武器/载体标签。"""
    tags = []
    for fragment in fragments or []:
        name = str(fragment or "").casefold()
        if "reflex" in name and "bow" in name:
            candidates = [("reflex_bow", "reflex_bow")]
        elif "longbow" in name:
            candidates = [("longbow", "longbow")]
        elif "composite" in name and "bow" in name:
            candidates = [("composite_bow", "composite_bow")]
        else:
            candidates = _WEAPON_SEQUENCE
        for token, label in candidates:
            if token in name and label not in tags:
                tags.append(label)
    return tags


def group_usage(land_rows: dict, main_rows: dict) -> dict:
    """按 man_animation 分组，返回每个动作下可展示的兵种行。"""
    main_by_land = {}
    for row in main_rows.values():
        land = str(row.get("land_unit") or "")
        unit = str(row.get("unit") or "")
        if land and unit:
            main_by_land.setdefault(land, []).append(unit)

    usage = {}
    for land_key, data in land_rows.items():
        animation = str(data.get("man_animation") or "").strip()
        if not animation:
            continue
        targets = main_by_land.get(land_key) or [""]
        for unit_key in targets:
            usage.setdefault(animation, []).append({
                "unit_key": unit_key,
                "land_unit": land_key,
                "class": str(data.get("class") or ""),
                "category": str(data.get("category") or ""),
                "primary_melee_weapon": str(data.get("primary_melee_weapon") or ""),
                "primary_missile_weapon": str(data.get("primary_missile_weapon") or ""),
                "man_entity": str(data.get("man_entity") or ""),
            })
    return usage


COMMON_FRAGMENTS = ["rome_man_unarmed_fragment", "rome_man_cinematic_fragment"]

FOOT_MELEE_OPTIONS = [
    {"id": "sword", "label": "剑", "fragments": ["rome_man_sword_fragment", "rome_man_sword_matched_combat_fragment"]},
    {"id": "sword_shield", "label": "剑 + 盾", "fragments": ["rome_man_sword_shield_fragment", "rome_man_sword_shield_matched_combat_fragment"]},
    {"id": "spear", "label": "矛", "fragments": ["rome_man_spear_fragment", "rome_man_spear_matched_combat_fragment"]},
    {"id": "spear_shield", "label": "矛 + 盾", "fragments": ["rome_man_spear_shield_fragment", "rome_man_spear_shield_matched_combat_fragment"]},
    {"id": "axe_shield", "label": "斧 + 盾", "fragments": ["rome_man_axe_shield_fragment", "rome_man_axe_shield_matched_combat_fragment"]},
    {"id": "falx", "label": "弯刀", "fragments": ["rome_man_falx_fragment", "rome_man_falx_matched_combat_fragment"]},
    {"id": "pike", "label": "长枪", "fragments": ["rome_man_pike_fragment", "rome_man_pike_matched_combat_fragment"]},
]

FOOT_RANGED_OPTIONS = [
    {"id": "bow", "label": "弓", "fragments": ["rome_man_bow_fragment"]},
    {"id": "celtic_bow", "label": "凯尔特弓", "fragments": ["rome_man_celtic_bow_fragment"]},
    {"id": "longbow", "label": "长弓", "fragments": ["rome_man_longbow_fragment"]},
    {"id": "reflex_bow", "label": "反曲弓", "fragments": ["rome_man_bow_reflex_fragment"]},
    {"id": "composite_bow", "label": "复合弓", "fragments": ["rome_man_bow_composite_fragment"]},
    {"id": "crossbow", "label": "弩", "fragments": ["rome_man_crossbow_fragment"]},
    {"id": "javelin", "label": "标枪", "fragments": ["rome_man_javelin_fragment"]},
    {"id": "javelin_precursor", "label": "标枪（骑乘/前置）", "fragments": ["rome_man_javelin_precursor_fragment"]},
    {"id": "sling", "label": "投石索", "fragments": ["rome_man_sling_fragment"]},
]

MOUNTED_MELEE_OPTIONS = {
    "horse": [
        {"id": "sword", "label": "剑", "fragments": ["rome_horse_rider_sword_fragment", "rome_horse_rider_sword_matched_combat_fragment"]},
        {"id": "sword_shield", "label": "剑 + 盾", "fragments": ["rome_horse_rider_sword_shield_fragment", "rome_horse_rider_sword_shield_matched_combat_fragment"]},
        {"id": "spear_shield", "label": "矛 + 盾", "fragments": ["rome_horse_rider_spear_shield_fragment", "rome_horse_rider_spear_shield_matched_combat_fragment"]},
        {"id": "axe_shield", "label": "斧 + 盾", "fragments": ["rome_horse_rider_axe_shield_fragment", "rome_horse_rider_axe_shield_matched_combat_fragment"]},
        {"id": "lance", "label": "骑枪", "fragments": ["rome_horse_rider_lance_fragment"]},
    ],
    "camel": [
        {"id": "sword", "label": "剑", "fragments": ["rome_camel_rider_sword_fragment", "rome_camel_rider_sword_matched_combat_fragment"]},
        {"id": "sword_shield", "label": "剑 + 盾", "fragments": ["rome_camel_rider_sword_shield_fragment", "rome_camel_rider_sword_shield_matched_combat_fragment"]},
        {"id": "spear_shield", "label": "矛 + 盾", "fragments": ["rome_camel_rider_spear_shield_fragment", "rome_camel_rider_spear_shield_matched_combat_fragment"]},
        {"id": "axe_shield", "label": "斧 + 盾", "fragments": ["rome_camel_rider_axe_shield_fragment", "rome_camel_rider_axe_shield_matched_combat_fragment"]},
        {"id": "lance", "label": "骑枪", "fragments": ["rome_camel_rider_lance_fragment"]},
    ],
    "elephant": [],
}

MOUNTED_RANGED_OPTIONS = {
    "horse": [
        {"id": "bow", "label": "弓", "fragments": ["rome_horse_rider_bow_fragment"]},
        {"id": "composite_bow", "label": "复合弓", "fragments": ["rome_horse_rider_bow_composite_fragment"]},
        {"id": "reflex_bow", "label": "反曲弓", "fragments": ["rome_horse_rider_bow_reflex_fragment"]},
        {"id": "crossbow", "label": "弩", "fragments": ["rome_horse_rider_crossbow_fragment"]},
        {"id": "javelin", "label": "标枪", "fragments": ["rome_horse_rider_javelin_fragment"]},
        {"id": "javelin_precursor", "label": "标枪（前置）", "fragments": ["rome_horse_rider_javelin_precursor_fragment"]},
    ],
    "camel": [
        {"id": "bow", "label": "弓", "fragments": ["rome_camel_rider_bow_fragment"]},
        {"id": "javelin", "label": "标枪", "fragments": ["rome_camel_rider_javelin_fragment"]},
        {"id": "javelin_precursor", "label": "标枪（前置）", "fragments": ["rome_camel_rider_javelin_precursor_fragment"]},
    ],
    "elephant": [
        {"id": "bow", "label": "弓", "fragments": ["rome_elephant_rider_bow_fragment"]},
        {"id": "composite_bow", "label": "复合弓", "fragments": ["rome_elephant_rider_bow_composite_fragment"]},
        {"id": "javelin", "label": "标枪", "fragments": ["rome_elephant_rider_javelin_fragment"]},
    ],
}

MOUNT_BASE_FRAGMENTS = {
    "horse": "rome_horse_rider_fragment",
    "camel": "rome_camel_rider_fragment",
    "elephant": "rome_elephant_rider_fragment",
}


def _option_map(options) -> dict:
    return {item["id"]: item for item in options or []}


def composer_groups(mount_type: str = "") -> dict:
    mount_type = str(mount_type or "").casefold()
    return {
        "common": list(COMMON_FRAGMENTS),
        "foot_melee": FOOT_MELEE_OPTIONS,
        "foot_ranged": FOOT_RANGED_OPTIONS,
        "mounted_melee": list(MOUNTED_MELEE_OPTIONS.get(mount_type, [])),
        "mounted_ranged": list(MOUNTED_RANGED_OPTIONS.get(mount_type, [])),
        "mount_type": mount_type,
        "mount_base_fragment": MOUNT_BASE_FRAGMENTS.get(mount_type, ""),
    }


def compose_fragments(recipe: dict, mount_type: str = "") -> list[str]:
    """按分类构造 fragment 列表；同一类只能选一个。"""
    mount_type = str(mount_type or "").casefold()
    recipe = recipe if isinstance(recipe, dict) else {}
    fragments = list(COMMON_FRAGMENTS)
    for key, options in (
        ("foot_melee", FOOT_MELEE_OPTIONS),
        ("foot_ranged", FOOT_RANGED_OPTIONS),
    ):
        value = str(recipe.get(key) or "").strip()
        if not value:
            continue
        option = _option_map(options).get(value)
        if option is None:
            raise ValueError("未知的%s选项：%s" % (
                "步战近战" if key == "foot_melee" else "步战远程", value
            ))
        for fragment in option["fragments"]:
            if fragment not in fragments:
                fragments.append(fragment)
    if mount_type:
        mounted_melee = str(recipe.get("mounted_melee") or "").strip()
        if mounted_melee:
            option = _option_map(MOUNTED_MELEE_OPTIONS.get(mount_type, [])).get(mounted_melee)
            if option is None:
                raise ValueError("未知的骑乘近战选项：%s" % mounted_melee)
            for fragment in option["fragments"]:
                if fragment not in fragments:
                    fragments.append(fragment)
        mounted_ranged = str(recipe.get("mounted_ranged") or "").strip()
        if mounted_ranged:
            option = _option_map(MOUNTED_RANGED_OPTIONS.get(mount_type, [])).get(mounted_ranged)
            if option is None:
                raise ValueError("未知的骑乘远程选项：%s" % mounted_ranged)
            for fragment in option["fragments"]:
                if fragment not in fragments:
                    fragments.append(fragment)
        base = MOUNT_BASE_FRAGMENTS.get(mount_type)
        if base and base not in fragments:
            fragments.append(base)
    if len(fragments) <= len(COMMON_FRAGMENTS):
        raise ValueError("至少要选择一个近战或远程片段")
    return fragments


def current_recipe(fragments, mount_type: str = "") -> dict:
    values = set(str(item) for item in (fragments or []))
    mount_type = str(mount_type or "").casefold()

    def find(options):
        matches = []
        for option in options or []:
            if all(fragment in values for fragment in option["fragments"]):
                matches.append(option)
        return matches[0]["id"] if matches else ""

    return {
        "foot_melee": find(FOOT_MELEE_OPTIONS),
        "foot_ranged": find(FOOT_RANGED_OPTIONS),
        "mounted_melee": find(MOUNTED_MELEE_OPTIONS.get(mount_type, [])),
        "mounted_ranged": find(MOUNTED_RANGED_OPTIONS.get(mount_type, [])),
    }


def mount_type_from_fragments(fragments) -> str:
    values = [str(item).casefold() for item in (fragments or [])]
    for mount_type in ("elephant", "camel", "horse"):
        token = "rome_%s_rider_" % mount_type
        if any(token in value for value in values):
            return mount_type
    return ""


def render_animation_table(name: str, fragments, mount_table: str = "",
                           skeleton_type: str = "rome_man_game",
                           skeleton_type_cinematic: str = "rome_man") -> str:
    lines = [
        "animation_table %s" % name,
        "{",
        "\t\tskeleton_type\t\t%s" % (skeleton_type or "rome_man_game"),
        "\t\tskeleton_type_cinematic\t\t%s" % (skeleton_type_cinematic or "rome_man"),
    ]
    if mount_table:
        lines.append("\t\tmount_table\t\t%s" % mount_table)
    lines.append("")
    for fragment in fragments or []:
        lines.append("\t\tfragment\t\t%s\t\t\t\t" % fragment)
    lines.append("}")
    return "\n".join(lines)
