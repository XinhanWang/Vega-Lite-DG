"""Derive a training drawing spec without changing observations or the source."""
from __future__ import annotations

import argparse
from copy import deepcopy
from decimal import Decimal, ROUND_HALF_UP
import json
import math
import re
from pathlib import Path
import sys

from axis_units import normalize_percent_axes
from generation.controls import KINDS
from drawing_simplify import remove_hatch_layers, simplify_drawing
from precision_redundancy import reduce_drawing_redundancy
from identity import ROW_FIELDS
from precision_native import build_native_layout, native_binding
from precision_finish import finish_precision, refine_layer_encodings, subset_zero_pie
from precision_visual import minimize_visual_information, refine_defaults, round_radial_styles, simplify_sorts
from precision_structure import normalize_drawing_structure, trim_auxiliary_data
from precision_tables import reduce_native_identities, restore_table_input, standardize_table_hints, trim_table_input
from spec_format import ENCODING_ORDER
from table_metadata import BOX_SUMMARY_FIELDS, table_metadata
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
CHANNEL_ORDER = ("field", "datum", "value", "type", "sort", "stack",
                 "title", "scale", "axis", "legend")
LEGACY_CHANNEL_ORDER = ("field", "datum", "value", "type", "aggregate", "bin", "timeUnit",
                        "sort", "stack", "title", "scale", "axis", "legend")
ROW_ORDER = ROW_FIELDS + ("q1", "median", "q3", "outliers", "label", "sector_order", "series_order",
                          "plot_x", "plot_y", "plot_category", "plot_x0", "plot_x1", "plot_y0", "plot_y1",
                          "error_lower", "error_upper", "value_lower", "value_upper", "reference_value")
ROW_COLUMNS = frozenset(ROW_ORDER)
BOX_SUMMARY_COLUMNS = frozenset(BOX_SUMMARY_FIELDS)
FONT_ORDER = ("font", "fontSize", "fontWeight", "fontStyle", "lineHeight")
LABEL_ORDER = ("labelFont", "labelFontSize", "labelFontWeight", "labelFontStyle", "labelColor",
               "labelAngle", "labelAlign", "labelBaseline", "labelLimit", "labelPadding",
               "labelOffset", "labelExpr", "labelOverlap")
GUIDE_TITLE_ORDER = ("titleFont", "titleFontSize", "titleFontWeight", "titleFontStyle",
                     "titleColor", "titlePadding", "titleLimit")
OBJECT_ORDER = {
    "mark": ("type", "orient", "point", "interpolate", "tension", "order", "size", "shape",
             "innerRadius", "outerRadius", "radius", "clip", "color", "fill", "stroke", "opacity",
             "fillOpacity", "strokeOpacity", "strokeWidth", "strokeDash", "thickness",
             "align", "baseline", "dx", "dy", *FONT_ORDER, "rule", "ticks"),
    "title": ("text", "subtitle", "anchor", "orient", "align", "baseline", "offset", "limit",
              "color", *FONT_ORDER),
    "axis": ("orient", "title", "values", "format", "formatType", "labels", *LABEL_ORDER,
             *GUIDE_TITLE_ORDER, "domain", "domainColor", "domainWidth", "domainDash",
             "grid", "gridColor", "gridOpacity", "gridWidth", "gridDash",
             "ticks", "tickColor", "tickSize", "tickWidth", "tickBand"),
    "legend": ("title", "orient", "symbolType", "direction", "columns", "values", "format", "formatType",
               "legendX", "legendY", "offset", "padding", "rowPadding", "columnPadding", "gridAlign",
               *LABEL_ORDER, *GUIDE_TITLE_ORDER, "symbolSize", "symbolStrokeWidth", "symbolDash"),
    "scale": ("type", "domain", "range", "nice", "zero", "reverse", "clamp", "base", "exponent", "constant",
              "padding", "paddingInner", "paddingOuter", "align", "round"),
    "config": ("background", "font", "view", "axis", "axisX", "axisY", "legend", "title",
               "mark", "bar", "line", "point", "arc", "text", "style"),
    "view": ("fill", "stroke", "strokeWidth", "continuousWidth", "continuousHeight",
             "discreteWidth", "discreteHeight"),
}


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


def _ordered(mapping, priority, *, last=(), stable_tail=False):
    first = {key: mapping[key] for key in priority if key in mapping}
    remaining = [key for key in mapping if key not in first and key not in last]
    if stable_tail:
        remaining.sort()
    middle = {key: mapping[key] for key in remaining}
    return {**first, **middle, **{key: mapping[key] for key in last if key in mapping}}


