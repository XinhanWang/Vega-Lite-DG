"""Normalize inline drawing scopes after the Precision numeric and table passes."""

from collections import defaultdict
from copy import deepcopy
import re

from drawing_simplify import (AXIS_CONFIG_TYPES, AXIS_STYLE, GRID_STYLE, _field_dependencies, _inline,
                              _json_number, _opaque_view, _same, _scope, _views)
from precision_redundancy import _contains_key, _mark_type
from workflow.io import serialize

POSITION = ("x", "y")
DERIVED = {"aggregate", "bin", "timeUnit", "condition", "impute"}
INACTIVE_AXIS_STYLE = {
    "grid": GRID_STYLE,
    "domain": {"domainColor", "domainDash", "domainDashOffset", "domainWidth", "domainOpacity", "domainCap"},
    "ticks": {"tickColor", "tickDash", "tickDashOffset", "tickWidth", "tickOpacity", "tickCap"},
    "labels": {"labelColor", "labelFont", "labelFontSize", "labelFontStyle", "labelFontWeight", "labelOpacity"},
}
POSITION_ALIASES = {"plot_x": "x", "plot_y": "y"}
LAYOUT_CONSTANT = re.compile(r"plot_[xy][01]|reference_value")
SERIES_LAYER = re.compile(r"(?:line|line_markers|scatter|bars)_\d+")
SERIES_STYLE = {"line": ("opacity",),
                "point": ("opacity", "shape", "size", "strokeWidth"),
                "bar": ("opacity", "strokeWidth")}


def _projection(rows, target):
    return len(rows) == len(target) and all(
        all(key in new and _same(value, new[key]) for key, value in old.items())
        for old, new in zip(rows, target))


def _rebind_positions(rows, target, encoding):
    """Check the ordered tuples and rewrite only simple, known coordinate aliases."""
    if len(rows) != len(target):
        return None
    replacements = {}
    for key, canonical in POSITION_ALIASES.items():
        if not all(key in row and canonical in other and _same(row[key], other[canonical])
                   and (canonical not in row or _same(row[key], row[canonical]))
                   for row, other in zip(rows, target)):
            continue
        users = [definition for definition in encoding.values()
                 if isinstance(definition, dict) and definition.get("field") == key]
        expected = (key[-1], "order")
        if not users or any(
                channel not in expected
                or (channel != "order" and not ("title" in definition or definition.get("axis", True) is None))
                or DERIVED & definition.keys()
                for channel, definition in encoding.items() if any(definition is user for user in users)):
            continue
        # Expressions and sort objects may look at the old field independently.
        dependencies = set()
        remaining = {channel: {k: v for k, v in val.items() if k != "field"}
                     if any(val is user for user in users) else val for channel, val in encoding.items()}
        if _field_dependencies(remaining, dependencies) and key not in dependencies:
            replacements[key] = canonical
    aligned = [{replacements.get(key, key): value for key, value in row.items()} for row in rows]
    if not _projection(aligned, target):
        return None
    return replacements


def _adds_referenced_fields(rows, target, fields):
    return any((new.keys() - old.keys()) & fields for old, new in zip(rows, target))


def _share_parent_data(parent, owners, pinned, encodings, live):
    for child in parent.get("layer", ()):
        if "mark" not in child or id(child) in pinned or child.get("resolve"):
            continue
        rows = _inline(child)
        inherited = owners[id(parent)]
        target = _inline(inherited) if inherited is not None else None
        if not rows or target is None:
            continue
        if not _projection(rows, target):
            effective = encodings[id(child)]
            replacements = _rebind_positions(rows, target, effective)
            if not replacements:
                continue
            aligned = [{replacements.get(key, key): value for key, value in row.items()} for row in rows]
            if _adds_referenced_fields(aligned, target, live.get(id(child), set()) - replacements.keys()):
                continue
            for channel, binding in effective.items():
                if isinstance(binding, dict) and (key := binding.get("field")) in replacements:
                    child.setdefault("encoding", {})[channel] = {**binding, "field": replacements[key]}
        elif _adds_referenced_fields(rows, target, live.get(id(child), set())):
            continue
        child.pop("data")


