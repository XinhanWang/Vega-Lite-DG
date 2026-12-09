"""Build native Cartesian Precision views from rounded generator observations."""

from collections import defaultdict
from copy import deepcopy
import json
import math
import re

from adapter import KINDS
from drawing_simplify import (LEGEND_LOOKUP, _constant_legend_symbols, _guide_labels,
                              _inline, _json_number, _mark_type, _same, _scope)
from identity import IDENTITIES
from ordering import needs_path_order
from workflow.io import serialize

PRIMARY_LAYER = re.compile(r"(bars|line|line_markers|scatter)_\d+")
PRIMARY_MARKS = {"bars": "bar", "line": "line", "line_markers": "point", "scatter": "point"}
ERROR = re.compile(r"(error_interval|error_lower_cap|error_upper_cap)_\d+")
TABLE = [{"id": "data", "path": "/data/values"}]
STYLE_CHANNELS = {
    "bar": ("stroke", "strokeWidth", "opacity"),
    "line": ("strokeDash", "strokeWidth", "opacity"),
    "point": ("shape", "size", "stroke", "strokeWidth", "opacity"),
}
AXES = ("x", "y")


def native_category_order(binding, rows):
    order = binding.get("sort")
    if isinstance(order, list):
        return order
    if "sort" in binding and order is None:
        field = binding.get("field")
        if all(field in row for row in rows):
            return list(dict.fromkeys(row[field] for row in rows))
    return None


def native_binding(spec, *, allow_radial=False):
    """Return the kind and observation encoding of a native Precision drawing."""
    meta = spec.get("usermeta", {})
    if not allow_radial and meta.get("chartType") in {"radar", "polar_bar"}:
        return None
    kind = meta.get("semantic", {}).get("kind")
    rows = _inline(spec)
    if (not rows or not spec.get("$schema", "").endswith("/vega-lite/v6.json")
            or meta.get("table_export", {}).get("tables") != TABLE
            or "series_id" in rows[0]):
        return None
    multiple = len({row.get("series") for row in rows}) > 1
    candidate = None
    for _, enc, unit in _scope(spec):
        definition = unit.get("mark")
        if not isinstance(definition, dict) or PRIMARY_LAYER.fullmatch(unit.get("name", "")):
            continue
        mark = definition.get("type")
        fields = tuple(enc.get(axis, {}).get("field") for axis in AXES)
        if mark == "bar" and "value" in fields and any(field in {"category", "category_id"} for field in fields):
            measure = AXES[fields.index("value")]
            category = "y" if measure == "x" else "x"
            if enc[category].get("type") == "nominal" and native_category_order(enc[category], rows):
                prefix = "barh" if category == "y" else "barv"
                suffix = "stack" if enc[measure].get("stack") == "zero" else "n" if category + "Offset" in enc else "1"
                return kind or f"{prefix}_{suffix}", enc
        if not all(
                field == axis and enc[axis].get("type") == "quantitative"
                or field in {axis, axis + "_id"} and enc[axis].get("type") == "nominal"
                and native_category_order(enc[axis], rows)
                for axis, field in zip(AXES, fields)):
            continue
        suffix = "n" if multiple else "1"
        if mark == "line":
            return kind or f"line_{suffix}", enc
        if mark == "point" and candidate is None:
            candidate = kind or f"scatter_{suffix}", enc
    return candidate


def native_axes(spec):
    binding = native_binding(spec)
    return binding[1] if binding else None


def _close(a, b):
    # Accept arithmetic noise from deriving the old explicit bounds.
    return abs(a - b) <= 32 * max(math.ulp(a), math.ulp(b))


def _position(definition, field):
    return {**definition, "field": field}


