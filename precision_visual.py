"""Keep the visual features needed to recognize and read a Precision chart."""

from collections import Counter, defaultdict
from decimal import Decimal, ROUND_HALF_UP, localcontext
import json
import math
import re

from drawing_simplify import (AXIS_CONFIG_TYPES, AXIS_STYLE, GRID_STYLE, LEGEND_LOOKUP,
                              _constant_legend_symbols, _guide_labels, _inline, _json_number, _lookup,
                              _mark_type, _merge_axis_style, _opaque_view, _same, _scope, _views)
from precision_native import PRIMARY_LAYER, STYLE_CHANNELS, native_axes
from workflow.io import serialize

AXES = ("x", "y")
LEGEND_CHANNELS = ("color", "fill", "stroke", "shape", "size", "opacity",
                   "fillOpacity", "strokeOpacity", "strokeWidth", "strokeDash")
BAND_MARKS = {"bar", "rect", "rule", "tick", "image"}
SIMPLE_MARKS = BAND_MARKS | {"point", "circle", "square", "line", "area", "trail", "text", "arc"}
POSITION_MARKS = SIMPLE_MARKS | {"errorbar"}
NONDEFAULT_STACK_MARKS = SIMPLE_MARKS - {"bar", "area", "arc"}
AXIS_DEFAULTS = {"labels": True, "domain": True, "ticks": True, "offset": 0,
                 "labelOffset": 0, "labelLimit": 180, "titleLimit": 0}
INACTIVE_AXIS_STYLE = {
    "grid": GRID_STYLE,
    "domain": {"domainColor", "domainDash", "domainDashOffset", "domainWidth", "domainOpacity", "domainCap"},
    "ticks": {"tickColor", "tickDash", "tickDashOffset", "tickWidth", "tickOpacity", "tickCap"},
    "labels": {"labelColor", "labelFont", "labelFontSize", "labelFontStyle", "labelFontWeight", "labelOpacity"},
}
SERIES_TEST = re.compile(r'datum\.series === (.+)')
SERIES_SET_TEST = re.compile(r'indexof\((\[.*\]), datum\.series\) >= 0')
CATEGORY_LOOKUP = re.compile(r'\((\{.*\})\)\[datum\.category\]')
AXIS_CATEGORY_LOOKUP = re.compile(r'\((\{.*\})\)\[datum\.value\]')
AXIS_WRAP_INDEXOF = re.compile(
    r'^indexof\((\[.*\]), datum\.value\) < 0 \? datum\.value : (\[.*\])\[indexof\((\[.*\]), datum\.value\)\]$'
)
AXIS_WRAP_DICT = re.compile(r'^\((\{.*\})\)\[datum\.value\] \|\| datum\.value$')
AXIS_WRAP_TERNARY = re.compile(
    r"^datum\.value === ('(?:[^'\\]|\\.)*'|\"(?:[^\"\\]|\\.)*\") \? (\[.*\]) : datum\.value$"
)
JS_OBJECT_PROTOTYPE_KEYS = frozenset({
    "__proto__", "constructor", "prototype", "toString", "valueOf",
    "hasOwnProperty", "isPrototypeOf", "propertyIsEnumerable", "toLocaleString",
    "__defineGetter__", "__defineSetter__", "__lookupGetter__", "__lookupSetter__",
})
PIE_LEGEND_LOOKUP = re.compile(r'\((\{.*\})\)\[datum\.label\]')
SYMBOL_CHANNELS = {
    "shape": "symbolType", "size": "symbolSize",
    "strokeDash": "symbolDash", "strokeWidth": "symbolStrokeWidth",
}
LEGEND_STYLE = ("labelExpr", "symbolType", "symbolDash", "symbolStrokeWidth", "symbolSize",
                "labelFontSize", "labelColor", "labelLimit", "labelOverlap",
                "titleLimit", "titleFont", "symbolLimit")
GUIDE_ROUNDING = {
    "labelFontSize": 0, "titleFontSize": 0, "labelLineHeight": 0,
    "labelPadding": 0, "titlePadding": 0, "labelOffset": 0, "tickSize": 0,
    "rowPadding": 0, "columnPadding": 0, "padding": 0, "offset": 0,
    "legendX": 0, "legendY": 0, "symbolSize": 0, "symbolStrokeWidth": 1,
    "gridOpacity": 1, "gridWidth": 1, "tickWidth": 1, "domainWidth": 1,
}
MARK_ROUNDING = {
    "size": 0, "fontSize": 0, "lineHeight": 0, "dx": 0, "dy": 0,
    "strokeWidth": 1, "opacity": 1, "fillOpacity": 1, "strokeOpacity": 1,
    "thickness": 1,
}
MARK_CHANNELS = {"size", "strokeWidth", "opacity", "fillOpacity", "strokeOpacity"}
# Pinned Vega guide defaults. These intervals permit small spacing and weight
# changes. Unusual lengths, inward ticks, and invisible strokes keep a value.
AXIS_ORDINARY = {
    "labelPadding": (1, 6), "titlePadding": (2, 8), "labelOffset": (0, 0),
    "tickSize": (3, 7), "tickWidth": (.6, 1.4), "gridWidth": (.6, 1.4),
}
LEGEND_ORDINARY = {
    "labelOffset": (3, 6), "rowPadding": (1, 4),
    "columnPadding": (7, 13), "cornerRadius": (0, 3),
}
STATIC_AUTOSIZE = {"type": "pad", "contains": "content", "resize": True}
CONSTANT_LEGEND = re.compile(r'indexof\(\[.*\], (?:isObject\(datum\) \? datum\.value : datum)\)\s*>=\s*0\s*\?\s*(\[[^\[\]]*\])\s*:\s*(\[[^\[\]]*\])')
LEGEND_NUMBER = re.compile(r'(indexof\(\[.*\], isObject\(datum\) \? datum\.value : datum\) >= 0) \? (\d+(?:\.\d+)?) : (\d+(?:\.\d+)?)')


# Property values and visual defaults.

def _drop_empty_config(spec, config):
    for key in list(config):
        if config[key] == {}:
            del config[key]
    if spec.get("config") == {}:
        del spec["config"]


def _number(value, places):
    if not _json_number(value):
        return value
    rounded = Decimal(str(value)).quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP)
    if value and (not rounded or (places == 0 and abs(value) < 2 and rounded != value)):
        return value
    return int(rounded) if rounded == int(rounded) else float(rounded)


def _round_properties(obj, places):
    for key in places.keys() & obj.keys():
        obj[key] = _number(obj[key], places[key])


def _normal_text(obj, *, title=False, defaults=None):
    defaults = defaults or {}
    for key in ("fontStyle", "labelFontStyle", "titleFontStyle"):
        if obj.get(key) == defaults.get(key, "normal") == "normal":
            obj.pop(key)
    for key in (("labelFontWeight",) if title else ("fontWeight", "labelFontWeight")):
        if obj.get(key) in (400, "normal") and defaults.get(key, "normal") in (400, "normal"):
            obj.pop(key)


def _remove_ordinary(obj, limits, defaults=None):
    for key, (low, high) in limits.items():
        value = obj.get(key)
        if _json_number(value) and low <= value <= high and (
                key not in (defaults or {}) or defaults[key] == value):
            del obj[key]


def _axis_style(obj, *, angled, defaults=None):
    limits = (AXIS_ORDINARY if not angled
              else {key: value for key, value in AXIS_ORDINARY.items() if key not in {"labelPadding", "titlePadding"}})
    _round_properties(obj, GUIDE_ROUNDING)
    _remove_ordinary(obj, limits, defaults)
    _normal_text(obj, title=True, defaults=defaults)


def _legend_style(obj, *, defaults=None):
    orient = obj.get("orient", (defaults or {}).get("orient", "right"))
    if orient in {"top", "bottom", "left", "right"}:
        _round_properties(obj, GUIDE_ROUNDING)
        _remove_ordinary(obj, LEGEND_ORDINARY, defaults)
        _remove_ordinary(obj, {"padding": (0, 6)}, defaults)
    else:
        # A panel anchored inside the plot can cover a different observation
        # when its row, symbol, or inset geometry changes.
        _remove_ordinary(obj, {"cornerRadius": (0, 3)}, defaults)
    _normal_text(obj, title=True, defaults=defaults)
    dash = obj.get("symbolDash")
    match = CONSTANT_LEGEND.fullmatch(dash.get("expr", "")) if isinstance(dash, dict) else None
    if match:
        try:
            left, right = map(json.loads, match.groups())
        except ValueError:
            return
        if left == right and all(_json_number(value) for value in left):
            obj["symbolDash"] = left


def _round_channel(binding, places):
    """Preserve distinct per-series styles and nonzero marks."""
    entries = []
    if "value" in binding:
        entries.append(binding)
    conditions = binding.get("condition", [])
    entries.extend([conditions] if isinstance(conditions, dict) else conditions)
    values = [entry.get("value") for entry in entries if "value" in entry]
    if values and all(_json_number(value) for value in values):
        rounded = [_number(value, places) for value in values]
        if len(set(values)) == len(set(rounded)):
            for entry, value in zip((e for e in entries if "value" in e), rounded):
                entry["value"] = value
    domain = binding.get("scale", {})
    values = domain.get("range") if isinstance(domain, dict) else None
    if isinstance(values, list) and values and all(_json_number(value) for value in values):
        rounded = [_number(value, places) for value in values]
        if len(set(values)) == len(set(rounded)):
            domain["range"] = rounded


def _trim_view(spec):
    config_view = spec.get("config", {}).get("view", {})
    view = spec.get("view", {})
    if isinstance(config_view, dict) and isinstance(view, dict):
        for style in (config_view, view):
            _round_properties(style, {"strokeWidth": 1})
            if style.get("stroke") is None and "stroke" in style:
                style.pop("strokeWidth", None)
            elif _json_number(style.get("strokeWidth")) and .7 <= style["strokeWidth"] <= 1.4:
                style.pop("strokeWidth")
        if config_view and config_view == view and all("layer" not in unit for unit in spec.get("layer", [])):
            spec["config"].pop("view")
        if "view" in spec and not view:
            spec.pop("view")


def _remove_hidden_title_style(guide):
    if "title" in guide and guide["title"] is None:
        for key in tuple(guide):
            if key != "title" and key.startswith("title"):
                del guide[key]


# Guide consolidation across effective encoding scopes.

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


def _axis_bindings(units, channel):
    bindings = {}
    for _, encoding, _ in units:
        if channel not in encoding:
            continue
        definition = encoding[channel]
        if (not isinstance(definition, dict) or "field" not in definition
                or {"aggregate", "bin", "timeUnit", "condition"} & definition.keys()):
            return []
        bindings[id(definition)] = definition
    return list(bindings.values())


def _remove_axis_titles(views):
    for view in views:
        for channel in AXES:
            definition = view.get("encoding", {}).get(channel)
            if not isinstance(definition, dict):
                continue
            axis = definition.get("axis")
            title = definition.get("title")
            if isinstance(axis, dict) and isinstance(title, (str, list)) and title and _same(title, axis.get("title")):
                del axis["title"]


