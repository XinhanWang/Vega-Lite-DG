"""Reduce an already rounded Precision spec, keeping each data scope explicit."""

import json
import math
import re

from adapter import DECORATION_PREFIX
from generation.controls import KINDS
from workflow.io import serialize

COMPOSITIONS = ("layer", "concat", "hconcat", "vconcat")
HATCH_LAYER = re.compile(re.escape(DECORATION_PREFIX) + r"hatch_(?:rules|symbols)_\d+")
GRID_STYLE = {"gridColor", "gridOpacity", "gridWidth", "gridDash", "gridDashOffset", "gridCap"}
# The native table exporter runs compact.normalize. These columns are read by
# compact._context / _data and ordering, even when a layer never encodes them.
NATIVE_IDENTITIES = {"series", "series_id", "series_name", "series_index", "point_index", "row_index"}
EXPRESSION_TOKEN = re.compile(
    r"""\bdatum\s*(?:\.\s*([\w$]+)|\[\s*(['"])([\w$ .-]+)\2\s*\])"""
    r"""|"(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*'"""
)
OPAQUE_EXPRESSION = re.compile(
    r"\b(?:datum|parent|item|event)\b|\b(?!bandwidth\b|format\b|indexof\b|replace\b|toString\b)[\w$]+\s*\("
)
GUIDE_VALUE = re.compile(r"\bisObject\(datum\)\s*\?\s*datum\.value\s*:\s*datum\b")
LABEL_LOOKUP = re.compile(r"^\((\{.*\})\)\[toString\(datum\.value\)\]$")
LEGEND_LOOKUP = re.compile(r"^\((\{.*\})\)\[isObject\(datum\) \? datum\.value : datum\]$")
AXIS_STYLE = (
    "labelFont", "labelFontSize", "labelFontStyle", "labelFontWeight", "labelColor",
    "labelPadding", "labelAngle", "labelAlign", "labelBaseline", "labelLimit",
    "labelOverlap", "labelBound", "titleFont", "titleFontWeight", "titleFontStyle",
    "titleFontSize", "titleColor", "titlePadding", "gridColor", "gridOpacity",
    "gridDash", "gridWidth", "domainColor", "domainWidth", "domainDash", "tickColor",
    "tickSize", "tickWidth", "tickDash",
)
AXIS_CONFIG_TYPES = ("Band", "Discrete", "Point", "Quantitative", "Temporal")


def _view_children(view):
    for key in COMPOSITIONS:
        for index, child in enumerate(view.get(key, ())):
            yield key, f"/{key}/{index}", child
    if isinstance(view.get("spec"), dict):
        yield "spec", "/spec", view["spec"]


def _views(view, path=""):
    yield path, view
    for _, suffix, child in _view_children(view):
        yield from _views(child, path + suffix)


def remove_hatch_layers(spec):
    """Drop adapter-generated texture overlays and reindex surviving tables."""
    views = dict(_views(spec))
    removed = {id(view) for view in views.values()
               if HATCH_LAYER.fullmatch(view.get("name", ""))}
    if not removed:
        return

    for view in reversed(views.values()):
        for key in COMPOSITIONS:
            children = view.get(key)
            if children and any(id(child) in removed for child in children):
                kept = [child for child in children if id(child) not in removed]
                view[key] = kept
                if not kept:
                    removed.add(id(view))

    exports = spec.get("usermeta", {}).get("table_export")
    if exports:
        paths = {id(view): path for path, view in _views(spec)}
        tables = []
        for table in exports["tables"]:
            owner = views[table["path"].removesuffix("/data/values")]
            if id(owner) in paths and id(owner) not in removed:
                table["path"] = paths[id(owner)] + "/data/values"
                tables.append(table)
        if tables:
            exports["tables"] = tables
        else:
            del spec["usermeta"]["table_export"]


def _inline(view):
    data = view.get("data")
    if isinstance(data, dict) and data.keys() == {"values"}:
        rows = data["values"]
        if isinstance(rows, list) and all(isinstance(row, dict) for row in rows):
            return rows
    return None


def _opaque_view(view):
    mark = view.get("mark")
    mark_type = mark.get("type") if isinstance(mark, dict) else mark
    return (bool(view.get("params") or view.get("transform"))
            or bool({"repeat", "facet", "projection"} & view.keys())
            or mark_type == "geoshape")


def _semantic_columns(semantic):
    kind = semantic.get("kind", "")
    if kind.startswith("bar"):
        columns = NATIVE_IDENTITIES | {"category", "value", "category_id", "category_position",
                                      "plot_category", "error_lower", "error_upper"}
        if kind.endswith("_stack"):
            columns |= {"category_index", "value_lower", "value_upper"}
        return columns
    if kind.startswith(("line", "scatter")):
        columns = NATIVE_IDENTITIES | {"x", "y", "plot_x", "plot_y"}
        if kind.startswith("line") and semantic.get("x_mode", "numeric") != "numeric":
            columns |= {"category", "category_id"}
        return columns
    if kind == "pie":
        return {"category", "value"}
    if kind == "boxplot":
        return {"category", "lower", "q1", "median", "q3", "upper", "outliers"}
    return None