def _category_axis(definition, field, labels, channel, *, band_width=None, allow_identities=True):
    coords = sorted(labels)
    # The source's category index is also the order used by the table exporter.
    if coords != list(range(len(labels))):
        return None
    repeated = len(set(labels.values())) != len(labels)
    if repeated and not allow_identities:
        return None
    keys = labels
    if repeated:
        field, prefix = IDENTITIES[field]
        keys = {position: f"{prefix}{i}" for i, position in enumerate(labels, 1)}
    scale = definition.get("scale", {})
    if scale.keys() - {"type", "domain", "nice", "zero", "reverse"} or scale.get("type", "linear") != "linear":
        return None
    bounds = scale.get("domain", [])
    if len(bounds) != 2:
        return None
    low, high = bounds
    width = band_width or 0
    left, right = -low, high - coords[-1]
    # Preserve intentionally cropped or displaced axes via the explicit layout.
    if min(left, right) < width / 2 - 1e-7 or abs(left - right) > .15:
        return None
    padding = round(max(0, (left + right - width) / 2), 5)
    nominal_scale = {"type": "point", "padding": padding} if band_width is None else {
        "type": "band", "paddingInner": round(1 - band_width, 5), "paddingOuter": min(1, padding)}
    if bool(scale.get("reverse")) != (channel == "y"):
        nominal_scale["reverse"] = True

    guide = deepcopy(definition.get("axis"))
    if isinstance(guide, dict):
        lookup = _guide_labels(guide)
        values = guide.pop("values", None)
        ticks = coords if values is None else values
        if any(value not in labels for value in ticks):
            return None
        if values is not None and set(values) != set(coords):
            guide["values"] = [keys[value] for value in values]
        if guide.get("labels", True) and "labelExpr" not in guide and any(
                labels[i] != str(i) for i in ticks):
            return None
        displays = {keys[i]: labels[i] for i in ticks} if repeated else {}
        if "labelExpr" in guide:
            if not lookup or any(str(i) not in lookup for i in ticks):
                return None
            for i in ticks:
                label, displayed = labels[i], lookup[str(i)]
                if displayed == label:
                    continue
                if not isinstance(displayed, list) or label not in (" ".join(displayed), "".join(displayed)):
                    return None
                displays[keys[i]] = displayed
            del guide["labelExpr"]
        if repeated and guide.get("labels", True):
            guide["labelExpr"] = f"({serialize(displays)})[datum.value]"
        elif displays and not repeated:
            # Display labels can be arbitrary text, including JavaScript object keys.
            domain = serialize(list(displays))
            guide["labelExpr"] = (f"indexof({domain}, datum.value) < 0 ? datum.value : "
                                  f"{serialize(list(displays.values()))}[indexof({domain}, datum.value)]")
        if guide.get("grid"):
            guide["tickBand"] = "center"
    result = {"field": field, "type": "nominal", "sort": [keys[i] for i in coords],
              "scale": nominal_scale, "axis": guide}
    if "title" in definition:
        result["title"] = definition["title"]
    return result


def _categories(rows, field, coordinate):
    labels = {}
    for row in rows:
        label, position = row[field], row[coordinate]
        if not isinstance(label, str) or labels.setdefault(position, label) != label:
            return None
    return labels


def _series_encoding_for_plot(binding, names):
    color = deepcopy(binding)
    single = len(names) == 1
    if not _series_encoding(color, names, single):
        return None
    _constant_legend_symbols({"color": color})
    if single and "value" in color:
        return color
    return {k: v for k, v in color.items() if k != "sort"}


def _combine_marks(members, names, base, color):
    """Combine styles using per-series scales when the marks share their behavior."""
    mark = dict(members[0][0]["mark"])
    kind = mark["type"]
    channels = STYLE_CHANNELS[kind]
    common = {key: value for key, value in mark.items() if key not in channels}
    if any({key: val for key, val in unit["mark"].items() if key not in channels} != common
           for unit, _ in members):
        return None
    encoding = {**base, "color": color}
    domain = [names[rows[0]["series_id"]] for _, rows in members]
    visible_legend = isinstance(color.get("legend"), dict)
    for channel in channels:
        values = [unit["mark"].get(channel) for unit, _ in members]
        if all(_same(values[0], val) for val in values):
            continue
        if any(value is None for value in values):
            return None
        del mark[channel]
        if visible_legend:
            # A second scale on the same field can merge with the color
            # legend in Vega-Lite, including styles from a partial point layer.
            encoding[channel] = {
                "condition": [{"test": f"datum.series === {serialize(name)}", "value": value}
                              for name, value in zip(domain[1:], values[1:]) if not _same(value, values[0])],
                "value": values[0],
            }
        else:
            encoding[channel] = {
                "field": "series", "type": "ordinal" if channel in {"opacity", "size", "strokeWidth"} else "nominal",
                "scale": {"type": "ordinal", "domain": domain, "range": values}, "legend": None,
            }
    return {"mark": mark, "encoding": encoding}