def _share_position_guides(bindings):
    if len(bindings) < 2:
        return
    first = bindings[0]
    guides = [binding.get("axis") for binding in bindings]
    if all(_same(first.get("type"), binding.get("type"))
           and _same(first.get("scale"), binding.get("scale"))
           and _same(first.get("sort"), binding.get("sort")) for binding in bindings):
        if all(isinstance(axis, dict) and not {"style", "encoding"} & axis.keys() for axis in guides):
            original = guides[0]
            expression = original.get("labelExpr")
            if isinstance(expression, str) and all(
                    _same(original.get(key), axis.get(key)) for axis in guides
                    for key in ("orient", "labelExpr", "values", "format", "formatType")):
                # Vega-Lite assembles the labels after merging the shared axis.
                # Keep every explicit tick array to avoid reintroducing tickCount.
                for axis in {id(item): item for item in guides if item is not original}.values():
                    axis.pop("labelExpr")
        scales = [binding.get("scale") for binding in bindings]
        if first.get("type") == "quantitative" and isinstance(scales[0], dict):
            domain = scales[0].get("domain")
            if isinstance(domain, list) and len(domain) == 2 and all(_json_number(value) for value in domain):
                # The compiler prefers the remaining explicit domain over implicit domains.
                for scale in {id(item): item for item in scales if item is not scales[0]}.values():
                    scale.pop("domain")


def _share_legend_style(units):
    guides = {}
    for _, encoding, _ in units:
        definition = encoding.get("color")
        if not isinstance(definition, dict) or "value" in definition:
            continue
        if encoding.keys() & {"stroke", "fill", "shape", "strokeDash", "strokeWidth",
                              "size", "opacity", "fillOpacity", "strokeOpacity"}:
            return
        legend = definition.get("legend")
        if not isinstance(legend, dict) or "encoding" in legend:
            return
        guides[id(legend)] = (definition, legend)
    if len(guides) < 2:
        return
    items = list(guides.values())
    if all(_same(items[0][0], definition) for definition, _ in items[1:]):
        for _, legend in items[1:]:
            for key in LEGEND_STYLE:
                legend.pop(key, None)


def share_redundant_guides(views, units):
    _remove_axis_titles(views)
    for channel in AXES:
        _share_position_guides(_axis_bindings(units, channel))
    _share_legend_style(units)


def simplify_pie_config(spec, units):
    if all(not set(AXES) & enc.keys() for _, enc, _ in units):
        config = spec.get("config", {})
        config.pop("axis", None)
        if "view" in spec and _same(config.get("view"), spec["view"]):
            config.pop("view", None)
        if not config:
            spec.pop("config", None)


def _common_cartesian_axis_style(spec, units):
    config = spec.get("config", {})
    if not _axis_config_supported(config):
        return
    guides = {}
    for axis in AXES:
        distinct = {id(guide): guide for _, enc, _ in units
                    if (binding := enc.get(axis)) and (guide := binding.get("axis", {})) is not None}
        if not distinct or any(not isinstance(guide, dict) or {"style", "encoding"} & guide.keys()
                               for guide in distinct.values()):
            return
        guides[axis] = list(distinct.values())
    root = config.get("axis", {})
    for key in AXIS_STYLE:
        defaults = {axis: config.get("axis" + axis.upper(), {}) for axis in AXES}
        values = [guide.get(key, defaults[axis].get(key, root.get(key)))
                  for axis in AXES for guide in guides[axis]]
        first = values[0]
        if (first is None or isinstance(first, dict) or any(not _same(first, value) for value in values[1:])
                or key in root and not _same(root[key], first)):
            continue
        definitions = [*defaults.values(), *(guide for group in guides.values() for guide in group)]
        if sum(key in definition for definition in definitions) < 2:
            continue
        spec.setdefault("config", {}).setdefault("axis", {})[key] = first
        for definition in definitions:
            definition.pop(key, None)