def _order_object(obj, role):
    if not isinstance(obj, dict):
        return obj
    if role == "config":
        for key, value in obj.items():
            if key == "style" and isinstance(value, dict):
                obj[key] = {name: _order_object(style, "mark") for name, style in sorted(value.items())}
                continue
            section = ("axis" if key.startswith("axis") else
                       key if key in {"legend", "title", "view"} else "mark")
            obj[key] = _order_object(value, section)
    elif role == "mark":
        for key in ("point", "rule", "ticks"):
            if key in obj:
                obj[key] = _order_object(obj[key], "mark")
    return _ordered(obj, OBJECT_ORDER[role], stable_tail=True)


def _order_channel(definition, channels, *, canonical=False):
    if isinstance(definition, list):
        return [_order_channel(item, channels, canonical=canonical) for item in definition]
    if not isinstance(definition, dict):
        return definition
    for key, priority in (("scale", ("type", "domain", "range", "nice")),
                          ("axis", ("orient", "title", "values", "format")),
                          ("legend", ("title", "orient", "symbolType"))):
        if isinstance(definition.get(key), dict):
            definition[key] = (_order_object(definition[key], key) if canonical
                               else _ordered(definition[key], priority))
    if "condition" in definition:
        definition["condition"] = _order_channel(definition["condition"], channels, canonical=canonical)
    if canonical and isinstance(definition.get("sort"), dict):
        definition["sort"] = _ordered(definition["sort"], ("field", "encoding", "op", "order"), stable_tail=True)
    return _ordered(definition, channels)


def _order_view(node, *, simplified=False, canonical=False):
    if canonical:
        for key in ("title", "mark", "view", "config"):
            if key in node:
                node[key] = _order_object(node[key], key)
        data = node.get("data")
        rows = data.get("values") if isinstance(data, dict) else None
        # Indexed user-defined columns fall outside the generated row contract.
        if isinstance(rows, list) and all(isinstance(row, dict) and row.keys() <= ROW_COLUMNS for row in rows):
            data["values"] = [_ordered(row, BOX_SUMMARY_FIELDS if BOX_SUMMARY_COLUMNS <= row.keys() else ROW_ORDER)
                              for row in rows]
    if isinstance(node.get("title"), dict):
        node["title"] = _ordered(node["title"], ("text", "subtitle"))
    if isinstance(node.get("mark"), dict):
        node["mark"] = _ordered(node["mark"], ("type",))
    if isinstance(node.get("encoding"), dict):
        channels = CHANNEL_ORDER if simplified else LEGACY_CHANNEL_ORDER
        node["encoding"] = {key: _order_channel(definition, channels, canonical=canonical)
                            for key, definition in _ordered(node["encoding"], ENCODING_ORDER).items()}
    for key in ("layer", "concat", "hconcat", "vconcat"):
        if key in node:
            node[key] = [_order_view(child, simplified=simplified, canonical=canonical) for child in node[key]]
    if isinstance(node.get("spec"), dict):
        node["spec"] = _order_view(node["spec"], simplified=simplified, canonical=canonical)
    if isinstance(node.get("resolve"), dict):
        resolution = _ordered(node["resolve"], ("scale", "axis", "legend"))
        node["resolve"] = {key: _ordered(value, ENCODING_ORDER) if isinstance(value, dict) else value
                           for key, value in resolution.items()}
    return _ordered(node, VIEW_ORDER, last=("config", "usermeta") if simplified else ("usermeta",))


def table_owner(spec, pointer):
    """Resolve the view that owns an indexed inline table."""
    owner = spec
    for part in pointer.removesuffix("/data/values").split("/")[1:]:
        key = part.replace("~1", "/").replace("~0", "~")
        owner = owner[int(key)] if isinstance(owner, list) else owner[key]
    return owner


def _training_metadata(spec, meta, *, legacy=False, legacy_calendar=False, include_render=False):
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
    if include_render:
        # Older replay obtained these options from Full after numeric projection.
        for key, names in (
            ("radarRender", ("version", "variant", "radius", "grid", "rotation",
                             "tickCount", "valueLabels", "gridColor")),
            ("extensionRender", ("targetSide",)),
        ):
            if isinstance(meta.get(key), dict):
                result[key] = {name: meta[key][name] for name in names if name in meta[key]}
        if kind not in KINDS and isinstance(meta.get("chartType"), str):
            result.setdefault("chartType", meta["chartType"])
    return result