def _union_rows(left, right):
    # Prefer projections of the same tuples. Shared values alone do not
    # establish identity for disjoint columns or a partial row selection.
    if _projection(right, left):
        return left
    if _projection(left, right):
        return right
    if len(left) != len(right):
        return None
    merged = []
    for a, b in zip(left, right):
        common = a.keys() & b.keys()
        if len(common) < 2 or any(not _same(a[key], b[key]) for key in common):
            return None
        merged.append({**a, **b})
    return merged


def _share_sibling_data(parent, pinned, live):
    children = parent.get("layer", [])
    if len(children) < 2 or parent.get("resolve") or any(child.get("resolve") for child in children):
        return
    output = []
    start = 0
    while start < len(children):
        child = children[start]
        rows = _unindexed_sibling_rows(child, pinned)
        end = start + 1
        if rows:
            while end < len(children):
                sibling = children[end]
                other = _unindexed_sibling_rows(sibling, pinned)
                union = _union_rows(rows, other) if other else None
                if union is None:
                    break
                rows = union
                end += 1
        members = children[start:end]
        if len(members) > 1 and not any(_adds_referenced_fields(_inline(member), rows, live.get(id(member), set()))
                                         for member in members):
            data = {"values": rows}
            # Layering a consecutive run preserves its paint order. Keep the
            # previous inherited context available to the other children.
            can_promote = len(members) == len(children) and "data" not in parent
            overhead = 0 if can_promote else len('{"layer":[]},')
            if len(serialize(data)) + overhead < sum(len(serialize(member["data"])) for member in members):
                for member in members:
                    del member["data"]
                if can_promote:
                    parent["data"] = data
                    output.extend(members)
                else:
                    output.append({"data": data, "layer": members})
            else:
                output.extend(members)
        else:
            output.extend(members)
        start = end
    parent["layer"] = output


def _unindexed_sibling_rows(child, pinned):
    # Native export reads these primary units at their original view depth.
    if "mark" in child and id(child) not in pinned and not SERIES_LAYER.fullmatch(child.get("name", "")):
        return _inline(child)
    return None


def _owner_map(view, inherited=None, owners=None):
    if owners is None:
        owners = {}
    owner = view if "data" in view else inherited
    owners[id(view)] = owner
    for child in view.get("layer", ()):
        _owner_map(child, owner, owners)
    return owners


def _series_layers(parent, pinned):
    if parent.get("resolve"):
        return False
    changed = False
    output = []
    children = parent.get("layer", ())
    start = 0
    while start < len(children):
        first = children[start]
        end = start + 1
        while end < len(children) and _compatible_series(first, children[end], pinned):
            end += 1
        members = children[start:end]
        merged = _merge_series(parent, members) if len(members) > 1 else None
        if merged is not None and len(serialize(merged)) < len(serialize(members)) - 2:
            output.append(merged)
            changed = True
        else:
            output.extend(members)
        start = end
    if changed:
        parent["layer"] = output
    return changed


def _compatible_series(first, second, pinned):
    kind = _mark_type(first)
    if kind not in SERIES_STYLE or _mark_type(second) != kind:
        return False
    for child in (first, second):
        if (id(child) in pinned or not _inline(child) or
                child.keys() - {"data", "mark", "encoding", "name"} or
                ("name" in child and not SERIES_LAYER.fullmatch(child["name"]))):
            return False
    if not _same(first.get("encoding", {}), second.get("encoding", {})):
        return False
    styles = SERIES_STYLE[kind]
    if isinstance(first["mark"], str) or isinstance(second["mark"], str):
        return _same(first["mark"], second["mark"])
    return _same({k: v for k, v in first["mark"].items() if k not in styles},
                 {k: v for k, v in second["mark"].items() if k not in styles})