def _bar_geometry(rows, kind, category, measure):
    grouped, stacked = kind.endswith("_n"), kind.endswith("_stack")
    centers = {}
    width = rows[0]["category_upper"] - rows[0]["category_lower"]
    totals = defaultdict(int)
    for row in sorted(rows, key=lambda r: (r["category_position"], r["series_index"])):
        series = row["series_id"]
        center = row["plot_category"]
        offset = center - row["category_position"]
        representative = centers.setdefault(series, offset)
        if (abs(offset - representative) > 1e-9
                or abs(row["category_lower"] - (center - width / 2)) > 1e-9
                or abs(row["category_upper"] - (center + width / 2)) > 1e-9
                or abs(row["plot_" + category + "0"] - row["category_lower"]) > 1e-7
                or abs(row["plot_" + category + "1"] - row["category_upper"]) > 1e-7):
            return None
        key = (row["category_position"], row["value"] < 0)
        start = totals[key] if stacked else 0
        end = start + row["value"]
        if (not _close(row["value_lower"], start) or not _close(row["value_upper"], end)
                or not _close(row["plot_" + measure + "0"], row["value_lower"])
                or not _close(row["plot_" + measure + "1"], row["value_upper"])):
            return None
        totals[key] = end
    slots = sorted(centers, key=centers.get)
    offsets = [centers[key] for key in slots]
    step = (offsets[-1] - offsets[0]) / (len(slots) - 1) if grouped and len(slots) > 1 else width
    envelope = width + step * (len(slots) - 1) if grouped else width
    if not 0 < width <= envelope <= 1 or step < width - 1e-9:
        return None
    if grouped:
        if any(abs(value - (i - (len(slots) - 1) / 2) * step) > 1e-9 for i, value in enumerate(offsets)):
            return None
    elif any(abs(value) > 1e-9 for value in offsets):
        return None
    return slots, envelope, round(max(0, 1 - width / step), 5)


def _error_units(parts, rows, base, measure, category, old, offset):
    if not parts:
        return [] if all("error_lower" not in r for r in rows) else None
    if not all("error_lower" in r and "error_upper" in r for r in rows):
        return None
    groups = defaultdict(dict)
    for unit in parts:
        part = ERROR.fullmatch(unit["name"])[1]
        selected = unit.get("data", {}).get("values", rows)
        members = {row["series_id"] for row in selected}
        if len(members) != 1 or [r["row_id"] for r in selected] != [
                r["row_id"] for r in rows if r["series_id"] in members]:
            return None
        member = members.pop()
        if member in groups[part]:
            return None
        definition = unit["encoding"]
        endpoint = "error_upper" if part == "error_upper_cap" else "error_lower"
        interval = part == "error_interval"
        if (set(definition) != ({"x", "y", measure + "2"} if interval else {"x", "y"})
                or unit["mark"].get("type") != ("rule" if interval else "tick")
                or definition[category].get("field") != "plot_category"
                or definition[measure].get("field") != endpoint
                or definition.get(measure + "2") != ({"field": "error_upper"} if interval else None)
                or any(not _same_position(definition[axis], old[axis]) for axis in AXES)):
            return None
        groups[part][member] = unit["mark"]
    required = ("error_interval", "error_lower_cap", "error_upper_cap")
    names = {row["series_id"] for row in rows}
    if set(groups) != set(required) or any(marks.keys() != names or
            any(mark != next(iter(marks.values())) for mark in marks.values()) for marks in groups.values()):
        return None
    rule, lower, upper = (next(iter(groups[part].values())) for part in required)
    interval = {**base, measure: _position(base[measure], "lower")}
    ranged = {**interval, measure + "2": {"field": "upper"}}
    # Vega-Lite's errorbar encoding does not expose offset channels.
    if (not offset and lower == upper and lower.get("color") == rule.get("color")
            and rule.get("clip") == lower.get("clip")
            and rule.keys() == {"type", "color", "strokeWidth", "clip"}
            and lower.keys() == {"type", "color", "size", "thickness", "orient", "clip"}
            and lower["orient"] == ("horizontal" if measure == "y" else "vertical")):
        mark = {"type": "errorbar", "clip": rule["clip"], "color": rule["color"],
                "ticks": {"size": lower["size"], "thickness": lower["thickness"]},
                "rule": {"strokeWidth": rule["strokeWidth"]}}
        return [{"mark": mark, "encoding": ranged}]
    return [{"mark": rule, "encoding": ranged}, {"mark": lower, "encoding": interval},
            {"mark": upper, "encoding": {**base, measure: _position(base[measure], "upper")}}]


