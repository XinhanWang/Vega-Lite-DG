"""Visible observation order shared by rendering, evidence and training GT.

Stable source IDs and point indices remain untouched. Only the table sequence
changes: horizontal categories run top-to-bottom; other categories and numeric
positions run left-to-right. Stacks run bottom-to-top (vertical) or left-to-right
(horizontal); scatter ties run top-to-bottom. Lines retain each series' actual
path; the spatial scan provides only the inter-series slots and legend order.
"""
from __future__ import annotations


def visual_rows(kind: str, rows: list[dict], *, x_reverse: bool = False,
                y_reverse: bool = False, line_category_axis: str | None = None) -> list[dict]:
    """Return canonical rows, keeping line adjacency and source records intact."""
    x_direction = -1 if x_reverse else 1
    y_direction = 1 if y_reverse else -1

    def key(row: dict) -> tuple:
        stable = (row.get("series_index", 0), row.get("point_index", 0), row.get("row_index", 0))
        if kind.startswith("barh"):
            inner = (x_direction * (row["value_lower"] + row["value_upper"]) / 2
                     if kind == "barh_stack" else y_direction * row["plot_category"])
            return (y_direction * row["category_position"], inner, *stable)
        if kind.startswith("barv"):
            inner = (-y_direction * (row["value_lower"] + row["value_upper"]) / 2
                     if kind == "barv_stack" else x_direction * row["plot_category"])
            return (x_direction * row["category_position"], inner, *stable)
        if kind.startswith("line"):
            position = y_direction * row["plot_y"] if line_category_axis == "y" else x_direction * row["plot_x"]
            return (position, *stable)
        return (x_direction * row["plot_x"], y_direction * row["plot_y"], *stable)

    visible = sorted(rows, key=key)
    if kind.startswith("line"):
        paths = {key: iter(sorted((r for r in rows if r["series_id"] == key), key=lambda r: r["point_index"]))
                 for key in first_seen(visible, "series_id")}
        return [next(paths[r["series_id"]]) for r in visible]
    return visible


def line_y_labels(matrix: list[list]) -> list:
    """Return nominal Y labels in the same first-seen order as line rows."""
    return list(dict.fromkeys(value for point in zip(*matrix) for value in point))


def first_seen(rows: list[dict], field: str) -> list:
    return list(dict.fromkeys(row[field] for row in rows))


def needs_path_order(rows: list[dict], *, x_reverse: bool = False,
                     category_axis: str | None = None, y_reverse: bool = False) -> bool:
    """Detect a retreat, or a repeat at the same discrete position, within a series."""
    axis = category_axis or "x"
    direction = (-1 if x_reverse else 1) if axis == "x" else (1 if y_reverse else -1)
    last = {}
    for row in rows:
        key, position = row["series_id"], direction * row["plot_" + axis]
        if key in last and (position < last[key] or category_axis and position == last[key]):
            return True
        last[key] = position
    return False


def needs_stack_endpoints(rows: list[dict]) -> bool:
    """Detect stacks whose supplied endpoints are not a zero-based diverging sum."""
    totals: dict[tuple, float] = {}
    for row in sorted(rows, key=lambda item: (item["category_index"], item["series_index"])):
        key = (row["category_id"], row["value"] < 0)
        lower = totals.get(key, 0)
        upper = lower + row["value"]
        if abs(row["value_lower"] - lower) > 1e-9 * max(1, abs(lower), abs(row["value_lower"])):
            return True
        if abs(row["value_upper"] - upper) > 1e-9 * max(1, abs(upper), abs(row["value_upper"])):
            return True
        totals[key] = upper
    return False