def _merge_series(parent, members):
    first = members[0]
    kind = _mark_type(first)
    effective = {**parent.get("encoding", {}), **first.get("encoding", {})}
    color = effective.get("color", {})
    if color.get("field") != "series" or color.get("type") != "nominal":
        return None
    if _contains_key(effective, {"tooltip", "condition", "impute"}) or set(effective) & {
            "fill", "stroke", "shape", "opacity", "size", "strokeDash", "strokeWidth", "detail"}:
        return None
    if kind == "bar" and not all("stack" in effective.get(axis, {}) and effective[axis]["stack"] is None
                                 and axis + "2" in effective for axis in POSITION):
        return None
    if kind == "line" and "order" not in effective:
        return None
    groups = [_inline(child) for child in members]
    names = [rows[0].get("series") for rows in groups]
    if (not all(isinstance(name, str) for name in names) or len(set(names)) != len(names)
            or not all(row.get("series") == name for name, rows in zip(names, groups) for row in rows)):
        return None
    merged = deepcopy(first)
    legend = color.get("legend", {})
    for channel in SERIES_STYLE[kind]:
        values = [child["mark"].get(channel) if isinstance(child["mark"], dict) else None for child in members]
        if all(_same(value, values[0]) for value in values):
            continue
        # With a visible guide Vega-Lite can merge legend channels that share a
        # domain. Keep authored symbol encodings and their styles in that case.
        if legend is not None or not all(_valid_mark_style(channel, value) for value in values):
            return None
        merged.setdefault("encoding", {})[channel] = {
            "field": "series", "type": "nominal" if channel == "shape" else "ordinal",
            "scale": {"type": "ordinal", "domain": names, "range": values},
            "legend": None,
        }
        del merged["mark"][channel]
    rows = [row for group in groups for row in group]
    target = _inline(parent)
    matched = target
    if target and kind == "line":
        grouped = defaultdict(list)
        for row in target:
            grouped[row.get("series")].append(row)
        matched = [row for group in grouped.values() for row in group] if list(grouped) == names else None
    if matched and _projection(rows, matched):
        del merged["data"]
    elif matched and (aliases := _rebind_positions(rows, matched, effective)):
        for channel, binding in effective.items():
            if isinstance(binding, dict) and (field := binding.get("field")) in aliases:
                merged.setdefault("encoding", {})[channel] = {**binding, "field": aliases[field]}
        del merged["data"]
    else:
        merged["data"] = {"values": rows}
    return merged


def _valid_mark_style(channel, value):
    if channel == "shape":
        return isinstance(value, str)
    return _json_number(value)


def _constants(spec, units, pinned):
    uses = defaultdict(list)
    for owner, encoding, _ in units:
        for channel in POSITION:
            binding = encoding.get(channel)
            if isinstance(binding, dict) and isinstance(binding.get("field"), str):
                uses[id(binding)].append((owner, binding, channel + "2" in encoding))
    changed = defaultdict(set)
    for scopes in uses.values():
        binding = scopes[0][1]
        field = binding["field"]
        if (any(secondary for _, _, secondary in scopes) or not LAYOUT_CONSTANT.fullmatch(field)
                or binding.get("type") != "quantitative"
                or not ("title" in binding or binding.get("axis", True) is None)
                or binding.keys() - {"field", "type", "title", "scale", "axis", "stack", "bandPosition"}
                or not isinstance(binding.get("scale"), dict) or "domain" not in binding["scale"]):
            continue
        owners = {id(owner): owner for owner, _, _ in scopes if owner is not None}
        if not owners or any(owner is None for owner, _, _ in scopes) or pinned & owners.keys():
            continue
        values = [_inline(owner) for owner in owners.values()]
        if not all(values):
            continue
        value = values[0][0].get(field)
        if not _json_number(value) or not all(_same(row.get(field), value) for rows in values for row in rows):
            continue
        binding["datum"] = value
        del binding["field"]
        for owner_id in owners:
            changed[owner_id].add(field)
    if changed:
        used = _drawing_fields(spec, units)
        for _, owner in _views(spec):
            for row in _inline(owner) or ():
                for key in changed.get(id(owner), set()) - used.get(id(owner), set()):
                    row.pop(key, None)