def _same_position(definition, original):
    omitted = {"field", "stack"}
    return {k: v for k, v in definition.items() if k not in omitted} == {
        k: v for k, v in original.items() if k not in omitted}


def _auxiliary(unit, base, old, category, category_keys, bar, offset, names, rows):
    """Remap annotations into the same native scales, retaining their own text."""
    name, mark = unit.get("name", ""), unit.get("mark", {})
    encoding = unit.get("encoding", {})
    values = unit.get("data", {}).get("values", [])
    if name.startswith("reference_") and mark.get("type") == "rule" and len(values) == 1 and len(encoding) == 1:
        axis, definition = next(iter(encoding.items()))
        if axis not in old or not _same_position(definition, old[axis]):
            return None
        value = values[0]["reference_value"]
        binding = {k: v for k, v in base[axis].items() if k not in {"field", "stack"}}
        if axis == category:
            if value not in category_keys:
                return None
            value = category_keys[value]
        return {"data": {"values": [{}]}, "mark": mark, "encoding": {axis: {**binding, "datum": value}}}
    if not name.startswith("__vsr_decoration_value_labels_") or mark.get("type") != "text":
        return None
    if set(encoding) != {"x", "y", "text"} or any(
            not _same_position(encoding[axis], old[axis]) for axis in AXES):
        return None
    projected = []
    if category:
        by_coordinate = {}
        for row in rows:
            coordinate = row["plot_category" if bar else "plot_" + category]
            position = row["category_position"] if bar else coordinate
            member = (category_keys[position], names[row["series_id"]] if offset else None)
            if by_coordinate.setdefault(coordinate, member) != member:
                return None
    positional = {axis: {k: v for k, v in binding.items() if k != "stack"} for axis, binding in base.items()}
    for row in values:
        record = {"label": row["label"]}
        for axis in AXES:
            if axis == category:
                source = row[axis]
                coordinate = min(by_coordinate, key=lambda value: abs(source - value))
                if abs(source - coordinate) > .001:
                    return None
                label, series = by_coordinate[coordinate]
                record[base[axis]["field"]] = label
                if offset:
                    record["series"] = series
            else:
                record[base[axis]["field"]] = row[axis]
        projected.append(record)
    return {"name": name, "mark": mark, "data": {"values": projected},
            "encoding": {**positional, "text": encoding["text"]}}