def _field_dependencies(value, fields, *, guide=False, ignore_guide_value=False):
    """Collect explicit fields. False means the payload can access opaque data."""
    if isinstance(value, list):
        return all(_field_dependencies(item, fields, guide=guide, ignore_guide_value=ignore_guide_value)
                   for item in value)
    if not isinstance(value, dict):
        return True
    for key, item in value.items():
        if key == "field" and isinstance(item, str):
            # Vega field paths can address nested values or escape literal dots.
            fields.add(item.replace("\\.", ".").replace("\\[", "[").replace("\\]", "]"))
            fields.add(re.split(r"(?<!\\)[.\[]", item, maxsplit=1)[0].replace("\\.", "."))
        elif key in {"expr", "signal", "test", "labelExpr"} and isinstance(item, str):
            def capture(match):
                field = match[1] or match[3]
                if field and not (ignore_guide_value and guide and field == "value"):
                    fields.add(field)
                return "0"

            # Generated legend symbol expressions accept either the guide's
            # value object or a scalar. This datum is local to the guide.
            expression = GUIDE_VALUE.sub("0", item) if guide else item
            if OPAQUE_EXPRESSION.search(EXPRESSION_TOKEN.sub(capture, expression)):
                return False
        elif key == "tooltip" and isinstance(item, dict) and (
                item.get("content") == "data" or not item):
            return False
        elif not _field_dependencies(item, fields, guide=guide or key in {"axis", "legend", "header"},
                                     ignore_guide_value=ignore_guide_value):
            return False
    return True


def _scope(view, inherited=None, encoding=None):
    """Yield the effective data owner, encoding and unit view."""
    owner = view if "data" in view else inherited
    enc = {**(encoding or {}), **view.get("encoding", {})}
    if "mark" in view:
        yield owner, enc, view
    for key, _, child in _view_children(view):
        yield from _scope(child, owner, enc if key in {"layer", "spec"} else None)


def _same(left, right):
    """Match JSON values without equating bools, ints, floats or signed zeros."""
    if type(left) is not type(right):
        return False
    if isinstance(left, dict):
        return left.keys() == right.keys() and all(_same(value, right[key]) for key, value in left.items())
    if isinstance(left, list):
        return len(left) == len(right) and all(_same(a, b) for a, b in zip(left, right))
    return repr(left) == repr(right) if isinstance(left, float) else left == right


def _json_number(value):
    return type(value) is int or type(value) is float and math.isfinite(value)


def _merge_axis_style(spec, units, channel):
    config = spec.get("config", {})
    config_key = "axis" + channel.upper()
    if (not isinstance(config, dict) or "style" in config or any(key in config for suffix in AXIS_CONFIG_TYPES
                                for key in ("axis" + suffix, config_key + suffix))):
        return
    guides = {}
    for _, encoding, _ in units:
        definition = encoding.get(channel)
        if not isinstance(definition, dict) or ("value" in definition and "condition" not in definition):
            continue
        axis = definition.get("axis")
        if "axis" in definition and axis in (None, False):
            continue
        if not isinstance(axis, dict) or {"style", "encoding"} & axis.keys():
            return
        guides[id(axis)] = axis
    if len(guides) < 2:
        return
    first = next(iter(guides.values()))
    if any(not _same(first.get("orient"), axis.get("orient")) for axis in guides.values()):
        return
    existing = config.get(config_key, {})
    if not isinstance(existing, dict):
        return
    shared = {}
    for key in AXIS_STYLE:
        if key not in first or (key in existing and not _same(existing[key], first[key])):
            continue
        value = first[key]
        # Signal, conditional and custom style objects keep their local precedence.
        literal = (isinstance(value, (str, bool)) or _json_number(value) or
                   isinstance(value, list) and all(_json_number(item) for item in value))
        if literal and all(key in axis and _same(value, axis[key]) for axis in guides.values()):
            shared[key] = value
    added = {key: value for key, value in shared.items() if key not in existing}
    if not shared:
        return
    # Retain compact local guides when introducing a config wrapper costs more.
    cost = (len(serialize({config_key: added})) if config_key not in config
            else len(serialize(added)) - 2)
    if "config" not in spec:
        cost += len('"config":{},')
    if (len(serialize(shared)) - 1) * len(guides) <= cost:
        return
    spec.setdefault("config", {}).setdefault(config_key, {}).update(added)
    for axis in guides.values():
        for key in shared:
            del axis[key]


