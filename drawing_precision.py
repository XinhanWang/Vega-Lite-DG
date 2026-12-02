"""Derive a training drawing spec without changing observations or the source."""
from __future__ import annotations

from copy import deepcopy
from decimal import Decimal, ROUND_HALF_UP
import json
import math
import re
from pathlib import Path
import sys

from generation.controls import KINDS
from spec_format import ENCODING_ORDER
from table_metadata import table_metadata
from workflow.io import dump, read, serialize

ARTIFACT = "precision.vl.json"
MAX_PLACES = 8
NUMBER = re.compile(r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?")
# Match literals while leaving identifiers and quoted strings intact.
EXPRESSION_TOKEN = re.compile(r"""(?:"(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*')|(?<![\w.])("""
                              + NUMBER.pattern + r")(?![\w.])")
AXIS_LOOKUP = re.compile(r"\((\{.*\})\)(\[toString\(datum\.value\)\])", re.DOTALL)
# Allow room for several rounded coordinates to contribute to a single mark.
PIXEL_BUDGET = 0.025
PIXEL_FIELDS = {
    "width", "height", "fontSize", "lineHeight", "offset", "strokeWidth",
    "strokeDash", "strokeDashOffset", "size", "thickness",
    "dx", "dy", "radius", "radius2", "innerRadius", "outerRadius",
    "radiusOffset", "cornerRadius", "cornerRadiusTopLeft", "cornerRadiusTopRight",
    "cornerRadiusBottomLeft", "cornerRadiusBottomRight",
    "padding", "top", "right", "bottom", "left", "rowPadding", "columnPadding",
    "labelPadding", "labelOffset", "labelFontSize", "titlePadding", "titleFontSize",
    "domainWidth", "gridWidth", "tickWidth", "tickSize", "symbolSize", "symbolStrokeWidth",
    "labelLineHeight", "legendX", "legendY",
}
STYLE_FRACTIONS = {"opacity", "fillOpacity", "strokeOpacity", "gridOpacity",
                   "domainOpacity", "labelOpacity", "tickOpacity", "titleOpacity"}
BAND_FRACTIONS = {"paddingInner", "paddingOuter", "band", "bandPosition", "align"}
DEGREE_FIELDS = {"angle", "labelAngle", "titleAngle", "rotation"}
RADIAN_FIELDS = {"theta", "theta2", "thetaOffset", "padAngle", "startAngle", "endAngle"}
STYLING = {"config", "mark", "axis", "legend", "header", "view", "title", "scale",
           "width", "height", "padding"}
VIEW_ORDER = ("$schema", "title", "width", "height", "data", "transform",
              "mark", "encoding", "layer", "facet", "repeat", "spec",
              "concat", "hconcat", "vconcat", "resolve")
CHANNEL_ORDER = ("field", "datum", "value", "type", "aggregate", "bin", "timeUnit",
                 "sort", "stack", "title", "scale", "axis", "legend")


def _long(value):
    return len(str(value).lower().split("e")[0].partition(".")[2]) > MAX_PLACES


def _rounded(value, places, *, ceiling=None):
    if type(value) is not float or not math.isfinite(value) or value.is_integer():
        return value
    result = float(Decimal(str(value)).quantize(Decimal(1).scaleb(-min(places, MAX_PLACES)),
                                              rounding=ROUND_HALF_UP))
    if result == 0:
        # Very small nonzero values keep their scale in scientific notation.
        result = float(format(value, f".{MAX_PLACES}g")) if _long(value) else value
    if ceiling is not None and result >= ceiling > value:
        return value if not _long(value) else ceiling - 10 ** -MAX_PLACES
    return int(result) if result.is_integer() else result


def _places(step, minimum):
    if not math.isfinite(step) or step <= 0:
        return MAX_PLACES
    return min(MAX_PLACES, max(minimum, math.ceil(-math.log10(step))))


def _number_text(value):
    if type(value) is float and value.is_integer():
        return str(int(value))
    return str(value)


def _round_expression(expression, places):
    def replace(match):
        literal = match[1]
        if literal and _long(literal):
            return _number_text(_rounded(float(literal), places))
        return match[0]
    return EXPRESSION_TOKEN.sub(replace, expression)


def _nodes(spec):
    yield spec
    for key in ("layer", "concat", "hconcat", "vconcat"):
        for child in spec.get(key, ()):
            yield from _nodes(child)
    if isinstance(spec.get("spec"), dict):
        yield from _nodes(spec["spec"])


def _ordered(mapping, priority, *, last=()):
    first = {key: mapping[key] for key in priority if key in mapping}
    middle = {key: value for key, value in mapping.items() if key not in first and key not in last}
    return {**first, **middle, **{key: mapping[key] for key in last if key in mapping}}


def _order_channel(definition):
    if isinstance(definition, list):
        return [_order_channel(item) for item in definition]
    if not isinstance(definition, dict):
        return definition
    for key, priority in (("scale", ("type", "domain", "range", "nice")),
                          ("axis", ("orient", "title", "values", "format")),
                          ("legend", ("title", "orient", "symbolType"))):
        if isinstance(definition.get(key), dict):
            definition[key] = _ordered(definition[key], priority)
    if "condition" in definition:
        definition["condition"] = _order_channel(definition["condition"])
    return _ordered(definition, CHANNEL_ORDER)


def _order_view(node):
    if isinstance(node.get("title"), dict):
        node["title"] = _ordered(node["title"], ("text", "subtitle"))
    if isinstance(node.get("mark"), dict):
        node["mark"] = _ordered(node["mark"], ("type",))
    if isinstance(node.get("encoding"), dict):
        node["encoding"] = {key: _order_channel(definition)
                            for key, definition in _ordered(node["encoding"], ENCODING_ORDER).items()}
    for key in ("layer", "concat", "hconcat", "vconcat"):
        if key in node:
            node[key] = [_order_view(child) for child in node[key]]
    if isinstance(node.get("spec"), dict):
        node["spec"] = _order_view(node["spec"])
    if isinstance(node.get("resolve"), dict):
        resolution = _ordered(node["resolve"], ("scale", "axis", "legend"))
        node["resolve"] = {key: _ordered(value, ENCODING_ORDER) if isinstance(value, dict) else value
                           for key, value in resolution.items()}
    return _ordered(node, VIEW_ORDER, last=("usermeta",))


def table_owner(spec, pointer):
    """Resolve the view that owns an indexed inline table."""
    owner = spec
    for part in pointer.removesuffix("/data/values").split("/")[1:]:
        key = part.replace("~1", "/").replace("~0", "~")
        owner = owner[int(key)] if isinstance(owner, list) else owner[key]
    return owner


def _training_metadata(spec, meta, *, legacy=False, legacy_calendar=False):
    result = {}
    tables = meta.get("table_export")
    semantic = meta.get("semantic", {})
    kind = semantic.get("kind")
    if meta.get("chartType") in ("radar", "polar_bar"):
        result["chartType"] = meta["chartType"]
        # Radar Full specs historically only described their table in Compact.
        if tables is None:
            tables = table_metadata(spec)
    if not legacy and kind in KINDS:
        kept = {"kind": kind}
        if kind.startswith("line"):
            kept.update({key: semantic[key] for key in ("x_mode", "y_mode") if key in semantic})
            if not legacy_calendar and kept.get("x_mode") == "temporal":
                kept["x_mode"] = "categorical"
        if kind in ("pie", "boxplot"):
            options = semantic.get("options", {})
            keys = ("value_mode", "percent_format") if kind == "pie" else ("orientation",)
            kept["options"] = {key: options[key] for key in keys if key in options}
        result["semantic"] = kept
        labels = meta.get("semantic_labels", {})
        if labels:
            result["semantic_labels"] = {key: labels[key] for key in ("x_title", "y_title") if key in labels}
        if tables is None:
            tables = table_metadata(spec, kind)
    if tables is not None:
        result["table_export"] = {**tables, "tables": [
            _ordered(table, ("id", "path")) for table in tables["tables"]
            if legacy or kind != "boxplot" or table["id"] != "outliers"
            or table_owner(spec, table["path"])["data"]["values"]
        ]}
    return result


def _protected_observations(spec, training_meta, kind):
    """Keep observation values and any positions used for semantic ordering."""
    fields = None
    if kind.startswith("bar"):
        fields = {"value", "value_lower", "value_upper", "error_lower", "error_upper",
                  "category_position", "plot_category"}
    elif kind.startswith(("line", "scatter")):
        fields = {"x", "y", "plot_x", "plot_y"}
    return {
        id(row): row.keys() if fields is None else fields
        for entry in training_meta.get("table_export", {}).get("tables", ())
        for row in table_owner(spec, entry["path"])["data"]["values"]
    }


def _coordinate_fields(kind, axis):
    fields = {f"h{axis}", f"h{axis}2"}
    if kind.startswith("barh" if axis == "y" else "barv"):
        fields |= {"category_lower", "category_upper", "plot_category",
                   f"plot_{axis}", f"plot_{axis}0", f"plot_{axis}1"}
    return fields


def _position_precision(spec, nodes, rows, axis, raster_scale):
    """Use the tightest active scale and retain the width of narrow bars."""
    pixels = spec.get("height" if axis == "y" else "width", 1)
    bounds = []
    for node in nodes:
        definition = (node.get("encoding", {}).get(axis) or {}).get("scale") or {}
        domain = definition.get("domain")
        if (not isinstance(domain, list) or len(domain) != 2
                or not all(type(v) in (int, float) for v in domain)):
            continue
        start, end = sorted(domain)
        if definition.get("type") == "log" and start * end > 0:
            bounds.append(min(abs(start), abs(end)) * abs(math.log(abs(end / start))))
        else:
            bounds.append(end - start)
    if type(pixels) not in (int, float) or not pixels or not bounds:
        return MAX_PLACES
    budget = 2 * PIXEL_BUDGET * min(bounds) / (pixels * raster_scale)
    kind = spec.get("usermeta", {}).get("semantic", {}).get("kind", "")
    if kind.startswith("barh" if axis == "y" else "barv"):
        widths = [row["category_upper"] - row["category_lower"] for row in rows
                  if {"category_lower", "category_upper"} <= row.keys()]
        if widths:
            budget = min(budget, min(widths) / 2)
    return _places(budget, 4)


def _round_guide(guide, places):
    ticks = guide.get("values")
    if not isinstance(ticks, list) or not all(type(value) in (float, int) for value in ticks):
        return
    updated = [_rounded(value, places) for value in ticks]
    if len(set(updated)) != len(set(ticks)):
        updated = [_rounded(value, MAX_PLACES) for value in ticks]
    expression = guide.get("labelExpr")
    lookup = AXIS_LOOKUP.fullmatch(expression) if isinstance(expression, str) else None
    if lookup:
        previous = json.loads(lookup[1])
        labels = {_number_text(new): previous[_number_text(old)]
                  for old, new in zip(ticks, updated) if _number_text(old) in previous}
        if len(labels) == len(previous):
            for key, label in labels.items():
                if isinstance(label, str) and NUMBER.fullmatch(label) and _long(label):
                    # Keep the tick at its original position, but format its visible value.
                    labels[key] = _number_text(_rounded(float(label), 4))
            guide["labelExpr"] = "(" + json.dumps(labels, ensure_ascii=False, separators=(",", ":")) + ")" + lookup[2]
        else:
            return
    guide["values"] = updated


def precision_spec(full, *, legacy=False, legacy_calendar=False):
    """Project drawing precision, training metadata and key order from Full."""
    result = deepcopy(full)
    nodes = list(_nodes(result))
    rows = [row for node in nodes for row in node.get("data", {}).get("values", [])
            if isinstance(row, dict)]
    meta = result.get("usermeta", {})
    extent = max([1] + [result[key] for key in ("width", "height")
                        if type(result.get(key)) in (float, int)])
    target = meta.get("extensionRender", {}).get("targetSide", extent)
    raster_scale = max(1, target / extent)
    angular_extent = extent * raster_scale
    pixels = _places(2 * PIXEL_BUDGET / raster_scale, 2)
    band = _places(PIXEL_BUDGET / angular_extent, 3)
    degrees = _places(math.degrees(2 * PIXEL_BUDGET / angular_extent), 2)
    radians = _places(2 * PIXEL_BUDGET / angular_extent, 4)

    def style(value, key):
        if isinstance(value, dict):
            for name, child in value.items():
                # Expressions, scale domains/ranges and data-valued guides carry semantics.
                if name not in {"expr", "signal", "domain", "range", "values", "data", "labelExpr"}:
                    value[name] = style(child, name)
        elif isinstance(value, list):
            if key == "strokeDash" and pixels is not None:
                return [_rounded(item, pixels) for item in value]
            for item in value:
                if isinstance(item, (dict, list)):
                    style(item, key)
        elif type(value) is float:
            places = (3 if key in STYLE_FRACTIONS else band if key in BAND_FRACTIONS
                      else degrees if key in DEGREE_FIELDS else radians if key in RADIAN_FIELDS
                      else pixels if key in PIXEL_FIELDS else None)
            if places is not None:
                return _rounded(value, places, ceiling=1 if key in STYLE_FRACTIONS | BAND_FRACTIONS else None)
        return value

    axis_places = {axis: _position_precision(result, nodes, rows, axis, raster_scale) for axis in ("x", "y")}
    semantic = meta.get("semantic", {})
    kind = semantic.get("kind", "")
    training_meta = _training_metadata(result, meta, legacy=legacy, legacy_calendar=legacy_calendar)
    protected = {} if legacy else _protected_observations(result, training_meta, kind)
    if not (legacy or legacy_calendar) and kind.startswith("line"):
        for row in rows:
            row.pop("x_temporal", None)
            row.pop("temporal_granularity", None)
    for axis, places in axis_places.items():
        fields = _coordinate_fields(kind, axis)
        for row in rows:
            for field in (fields & row.keys()) - protected.get(id(row), set()):
                row[field] = _rounded(row[field], places)
    if kind.startswith("line") and semantic.get("x_mode") == "numeric":
        for row in rows:
            x = row.get("x")
            if type(x) in (int, float):
                for key in ("x_label", "category"):
                    label = row.get(key)
                    if isinstance(label, str) and NUMBER.fullmatch(label) and _long(label):
                        row[key] = _number_text(x)
    for node in nodes:
        if node.get("name", "").startswith("__vsr_decoration_value_labels_"):
            # These x/y values position rendered text. Observation tables
            # can also have x/y fields, so only use the drawing layer's bindings.
            for axis, places in axis_places.items():
                field = (node.get("encoding", {}).get(axis) or {}).get("field")
                for row in node.get("data", {}).get("values", []):
                    if field in row:
                        row[field] = _rounded(row[field], places)
        for key in STYLING & node.keys():
            node[key] = style(node[key], key)
        for channel, definition in node.get("encoding", {}).items():
            if isinstance(definition, dict):
                for key in {"axis", "legend", "scale", "bandPosition"} & definition.keys():
                    definition[key] = style(definition[key], key)
                if channel in axis_places:
                    places = axis_places[channel]
                    scale = definition.get("scale") or {}
                    if isinstance(scale.get("domain"), list):
                        scale["domain"] = [_rounded(value, places) for value in scale["domain"]]
                    if isinstance(definition.get("axis"), dict):
                        _round_guide(definition["axis"], places)

    # Keep the pie's shared angular span, then round both written endpoints.
    theta_scale = result.get("encoding", {}).get("theta", {}).get("scale", {})
    angle_range = theta_scale.get("range")
    if (kind == "pie" and isinstance(angle_range, list) and len(angle_range) == 2
            and all(type(value) in (int, float) for value in angle_range)):
        start, end = angle_range
        rounded_start = _rounded(start, radians)
        theta_scale["range"] = [rounded_start, _rounded(rounded_start + (end - start), radians)]

    def finish(value, key=None, parent=None):
        if isinstance(value, dict):
            keep = protected.get(id(value), ())
            for child, item in value.items():
                if child not in keep:
                    value[child] = finish(item, child, key)
        elif isinstance(value, list):
            for index, item in enumerate(value):
                value[index] = finish(item, key, parent)
        elif type(value) is float and _long(value):
            value = _rounded(value, MAX_PLACES)
        elif isinstance(value, str) and key in {"expr", "signal", "labelExpr"}:
            places = pixels if key == "expr" and parent in PIXEL_FIELDS else MAX_PLACES
            value = _round_expression(value, places)
        return value

    result.pop("usermeta", None)
    finish(result)
    if training_meta:
        result["usermeta"] = training_meta
    return _order_view(result)


def matches_precision_spec(full, saved):
    expected = precision_spec(full)
    if serialize(saved) == serialize(expected):
        return True
    if saved.get("usermeta", {}).get("semantic", {}).get("x_mode") == "temporal":
        if serialize(saved) == serialize(precision_spec(full, legacy_calendar=True)):
            return True
    previous = precision_spec(full, legacy=True)
    if serialize(saved) == serialize(previous):
        return True
    # Archived Precision specs kept the Full key order and metadata shape.
    legacy_meta = saved.get("usermeta")
    if (not isinstance(legacy_meta, dict) or legacy_meta.keys() != full.get("usermeta", {}).keys()
            or tuple(saved) != tuple(full)):
        return False
    if legacy_meta.get("table_export") != full["usermeta"].get("table_export"):
        return False
    return {**saved, "usermeta": _training_metadata(full, legacy_meta, legacy=True)} == previous


def write_precision_spec(directory):
    directory = Path(directory)
    dump(directory / ARTIFACT, precision_spec(read(directory / "full.vl.json")))


if __name__ == "__main__":
    for directory in (sys.argv[1:] or json.load(sys.stdin)):
        write_precision_spec(directory)