def _bar(source_rows, rows, groups, names, color, old, primary, extra, kind, allow_identities):
    category, measure = ("y", "x") if kind.startswith("barh") else ("x", "y")
    primary_units = [unit for unit, _ in primary]
    if (len(primary) != len(groups) or any(set(unit["encoding"]) != {"x", "y", "x2", "y2", "color", "detail"}
            or unit["encoding"][category].get("field") != "plot_" + category + "0"
            or unit["encoding"][measure].get("field") != "plot_" + measure + "0"
            or any(unit["encoding"][axis + "2"] != {"field": "plot_" + axis + "1"} for axis in AXES)
            for unit in primary_units)):
        return None
    geometry = _bar_geometry(source_rows, kind, category, measure)
    labels = _categories(rows, "category", "category_position")
    if not labels or geometry is None or len(rows) != len(groups) * len(labels) or len({
            (r["category_position"], r["series_id"]) for r in rows}) != len(rows):
        return None
    slots, width, inner_padding = geometry
    nominal = _category_axis(old[category], "category", labels, category, band_width=width,
                             allow_identities=allow_identities)
    if nominal is None:
        return None
    category_keys = dict(enumerate(nominal["sort"]))
    quantitative = _position(old[measure], "value")
    if (quantitative.get("scale") or {}).get("type") == "log":
        return None
    stacked = kind.endswith("_stack")
    offset = category + "Offset" if kind.endswith("_n") and len(groups) > 1 else None
    base = {category: nominal, measure: quantitative}
    if offset:
        domain = [names[key] for key in slots]
        if nominal["scale"].get("reverse"):
            domain.reverse()
        base[offset] = {"field": "series", "type": "nominal",
                        "scale": {"domain": domain, "paddingInner": inner_padding, "paddingOuter": 0}}
    bar = _combine_marks(primary, names, base, color)
    if bar is None:
        return None
    # An explicit origin also protects bars when the visible scale excludes zero.
    if stacked:
        bar["encoding"][measure] = {**quantitative, "stack": "zero"}
        bar["encoding"]["order"] = {"field": "stack_order", "type": "quantitative", "sort": "ascending"}
    else:
        bar["encoding"][measure + "2"] = {"datum": 0}
    parts = [unit for unit in extra if ERROR.fullmatch(unit.get("name", ""))]
    if stacked and parts:
        return None
    interval = _error_units(parts, rows, base, measure, category, old, offset)
    if interval is None:
        return None
    tail = [_auxiliary(unit, base, old, category, category_keys, True, offset, names, rows)
            for unit in extra if unit not in parts]
    if any(unit is None for unit in tail):
        return None
    values = []
    for row in rows:
        out = {"category": row["category"]}
        if nominal["field"] == "category_id":
            out["category_id"] = category_keys[row["category_position"]]
        if "field" in color:
            out["series"] = names[row["series_id"]]
        out["value"] = row["value"]
        if stacked:
            out["stack_order"] = row["series_index"]
        if "error_lower" in row:
            out.update(lower=row["error_lower"], upper=row["error_upper"])
        values.append(out)
    return values, [bar, *interval, *tail]