def _trim_radar_options(spec, metadata, places):
    settings = metadata.get("radarRender")
    if metadata.get("chartType") not in ("radar", "polar_bar") or not settings:
        return
    version = settings.get("version", 1)
    if type(version) is not int or version != 1:
        return
    settings.pop("version", None)
    categories = spec.get("encoding", {}).get("x", {}).get("sort")
    if isinstance(categories, list) and settings.get("radius") == (240 if len(categories) > 20 else 205):
        settings.pop("radius")
    if settings.get("grid") == "polygon":
        settings.pop("grid")
    if settings.get("valueLabels") is False:
        settings.pop("valueLabels")
    rotation = settings.get("rotation")
    if type(rotation) is not float or not math.isfinite(rotation) or abs(rotation) > 360:
        return

    def alignments(angle):
        if not isinstance(categories, list):
            return ()
        # Match the renderer's discontinuous category-label alignment choices.
        cosines = (math.cos(angle * math.pi / 180 + i * math.pi * 2 / len(categories))
                   for i in range(len(categories)))
        return tuple((abs(value) < .1, value < -.1) for value in cosines)

    original_alignment = alignments(rotation)
    for digits in range(max(3, places), MAX_PLACES + 1):
        rounded = float(Decimal(str(rotation)).quantize(Decimal(1).scaleb(-digits), rounding=ROUND_HALF_UP))
        if alignments(rounded) == original_alignment:
            settings["rotation"] = int(rounded) if rounded.is_integer() else rounded
            break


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
    if legacy or legacy_calendar:
        return _project_precision(full, legacy=legacy, legacy_calendar=legacy_calendar)
    return _standard_precision(full, final_contract=True)


def _standard_precision(full, *, final_contract, focused=True, native_defaults=True):
    if final_contract:
        full = normalize_percent_axes(full)
    if native_binding(full, allow_radial=not final_contract):
        result = deepcopy(full)
        finish_precision(result)
        standardize_table_hints(result)
    else:
        result = _project_precision(
            full, simplify=True, lean_tables=True, lean_radar=True, deduplicate=True,
            strip_hatches=True, lean_identities=True, normalize_structure=True,
            native_layout=True, final_style=True, encoding_semantics=True, final_contract=final_contract,
        )
    minimize_visual_information(result, final_contract=final_contract)
    if final_contract:
        if focused and not result.get("usermeta", {}).get("chartType"):
            refine_defaults(result, standardize=native_defaults)
            refine_layer_encodings(result, native_format=native_defaults)
        elif native_defaults and result.get("usermeta", {}).get("chartType") in {"radar", "polar_bar"}:
            round_radial_styles(result)
        trim_auxiliary_data(result)
        simplify_sorts(result)
    return _order_view(result, simplified=True, canonical=final_contract)