def _constant_legend_symbols(encoding):
    color = encoding.get("color")
    if not isinstance(color, dict) or not isinstance(legend := color.get("legend"), dict):
        return
    scale = color.get("scale")
    domain = scale.get("domain") if isinstance(scale, dict) else None
    entries = legend.get("values", domain)
    if not isinstance(entries, list) or not entries or not all(isinstance(value, str) for value in entries):
        return
    for key in ("symbolType", "symbolDash", "symbolStrokeWidth", "symbolSize"):
        reference = legend.get(key)
        if not isinstance(reference, dict) or reference.keys() != {"expr"}:
            continue
        expression = reference["expr"]
        match = LEGEND_LOOKUP.fullmatch(expression) if isinstance(expression, str) else None
        if not match:
            continue
        try:
            values = json.loads(match[1])
        except ValueError:
            continue
        if not all(entry in values for entry in entries):
            continue
        value = values[entries[0]]
        if key == "symbolType":
            literal = isinstance(value, str)
        elif key == "symbolDash":
            literal = isinstance(value, list) and all(_json_number(item) for item in value)
        else:
            literal = _json_number(value)
        if literal and all(_same(value, values[entry]) for entry in entries):
            legend[key] = value


def _simplify_guides(spec, semantic):
    if semantic.get("kind") not in KINDS:
        return
    views = [view for _, view in _views(spec)]
    if spec.get("layer") and all("mark" in unit for unit in spec["layer"]) and not any(
            "resolve" in view for view in views):
        units = list(_scope(spec))
        for channel in ("x", "y"):
            _merge_axis_style(spec, units, channel)
    for view in views:
        _constant_legend_symbols(view.get("encoding", {}))


def _simplify_layers(view, pinned, semantic):
    for key in ("concat", "hconcat", "vconcat"):
        for child in view.get(key, ()):
            _simplify_layers(child, pinned, semantic)
    if isinstance(view.get("spec"), dict):
        _simplify_layers(view["spec"], pinned, semantic)
    layers = view.get("layer")
    if not layers:
        return
    for child in layers:
        _simplify_layers(child, pinned, semantic)
    if "resolve" in view:
        return

    if not semantic:
        # Native table projection also locates marks by their layer depth.
        # Elsewhere, only unwrap scopes that have no properties or name.
        view["layer"] = layers = [
            unit for child in layers
            for unit in (child["layer"] if child.keys() == {"layer"} and child["layer"]
                         and all("mark" in member for member in child["layer"]) else [child])
        ]
    if not all("mark" in child for child in layers):
        return

    first_rows = _inline(layers[0])
    if ("data" not in view and len(layers) > 1 and first_rows is not None
            and all(id(child) not in pinned and _same(first_rows, _inline(child)) for child in layers)):
        view["data"] = layers[0]["data"]
    parent_rows = _inline(view)
    if parent_rows is not None:
        for child in layers:
            if id(child) not in pinned and _same(parent_rows, _inline(child)):
                child.pop("data")

    if len(layers) < 2:
        return
    common = {key: value for key, value in layers[0].get("encoding", {}).items()
              if all(key in child.get("encoding", {}) and _same(value, child["encoding"][key])
                     for child in layers[1:])}
    if semantic and "encoding" not in view and not {"x", "y", "color"} <= common.keys():
        # compact._primary_encoding uses the root if present. Keep its primary
        # axes and legend together when creating a new root encoding.
        return
    if common:
        view.setdefault("encoding", {}).update(common)
        for child in layers:
            for key in common:
                del child["encoding"][key]
            if not child["encoding"]:
                del child["encoding"]


def _merge_bar_endpoint(semantic, units):
    # For the adapter's zero-baseline bars, value and the upper plotted endpoint
    # have the same role. Only rewrite an exact, simple endpoint binding.
    # The dependency scan preserves any other references to the original field.
    kind = semantic.get("kind")
    if kind not in {"barh_1", "barh_n", "barv_1", "barv_n"}:
        return
    axis = "x" if kind.startswith("barh") else "y"
    field, channel = f"plot_{axis}1", f"{axis}2"
    for owner, enc, view in units:
        if owner is None or not view.get("name", "").startswith("bars_"):
            continue
        local = view.get("encoding", {})
        rows = _inline(owner)
        position = enc.get(axis, {})
        if (rows and local.get(channel) == {"field": field} and isinstance(position, dict) and "title" in position
                and not {"aggregate", "bin", "timeUnit"} & position.keys()
                and all(field in row and "value" in row and _same(row[field], row["value"]) for row in rows)):
            local[channel] = {"field": "value"}