def _xy(rows, groups, names, color, old, primary, extra, kind, allow_identities):
    is_line = kind.startswith("line")
    category = next((axis for axis in AXES if isinstance(rows[0][axis], str)), None)
    category_keys = None
    base = {axis: _position(old[axis], axis) for axis in AXES}
    for axis in AXES:
        if old[axis].get("field") != "plot_" + axis:
            return None
        if axis == category:
            labels = _categories(rows, axis, "plot_" + axis)
            if not is_line or not labels or (nominal := _category_axis(
                    old[axis], axis, labels, axis, allow_identities=allow_identities)) is None:
                return None
            base[axis] = nominal
            category_keys = dict(enumerate(nominal["sort"]))
        elif any(not _same(row[axis], row["plot_" + axis]) for row in rows):
            return None
    if any(set(unit["encoding"]) - {"x", "y", "color", "detail", "order"} for unit, _ in primary):
        return None
    if any(unit["mark"]["type"] == "line" and unit["encoding"].get("order") != {
            "field": "point_index", "type": "quantitative", "sort": "ascending"} for unit, _ in primary):
        return None
    original_path = needs_path_order(rows, category_axis=category,
                                    x_reverse=bool(old["x"]["scale"].get("reverse")),
                                    y_reverse=bool(old["y"]["scale"].get("reverse"))) if is_line else False
    if is_line and any(any(a["point_index"] >= b["point_index"] for a, b in zip(group, group[1:]))
                       for group in groups.values()):
        return None
    paint_order = {}

    def project(row):
        result = {axis: row[axis] for axis in AXES}
        if category and base[category]["field"] != category:
            result[base[category]["field"]] = category_keys[row["plot_" + category]]
        if "field" in color:
            result["series"] = names[row["series_id"]]
        if original_path:
            result["path_order"] = row["point_index"]
        if paint_order:
            result["series_order"] = paint_order[result["series"]]
        return result

    units = []
    source_order = {id(unit): index for index, (unit, _) in enumerate(primary)}
    for mark_type in ("line", "point"):
        members = [(unit, group) for unit, group in primary if unit["mark"]["type"] == mark_type]
        if not members:
            continue
        merged = _combine_marks(members, names, base, color)
        if merged and mark_type == "point" and not is_line and len(groups) > 1:
            sequence = [names[group[0]["series_id"]] for _, group in members]
            if sequence in (sorted(sequence), sorted(sequence, reverse=True)):
                merged["encoding"]["order"] = {"field": "series", "type": "nominal",
                                                "sort": "ascending" if sequence == sorted(sequence) else "descending"}
            else:
                paint_order = {name: i for i, name in enumerate(sequence)}
                merged["encoding"]["order"] = {
                    "field": "series_order", "type": "quantitative", "sort": "ascending"}
        batches = [(merged, members)] if merged else [
            (_combine_marks([member], names, base, color), [member]) for member in members]
        for unit, chosen in batches:
            selected = {r["row_id"] for _, group in chosen for r in group}
            if len(selected) != len(rows):
                local = [r for r in rows if r["row_id"] in selected] if merged else chosen[0][1]
                unit["data"] = {"values": [project(r) for r in local]}
                if mark_type != "line":
                    for record in unit["data"]["values"]:
                        record.pop("path_order", None)
            if mark_type == "line":
                if original_path:
                    unit["encoding"]["order"] = {"field": "path_order", "type": "quantitative", "sort": "ascending"}
                else:
                    unit["mark"]["order"] = False
            units.append((source_order[id(chosen[0][0])], unit))
    tail = [_auxiliary(unit, base, old, category, category_keys, False, None, names, rows) for unit in extra]
    if any(unit is None for unit in tail):
        return None
    return [project(row) for row in rows], [*(unit for _, unit in sorted(units)), *tail]


def _view(values, units):
    if len(units) == 1 and "data" not in units[0]:
        return {"data": {"values": values}, **units[0]}
    common = {key: val for key, val in units[0]["encoding"].items()
              if all(key in unit["encoding"] and _same(unit["encoding"][key], val) for unit in units[1:])}
    for unit in units:
        unit["encoding"] = {key: val for key, val in unit["encoding"].items() if key not in common}
        if not unit["encoding"]:
            del unit["encoding"]
    result = {"data": {"values": values}, "layer": units}
    if common:
        result["encoding"] = common
    # Styles of distinct mark families may use the same channel with different ranges.
    style_channels = set().union(*STYLE_CHANNELS.values())
    bindings = defaultdict(list)
    for unit in units:
        for key, binding in unit.get("encoding", {}).items():
            if key in style_channels and "scale" in binding:
                bindings[key].append(binding)
    independent = {key: "independent" for key, defs in sorted(bindings.items())
                   if any(definition != defs[0] for definition in defs[1:])}
    if independent:
        result["resolve"] = {"scale": dict(sorted(independent.items()))}
    return result