def _drawing_fields(spec, units):
    """Collect source-row dependencies, keeping guides' datum.value local to the guide."""
    config = set()
    if not _field_dependencies(spec.get("config", {}), config, ignore_guide_value=True):
        return None
    fields = {}
    for owner, enc, view in units:
        live = fields.setdefault(id(owner), set(config))
        style = {key: value for key, value in view.items() if key not in {"data", "encoding", "usermeta"}}
        if not _field_dependencies(enc, live, ignore_guide_value=True) or not _field_dependencies(style, live):
            return None
    return fields


def trim_auxiliary_data(spec):
    """Drop unused columns from drawing-only tables after all encoding rewrites."""
    meta = spec.get("usermeta", {})
    views = dict(_views(spec))
    tables = meta.get("table_export", {}).get("tables")
    if not tables or meta.get("chartType") or spec.get("datasets") or spec.get("config", {}).get("mark", {}).get("tooltip"):
        return
    if any(_opaque_view(view) for view in views.values()):
        return
    units = list(_scope(spec))
    live = _drawing_fields(spec, units)
    if live is None:
        return
    pinned = {id(spec), *(id(views[table["path"].removesuffix("/data/values")]) for table in tables)}
    # A mark-level tooltip may expose otherwise unbound observation columns.
    pinned.update(id(owner) for owner, _, view in units
                  if isinstance(view["mark"], dict) and view["mark"].get("tooltip"))
    for view in views.values():
        if id(view) in pinned or id(view) not in live:
            continue
        for row in _inline(view) or ():
            for key in row.keys() - live[id(view)]:
                del row[key]
    owners = _owner_map(spec)
    encodings = {id(unit): enc for _, enc, unit in units}
    for parent in reversed(views.values()):
        _share_parent_data(parent, owners, pinned, encodings, live)


def _styles(spec, units):
    config = spec.get("config", {})
    if (isinstance(config.get("view"), dict) and _same(config["view"], spec.get("view"))
            and all("layer" not in child for child in spec.get("layer", ()))):
        del config["view"]
    if "config" in spec and not config:
        del spec["config"]
    for channel in POSITION:
        defs = {id(defn): defn for _, enc, _ in units if isinstance(defn := enc.get(channel), dict)
                and ("field" in defn or "datum" in defn)}
        if not defs:
            continue
        definitions = list(defs.values())
        axes = [d.get("axis", {}) for d in definitions]
        if all(axis is None or isinstance(axis, dict) and "encoding" not in axis and
               ("labelExpr" not in axis or axis["labelExpr"] == "datum.label") for axis in axes):
            for axis in axes:
                if isinstance(axis, dict):
                    axis.pop("labelExpr", None)
        scales = [d.get("scale", {}) for d in definitions]
        if all(isinstance(scale, dict) for scale in scales):
            linear = all(d.get("type") == "quantitative" and not DERIVED & d.keys()
                         and scale.get("type", "linear") == "linear" for d, scale in zip(definitions, scales))
            normal = (not (channel == "x" and "xReverse" in config.get("scale", {}))
                      and all(scale.get("reverse", False) is False and d.get("sort") != "descending"
                              for d, scale in zip(definitions, scales)))
            for scale in scales:
                if linear:
                    scale.pop("type", None)
                if normal:
                    scale.pop("reverse", None)
            for definition in definitions:
                if definition.get("scale") == {}:
                    definition.pop("scale")
        for component, properties in INACTIVE_AXIS_STYLE.items():
            if all(axis is None or (isinstance(axis, dict) and axis.get(component) is False) for axis in axes):
                for axis in axes:
                    if isinstance(axis, dict):
                        for key in properties & axis.keys():
                            del axis[key]
        _trim_axis_config(config, channel, axes)
    _share_axis_config(config, units)