def simplify_drawing(spec, *, guides=True):
    """Simplify a Precision projection in place. No numeric values are changed."""
    meta = spec.get("usermeta", {})
    if (meta.get("chartType") or "/schema/vega/" in spec.get("$schema", "")
            or spec.get("datasets")):
        return
    views = dict(_views(spec))
    if any(_opaque_view(view) for view in views.values()):
        return

    tables = meta.get("table_export", {}).get("tables", ())
    indexed = [(table, views[table["path"].removesuffix("/data/values")]) for table in tables]
    pinned = {id(owner) for _, owner in indexed}
    semantic = meta.get("semantic", {})

    # Stop before changing scopes if an expression or a whole-datum tooltip
    # can observe fields outside the explicit bindings.
    global_fields = set()
    if not _field_dependencies(spec.get("config", {}), global_fields):
        return
    for _, enc, view in _scope(spec):
        fields = set()
        if not _field_dependencies(enc, fields) or not _field_dependencies(view.get("mark"), fields):
            return
    # Other view-level properties are uncommon and may carry ExprRefs.
    for view in views.values():
        props = {key: value for key, value in view.items()
                 if key not in {*COMPOSITIONS, "spec", "data", "encoding", "mark", "config", "usermeta"}}
        if not _field_dependencies(props, global_fields):
            return

    for view in views.values():
        for key in ("encoding", "config", "resolve", "transform", "params"):
            if key in view and view[key] in ({}, []):
                del view[key]
        if "title" in view and view["title"] is None:
            del view["title"]
    if "mark" in spec and not global_fields:
        # A single unit has no other axis whose grid configuration can merge.
        for definition in spec.get("encoding", {}).values():
            axis = definition.get("axis") if isinstance(definition, dict) else None
            if isinstance(axis, dict) and axis.get("grid") is False:
                for key in GRID_STYLE & axis.keys():
                    del axis[key]

    # Only merge generated endpoints, and only if nothing else can inspect the
    # encoded row. Other bindings to the old name keep that column live.
    if not global_fields:
        _merge_bar_endpoint(semantic, list(_scope(spec)))
    _simplify_layers(spec, pinned, semantic)
    columns = _semantic_columns(semantic)
    live = {}
    for owner, enc, view in _scope(spec):
        fields = live.setdefault(id(owner), set(global_fields))
        _field_dependencies(enc, fields)
        _field_dependencies(view.get("mark"), fields)
        if not view.get("name", "").startswith("__vsr_decoration_"):
            # render.mjs uses this classification for its geometry audit.
            fields.add("decoration_role")
    for path, view in _views(spec):
        fields = live.get(id(view), set(global_fields))
        if id(view) in pinned:
            if columns is None or path and semantic.get("kind") != "boxplot":
                continue  # The direct exporter emits every column in these tables.
            fields = fields | ({"category", "value"} if path else columns)
        rows = _inline(view)
        if rows is not None:
            view["data"]["values"] = [{key: value for key, value in row.items() if key in fields}
                                     for row in rows]

    # Projection may also make previously different unindexed tables equal.
    _simplify_layers(spec, pinned, semantic)
    if guides:
        _simplify_guides(spec, semantic)
    paths = {id(view): path for path, view in _views(spec)}
    for table, owner in indexed:
        table["path"] = paths[id(owner)] + "/data/values"


def _mark_type(unit):
    mark = unit.get("mark")
    return mark.get("type") if isinstance(mark, dict) else mark


def _lookup(expression, pattern):
    match = pattern.fullmatch(expression) if isinstance(expression, str) else None
    if match:
        try:
            return json.loads(match[1])
        except ValueError:
            pass
    return {}


def _guide_labels(guide):
    expression = guide.get("labelExpr") if isinstance(guide, dict) else None
    return _lookup(expression, LABEL_LOOKUP)


def _view_fields(views, *, guide_values_are_local=False):
    """Collect conservative dependencies outside data and channel bindings."""
    fields = set()
    for view in views:
        properties = {key: value for key, value in view.items()
                      if key not in {"data", "layer", "encoding", "usermeta"}}
        if not _field_dependencies(properties, fields, ignore_guide_value=guide_values_are_local):
            return None
    return fields


def _scoped_fields(units, common, *, guide_values_are_local=False, unit_styles=False):
    """Add effective encoding dependencies to each data owner's field set."""
    fields = {}
    for owner, enc, unit in units:
        live = fields.setdefault(id(owner), set(common))
        if not _field_dependencies(enc, live, ignore_guide_value=guide_values_are_local):
            return None
        if unit_styles:
            style = {key: value for key, value in unit.items() if key not in {"data", "encoding", "usermeta"}}
            if not _field_dependencies(style, live):
                return None
    return fields


def _bound_fields(views, units, *, guide_values_are_local=False):
    """Use the conservative view-wide dependencies for table reconstruction."""
    common = _view_fields(views, guide_values_are_local=guide_values_are_local)
    if common is None:
        return None
    return _scoped_fields(units, common, guide_values_are_local=guide_values_are_local)
