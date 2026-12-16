"""基于关系注册表的行级反向查询：找出引用目标行的其他表行。"""

from __future__ import annotations


def incoming_references(relations: list[dict], target_table: str, target_data: dict,
                        find_rows, max_rows: int = 50) -> dict:
    """按关系注册表反向查询引用目标行的行。

    relations 是 metadata.relation_rows() 的输出；只使用 schema/implicit 关系。
    find_rows(table, conditions) 返回匹配条件的行列表，行可带 row_key/data/source。
    max_rows 只限制返回的明细行数，不影响匹配总数。
    """
    groups = []
    total_rows = 0
    checked = 0
    for relation in relations:
        if relation.get("to_table") != target_table or relation.get("kind") not in ("schema", "implicit"):
            continue
        from_columns = relation.get("from_columns") or []
        to_columns = relation.get("to_columns") or []
        if not from_columns or len(from_columns) != len(to_columns):
            continue
        checked += 1
        target_values = []
        usable = True
        for column in to_columns:
            value = target_data.get(column)
            if value is None or value == "":
                usable = False
                break
            target_values.append(value)
        if not usable:
            continue
        conditions = list(zip(from_columns, target_values))
        matches = list(find_rows(relation.get("from_table"), conditions) or [])
        if not matches:
            continue
        total_rows += len(matches)
        groups.append({
            "id": relation.get("id", ""),
            "kind": relation.get("kind", ""),
            "source": relation.get("source", ""),
            "from_table": relation.get("from_table", ""),
            "from_columns": from_columns,
            "to_table": relation.get("to_table", ""),
            "to_columns": to_columns,
            "cardinality": relation.get("cardinality", ""),
            "role_zh": relation.get("role_zh", ""),
            "role_en": relation.get("role_en", ""),
            "status": relation.get("status", ""),
            "notes": relation.get("notes", ""),
            "total": len(matches),
            "truncated": len(matches) > max_rows,
            "rows": matches[:max_rows],
        })
    return {
        "target_table": target_table,
        "checked_relations": checked,
        "relation_count": len(groups),
        "total_rows": total_rows,
        "relations": groups,
    }