def _axis_config_supported(config):
    return (not {"style", "axisLeft", "axisRight", "axisTop", "axisBottom"} & config.keys()
            and not any(prefix + suffix in config for prefix in ("axis", "axisX", "axisY")
                        for suffix in AXIS_CONFIG_TYPES))


def _trim_axis_config(config, channel, axes):
    if not _axis_config_supported(config) or any(
            axis is not None and (not isinstance(axis, dict) or {"style", "encoding"} & axis.keys()) for axis in axes):
        return
    defaults = {**config.get("axis", {}), **config.get("axis" + channel.upper(), {})}
    for key in AXIS_STYLE:
        if key in defaults and all(axis is None or key not in axis or _same(axis[key], defaults[key]) for axis in axes):
            for axis in axes:
                if axis is not None:
                    axis.pop(key, None)


def _share_axis_config(config, units):
    if (not _axis_config_supported(config) or not {"axisX", "axisY"} <= config.keys()
            or any({"theta", "radius"} & enc.keys() for _, enc, _ in units)):
        return
    x, y = config["axisX"], config["axisY"]
    defaults = config.get("axis", {})
    shared = {key: x[key] for key in AXIS_STYLE if key in x and key in y and _same(x[key], y[key])
              and (key not in defaults or _same(x[key], defaults[key]))}
    if shared:
        config.setdefault("axis", {}).update(shared)
        for axis_key in ("axisX", "axisY"):
            axis = config[axis_key]
            for key in shared:
                del axis[key]
            if not axis:
                del config[axis_key]


def _fold_constant_conditions(views):
    for view in views:
        for binding in view.get("encoding", {}).values():
            if not isinstance(binding, dict) or binding.keys() != {"condition", "value"}:
                continue
            conditions = binding["condition"]
            if isinstance(conditions, dict):
                conditions = [conditions]
            if isinstance(conditions, list) and conditions and all(
                    isinstance(branch, dict) and branch.keys() == {"test", "value"}
                    and _same(branch["value"], binding["value"]) for branch in conditions):
                del binding["condition"]


def normalize_drawing_structure(spec):
    """Apply deterministic, data-scope-aware reductions to a rounded drawing."""
    meta = spec.get("usermeta", {})
    if meta.get("chartType") or "/schema/vega/" in spec.get("$schema", "") or spec.get("datasets"):
        return
    views = dict(_views(spec))
    if any(_opaque_view(view) or {"concat", "hconcat", "vconcat", "spec"} & view.keys()
           for view in views.values()):
        return
    _fold_constant_conditions(views.values())
    units = list(_scope(spec))
    live = _drawing_fields(spec, units)
    if live is None or any(_contains_key(enc, DERIVED | {"tooltip"}) for _, enc, _ in units):
        return
    tables = [(table, views[table["path"].removesuffix("/data/values")])
              for table in meta.get("table_export", {}).get("tables", ())]
    pinned = {id(owner) for _, owner in tables}
    owners = _owner_map(spec)
    encodings = {id(unit): enc for _, enc, unit in units}
    for view in reversed(views.values()):
        _share_parent_data(view, owners, pinned, encodings, live)
        _share_sibling_data(view, pinned, live)
    if not any(view.get("resolve") for view in views.values()):
        # Keep the same native table projection if coalescing series changes
        # the generator's per-layer identity hints.
        from precision_tables import _drawing
        if _drawing(spec):
            from compact import normalize
            if all(owner is spec for _, owner in tables):
                candidate = dict(spec)
                if _series_layers(candidate, set()):
                    try:
                        if normalize(candidate) == normalize(spec):
                            spec["layer"] = candidate["layer"]
                    except (KeyError, TypeError, ValueError):
                        pass
        else:
            _series_layers(spec, pinned)
    units = list(_scope(spec))
    if not any(view.get("resolve") for view in views.values()):
        _constants(spec, units, pinned)
        _styles(spec, units)
    paths = {id(view): path for path, view in _views(spec)}
    for table, owner in tables:
        table["path"] = paths[id(owner)] + "/data/values"