def build_native_layout(spec, source, *, allow_identities=True):
    """Return a native view for a supported generated layout, or defer to Precision's fallback."""
    meta = spec.get("usermeta", {})
    kind = meta.get("semantic", {}).get("kind")
    if (kind not in KINDS or meta.get("table_export", {}).get("tables") != TABLE
            or not spec.get("layer") or {"resolve", "encoding", "datasets", "transform", "params"} & spec.keys()
            or any(unit.keys() - {"name", "data", "mark", "encoding"} for unit in spec["layer"])):
        return None
    rows = _inline(spec)
    source_rows = _inline(source)
    required = {"row_id", "series_id", "series_index", "series_name", "point_index"}
    required |= ({"category", "category_position", "category_lower", "category_upper", "plot_category",
                  "value", "value_lower", "value_upper", "plot_x0", "plot_y0", "plot_x1", "plot_y1"}
                 if kind.startswith("bar") else {"x", "y", "plot_x", "plot_y"})
    if (not rows or not source_rows or not all(required <= row.keys() for row in rows)
            or not all(required <= row.keys() for row in source_rows)):
        return None
    by_id = {r["row_id"]: r for r in rows}
    if len(by_id) != len(rows):
        return None
    groups = defaultdict(list)
    names = {}
    for row in rows:
        key = row["series_id"]
        groups[key].append(row)
        if names.setdefault(key, row["series_name"]) != row["series_name"]:
            return None
    if len(set(names.values())) != len(names):
        return None
    primary, extra = [], []
    original_views = {unit.get("name"): unit for unit in source["layer"]}
    original_rows = {row["row_id"]: row for row in source_rows}
    for unit in spec["layer"]:
        match = PRIMARY_LAYER.fullmatch(unit.get("name", ""))
        if not match:
            extra.append(unit)
            continue
        if not isinstance(unit.get("mark"), dict) or unit["mark"].get("type") != PRIMARY_MARKS[match[1]]:
            return None
        local = _inline(unit) if "data" in unit else rows
        if local is None:
            return None
        if not local:
            # No points were selected for this optional marker layer.
            if match[1] == "line_markers":
                continue
            return None
        if any(row.get("row_id") not in by_id for row in local):
            return None
        selected = [by_id[row["row_id"]] for row in local]
        member = selected[0]["series_id"]
        fields = {definition["field"] for definition in unit["encoding"].values()
                  if isinstance(definition, dict) and "field" in definition}
        original_view = original_views[unit["name"]]
        original = _inline(original_view) if "data" in original_view else source_rows
        if (len({row["series_id"] for row in selected}) != 1
                or len({row["row_id"] for row in selected}) != len(selected)
                or (match[1] != "line_markers" and selected != groups[member])
                or original is None
                or any(row.get("row_id") not in original_rows
                       or any(not _same(row.get(field), original_rows[row["row_id"]].get(field))
                              for field in fields) for row in original)):
            return None
        primary.append((unit, selected))
    if not primary:
        return None
    old = primary[0][0]["encoding"]
    if any(any(not _same(unit["encoding"].get(key), old.get(key)) for key in ("x", "y", "color"))
           for unit, _ in primary):
        return None
    color = _series_encoding_for_plot(old["color"], names)
    if color is None:
        return None
    # Even with identical colors, keep explicitly distinct series as line groups.
    if kind.startswith("line") and len(groups) > 1 and "field" not in color:
        return None
    args = (rows, groups, names, color, old, primary, extra, kind, allow_identities)
    drawing = _bar(source_rows, *args) if kind.startswith("bar") else _xy(*args)
    if drawing is None:
        return None
    values, units = drawing
    meta = {**meta, "semantic": {"kind": kind}}
    labels = {key: label for key, label in meta.get("semantic_labels", {}).items()
              if (axis := old[key[0]]).get("title", (axis.get("axis") or {}).get("title")) != label}
    if labels:
        meta["semantic_labels"] = labels
    else:
        meta.pop("semantic_labels", None)
    result = {key: value for key, value in spec.items() if key not in {"layer", "data", "usermeta"}}
    if isinstance(description := result.get("description"), str) and description.startswith(("VSR-inspired ", "VSR ")):
        result.pop("description")
    if isinstance(title := result.get("title"), dict) and not (title.get("text") or title.get("subtitle")):
        result.pop("title")
    return {**result, **_view(values, units), "usermeta": meta}


