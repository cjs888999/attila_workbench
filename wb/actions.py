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