def simplify_scope_styles(spec, units):
    config = spec.get("config", {})
    if (isinstance(config.get("view"), dict) and _same(config["view"], spec.get("view"))
            and all("layer" not in child for child in spec.get("layer", ()))):
        del config["view"]
    if "config" in spec and not config:
        del spec["config"]
    for channel in AXES:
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
            linear = all(d.get("type") == "quantitative" and not {"aggregate", "bin", "timeUnit", "condition", "impute"} & d.keys()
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


def finish_guide_styles(spec, views):
    """Keep style-only conditions separate from the scope-based structure passes."""
    units = list(_scope(spec))
    config = spec.get("config", {})
    _remove_axis_titles(views)
    independent = any(view.get("resolve", {}).get("scale", {}).get(axis) == "independent"
                      or view.get("resolve", {}).get("axis", {}).get(axis) == "independent"
                      for view in views for axis in AXES)
    if _axis_config_supported(config) and not independent:
        for axis in AXES:
            _merge_axis_style(spec, units, axis)
    simplify_scope_styles(spec, units)
    if not independent:
        _common_cartesian_axis_style(spec, units)
    if not independent and native_axes(spec):
        for axis in AXES:
            bindings = {id(enc[axis]): enc[axis] for _, enc, _ in units if axis in enc}
            if all("field" in d for d in bindings.values()):
                _share_position_guides(list(bindings.values()))

    config = spec.get("config", {})
    font_slots = []
    for block in (config, *(view.get("encoding", {}) for view in views)):
        for key, obj in block.items():
            if not isinstance(obj, dict):
                continue
            guide = obj.get("axis", obj.get("legend", obj))
            if isinstance(guide, dict) and (key.startswith("axis") or key in ("legend", "x", "y", "theta", "color", "radius", "shape")):
                font_slots.extend((guide, key) for key in ("labelFont", "titleFont"))
    if isinstance(spec.get("title"), dict) and spec["title"].get("text"):
        font_slots.append((spec["title"], "font"))
    if isinstance(config.get("title"), dict):
        font_slots.append((config["title"], "font"))
    if isinstance(config.get("text"), dict):
        font_slots.append((config["text"], "font"))
    for _, _, unit in units:
        if _mark_type(unit) == "text" and isinstance(unit["mark"], dict):
            font_slots.append((unit["mark"], "font"))

    explicit = {value for obj, key in font_slots if isinstance(value := obj.get(key), str)}
    if (len(explicit) == 1 and not config.get("style") and "font" not in config
            and sum(key in obj for obj, key in font_slots) > 1
            and all(key not in obj or isinstance(obj[key], str) for obj, key in font_slots)):
        # Generated presentations assign the same face to all active guides.
        # A default may also be inherited through an axis or legend config.
        def has_font(guide, defaults):
            return guide is None or isinstance(guide, dict) and (
                "encoding" not in guide and "style" not in guide and
                all(key in guide or any(key in block for block in defaults)
                    for key in ("labelFont", "titleFont")))

        complete = all(
            has_font(enc[axis].get("axis", {}), (config.get("axis" + axis.upper(), {}), config.get("axis", {})))
            for _, enc, _ in units for axis in AXES if axis in enc and "value" not in enc[axis])
        complete &= all(
            has_font(enc["color"].get("legend", {}), (config.get("legend", {}),))
            for _, enc, _ in units if "color" in enc and "value" not in enc["color"])
        title = spec.get("title")
        complete &= not title or isinstance(title, dict) and (
            "font" in title or "font" in config.get("title", {})) and not title.get("subtitle")
        complete &= all(_mark_type(unit) != "text" or "font" in unit["mark"] or "font" in config.get("text", {})
                        for _, _, unit in units)
        if complete:
            config = spec.setdefault("config", {})
            config["font"] = explicit.pop()
            for obj, key in font_slots:
                obj.pop(key, None)

    for section in ("axisX", "axisY"):
        axis_config = config.get(section, {})
        default = config.get("axis", {})
        for key in list(axis_config):
            if key in default and _same(axis_config[key], default[key]) and _axis_config_supported(config):
                del axis_config[key]
    title = spec.get("title")
    if isinstance(title, dict):
        for key, value in config.get("title", {}).items():
            if key in title and _same(title[key], value):
                del title[key]
    for view in views:
        for definition in view.get("encoding", {}).values():
            if not isinstance(definition, dict):
                continue
            legend = definition.get("legend")
            if isinstance(legend, dict) and not {"encoding", "style"} & legend.keys():
                for key, value in config.get("legend", {}).items():
                    if key in legend and _same(legend[key], value):
                        del legend[key]
    _drop_empty_config(spec, config)


def share_layer_axes(spec, *, share_encodings=False, canonical_expressions=False):
    """Use one explicit guide for each group of compatible shared scales."""
    share_titles = share_encodings and _axis_config_supported(spec.get("config", {}))
    tables = spec.get("usermeta", {}).get("table_export", {}).get("tables", ())
    table_views = {table["path"].removesuffix("/data/values") for table in tables}
    for path, parent in reversed(list(_views(spec))):
        children = parent.get("layer", [])
        if len(children) < 2 or not all("mark" in child for child in children):
            continue
        can_share = share_encodings and not _opaque_view(parent) and not any(
            f"{path}/layer/{index}" in table_views for index in range(len(children)))
        resolutions = parent.get("resolve", {})
        for channel in AXES:
            if any(resolutions.get(kind, {}).get(channel) == "independent" for kind in ("axis", "scale")):
                continue
            definitions = [child.get("encoding", {}).get(channel) for child in children]
            if can_share and _share_layer_position(parent, children, channel, definitions):
                continue
            _share_quantitative_layer_axis(children, channel, definitions)
            if can_share and share_titles and channel not in parent.get("encoding", {}):
                _share_layer_titles(children, definitions)
        if canonical_expressions and can_share and len(children) >= 3 and not resolutions.get("scale") and not resolutions.get("axis"):
            _group_consecutive_layers(parent, children, share_titles=share_titles)
    if canonical_expressions and share_encodings:
        _share_nominal_layer_axes(spec)


def _compatible_shared_nominal(anchor, other):
    if _same(anchor, other):
        return True
    if (not isinstance(anchor, dict) or not isinstance(other, dict)
            or anchor.get("type") != "nominal" or other.get("type") != "nominal"
            or "field" not in anchor or anchor.get("field") != other.get("field")
            or {"aggregate", "bin", "timeUnit", "condition"} & (anchor.keys() | other.keys())):
        return False
    guide_keys = {"title", "axis", "scale"}
    if not _same({k: v for k, v in anchor.items() if k not in guide_keys},
                 {k: v for k, v in other.items() if k not in guide_keys}):
        return False
    if "title" in other and not _same(other["title"], anchor.get("title")):
        return False
    if "scale" in other:
        a_scale, o_scale = anchor.get("scale"), other["scale"]
        if not isinstance(a_scale, dict) or not isinstance(o_scale, dict):
            return False
        if any(k not in a_scale or not _same(a_scale[k], v) for k, v in o_scale.items()):
            return False
    if "axis" in other:
        a_axis, o_axis = anchor.get("axis"), other["axis"]
        if not isinstance(a_axis, dict) or not isinstance(o_axis, dict):
            return False
        if {"style", "encoding"} & (a_axis.keys() | o_axis.keys()):
            return False
        if any(k not in a_axis or not _same(a_axis[k], v) for k, v in o_axis.items()):
            return False
    return True


def _group_consecutive_layers(parent, children, *, share_titles):
    """Wrap consecutive non-rule unit layers that share structural channels."""
    if any(PRIMARY_LAYER.fullmatch(child.get("name", "")) for child in children):
        return
    parent_enc = parent.get("encoding", {})
    channels = ("x", "y", "xOffset", "yOffset", "color")

    def pair_shared(first, second):
        e1, e2 = first.get("encoding", {}), second.get("encoding", {})
        shared = {}
        for ch in channels:
            if ch in parent_enc or ch not in e1 or ch not in e2:
                continue
            b1, b2 = e1[ch], e2[ch]
            if not isinstance(b1, dict) or not isinstance(b2, dict):
                continue
            if ch in AXES:
                if "field" not in b1 or {"aggregate", "bin", "timeUnit", "condition"} & b1.keys():
                    continue
                if _compatible_shared_nominal(b1, b2):
                    shared[ch] = b1
            elif ch == "color":
                if "field" in b1 and _same(b1, b2):
                    shared[ch] = b1
            elif _same(b1, b2):
                shared[ch] = b1
        return shared

    def eligible(child):
        return (not _opaque_view(child) and _mark_type(child) in POSITION_MARKS - {"rule"}
                and not PRIMARY_LAYER.fullmatch(child.get("name", ""))
                and isinstance(child.get("encoding"), dict) and not child.get("resolve"))

    output = []
    changed = False
    i = 0
    while i < len(children):
        if i + 1 < len(children) and eligible(children[i]) and eligible(children[i + 1]):
            shared = pair_shared(children[i], children[i + 1])
            if shared:
                j = i + 2
                while j < len(children) and eligible(children[j]):
                    next_shared = {ch: val for ch, val in shared.items()
                                   if ch in children[j]["encoding"] and (
                                       _compatible_shared_nominal(val, children[j]["encoding"][ch])
                                       if ch in AXES else _same(val, children[j]["encoding"][ch]))}
                    if not next_shared:
                        break
                    shared = next_shared
                    j += 1
                run = children[i:j]
                if len(run) < len(children):
                    for child in run:
                        enc = child["encoding"]
                        for ch in shared:
                            del enc[ch]
                        if not enc:
                            del child["encoding"]
                    sub = {"encoding": shared, "layer": run}
                    for ch in AXES:
                        if ch not in shared:
                            defs = [child.get("encoding", {}).get(ch) for child in run]
                            _share_quantitative_layer_axis(run, ch, defs)
                            if share_titles:
                                _share_layer_titles(run, defs)
                    output.append(sub)
                    changed = True
                    i = j
                    continue
        output.append(children[i])
        i += 1
    if changed:
        parent["layer"] = output


def _share_nominal_layer_axes(spec):
    """Strip redundant scale/axis/title from secondary bindings sharing a nominal axis."""
    units = list(_scope(spec))
    for channel in AXES:
        if not _shared_position_scope(spec, channel, independent_axis=True):
            continue
        by_id = {}
        for _, enc, unit in units:
            binding = enc.get(channel)
            if not isinstance(binding, dict):
                continue
            if (binding.get("type") != "nominal" or "field" not in binding
                    or {"aggregate", "bin", "timeUnit", "condition"} & binding.keys()):
                by_id = {}
                break
            by_id.setdefault(id(binding), [binding, []])[1].append(unit)
        entries = list(by_id.values())
        if len(entries) < 2:
            continue
        anchor = entries[0][0]
        if any(not _compatible_shared_nominal(anchor, other) for other, _ in entries[1:]):
            continue
        for other, users in entries[1:]:
            other.pop("scale", None)
            other.pop("axis", None)
            if (all(_mark_type(u) in SIMPLE_MARKS for u in users)
                    and "title" in other and _same(other["title"], anchor.get("title"))):
                other.pop("title", None)


def _share_quantitative_layer_axis(children, channel, definitions):
    if not all(isinstance(d, dict) and d.get("type") == "quantitative" and ("field" in d or "datum" in d)
               and d.keys() <= {"field", "datum", "type", "title", "axis", "scale", "stack"} for d in definitions):
        return
    anchor = definitions[0]
    axis = anchor.get("axis")
    title = anchor.get("title", axis.get("title") if isinstance(axis, dict) else None)
    orient = "bottom" if channel == "x" else "left"
    if (not isinstance(axis, dict) or not isinstance(title, str) or not title
            or {"style", "encoding"} & axis.keys() or axis.get("orient", orient) != orient
            or not all(d.get("axis") == axis and d.get("title") == anchor.get("title") for d in definitions)):
        return
    scale = anchor.get("scale", {})
    if not isinstance(scale, dict) or not all(
            isinstance(other := d.get("scale", {}), dict)
            and all(key in scale and _same(value, scale[key]) for key, value in other.items())
            for d in definitions):
        return
    composite = any(_mark_type(child) == "errorbar" for child in children)
    for definition in definitions[1:]:
        for key in ("axis", "scale"):
            definition.pop(key, None)
        if composite:
            definition["title"] = title


def _share_layer_position(parent, children, channel, definitions):
    """Share a full position binding when all of its consumers would inherit it."""
    encoding = parent.get("encoding", {})
    binding = encoding.get(channel, definitions[0])
    if (not isinstance(binding, dict) or "field" not in binding
            or {"aggregate", "condition", "bin", "timeUnit"} & binding.keys()
            or any(_opaque_view(child) or _mark_type(child) not in POSITION_MARKS
                   or definition is None and channel in child.get("encoding", {})
                   for child, definition in zip(children, definitions))):
        return False
    present = [definition for definition in definitions if definition is not None]
    if not present or (channel not in encoding and len(present) != len(children)) or any(
            not _same(definition, binding) for definition in present):
        return False
    parent.setdefault("encoding", {})[channel] = binding
    for child in children:
        encoding = child.get("encoding")
        if encoding is not None and channel in encoding:
            del encoding[channel]
            if not encoding:
                del child["encoding"]
    return True


def _share_layer_titles(children, definitions):
    active = [(child, binding) for child, binding in zip(children, definitions) if binding is not None]
    if len(active) < 2 or not all(
            not _opaque_view(child) and isinstance(binding, dict) and {"field", "datum"} & binding.keys()
            and not {"condition", "aggregate", "bin", "timeUnit"} & binding.keys()
            and isinstance(binding.get("scale", {}), dict) and isinstance(binding.get("axis", {}), dict)
            for child, binding in active):
        return
    first = active[0][1]
    guide = first.get("axis", {})
    title = guide.get("title", first.get("title"))
    if not isinstance(title, str) or not title or not all(
            _same(binding.get("type"), first.get("type"))
            and _same(binding.get("scale", {}).get("type"), first.get("scale", {}).get("type"))
            and _same(binding.get("axis", {}).get("orient"), guide.get("orient"))
            and not {"style", "encoding"} & binding.get("axis", {}).keys()
            for _, binding in active):
        return
    for child, binding in active[1:]:
        # A normalized errorbar can replace a missing title with its
        # endpoint fields. That generated title is explicit.
        if (_mark_type(child) in SIMPLE_MARKS and _same(binding.get("title"), title)
                and "title" not in binding.get("axis", {})):
            del binding["title"]


# Label and series presentation.

def _format_label(value, fmt):
    """Match only the common fixed decimal subset of the Vega number locale."""
    number = Decimal(str(value))
    if fmt == "d":
        return str(int(number)).replace("-", "−") if number == number.to_integral_value() else None
    percent = fmt.endswith("%")
    if percent:
        number *= 100
    if fmt == ".0%":
        number = Decimal.from_float(float(value) * 100).quantize(Decimal(1), rounding=ROUND_HALF_UP)
    elif (number and not Decimal("0.000001") <= abs(number) < Decimal(1000000)
          or number.normalize().as_tuple().exponent < -6):
        return None
    result = format(number if number else Decimal(0), "f")
    if "." in result:
        result = result.rstrip("0").rstrip(".")
    return result.replace("-", "−") + ("%" if percent else "")


def label_format(pairs):
    pairs = list(pairs)
    if pairs and all(type(value) in (int, float) for value, _ in pairs):
        for fmt in ("~f", "~%", ".0%"):
            if all(_format_label(value, fmt) == label for value, label in pairs):
                return fmt
    return None


def simplify_native_formats(spec):
    """Replace verified numeric guide lookups and remove unused stack controls."""
    for _, enc, unit in _scope(spec):
        for channel in AXES:
            definition = unit.get("encoding", {}).get(channel, {})
            if (definition.get("stack", False) is None
                    and _mark_type(unit) in {"errorbar", "text", "line", "point", "rule", "tick"}):
                del definition["stack"]
        for channel in AXES:
            definition = enc.get(channel, {})
            guide = definition.get("axis")
            if (definition.get("type") != "quantitative" or not isinstance(guide, dict)
                    or guide.get("formatType", "number") != "number"
                    or not isinstance(ticks := guide.get("values"), list) or not ticks):
                continue
            labels = _guide_labels(guide)
            if not labels or not all(_json_number(v) for v in ticks):
                continue
            displayed = [labels.get(str(int(v)) if float(v).is_integer() else str(v)) for v in ticks]
            if not all(isinstance(label, str) for label in displayed):
                continue
            for fmt in ("d", "~f", "~%"):
                if all(_format_label(value, fmt) == label.replace("-", "−")
                       for value, label in zip(ticks, displayed)):
                    if fmt == "d":
                        guide["format"] = fmt
                    else:
                        # Vega's tick formatter otherwise infers decimal
                        # precision from spacing, including single-tick axes.
                        places = max(len(label.rstrip("%").partition(".")[2]) for label in displayed)
                        guide["format"] = f".{places}{fmt}"
                    del guide["labelExpr"]
                    break

    theta = spec.get("encoding", {}).get("theta", {})
    scale = theta.get("scale")
    if theta.get("field") == "value" and isinstance(scale, dict) and isinstance(angles := scale.get("range"), list):
        if (len(angles) == 2 and all(_json_number(angle) for angle in angles)
                and abs(angles[0]) <= 1e-8 and abs(angles[1] - math.tau) <= .00005
                and any(_mark_type(unit) == "arc" for _, _, unit in _scope(spec))):
            del scale["range"]
            if not scale:
                del theta["scale"]
    if theta.get("field") == "value":
        for _, view in _views(spec):
            encoding = view.get("encoding", {})
            for obj, key, suffix in (
                    (encoding.get("color", {}).get("legend"), "labelExpr", "[datum.label]"),
                    (encoding.get("text", {}).get("value"), "expr", "[datum.category]"),
                    (view.get("mark", {}).get("align"), "expr", "[datum.category]")):
                expr = obj.get(key) if isinstance(obj, dict) else None
                if not isinstance(expr, str):
                    continue
                match = re.fullmatch(r"\((\{.*\})\)" + re.escape(suffix) + r"( \|\| datum.label)?", expr)
                if match:
                    try:
                        values = json.loads(match[1])
                    except ValueError:
                        continue
                    obj[key] = f"({serialize(values)}){suffix}{match[2] or ''}"


def _js_single_string(text):
    escaped = (text.replace("\\", "\\\\").replace("'", "\\'")
               .replace("\n", "\\n").replace("\r", "\\r").replace("\t", "\\t")
               .replace("\u2028", "\\u2028").replace("\u2029", "\\u2029"))
    return f"'{escaped}'"


def _js_single_array(items):
    return "[" + ",".join(_js_single_string(item) for item in items) + "]"


def _parse_js_string(token):
    if len(token) < 2 or token[0] != token[-1] or token[0] not in ("'", '"'):
        return None
    if token[0] == '"':
        try:
            value = json.loads(token)
        except ValueError:
            return None
        return value if isinstance(value, str) else None
    out = []
    i = 1
    end = len(token) - 1
    escapes = {"'": "'", '"': '"', "\\": "\\", "n": "\n", "r": "\r", "t": "\t"}
    while i < end:
        ch = token[i]
        if ch == "\\":
            i += 1
            if i >= end:
                return None
            esc = token[i]
            if esc in escapes:
                out.append(escapes[esc])
            elif esc == "u" and i + 4 < end:
                try:
                    out.append(chr(int(token[i + 1:i + 5], 16)))
                except ValueError:
                    return None
                i += 4
            else:
                return None
        else:
            out.append(ch)
        i += 1
    return "".join(out)


def _parse_js_string_array(text):
    if not (text.startswith("[") and text.endswith("]")):
        return None
    inner = text[1:-1].strip()
    if not inner:
        return []
    items = []
    pos = 0
    pattern = re.compile(r"\s*('(?:[^'\\]|\\.)*'|\"(?:[^\"\\]|\\.)*\")\s*(?:,|$)")
    while pos < len(inner):
        match = pattern.match(inner, pos)
        if not match:
            return None
        value = _parse_js_string(match[1])
        if value is None:
            return None
        items.append(value)
        pos = match.end()
        if inner[pos - 1] == "," and pos >= len(inner):
            return None
    return items


def _parse_axis_wrap(expr):
    if not isinstance(expr, str):
        return {}
    if match := AXIS_WRAP_INDEXOF.fullmatch(expr):
        try:
            keys1, vals, keys2 = json.loads(match[1]), json.loads(match[2]), json.loads(match[3])
        except ValueError:
            return {}
        if (isinstance(keys1, list) and keys1 == keys2 and isinstance(vals, list)
                and len(keys1) == len(vals) and keys1
                and all(isinstance(k, str) for k in keys1)
                and all(isinstance(v, list) and v and all(isinstance(s, str) for s in v) for v in vals)):
            return dict(zip(keys1, vals))
    elif match := AXIS_WRAP_DICT.fullmatch(expr):
        try:
            mapping = json.loads(match[1])
        except ValueError:
            return {}
        if (isinstance(mapping, dict) and mapping
                and all(isinstance(k, str) and isinstance(v, list) and v and all(isinstance(s, str) for s in v)
                        for k, v in mapping.items())):
            return mapping
    elif match := AXIS_WRAP_TERNARY.fullmatch(expr):
        key = _parse_js_string(match[1])
        val = _parse_js_string_array(match[2])
        if isinstance(key, str) and isinstance(val, list) and val:
            return {key: val}
    return {}


def format_axis_wrap_expr(mapping, domain_values):
    """Format wrapped axis label replacements with a deterministic, safe Vega expression."""
    if not mapping:
        return None
    if len(mapping) == 1:
        key, lines = next(iter(mapping.items()))
        return f"datum.value === {_js_single_string(key)} ? {_js_single_array(lines)} : datum.value"
    all_keys = set(mapping) | set(domain_values)
    if (domain_values and all_keys.isdisjoint(JS_OBJECT_PROTOTYPE_KEYS)
            and all(isinstance(v, list) and v and all(isinstance(s, str) for s in v) for v in mapping.values())):
        return f"({serialize(mapping)})[datum.value] || datum.value"
    dom = serialize(list(mapping))
    return f"indexof({dom}, datum.value) < 0 ? datum.value : {serialize(list(mapping.values()))}[indexof({dom}, datum.value)]"


def normalize_label_expressions(spec):
    """Normalize wrapped axis labelExpr forms without altering visible labels or data."""
    meta = spec.get("usermeta", {})
    if not meta.get("table_export") or meta.get("chartType") or spec.get("datasets"):
        return
    units = list(_scope(spec))
    domain_by_channel = defaultdict(set)
    unknown_domain = set()
    opaque = any(_opaque_view(view) for _, view in _views(spec))
    config = spec.get("config", {})
    axis_defaults = {channel: {**config.get("axis", {}), **config.get("axis" + channel.upper(), {})}
                     for channel in AXES}
    guides = []
    seen = set()
    for owner, enc, _ in units:
        rows = _inline(owner) if owner is not None else None
        for channel in AXES:
            binding = enc.get(channel)
            if not isinstance(binding, dict):
                continue
            if not {"field", "datum", "condition"} & binding.keys():
                continue
            field = binding.get("field")
            scale = binding.get("scale", {})
            guide = binding.get("axis")
            if (opaque or not isinstance(field, str) or rows is None
                    or re.search(r"[.\[\]\\]", field)
                    or binding.get("type") not in {"nominal", "ordinal"}
                    or {"aggregate", "bin", "timeUnit", "condition", "datum"} & binding.keys()
                    or not isinstance(scale, dict) or "domainRaw" in scale):
                unknown_domain.add(channel)
            else:
                values = [row.get(field) for row in rows]
                axis = guide if isinstance(guide, dict) else {}
                for extra in (scale.get("domain", []),
                              axis.get("values", axis_defaults[channel].get("values", []))):
                    if isinstance(extra, list):
                        values.extend(extra)
                    else:
                        unknown_domain.add(channel)
                if all(isinstance(value, str) for value in values):
                    domain_by_channel[channel].update(values)
                else:
                    unknown_domain.add(channel)
            if isinstance(guide, dict):
                if id(guide) not in seen and isinstance(guide.get("labelExpr"), str):
                    seen.add(id(guide))
                    guides.append((channel, guide))
    for channel, guide in guides:
        mapping = _parse_axis_wrap(guide["labelExpr"])
        if mapping:
            guide["labelExpr"] = format_axis_wrap_expr(
                mapping, () if channel in unknown_domain else domain_by_channel[channel])


def _extract_series_scale(binding, domain):
    scale = binding.get("scale")
    if (binding.get("field") == "series"
            and binding.keys() <= {"field", "type", "scale", "legend"}
            and isinstance(scale, dict) and scale.keys() <= {"type", "domain", "range"}
            and scale.get("type", "ordinal") == "ordinal" and scale.get("domain") == domain
            and isinstance(scale.get("range"), list) and len(scale["range"]) == len(domain)):
        return dict(zip(domain, scale["range"]))
    return None


def simplify_series_styles(spec, *, canonical=False):
    """Use native series scales when legend equivalence or independence is proven."""
    meta = spec.get("usermeta", {})
    if not canonical:
        if not native_axes(spec):
            return
    elif (not meta.get("table_export") or meta.get("chartType") or spec.get("datasets")
          or any(_opaque_view(view) for _, view in _views(spec))):
        return
    views = [view for _, view in _views(spec)]
    units = list(_scope(spec))
    layered = "layer" in spec and all("mark" in view or "layer" in view for view in views)
    channel_users = defaultdict(set)
    for _, encoding, unit in units:
        for ch in LEGEND_CHANNELS:
            if isinstance(encoding.get(ch), dict):
                channel_users[ch].add(id(unit))
    independent = {ch for view in views for kind in ("scale", "legend")
                   for ch, resolution in view.get("resolve", {}).get(kind, {}).items()
                   if resolution == "independent"}
    color_bindings = {id(enc["color"]) for _, enc, _ in units if "color" in enc}
    for owner, encoding, unit in units:
        color = encoding.get("color", {})
        if not isinstance(color, dict) or color.get("field") != "series":
            continue
        domain = (color.get("scale") or {}).get("domain", [])
        legend = color.get("legend")
        if (not isinstance(domain, list) or not domain
                or any(not isinstance(name, str) for name in domain)
                or (not isinstance(legend, dict) and not (canonical and legend is None))):
            continue
        if canonical:
            rows = _inline(owner) if owner is not None else None
            if rows is None or any(row.get("series") not in domain for row in rows):
                continue
        local = unit.get("encoding", {})
        mark_type = _mark_type(unit)
        hidden_guides = canonical and legend is None and not _has_legend(encoding)
        for channel, binding in list(local.items()):
            if not isinstance(binding, dict) or {"color", channel} & independent:
                continue
            if hidden_guides and channel in STYLE_CHANNELS.get(mark_type, ()):
                if channel == "stroke" and "color" in encoding:
                    continue
                if _canonical_hidden_series_style(unit, local, channel, binding, domain):
                    continue
            if not isinstance(legend, dict):
                continue
            values = _series_conditions(binding, domain, groups=canonical)
            existing_scale = _extract_series_scale(binding, domain) if canonical and values is None else None
            if values is None and existing_scale is None:
                continue
            effective_values = values if values is not None else existing_scale
            if any(value is None or isinstance(value, dict) for value in effective_values.values()):
                continue
            symbol = SYMBOL_CHANNELS.get(channel)
            authored = _lookup(legend.get(symbol, {}).get("expr"), LEGEND_LOOKUP) if (
                symbol and isinstance(legend.get(symbol), dict)) else {}
            unique_channel = len(channel_users[channel]) == 1
            if (symbol and effective_values == authored and not legend.get("encoding")
                    and not legend.get("values")
                    and ("mark" in spec or (canonical and layered and unique_channel
                                            and len(color_bindings) == 1))):
                mapped = {"field": "series", "type": "ordinal" if channel in {"size", "strokeWidth"} else "nominal",
                          "scale": {"type": "ordinal", "domain": domain, "range": list(effective_values.values())}}
                if canonical or len(serialize(mapped)) < len(serialize(binding)) + len(serialize(legend[symbol])):
                    if isinstance(unit.get("mark"), dict):
                        unit["mark"].pop(channel, None)
                    local[channel] = mapped
                    del legend[symbol]
                    continue
            if canonical and layered and unique_channel and not legend.get("encoding"):
                legend_independent = (
                    (channel == "shape" and mark_type in {"point", "circle", "square"} and "symbolType" in legend)
                    or (channel == "size" and mark_type in {"point", "circle", "square"} and "symbolSize" in legend)
                )
                if legend_independent:
                    first = effective_values[domain[0]]
                    if all(_same(first, v) for v in effective_values.values()) and isinstance(unit.get("mark"), dict):
                        unit["mark"][channel] = first
                        del local[channel]
                        if not local:
                            del unit["encoding"]
                    else:
                        if isinstance(unit.get("mark"), dict):
                            unit["mark"].pop(channel, None)
                        local[channel] = {
                            "field": "series",
                            "type": "ordinal" if channel in {"size", "opacity", "strokeWidth"} else "nominal",
                            "scale": {"type": "ordinal", "domain": domain, "range": list(effective_values.values())},
                            "legend": None,
                        }
                        spec.setdefault("resolve", {}).setdefault("legend", {})[channel] = "independent"
                    continue
            if values is not None and isinstance(binding.get("condition"), list):
                groups = {}
                for name, value in values.items():
                    groups.setdefault(serialize(value), []).append(name)
                # A guide can take its symbol style from the value branch.
                default = serialize(binding["value"])
                conditions = []
                for value, names in groups.items():
                    if value == default:
                        continue
                    if len(names) == 1:
                        test = f"datum.series === {serialize(names[0])}"
                    else:
                        test = f"indexof({serialize(names)}, datum.series) >= 0"
                    conditions.append({"test": test, "value": json.loads(value)})
                candidate = {"value": json.loads(default)}
                if conditions:
                    candidate["condition"] = conditions
                if canonical or len(serialize(candidate)) < len(serialize(binding)):
                    local[channel] = candidate


def _series_conditions(binding, domain, *, groups):
    if binding.keys() != {"condition", "value"}:
        return None
    conds = binding["condition"]
    if isinstance(conds, dict):
        conds = [conds]
    if not isinstance(conds, list):
        return None
    values = dict.fromkeys(domain, binding["value"])
    seen = set()
    for branch in conds:
        if not isinstance(branch, dict):
            return None
        test = branch.get("test", "")
        try:
            if match := SERIES_TEST.fullmatch(test):
                names = [json.loads(match[1])]
            elif groups and (match := SERIES_SET_TEST.fullmatch(test)):
                names = json.loads(match[1])
            else:
                return None
        except ValueError:
            return None
        if "value" not in branch or any(not isinstance(name, str) or name not in values or name in seen for name in names):
            return None
        seen.update(names)
        values.update(dict.fromkeys(names, branch["value"]))
    return values


def _canonical_hidden_series_style(unit, encoding, channel, binding, domain):
    if not isinstance(unit["mark"], dict) or any(not isinstance(name, str) for name in domain):
        return False
    values = _extract_series_scale(binding, domain) if binding.get("legend", False) is None else None
    if values is None:
        values = _series_conditions(binding, domain, groups=True)
    if not values or any(value is None or isinstance(value, dict) for value in values.values()):
        return False
    first = values[domain[0]]
    if all(_same(first, value) for value in values.values()):
        unit["mark"][channel] = first
        del encoding[channel]
    else:
        unit["mark"].pop(channel, None)
        encoding[channel] = {"field": "series", "type": "ordinal" if channel in {"size", "opacity", "strokeWidth"} else "nominal",
                             "scale": {"type": "ordinal", "domain": domain, "range": list(values.values())}, "legend": None}
    return True


def _category_condition(mapping):
    common = Counter(mapping.values()).most_common(1)[0][0]
    exceptions = {key: value for key, value in mapping.items() if value != common}
    if not exceptions:
        return {"value": common}
    if len(set(exceptions.values())) == 1:
        test = f"indexof({serialize(list(exceptions))}, datum.category) >= 0"
        return {"value": common, "condition": {"test": test, "value": next(iter(exceptions.values()))}}
    return None


def simplify_pie_labels(spec):
    for owner, enc, unit in _scope(spec):
        if _mark_type(unit) != "text" or owner is None:
            continue
        text = enc.get("text", {})
        expr = text.get("value", {}).get("expr") if isinstance(text.get("value"), dict) else None
        rows = _inline(owner)
        bindings = unit.get("encoding", {})
        if expr == "datum.category":
            bindings["text"] = {"field": "category", "type": "nominal"}
        elif rows and (labels := _lookup(expr, CATEGORY_LOOKUP)) and all(
                "value" in row and row.get("category") in labels for row in rows):
            direct = [(row["value"], labels[row["category"]]) for row in rows]
            if fmt := label_format(direct):
                bindings["text"] = {"field": "value", "type": "quantitative", "format": fmt}
            elif all(label.startswith(row["category"] + ": ") for row, (_, label) in zip(rows, direct)):
                suffixes = [(value, label[len(row["category"]) + 2:]) for row, (value, label) in zip(rows, direct)]
                if fmt := label_format(suffixes):
                    bindings["text"] = {"value": {"expr": f'datum.category + ": " + format(datum.value, "{fmt}")'}}
        color = bindings.get("color", {})
        if isinstance(color.get("value"), dict) and (mapping := _lookup(color["value"].get("expr"), CATEGORY_LOOKUP)):
            candidate = _category_condition(mapping)
            if candidate and len(serialize(candidate)) < len(serialize(color)):
                bindings["color"] = candidate
        align = unit["mark"].get("align")
        if isinstance(align, dict) and (mapping := _lookup(align.get("expr"), CATEGORY_LOOKUP)):
            candidate = _category_condition(mapping)
            if candidate:
                default, condition = candidate["value"], candidate.get("condition")
                replacement = {"expr": f'{condition["test"]} ? {serialize(condition["value"])} : {serialize(default)}'} if condition else default
                if len(serialize(replacement)) < len(serialize(align)):
                    unit["mark"]["align"] = replacement
    legend = spec.get("encoding", {}).get("color", {}).get("legend")
    if isinstance(legend, dict) and (labels := _lookup(legend.get("labelExpr"), PIE_LEGEND_LOOKUP)):
        exceptions = {key: label for key, label in labels.items() if key != label}
        if not exceptions:
            legend.pop("labelExpr")
        elif len(exceptions) < len(labels):
            expr = f"({serialize(exceptions)})[datum.label] || datum.label"
            if len(expr) < len(legend["labelExpr"]):
                legend["labelExpr"] = expr


# Visual passes used at the selected projection stages.

def _simplify_radial_sort(spec):
    x = spec.get("encoding", {}).get("x")
    rows = _inline(spec)
    if (not isinstance(x, dict) or x.get("field") != "category" or x.get("type") != "nominal"
            or not isinstance(order := x.get("sort"), list) or len(order) < 3
            or not rows or not all(isinstance(row.get("category"), str) for row in rows)):
        return
    if list(dict.fromkeys(row["category"] for row in rows)) != order:
        return
    rank = {name: i for i, name in enumerate(order)}
    by_series = defaultdict(list)
    for row in rows:
        by_series[row.get("series")].append(rank[row["category"]])
    if all(indices == sorted(indices) for indices in by_series.values()):
        x["sort"] = None


def simplify_sorts(spec, *, effective_domains=False):
    """Recheck implicit order against the final effective data scopes."""
    meta = spec.get("usermeta", {})
    if effective_domains and meta.get("chartType") in ("radar", "polar_bar") and meta.get("table_export"):
        _simplify_radial_sort(spec)
        return
    if (meta.get("table_export") and not meta.get("chartType")
            and "/vega-lite/" in spec.get("$schema", "")
            and not any(view.get("params") or view.get("projection") for _, view in _views(spec))):
        _simplify_sorts(spec, _scope(spec), effective_domains=effective_domains)


def _simplify_sorts(spec, units, *, effective_domains=False):
    scale_users = defaultdict(list)
    color_users = defaultdict(list)
    for owner, enc, unit in units:
        for channel in AXES:
            binding = enc.get(channel)
            if isinstance(binding, dict) and {"field", "datum", "condition"} & binding.keys():
                scale_users[channel].append((owner, binding, unit, enc))
        color = enc.get("color")
        if (isinstance(color, dict) and color.get("type") == "nominal"
                and isinstance(color.get("field"), str) and isinstance(color.get("sort"), list)):
            color_users[id(color)].append((owner, color))
    for channel, users in scale_users.items():
        if effective_domains:
            opposite = "x" if channel == "y" else "y"
            _cancel_reverse_sort(spec, channel, users, scale_users.get(opposite, ()))
        if effective_domains or len(users) == 1:
            _simplify_shared_positional_sort(spec, channel, users)
    for scopes in color_users.values():
        _, binding = scopes[0]
        order = binding["sort"]
        domain = (binding.get("scale") or {}).get("domain")
        if order == domain:
            del binding["sort"]
            continue
        if domain is not None:
            continue
        field = binding["field"]
        if all(owner is not None and (rows := _inline(owner))
               and all(field in row for row in rows)
               and list(dict.fromkeys(row[field] for row in rows)) == order for owner, _ in scopes):
            binding["sort"] = None


def _simplify_shared_positional_sort(spec, channel, users):
    """Simplify explicit sort to null across all compatible consumers of a shared nominal scale."""
    if not users or not _shared_position_scope(spec, channel, independent_axis=True):
        return
    first_owner, first, _, _ = users[0]
    order = first.get("sort")
    field = first.get("field")
    if (first_owner is None or (len(users) > 1 and first_owner is not spec)
            or not isinstance(field, str) or not isinstance(order, list) or first.get("type") != "nominal"):
        return
    for owner, binding, _, encoding in users:
        if (owner is None or binding.get("type") != "nominal" or binding.get("field") != field
                or binding.get("sort") != order
                or (binding.get("scale") or {}).get("domain") is not None
                or {"aggregate", "bin", "timeUnit", "condition", "datum"} & binding.keys()
                or channel + "2" in encoding):
            return
        if binding is not first and not _compatible_shared_nominal(first, binding):
            return
    if _matches_first_seen_domain(field, order, users):
        for binding in {id(b): b for _, b, _, _ in users}.values():
            binding["sort"] = None


def _shared_position_scope(spec, channel, *, independent_axis=False):
    resolutions = ("scale", "axis") if independent_axis else ("scale",)
    return not any(_opaque_view(view) or {"concat", "hconcat", "vconcat", "spec"} & view.keys()
                   or any(view.get("resolve", {}).get(part, {}).get(channel) == "independent"
                          for part in resolutions)
                   for _, view in _views(spec))


def _unfiltered_domain_rows(rows, encoding):
    """Require inputs that implicit Vega-Lite filtering cannot reorder or drop."""
    for channel, binding in encoding.items():
        if not isinstance(binding, dict):
            continue
        if {"aggregate", "bin", "timeUnit", "impute"} & binding.keys():
            return False
        conditions = binding.get("condition", ())
        conditions = [conditions] if isinstance(conditions, dict) else conditions
        for definition in (binding, *conditions):
            field = definition.get("field")
            if field is None:
                continue
            if (not isinstance(field, str) or re.search(r"[.\[\]\\]", field)
                    or any(field not in row or row[field] is None for row in rows)):
                return False
            field_type = definition.get("type")
            if field_type in {"quantitative", "temporal"} and not all(_json_number(row[field]) for row in rows):
                return False
            if channel in {"x2", "y2"}:
                primary = encoding.get(channel[0], {})
                if primary.get("type") in {"quantitative", "temporal"} and not all(
                        _json_number(row[field]) for row in rows):
                    return False
    return True


def _matches_first_seen_domain(field, expected, participants):
    """The first compiled input must cover the domain and later inputs must preserve its order."""
    if not expected or not all(isinstance(value, str) for value in expected):
        return False
    rank = {value: index for index, value in enumerate(expected)}
    for i, (owner, _, _, encoding) in enumerate(participants):
        rows = _inline(owner) if owner is not None else None
        if (rows is None or not all(isinstance(row.get(field), str) and row[field] in rank for row in rows)
                or not _unfiltered_domain_rows(rows, encoding)):
            return False
        order = list(dict.fromkeys(row[field] for row in rows))
        if i == 0:
            if order != expected:
                return False
        elif order != sorted(order, key=rank.__getitem__):
            return False
    return True


def _has_dashed_cross_grid(cross_users, cross_defaults):
    active = []
    for _, binding, _, _ in cross_users:
        axis = binding.get("axis", {})
        if axis is None or binding.get("scale", {}) is None:
            continue
        if not isinstance(axis, dict) or {"style", "encoding"} & axis.keys() or "condition" in binding:
            return True
        active.append((binding, axis))
    if not active:
        return False
    explicit_grids = [axis["grid"] for _, axis in active if "grid" in axis]
    if any(g is True for g in explicit_grids):
        has_grid = True
    elif any(g is False for g in explicit_grids):
        has_grid = False
    else:
        has_grid = False
        for binding, _ in active:
            cross_scale = binding.get("scale", {})
            default_type = (None, "band", "point") if binding.get("type") in {"nominal", "ordinal"} else ()
            discrete = isinstance(cross_scale, dict) and cross_scale.get("type") in default_type
            if cross_defaults.get("grid", "field" in binding and not discrete) is not False:
                has_grid = True
                break
    if not has_grid:
        return False
    dashes = [axis["gridDash"] for _, axis in active if "gridDash" in axis]
    if not dashes and "gridDash" in cross_defaults:
        dashes = [cross_defaults["gridDash"]]
    return any(dash != [] for dash in dashes)


def _cancel_reverse_sort(spec, channel, users, cross_users):
    first_owner, first, _, _ = users[0]
    order = first.get("sort")
    scale = first.get("scale")
    field = first.get("field")
    if (first_owner is not spec or not isinstance(field, str) or not isinstance(order, list) or len(order) < 2
            or not isinstance(scale, dict) or scale.get("reverse") is not True
            or scale.keys() - {"type", "reverse", "padding", "paddingInner", "paddingOuter", "align", "round"}
            or scale.get("type") not in (None, "band", "point")):
        return
    config = spec.get("config", {})
    if (not _axis_config_supported(config) or (channel == "x" and config.get("scale", {}).get("xReverse", False) is not False)
            or not _shared_position_scope(spec, channel, independent_axis=True)):
        return
    defaults = {**config.get("axis", {}), **config.get("axis" + channel.upper(), {})}
    for _, binding, unit, encoding in users:
        if (binding.get("type") != "nominal" or binding.get("field") != field
                or binding.get("sort") != order
                or ("scale" in binding and not _same(binding["scale"], scale))
                or {"aggregate", "bin", "timeUnit", "condition", "datum"} & binding.keys()
                or channel + "2" in encoding or _mark_type(unit) not in POSITION_MARKS):
            return
        axis = binding.get("axis", {})
        if axis is None:
            continue
        if (not isinstance(axis, dict) or {"style", "encoding"} & axis.keys()
                or axis.get("labelOverlap", defaults.get("labelOverlap", False)) is not False
                or axis.get("labelFlush", defaults.get("labelFlush", False)) is not False):
            return
        expr = axis.get("labelExpr", defaults.get("labelExpr"))
        if expr not in (None, "datum.label", "datum.value") and not (
                _lookup(expr, AXIS_CATEGORY_LOOKUP) or _guide_labels(axis) or _parse_axis_wrap(expr)):
            return
    # Reversing the scale's range also reverses a perpendicular Vega grid.
    # Solid grid lines rasterize identically from either end; dashed grids do not.
    opposite = "x" if channel == "y" else "y"
    cross_defaults = {**config.get("axis", {}), **config.get("axis" + opposite.upper(), {})}
    if _has_dashed_cross_grid(cross_users, cross_defaults):
        return
    if _matches_first_seen_domain(field, order[::-1], users):
        for binding in {id(b): b for _, b, _, _ in users}.values():
            binding["sort"] = None
            if isinstance(binding.get("scale"), dict):
                binding["scale"].pop("reverse", None)
                if not binding["scale"]:
                    del binding["scale"]


def minimize_visual_information(spec, *, final_contract=True):
    """Use visual defaults without touching observations, scales' domains or ticks."""
    meta = spec.get("usermeta", {})
    if not meta.get("table_export") or meta.get("chartType") or "/vega-lite/" not in spec.get("$schema", ""):
        return
    views = [view for _, view in _views(spec)]
    if any(view.get("params") or view.get("projection") for view in views):
        return
    units = list(_scope(spec))
    if not units:
        return

    config = spec.get("config", {})
    original_axis_styles = {key: dict(config.get(key, {})) for key in ("axis", "axisX", "axisY")}
    axes = {}
    angled = defaultdict(bool)
    has_legend = False
    for _, enc, _ in units:
        for axis in AXES:
            binding = enc.get(axis)
            if not isinstance(binding, dict) or "value" in binding or binding.get("axis", {}) is None:
                continue
            guide = binding.get("axis", {})
            if not isinstance(guide, dict):
                continue
            axes.setdefault(id(guide), (axis, guide))
            angle = guide.get("labelAngle", original_axis_styles["axis" + axis.upper()].get(
                "labelAngle", original_axis_styles["axis"].get("labelAngle", -90 if axis == "x" and binding.get("type") == "nominal" else 0)))
            angled[axis] |= not _json_number(angle) or abs(angle) > 5
        for key in LEGEND_CHANNELS:
            definition = enc.get(key)
            if isinstance(definition, dict) and ("field" in definition or "datum" in definition):
                has_legend |= definition.get("legend", True) not in (None, False) and definition.get("scale", {}) is not None

    if _axis_config_supported(config):
        for key, angle in (("axis", any(angled.values())), ("axisX", angled["x"]), ("axisY", angled["y"])):
            if key in config:
                _axis_style(config[key], angled=angle)
        for axis, guide in axes.values():
            if not {"encoding", "style"} & guide.keys():
                defaults = {**config.get("axis", {}), **config.get("axis" + axis.upper(), {})}
                _axis_style(guide, angled=angled[axis], defaults=defaults)
                if final_contract:
                    if "titleLimit" in guide and guide["titleLimit"] == defaults.get("titleLimit"):
                        del guide["titleLimit"]
                    _remove_hidden_title_style(guide)
                if guide.get("labelExpr") == "datum.label":
                    guide.pop("labelExpr")

    if not has_legend:
        config.pop("legend", None)
    elif "legend" in config:
        _legend_style(config["legend"])
    title = spec.get("title")
    if isinstance(title, dict):
        _round_properties(title, {"fontSize": 0, "lineHeight": 0, "offset": 0})
        _normal_text(title, title=True, defaults=config.get("title"))
    for view in views:
        mark = view.get("mark")
        if isinstance(mark, dict):
            _round_properties(mark, MARK_ROUNDING)
            for part in ("rule", "ticks"):
                if isinstance(mark.get(part), dict):
                    _round_properties(mark[part], MARK_ROUNDING)
            if mark.get("type") == "text" and not config.get("style"):
                _normal_text(mark, defaults={**config.get("mark", {}), **config.get("text", {})})
        encoding = view.get("encoding", {})
        _constant_legend_symbols(encoding)
        for channel, definition in encoding.items():
            if not isinstance(definition, dict):
                continue
            legend = definition.get("legend")
            if isinstance(legend, dict) and not {"encoding", "style"} & legend.keys():
                _legend_style(legend, defaults=config.get("legend"))
                if final_contract:
                    if legend.get("gridAlign") == config.get("legend", {}).get("gridAlign", "each") == "each":
                        del legend["gridAlign"]
                    _remove_hidden_title_style(legend)
            if channel in MARK_CHANNELS:
                _round_channel(definition, MARK_ROUNDING[channel])
            scale = definition.get("scale")
            if (channel in {"x", "y", "xOffset", "yOffset"} and isinstance(scale, dict)
                    and scale.get("type") in (None, "band", "point") and definition.get("type") == "nominal"):
                _round_properties(scale, {"padding": 2, "paddingInner": 2, "paddingOuter": 2})

    _simplify_sorts(spec, units)
    _trim_view(spec)
    if spec.get("autosize") == STATIC_AUTOSIZE and all(_json_number(spec.get(key)) for key in ("width", "height")):
        spec.pop("autosize")
    _round_properties(spec, {"width": 0, "height": 0})
    _drop_empty_config(spec, config)
    layers = spec.get("layer", [])
    if (len(layers) == 1 and "mark" in layers[0] and layers[0].keys() <= {"mark", "encoding"}
            and not spec.get("resolve") and all(
                not table["path"].startswith("/layer/") for table in meta["table_export"]["tables"])):
        unit = layers[0]
        spec["mark"] = unit["mark"]
        spec["encoding"] = {**spec.get("encoding", {}), **unit.get("encoding", {})}
        del spec["layer"]


def refine_defaults(spec, *, standardize=False):
    """Clean guide defaults with their effective overrides in scope."""
    config = spec.get("config", {})
    units = list(_scope(spec))
    axes = defaultdict(list)
    legends = []
    legend_fields = defaultdict(list)
    for _, enc, _ in units:
        for channel in AXES:
            binding = enc.get(channel, {})
            if isinstance(binding, dict) and ("field" in binding or "datum" in binding):
                axes[channel].append(binding)
        for channel in LEGEND_CHANNELS:
            binding = enc.get(channel, {})
            if (isinstance(binding, dict) and ("field" in binding or "datum" in binding)
                    and binding.get("scale", {}) is not None and binding.get("legend", {}) is not None):
                guide = binding.get("legend", {})
                legends.append((binding.get("field"), guide))
                if isinstance(binding.get("field"), str):
                    legend_fields[binding["field"]].append(guide)

    if _axis_config_supported(config):
        def inactive(binding, channel, component):
            guide = binding.get("axis", {})
            defaults = {**config.get("axis", {}), **config.get("axis" + channel.upper(), {})}
            return guide is None or isinstance(guide, dict) and not ({"style", "encoding"} & guide.keys()) and (
                guide.get("title", binding.get("title", defaults.get("title", True))) is None if component == "title"
                else guide.get(component, defaults.get(component)) is False)

        for section, channels in (("axis", AXES), ("axisX", ("x",)), ("axisY", ("y",))):
            style = config.get(section, {})
            for component, keys in INACTIVE_AXIS_STYLE.items():
                if all(inactive(binding, channel, component) for channel in channels for binding in axes[channel]):
                    for key in keys & style.keys():
                        style.pop(key)
            if all(inactive(binding, channel, "title") for channel in channels for binding in axes[channel]):
                for key in tuple(style):
                    if key != "title" and key.startswith("title"):
                        del style[key]

    for channel, bindings in axes.items():
        defaults = {**config.get("axis", {}), **config.get("axis" + channel.upper(), {})}
        for binding in bindings:
            guide = binding.get("axis")
            if not isinstance(guide, dict) or {"style", "encoding"} & guide.keys():
                continue
            tick = guide.get("tickSize")
            if isinstance(tick, dict) and tick.keys() == {"expr"} and re.fullmatch(
                    r"-?(?:\d+(?:\.\d+)?|\.\d+)", tick["expr"]):
                value = float(tick["expr"])
                # The v6 schema requires a nonnegative numeric tick length.
                if 0 <= value < float("inf"):
                    guide["tickSize"] = int(value) if value.is_integer() else value
            if (_axis_config_supported(config) and guide.get("labelAngle") == 0
                    and binding.get("type") == "quantitative" and defaults.get("labelAngle", 0) == 0):
                del guide["labelAngle"]
            if (guide.get("gridDash") == [] and defaults.get("gridDash", []) == []
                    and all(not (isinstance(a := d.get("axis"), dict) and a.get("gridDash")) for d in bindings)):
                del guide["gridDash"]

    def _hidden_legend_title(field, guide):
        if not isinstance(guide, dict) or {"style", "encoding"} & guide.keys():
            return False
        if "title" in guide:
            return guide["title"] is None
        return (isinstance(field, str)
                and any(isinstance(g, dict) and g.get("title", True) is None for g in legend_fields[field])
                and all(isinstance(g, dict) and not {"style", "encoding"} & g.keys()
                        and ("title" not in g or g["title"] is None) for g in legend_fields[field]))

    if legends and all(_hidden_legend_title(field, guide) for field, guide in legends):
        for key in tuple(config.get("legend", {})):
            if key != "title" and key.startswith("title"):
                del config["legend"][key]
    if config.get("legend", {}).get("symbolDash", []) == [] and all(
            isinstance(guide, dict) and not guide.get("symbolDash") and not {"style", "encoding"} & guide.keys()
            for _, guide in legends):
        for _, guide in legends:
            guide.pop("symbolDash", None)
    def normalize_zero(obj):
        for key, value in obj.items():
            if isinstance(value, dict):
                normalize_zero(value)
            elif type(value) is float and value == 0:
                obj[key] = 0
    for _, view in _views(spec):
        for key in ("encoding", "mark", "config", "title"):
            if isinstance(view.get(key), dict):
                normalize_zero(view[key])
        mark = view.get("mark")
        if (isinstance(mark, dict) and mark.get("type") in {"bar", "line", "rect", "rule", "text"}
                and mark.get("opacity") == 1 and not mark.get("style") and not config.get("style")
                and not any("opacity" in config.get(section, {}) for section in ("mark", mark["type"]))):
            del mark["opacity"]
    if standardize:
        _secondary_style(spec, units, config)
    _drop_empty_config(spec, config)


def _drop_defaults(obj, defaults, config):
    for key, default in defaults.items():
        if key in obj and _same(obj[key], default) and _same(config.get(key, default), default):
            del obj[key]


def _position_type(channel, binding, encoding, mark):
    """Default for the untransformed Cartesian encodings handled here."""
    kind = binding.get("type")
    if kind == "quantitative":
        return "linear"
    if kind == "temporal":
        return "time"
    if kind not in {"nominal", "ordinal"}:
        return None
    guide = binding.get("axis")
    size = mark.get("width" if channel == "x" else "height")
    offset = encoding.get(channel + "Offset")
    if (mark["type"] in BAND_MARKS | {"errorbar"} or isinstance(size, dict) and "band" in size
            or isinstance(guide, dict) and guide.get("tickBand")):
        return "band"
    if offset is not None and not (isinstance(offset, dict) and "value" in offset):
        return "band" if isinstance(offset, dict) and {"field", "datum"} & offset.keys() else None
    return "point"


def _position_defaults(channel, participants, config, *, axis_supported, single_axis):
    # Implicit and explicit values have different merge precedence. Only
    # remove a default if every participant agrees on the effective value.
    written = {}
    inferred = set()
    for binding, encoding, mark in participants:
        if (not isinstance(binding, dict) or not ({"field", "datum"} & binding.keys())
                or {"aggregate", "bin", "timeUnit", "condition"} & binding.keys()):
            return
        scale = binding.get("scale", {})
        if scale is None:
            continue
        if not isinstance(scale, dict):
            return
        written[id(binding)] = binding
        inferred.add(_position_type(channel, binding, encoding, mark))

    if not written or None in inferred:
        return
    bindings = list(written.values())
    implicit = next(iter(inferred)) if len(inferred) == 1 else (
        "band" if inferred == {"point", "band"} else None)
    scales = [binding.get("scale", {}) for binding in bindings]
    explicit = {scale["type"] for scale in scales if isinstance(scale.get("type"), str)}
    if any("type" in scale and not isinstance(scale["type"], str) for scale in scales) or len(explicit) > 1:
        return
    scale_type = next(iter(explicit), implicit)
    if scale_type is None or any(kind != scale_type and {kind, scale_type} != {"band", "point"} for kind in inferred):
        return
    scale_config = config.get("scale", {})

    def default_false(key, binding, scale):
        domain = scale.get("domain")
        bounds = isinstance(domain, list) and len(domain) == 2 and all(map(_json_number, domain))
        if key == "nice":
            return bounds or any(_json_number(scale.get(end)) for end in ("domainMin", "domainMax"))
        if key == "zero":
            return bounds and (max(domain) < 0 or min(domain) > 0)
        return (binding.get("sort") != "descending"
                and (channel != "x" or scale_config.get("xReverse", False) is False))

    redundant = {key for key in ("reverse", "nice", "zero")
                 if (key == "reverse" or scale_type == "linear")
                 and all(scale.get(key, False) is False and default_false(key, binding, scale)
                         for binding, scale in zip(bindings, scales))}
    for binding, scale in zip(bindings, scales):
        if scale_type == implicit:
            scale.pop("type", None)
        for key in redundant:
            scale.pop(key, None)
        if binding.get("scale") == {}:
            del binding["scale"]

    if not axis_supported:
        return
    guides = [binding.get("axis") for binding in bindings]
    if any(guide is not None and (not isinstance(guide, dict) or {"style", "encoding"} & guide.keys())
           for guide in guides):
        return
    axis_config = {**config.get("axis", {}), **config.get("axis" + channel.upper(), {})}
    direct = [(binding, binding.get("axis", {})) for binding in bindings if binding.get("axis", {}) is not None]
    if not direct:
        return
    discrete = scale_type in {"band", "point", "ordinal"}
    defaults = dict(AXIS_DEFAULTS)
    if scale_type != "band":
        defaults["tickOffset"] = 0
    if all("field" in binding for binding, _ in direct):
        defaults["grid"] = not discrete
    if all(binding.get("type") in {"nominal", "ordinal"} for binding, _ in direct):
        defaults["labelOverlap"] = False
    elif all(binding.get("type") in {"quantitative", "temporal"} for binding, _ in direct):
        defaults["labelOverlap"] = "greedy" if scale_type in {"log", "symlog"} else True
    if single_axis:
        defaults["orient"] = "bottom" if channel == "x" else "left"
        if (direct[0][0].get("type") == "quantitative" and "formatType" not in axis_config
                and not config.get("customFormatTypes")):
            defaults["formatType"] = "number"
    defaults = {key: value for key, value in defaults.items()
                if all(_same(guide.get(key, value), value) for _, guide in direct)}
    inactive = set().union(*(keys for component, keys in INACTIVE_AXIS_STYLE.items()
                             if all(guide.get(component, axis_config.get(component)) is False
                                    for _, guide in direct)))
    hidden_titles = all(guide.get("title", binding.get("title", True)) is None for binding, guide in direct)
    for binding, guide in direct:
        for key in inactive & guide.keys():
            del guide[key]
        if hidden_titles:
            _remove_hidden_title_style(guide)
        _drop_defaults(guide, defaults, axis_config)
        if (binding.get("axis") == {} and not axis_config.get("disable")
                and len(direct) == len(bindings)):
            del binding["axis"]


def _canonical_axis_titles(units):
    users = defaultdict(list)
    for _, encoding, unit in units:
        for channel in AXES:
            binding = encoding.get(channel)
            if isinstance(binding, dict):
                users[id(binding)].append((binding, _mark_type(unit)))
    for entries in users.values():
        binding = entries[0][0]
        guide = binding.get("axis")
        if (not isinstance(guide, dict) or "title" not in guide or {"style", "encoding"} & guide.keys()
                or {"aggregate", "bin", "timeUnit", "condition"} & binding.keys()
                or not all(mark in SIMPLE_MARKS for _, mark in entries)):
            continue
        title = guide["title"]
        if (title is None or isinstance(title, str)) and ("title" not in binding or _same(binding["title"], title)):
            binding["title"] = guide.pop("title")


def _number_label_without_grouping(value):
    if not _json_number(value) or abs(value) >= 1e21:
        return False
    # d3-format's default f precision is six. JS toFixed rounds the
    # binary Number, after which ~ trims trailing fractional zeroes.
    with localcontext() as context:
        context.prec = 32
        rendered = Decimal.from_float(abs(float(value))).quantize(Decimal(".000001"), rounding=ROUND_HALF_UP)
    integer, _, fraction = format(rendered, "f").partition(".")
    return format(int(integer), ",") + fraction == integer + fraction


def _canonical_unit_style(owner, encoding, unit, mark_config, *, inherited_color):
    mark = unit["mark"]
    local = unit.get("encoding", {})
    if mark["type"] == "text":
        text = local.get("text", {})
        if (isinstance(text, dict) and text.get("format") == ",~f" and text.get("type") == "quantitative"
                and text.get("formatType", "number") == "number"
                and not {"aggregate", "bin", "timeUnit", "condition"} & text.keys()
                and owner is not None and (rows := _inline(owner))
                and all(_number_label_without_grouping(row.get(text.get("field"))) for row in rows)):
            text["format"] = "~f"

    color = encoding.get("color")
    if (not isinstance(color, dict) or not isinstance(value := color.get("value"), str)
            or color.keys() - {"condition", "value"}
            or {"fill", "stroke"} & (encoding.keys() | mark.keys() | mark_config.keys())):
        return
    conditions = color.get("condition", [])
    conditions = [conditions] if isinstance(conditions, dict) else conditions
    if not all(isinstance(branch.get("value"), str) for branch in conditions):
        return
    mark.pop("color", None)
    if (color.keys() == {"value"} and local.get("color") is color and not inherited_color
            and not _has_legend(encoding)):
        mark["color"] = value
        del local["color"]
        if not local:
            del unit["encoding"]


def _has_legend(encoding):
    for channel in LEGEND_CHANNELS:
        binding = encoding.get(channel)
        if not isinstance(binding, dict) or binding.get("scale", {}) is None or binding.get("legend", {}) is None:
            continue
        conditions = binding.get("condition", [])
        conditions = [conditions] if isinstance(conditions, dict) else conditions
        if any({"field", "datum"} & definition.keys() for definition in (binding, *conditions)):
            return True
    return False


def prune_visual_defaults(spec, *, canonical_expressions=False):
    """Remove exact defaults after Precision's drawing and table scopes are final."""
    meta = spec.get("usermeta", {})
    # The radial renderer consumes mark.interpolate as a closed-path flag.
    if (meta.get("chartType") or not meta.get("table_export") or spec.get("datasets")
            or not spec.get("$schema", "").endswith("/vega-lite/v6.json")):
        return
    paths = dict(_views(spec))
    views = list(paths.values())
    if any(_opaque_view(view) or {"concat", "hconcat", "vconcat", "spec"} & view.keys() for view in views):
        return
    units = list(_scope(spec))
    if canonical_expressions:
        _canonical_axis_titles(units)
    inherited_color = {}
    for path, view in paths.items():
        if path:
            parent = path.rsplit("/layer/", 1)[0]
            inherited_color[id(view)] = "color" in paths[parent].get("encoding", {}) or inherited_color.get(id(paths[parent]), False)
    config = spec.get("config", {})
    axis_supported = _axis_config_supported(config)
    has_legend = False
    has_axis = False
    stack_users = defaultdict(list)
    for owner, encoding, unit in units:
        mark = unit["mark"]
        mark_type = _mark_type(unit)
        has_axis |= any(isinstance(binding := encoding.get(channel), dict)
                        and bool({"field", "datum", "condition"} & binding.keys())
                        and binding.get("axis", {}) is not None and binding.get("scale", {}) is not None
                        for channel in AXES)
        for channel in (*AXES, "theta", "radius"):
            binding = encoding.get(channel)
            if isinstance(binding, dict) and "stack" in binding and binding["stack"] is None:
                stack_users[id(binding)].append((binding, mark_type))
        if isinstance(mark, dict) and mark["type"] in SIMPLE_MARKS and not mark.get("style") and not config.get("style"):
            mark_config = {**config.get("mark", {}), **config.get(mark["type"], {})}
            defaults = {"clip": False}
            if mark["type"] in {"line", "area", "trail"}:
                defaults["interpolate"] = "linear"
            if canonical_expressions and mark["type"] == "line":
                defaults["strokeDash"] = []
                if "shape" not in encoding:
                    defaults["point"] = False
            if mark["type"] == "text":
                defaults.update(dx=0, dy=0)
            if (mark["type"] in {"bar", "rect"} and not any(
                    key.startswith("cornerRadius") and key != "cornerRadius"
                    for key in mark.keys() | mark_config.keys())):
                defaults["cornerRadius"] = 0
            _drop_defaults(mark, defaults, mark_config)
            if (mark.get("stroke") is None and "stroke" in mark and mark["type"] in {"bar", "rect", "text"}
                    and mark.get("filled", mark_config.get("filled", True)) is True
                    and "stroke" not in encoding and not {"color", "fill"} & encoding.keys()):
                for key in ("strokeWidth", "strokeDash", "strokeDashOffset", "strokeOpacity",
                            "strokeCap", "strokeJoin", "strokeMiterLimit"):
                    mark.pop(key, None)
            if canonical_expressions:
                _canonical_unit_style(owner, encoding, unit, mark_config, inherited_color=inherited_color.get(id(unit), False))
        has_legend |= _has_legend(encoding)

    for users in stack_users.values():
        if all(mark_type in NONDEFAULT_STACK_MARKS for _, mark_type in users):
            del users[0][0]["stack"]

    for channel in AXES:
        if not any(view.get("resolve", {}).get(kind, {}).get(channel) == "independent"
                   for view in views for kind in ("scale", "axis")):
            participants = [(encoding[channel], encoding, {"type": unit["mark"]} if isinstance(unit["mark"], str)
                             else unit["mark"]) for _, encoding, unit in units if channel in encoding]
            if all(mark["type"] in POSITION_MARKS for _, _, mark in participants):
                _position_defaults(channel, participants, config, axis_supported=axis_supported,
                                   single_axis=len(participants) == 1)

    for view in views:
        if "layer" in view and isinstance(resolve := view.get("resolve"), dict):
            for kind in ("scale", "axis", "legend"):
                if isinstance(section := resolve.get(kind), dict):
                    for channel in tuple(section):
                        if (section[channel] == "shared" and (kind == "scale"
                                or resolve.get("scale", {}).get(channel) != "independent")):
                            del section[channel]
                    if not section:
                        del resolve[kind]
            if not resolve:
                del view["resolve"]
        title = view.get("title")
        if isinstance(title, dict) and "style" not in title and "style" not in config:
            _drop_defaults(title, {"limit": 0}, config.get("title", {}))
    if not has_legend:
        config.pop("legend", None)
    if not has_axis and axis_supported:
        for key in ("axis", "axisX", "axisY"):
            config.pop(key, None)
    if not any(view.get("title") for view in views):
        config.pop("title", None)
    elif "style" not in config:
        _drop_defaults(config.get("title", {}), {"limit": 0}, {})
    _drop_empty_config(spec, config)


def _single_line(value):
    return isinstance(value, str) and "\n" not in value and "\r" not in value


def _secondary_style(spec, units, config):
    if _axis_config_supported(config):
        for channel in AXES:
            bindings = [(owner, enc[channel]) for owner, enc, _ in units
                        if channel in enc and isinstance(enc[channel], dict) and "value" not in enc[channel]]
            guides = [d.get("axis", {}) for _, d in bindings]
            ranged_offset = any(isinstance(offset := enc.get(channel + "Offset"), dict)
                                and offset.get("type") == "quantitative" for _, enc, _ in units)
            defaults = {**config.get("axis", {}), **config.get("axis" + channel.upper(), {})}
            for (owner, binding), guide in zip(bindings, guides):
                if not isinstance(guide, dict) or {"style", "encoding"} & guide.keys():
                    continue
                for key, default in (("ticks", True), ("labelBound", False), ("tickColor", "#888")):
                    if (guide.get(key) == default and defaults.get(key, default) == default
                            and all(other is None or other.get(key, default) == default for other in guides)):
                        del guide[key]
                if (guide.get("tickBand") == "center" and not ranged_offset and not any(key in guide or key in defaults
                        for key in ("bandPosition", "tickExtra")) and defaults.get("tickBand", "center") == "center"
                        and all(other is None or other.get("tickBand", "center") == "center" for other in guides)):
                    del guide["tickBand"]
                if "labelLineHeight" in guide:
                    mapping = _guide_labels(guide)
                    values = guide.get("values", [row.get(binding.get("field")) for row in (_inline(owner) or [])]
                                       if owner is not None else [])
                    if isinstance(values, list) and (not guide.get("labelExpr") or mapping and all(map(_single_line, mapping.values()))) and all(
                            not isinstance(value, (list, str)) or _single_line(value) for value in values):
                        del guide["labelLineHeight"]

                angle = guide.get("labelAngle", defaults.get("labelAngle"))
                orient = guide.get("orient", "bottom" if channel == "x" else "left")
                if _json_number(angle) and isinstance(orient, str):
                    normalized = angle % 360
                    rounded = _number(angle, 0)
                    if ("labelAngle" in guide and (rounded % 45 or normalized % 45 == 0)
                            and (abs(angle) > 5) == (abs(rounded) > 5)):
                        guide["labelAngle"] = rounded
                    if channel == "x":
                        align = None if normalized % 180 == 0 else (
                            "left" if (0 < normalized < 180) == (orient == "bottom") else "right")
                        baseline = ("middle" if 45 < normalized < 135 or 225 < normalized < 315 else
                                    "bottom" if (normalized <= 45 or normalized >= 315) == (orient == "top") else "top")
                    else:
                        align = ("center" if (normalized + 90) % 180 == 0 else
                                 "left" if (90 < normalized < 270) == (orient == "left") else "right")
                        baseline = ("middle" if normalized <= 45 or normalized >= 315 or 135 <= normalized <= 225 else
                                    "top" if (45 <= normalized <= 135) == (orient == "left") else "bottom")
                    for key, default in (("labelAlign", align), ("labelBaseline", baseline)):
                        if default and guide.get(key) == default and defaults.get(key, default) == default:
                            del guide[key]

        axis_defaults = config.get("axis", {})
        for key, value in (("ticks", True), ("labelBound", False), ("tickColor", "#888")):
            if axis_defaults.get(key) == value:
                del axis_defaults[key]

    title = spec.get("title")
    title_config = config.get("title", {})
    if title_config.get("anchor") == "middle":
        del title_config["anchor"]
    _remove_ordinary(title_config, {"offset": (3, 12)})
    if _single_line(title) or isinstance(title, dict) and _single_line(title.get("text")):
        title_config.pop("lineHeight", None)
    if isinstance(title, dict):
        if _single_line(title.get("text")):
            title.pop("lineHeight", None)
        for key, default in (("anchor", "middle"), ("frame", "bounds"), ("orient", "top")):
            if title.get(key) == default and title_config.get(key, default) == default:
                del title[key]
        _remove_ordinary(title, {"offset": (3, 12)}, title_config)

    for _, view in _views(spec):
        mark = view.get("mark", {})
        if isinstance(mark, dict):
            if isinstance(point := mark.get("point"), dict):
                _round_properties(point, MARK_ROUNDING)
            for key in ("size", "width", "height"):
                if isinstance(part := mark.get(key), dict) and "band" in part:
                    _round_properties(part, {"band": 2})
        for channel in view.get("encoding", {}).values():
            legend = channel.get("legend") if isinstance(channel, dict) else None
            if not isinstance(legend, dict):
                continue
            numeric_styles = {"symbolSize": 0, "symbolStrokeWidth": 1, "symbolOpacity": 1}
            _round_properties(legend, numeric_styles)
            for key, places in numeric_styles.items():
                value = legend.get(key)
                if not isinstance(value, dict):
                    continue
                expr = value.get("expr")
                if isinstance(expr, str) and (match := LEGEND_NUMBER.fullmatch(expr)):
                    values = tuple(map(float, match.groups()[1:]))
                    rounded = tuple(_number(v, places) for v in values)
                    if values[0] == values[1]:
                        legend[key] = rounded[0]
                    elif rounded[0] != rounded[1]:
                        legend[key] = {"expr": f"{match[1]} ? {rounded[0]} : {rounded[1]}"}
                elif (mapping := _lookup(expr, LEGEND_LOOKUP)) and all(_json_number(v) for v in mapping.values()):
                    rounded = {name: _number(v, places) for name, v in mapping.items()}
                    if len(set(mapping.values())) == len(set(rounded.values())):
                        legend[key] = {"expr": f"({serialize(rounded)})[isObject(datum) ? datum.value : datum]"}


def round_radial_styles(spec):
    mark = spec.get("mark")
    if isinstance(mark, dict):
        _round_properties(mark, MARK_ROUNDING)


def trim_radar_options(spec, metadata, places, max_places):
    settings = metadata.get("radarRender")
    if metadata.get("chartType") not in ("radar", "polar_bar") or not settings:
        return
    version = settings.get("version", 1)
    if type(version) is not int or version != 1:
        return
    settings.pop("version", None)
    categories = spec.get("encoding", {}).get("x", {}).get("sort")
    if categories is None:
        rows = _inline(spec) or []
        categories = list(dict.fromkeys(row["category"] for row in rows if isinstance(row.get("category"), str)))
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
    for digits in range(max(3, places), max_places + 1):
        rounded = float(Decimal(str(rotation)).quantize(Decimal(1).scaleb(-digits), rounding=ROUND_HALF_UP))
        if alignments(rounded) == original_alignment:
            settings["rotation"] = int(rounded) if rounded.is_integer() else rounded
            break