def _series_encoding(binding, names, fixed):
    """Rewrite the generated color scale and its guide-local lookup expressions."""
    scale = binding.get("scale")
    if (not isinstance(scale, dict) or not isinstance(domain := scale.get("domain"), list)
            or set(scale) != {"domain", "range"} or not isinstance(scale["range"], list)
            or not domain or len(domain) != len(scale["range"]) or any(key not in names for key in domain)):
        return False
    legend = binding.get("legend")
    if set(binding) - {"field", "type", "sort", "scale", "legend"}:
        return False
    if legend is None and len(names) == 1 and fixed:
        binding.clear()
        binding["value"] = scale["range"][0]
        return True
    if isinstance(legend, dict):
        if "labelExpr" in legend:
            if _guide_labels(legend) != {key: names[key] for key in domain}:
                return False
            del legend["labelExpr"]
        if "values" in legend:
            if not isinstance(legend["values"], list) or any(key not in names for key in legend["values"]):
                return False
            if legend["values"] == domain:
                del legend["values"]
            else:
                legend["values"] = [names[key] for key in legend["values"]]
        for item in legend.values():
            if isinstance(item, dict) and "expr" in item:
                match = LEGEND_LOOKUP.fullmatch(item["expr"])
                if not match:
                    return False
                mapping = json.loads(match[1])
                if mapping.keys() - names.keys():
                    return False
                item["expr"] = ("(" + serialize({names[key]: value for key, value in mapping.items()})
                                + ")[isObject(datum) ? datum.value : datum]")
    scale["domain"] = [names[key] for key in domain]
    binding["field"] = "series"
    return True


def combine_grouped_errorbar(spec):
    """The composite mark inherits its offset through the layer encoding."""
    if not spec.get("layer") or not all("mark" in child for child in spec["layer"]):
        return
    layers = spec["layer"]
    units = list(_scope(spec))
    for index, (owner, interval, rule) in enumerate(units[:-2]):
        if owner is not spec or _mark_type(rule) != "rule" or "data" in rule:
            continue
        axis = next((axis for axis in AXES if interval.get(axis + "2") == {"field": "upper"}
                     and interval.get(axis, {}).get("field") == "lower"), None)
        if axis is None:
            continue
        offset = ("x" if axis == "y" else "y") + "Offset"
        if offset not in interval:
            continue
        (owner1, enc1, cap1), (owner2, enc2, cap2) = units[index + 1:index + 3]
        if owner1 is not owner or owner2 is not owner or _mark_type(cap1) != "tick" or _mark_type(cap2) != "tick":
            continue
        tick, line = cap1["mark"], rule["mark"]
        lower = {key: value for key, value in interval.items() if key != axis + "2"}
        upper = {**lower, axis: {**lower[axis], "field": "upper"}}
        if (enc1 != lower or enc2 != upper or tick != cap2["mark"]
                or set(tick) != {"type", "color", "clip", "orient", "size", "thickness"}
                or set(line) != {"type", "color", "clip", "strokeWidth"}
                or tick["color"] != line["color"] or tick["clip"] != line["clip"]
                or tick["orient"] != ("horizontal" if axis == "y" else "vertical")):
            continue
        mark = {"type": "errorbar", "clip": line["clip"], "color": line["color"],
                "ticks": {"size": tick["size"], "thickness": tick["thickness"]},
                "rule": {"strokeWidth": line["strokeWidth"]}}
        layers[index:index + 3] = [{"mark": mark, "encoding": dict(rule.get("encoding", {}))}]
        return


def omit_native_bar_baseline(spec):
    if not native_axes(spec):
        return
    for _, enc, unit in _scope(spec):
        if _mark_type(unit) != "bar":
            continue
        written = unit.get("encoding", {})
        for channel in AXES:
            measure = enc.get(channel, {})
            scale = measure.get("scale", {})
            domain = scale.get("domain", []) if isinstance(scale, dict) else []
            if (written.get(channel + "2") == {"datum": 0} and measure.get("field") == "value"
                    and enc.get("y" if channel == "x" else "x", {}).get("type") == "nominal"
                    and scale.get("type", "linear") in {"linear", "sqrt", "pow", "symlog"}
                    and len(domain) == 2 and all(_json_number(value) for value in domain)
                    and min(domain) <= 0 <= max(domain)):
                # Without a ranged endpoint, Vega-Lite can infer a stack from
                # series encodings. Keep the existing zero-origin bar semantics.
                if enc.get("color", {}).get("field") and "stack" not in measure:
                    unit.setdefault("encoding", {})[channel] = {**measure, "stack": None}
                del written[channel + "2"]