def _project_precision(full, *, legacy=False, legacy_calendar=False, simplify=False, guides=True,
                       lean_tables=False, lean_radar=False, deduplicate=False, strip_hatches=False,
                       lean_identities=False, normalize_structure=False, native_layout=False, final_style=False,
                       encoding_semantics=False, final_contract=False):
    if lean_tables:
        restored = restore_table_input(full)
        # Recovery aliases are for the exporter's data model. Keep already
        # projected drawing tables in their saved shape.
        if lean_identities and restored is not full and not any(
                "series_id" in row for row in full.get("data", {}).get("values", ())):
            full = {**full, "usermeta": restored["usermeta"]}
        else:
            full = restored
    result = deepcopy(full)
    nodes = list(_nodes(result))
    rows = [row for node in nodes for row in (node.get("data") or {}).get("values", [])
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
    training_meta = _training_metadata(result, meta, legacy=legacy, legacy_calendar=legacy_calendar,
                                       include_render=simplify)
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
                for row in (node.get("data") or {}).get("values", []):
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
    if lean_radar:
        _trim_radar_options(result, training_meta, degrees)
    if training_meta:
        result["usermeta"] = training_meta
    if strip_hatches:
        remove_hatch_layers(result)
    if final_contract:
        subset_zero_pie(result)
    if native_layout and (native := build_native_layout(result, full, allow_identities=final_contract)) is not None:
        from compact import normalize

        normalize_drawing_structure(native)
        if serialize(normalize(native)) == serialize(normalize(result)):
            if final_style:
                native = _finish_style(native, simplify)
            if encoding_semantics:
                standardize_table_hints(native)
            return _order_view(native, simplified=True)
    if simplify:
        simplify_drawing(result, guides=guides)
    if deduplicate and reduce_drawing_redundancy(result):
        # Some rows lose their last dependency with the duplicate guide.
        simplify_drawing(result, guides=False)
    if lean_tables:
        result = trim_table_input(result)
    if lean_identities:
        result = reduce_native_identities(result)
    if normalize_structure:
        normalize_drawing_structure(result)
    if final_style:
        result = _finish_style(result, simplify)
    if encoding_semantics:
        standardize_table_hints(result)
    return _order_view(result, simplified=simplify)


def _finish_style(spec, simplified):
    # Give each written binding its own guide before changing guide scopes.
    spec = _order_view(spec, simplified=simplified)
    finish_precision(spec)
    return spec


def matches_precision_spec(full, saved):
    expected = precision_spec(full)
    expected_json, saved_json = serialize(expected), serialize(saved)
    if saved_json == expected_json:
        return True
    # Earlier drawings may differ only in summary key order or an equivalent
    # explicit category order. Keep their saved payloads valid for replay.
    archived = deepcopy(saved)
    if full.get("usermeta", {}).get("semantic", {}).get("kind") == "boxplot":
        rows = archived.get("data", {}).get("values", [])
        if rows and all(isinstance(row, dict) and tuple(row) == tuple(_ordered(row, ROW_ORDER)) for row in rows):
            archived["data"]["values"] = [_ordered(row, BOX_SUMMARY_FIELDS) for row in rows]
    simplify_sorts(archived)
    if serialize(archived) == expected_json:
        return True
    if (saved_json == serialize(_standard_precision(full, final_contract=True, native_defaults=False))
            or saved_json == serialize(_standard_precision(full, final_contract=True, focused=False))
            or saved_json == serialize(_standard_precision(full, final_contract=False))):
        return True
    if saved_json == serialize(_project_precision(full, simplify=True, lean_tables=True, lean_radar=True,
                                                  deduplicate=True, strip_hatches=True, lean_identities=True,
                                                  normalize_structure=True, native_layout=True, final_style=True,
                                                  encoding_semantics=True)):
        return True
    if saved_json == serialize(_project_precision(full, simplify=True, lean_tables=True, lean_radar=True,
                                                  deduplicate=True, strip_hatches=True, lean_identities=True,
                                                  normalize_structure=True, native_layout=True, final_style=True)):
        return True
    if saved_json == serialize(_project_precision(full, simplify=True, lean_tables=True, lean_radar=True,
                                                  deduplicate=True, strip_hatches=True, lean_identities=True,
                                                  normalize_structure=True, native_layout=True)):
        return True
    previous_structure = _project_precision(full, simplify=True, lean_tables=True, lean_radar=True,
                                             deduplicate=True, strip_hatches=True, lean_identities=True,
                                             normalize_structure=True)
    if saved_json == serialize(previous_structure):
        return True
    if saved_json == serialize(_project_precision(full, simplify=True, lean_tables=True, lean_radar=True,
                                                  deduplicate=True, strip_hatches=True, lean_identities=True)):
        return True
    if saved_json == serialize(_project_precision(full, simplify=True, lean_tables=True, lean_radar=True,
                                                  deduplicate=True, strip_hatches=True)):
        return True
    # Reproduce the immediately preceding projection for archived samples.
    if saved_json == serialize(_project_precision(full, simplify=True, lean_tables=True, lean_radar=True,
                                                  deduplicate=True)):
        return True
    if saved_json == serialize(_project_precision(full, simplify=True, lean_tables=True, lean_radar=True)):
        return True
    meta = saved.get("usermeta", {})
    kind = full.get("usermeta", {}).get("semantic", {}).get("kind")
    if (kind in {"barv_stack", "barh_stack"} and meta.get("semantic") == {"kind": kind}
            and "semantic" not in previous_structure.get("usermeta", {})):
        compact_meta = {key: value for key, value in meta.items() if key != "semantic"}
        if serialize({**saved, "usermeta": compact_meta}) == serialize(previous_structure):
            return True
    if saved_json == serialize(_project_precision(full, simplify=True)):
        return True
    if saved_json == serialize(_project_precision(full, simplify=True, guides=False)):
        return True
    if saved_json == serialize(_project_precision(full)):
        return True
    if saved.get("usermeta", {}).get("semantic", {}).get("x_mode") == "temporal":
        if saved_json == serialize(precision_spec(full, legacy_calendar=True)):
            return True
    previous = precision_spec(full, legacy=True)
    if saved_json == serialize(previous):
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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directories", metavar="SAMPLE", type=Path, nargs="*",
                        help="Sample directories. With no arguments, read a JSON list from stdin.")
    parser.add_argument("--tree", type=Path, help="Rebuild Precision for every Full spec under this directory.")
    args = parser.parse_args()
    if args.tree is not None:
        if args.directories:
            parser.error("--tree cannot be combined with sample directories")
        directories = [file.parent for file in sorted(args.tree.rglob("full.vl.json")) if file.is_file()]
        if not directories:
            parser.error(f"No full.vl.json found under {args.tree}")
    else:
        directories = args.directories or json.load(sys.stdin)
    for directory in directories:
        write_precision_spec(directory)
    if args.tree is not None:
        print(f"Rebuilt {len(directories)} Precision specs")


if __name__ == "__main__":
    main()
