"""Keep the visual features needed to recognize and read a Precision chart."""

from collections import defaultdict
from decimal import Decimal, ROUND_HALF_UP
import json
import re

from drawing_simplify import (_constant_legend_symbols, _inline, _json_number, _scope, _views)
from precision_structure import INACTIVE_AXIS_STYLE, _axis_config_supported

AXES = ("x", "y")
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


def simplify_sorts(spec):
    """Recheck implicit order against the final effective data scopes."""
    meta = spec.get("usermeta", {})
    if (meta.get("table_export") and not meta.get("chartType")
            and "/vega-lite/" in spec.get("$schema", "")
            and not any(view.get("params") or view.get("projection") for _, view in _views(spec))):
        _simplify_sorts(spec, _scope(spec))


def _simplify_sorts(spec, units):
    uses = defaultdict(list)
    positional_scopes = defaultdict(list)
    for owner, enc, _ in units:
        for channel in ("x", "y", "color"):
            binding = enc.get(channel)
            if channel in AXES and isinstance(binding, dict) and binding.get("type") == "nominal":
                positional_scopes[channel].append(owner)
            if (isinstance(binding, dict) and binding.get("type") == "nominal"
                    and isinstance(binding.get("field"), str) and isinstance(binding.get("sort"), list)):
                uses[id(binding)].append((owner, channel, binding))
    for scopes in uses.values():
        _, channel, binding = scopes[0]
        order = binding["sort"]
        domain = (binding.get("scale") or {}).get("domain")
        if channel == "color" and order == domain:
            del binding["sort"]
            continue
        if domain is not None or any(owner is None for owner, _, _ in scopes):
            continue
        # Shared positional domains can combine partially overlapping local
        # tables in compiler order. Keep explicit order in that case.
        if channel in AXES and any(owner is not spec for owner in positional_scopes[channel]):
            continue
        field = binding["field"]
        if all((rows := _inline(owner)) and all(field in row for row in rows)
               and list(dict.fromkeys(row[field] for row in rows)) == order for owner, _, _ in scopes):
            binding["sort"] = None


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


def refine_defaults(spec, *, standardize=False):
    """Clean guide defaults with their effective overrides in scope."""
    config = spec.get("config", {})
    units = list(_scope(spec))
    axes = defaultdict(list)
    legends = []
    for _, enc, _ in units:
        for channel in AXES:
            binding = enc.get(channel, {})
            if isinstance(binding, dict) and ("field" in binding or "datum" in binding):
                axes[channel].append(binding)
        for channel in ("color", "fill", "stroke", "shape", "size", "opacity", "strokeWidth", "strokeDash"):
            binding = enc.get(channel, {})
            if (isinstance(binding, dict) and ("field" in binding or "datum" in binding)
                    and binding.get("scale", {}) is not None and binding.get("legend", {}) is not None):
                legends.append(binding.get("legend", {}))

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

    if legends and all(isinstance(guide, dict) and guide.get("title", True) is None
                       and not {"style", "encoding"} & guide.keys() for guide in legends):
        for key in tuple(config.get("legend", {})):
            if key != "title" and key.startswith("title"):
                del config["legend"][key]
    if config.get("legend", {}).get("symbolDash", []) == [] and all(
            isinstance(guide, dict) and not guide.get("symbolDash") and not {"style", "encoding"} & guide.keys()
            for guide in legends):
        for guide in legends:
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
    for key in tuple(config):
        if config[key] == {}:
            del config[key]
    if spec.get("config") == {}:
        del spec["config"]


def _single_line(value):
    return isinstance(value, str) and "\n" not in value and "\r" not in value


def _secondary_style(spec, units, config):
    from precision_finish import SYMBOL_LOOKUP, _lookup
    from precision_tables import _guide_labels
    from workflow.io import serialize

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
                elif (mapping := _lookup(expr, SYMBOL_LOOKUP)) and all(_json_number(v) for v in mapping.values()):
                    rounded = {name: _number(v, places) for name, v in mapping.items()}
                    if len(set(mapping.values())) == len(set(rounded.values())):
                        legend[key] = {"expr": f"({serialize(rounded)})[isObject(datum) ? datum.value : datum]"}


def round_radial_styles(spec):
    mark = spec.get("mark")
    if isinstance(mark, dict):
        _round_properties(mark, MARK_ROUNDING)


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
        for key in ("color", "fill", "stroke", "shape", "size", "opacity", "strokeDash", "strokeWidth"):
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
    for key in list(config):
        if config[key] == {}:
            config.pop(key)
    if spec.get("config") == {}:
        spec.pop("config")
    layers = spec.get("layer", [])
    if (len(layers) == 1 and "mark" in layers[0] and layers[0].keys() <= {"mark", "encoding"}
            and not spec.get("resolve") and all(
                not table["path"].startswith("/layer/") for table in meta["table_export"]["tables"])):
        unit = layers[0]
        spec["mark"] = unit["mark"]
        spec["encoding"] = {**spec.get("encoding", {}), **unit.get("encoding", {})}
        del spec["layer"]
