"""Final presentation and auxiliary encoding reductions for Precision drawings."""

from collections import Counter
from decimal import Decimal, ROUND_HALF_UP
import json
import re

from drawing_simplify import (AXIS_STYLE, _inline, _json_number, _merge_axis_style, _opaque_view, _same, _scope, _views)
from precision_native import native_axes
from precision_tables import _guide_labels
from precision_redundancy import _mark_type, _remove_axis_titles, _share_position_guides
from precision_structure import _axis_config_supported, _drawing_fields, _projection, _styles
from workflow.io import serialize

AXES = ("x", "y")
SERIES_TEST = re.compile(r'datum\.series === (.+)')
CATEGORY_LOOKUP = re.compile(r'\((\{.*\})\)\[datum\.category\]')
LEGEND_LOOKUP = re.compile(r'\((\{.*\})\)\[datum\.label\]')
SYMBOL_CHANNELS = {"shape": "symbolType", "size": "symbolSize", "strokeDash": "symbolDash"}
SYMBOL_LOOKUP = re.compile(r'\((\{.*\})\)\[isObject\(datum\) \? datum\.value : datum\]')
HYPHEN_FORMAT = re.compile(r'replace\(format\(datum\[("(?:[^"\\]|\\.)*")\], "(~f|~%|\.0%)"\), "−", "-"\)')


def _lookup(expression, pattern):
    match = pattern.fullmatch(expression) if isinstance(expression, str) else None
    if match:
        try:
            return json.loads(match[1])
        except ValueError:
            pass
    return {}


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


def _guide_styles(spec, views):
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
    _styles(spec, units)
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
    for key in list(config):
        if config[key] == {}:
            del config[key]
    if spec.get("config") == {}:
        del spec["config"]


def _series_styles(spec):
    """Use merged legend scales when the guide and a single unit agree exactly."""
    axes = native_axes(spec)
    if not axes:
        return
    for _, encoding, unit in _scope(spec):
        color = encoding.get("color", {})
        domain = color.get("scale", {}).get("domain", [])
        legend = color.get("legend")
        if not domain or not isinstance(legend, dict):
            continue
        local = unit.get("encoding", {})
        for channel, binding in list(local.items()):
            if not isinstance(binding, dict) or binding.keys() != {"condition", "value"}:
                continue
            values = dict.fromkeys(domain, binding["value"])
            for branch in binding["condition"]:
                match = SERIES_TEST.fullmatch(branch.get("test", ""))
                if not match:
                    break
                name = json.loads(match[1])
                if name not in values or name not in domain:
                    break
                values[name] = branch["value"]
            else:
                symbol = SYMBOL_CHANNELS.get(channel)
                authored = _lookup(legend.get(symbol, {}).get("expr"), SYMBOL_LOOKUP) if isinstance(
                    legend.get(symbol), dict) else {}
                if ("mark" in spec and symbol and values == authored and not legend.get("encoding")
                        and not legend.get("values")):
                    mapped = {"field": "series", "type": "nominal" if channel != "size" else "ordinal",
                              "scale": {"type": "ordinal", "domain": domain, "range": list(values.values())}}
                    if len(serialize(mapped)) < len(serialize(binding)) + len(serialize(legend[symbol])):
                        local[channel] = mapped
                        del legend[symbol]
                        continue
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
                if len(serialize(candidate)) < len(serialize(binding)):
                    local[channel] = candidate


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


def _label_format(pairs):
    pairs = list(pairs)
    if pairs and all(type(value) in (int, float) for value, _ in pairs):
        for fmt in ("~f", "~%", ".0%"):
            if all(_format_label(value, fmt) == label for value, label in pairs):
                return fmt
    return None


def _cartesian_labels(spec, *, exact_hyphen=False, native_format=False):
    for owner, enc, unit in _scope(spec):
        if _mark_type(unit) != "text" or not unit.get("name", "").startswith("__vsr_decoration_value_labels_"):
            continue
        text_channel = enc.get("text", {})
        expression = text_channel.get("value", {})
        if native_format and isinstance(expression, dict) and (match := HYPHEN_FORMAT.fullmatch(expression.get("expr", ""))):
            unit["encoding"]["text"] = {"field": json.loads(match[1]), "type": "quantitative", "format": match[2]}
            continue
        rows = _inline(unit)
        if owner is spec or not rows or text_channel.get("field") != "label":
            continue
        fields = [enc.get(key, {}).get("field") for key in ("x", "y", "xOffset", "yOffset")]
        fields = [field for field in fields if field]
        label_field = next((key for key in ("value", "y", "x") if key in fields), None)
        if label_field is None or not all(set(fields) | {"label"} <= row.keys() for row in rows):
            continue
        labels = [(row[label_field], row["label"]) for row in rows]
        fmt = _label_format(labels)
        if fmt:
            text = {"field": label_field, "type": "quantitative", "format": fmt}
        elif exact_hyphen and (fmt := _label_format(
                (value, label.replace("-", "−") if isinstance(label, str) else label) for value, label in labels
        )) and all("−" not in label for _, label in labels):
            # The default Vega locale writes a Unicode minus. Keep the visible
            # source glyph when labels were generated with ASCII hyphens.
            text = ({"field": label_field, "type": "quantitative", "format": fmt} if native_format else
                    {"value": {"expr": f'replace(format(datum[{serialize(label_field)}], "{fmt}"), "−", "-")'}})
        elif all(type(value) is str and value == label for value, label in labels):
            text = {"field": label_field, "type": "nominal"}
        else:
            continue
        unit["encoding"]["text"] = text
        live = _drawing_fields(spec, list(_scope(spec))) if exact_hyphen else None
        if exact_hyphen and (live is None or "label" in live.get(id(owner), ())):
            continue
        projected = [{key: value for key, value in row.items() if key != "label"} for row in rows]
        if not exact_hyphen and (inherited := _inline(spec)) and _projection(projected, inherited):
            del unit["data"]
        else:
            unit["data"]["values"] = projected


def refine_layer_encodings(spec, *, native_format=False):
    """Use one explicit guide for each group of compatible shared scales."""
    _cartesian_labels(spec, exact_hyphen=True, native_format=native_format)
    for _, parent in reversed(list(_views(spec))):
        children = parent.get("layer", [])
        if len(children) < 2 or not all("mark" in child for child in children):
            continue
        resolutions = parent.get("resolve", {})
        for channel in AXES:
            if any(resolutions.get(kind, {}).get(channel) == "independent" for kind in ("axis", "scale")):
                continue
            definitions = [child.get("encoding", {}).get(channel) for child in children]
            if not all(isinstance(d, dict) and d.get("type") == "quantitative" and ("field" in d or "datum" in d)
                       and d.keys() <= {"field", "datum", "type", "title", "axis", "scale", "stack"} for d in definitions):
                continue
            anchor = definitions[0]
            axis = anchor.get("axis")
            title = anchor.get("title", axis.get("title") if isinstance(axis, dict) else None)
            if (not isinstance(axis, dict) or not isinstance(title, str) or not title
                    or {"style", "encoding"} & axis.keys()
                    or axis.get("orient", "bottom" if channel == "x" else "left")
                    != ("bottom" if channel == "x" else "left")
                    or not all(d.get("axis") == axis and d.get("title") == anchor.get("title") for d in definitions)):
                continue
            scale = anchor.get("scale", {})
            if not isinstance(scale, dict) or not all(
                    isinstance(other := d.get("scale", {}), dict)
                    and all(key in scale and _same(value, scale[key]) for key, value in other.items())
                    for d in definitions):
                continue
            composite = any(_mark_type(child) == "errorbar" for child in children)
            for definition in definitions[1:]:
                for key in ("axis", "scale"):
                    definition.pop(key, None)
                # Composite marks can turn an inferred field name into an
                # explicit title. Retain the common title on those bindings.
                if composite:
                    definition["title"] = title

    if native_format:
        _native_formats(spec)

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


def _native_formats(spec):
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
        from math import tau

        if (len(angles) == 2 and all(_json_number(angle) for angle in angles)
                and abs(angles[0]) <= 1e-8 and abs(angles[1] - tau) <= .00005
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


def subset_zero_pie(spec):
    """Replace the generator's zero-sector filters with local drawing data."""
    from precision_tables import _drawing

    drawing = _drawing(spec)
    if drawing is None or drawing[0] != "pie":
        return
    rows = drawing[1]
    positive = [row.copy() for row in rows if row["value"] > 0]
    zeros = [row.copy() for row in rows if row["value"] == 0]
    layers = spec["layer"]
    arcs = [{"filter": "datum.value > 0"}]
    zero_labels = [{"filter": "datum.value === 0"}]
    if not (zeros and positive and layers[0].get("name") == "sectors" and
            all("data" not in unit and (
                unit.get("name") in {"sectors", "sector_labels"} and unit.get("transform") == arcs
                or unit.get("name") == "zero_labels" and unit.get("transform") == zero_labels)
                for unit in layers)):
        return
    # Both positive drawing units use the same records. Keep the complete
    # observation table at its exported root path, also for an invisible zero.
    units = [{key: value for key, value in unit.items() if key != "transform"} for unit in layers]
    positive_units = [unit for unit in units if unit.get("name") != "zero_labels"]
    parent = positive_units[0] if len(positive_units) == 1 else {"layer": positive_units}
    parent["data"] = {"values": positive}
    spec["layer"] = [parent, *({**unit, "data": {"values": zeros}}
                               for unit in units if unit.get("name") == "zero_labels")]


def _category_condition(mapping):
    common = Counter(mapping.values()).most_common(1)[0][0]
    exceptions = {key: value for key, value in mapping.items() if value != common}
    if not exceptions:
        return {"value": common}
    if len(set(exceptions.values())) == 1:
        test = f"indexof({serialize(list(exceptions))}, datum.category) >= 0"
        return {"value": common, "condition": {"test": test, "value": next(iter(exceptions.values()))}}
    return None


def _pie_labels(spec):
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
            if fmt := _label_format(direct):
                bindings["text"] = {"field": "value", "type": "quantitative", "format": fmt}
            elif all(label.startswith(row["category"] + ": ") for row, (_, label) in zip(rows, direct)):
                suffixes = [(value, label[len(row["category"]) + 2:]) for row, (value, label) in zip(rows, direct)]
                if fmt := _label_format(suffixes):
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
    if isinstance(legend, dict) and (labels := _lookup(legend.get("labelExpr"), LEGEND_LOOKUP)):
        exceptions = {key: label for key, label in labels.items() if key != label}
        if not exceptions:
            legend.pop("labelExpr")
        elif len(exceptions) < len(labels):
            expr = f"({serialize(exceptions)})[datum.label] || datum.label"
            if len(expr) < len(legend["labelExpr"]):
                legend["labelExpr"] = expr


def _grouped_errorbar(spec):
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


def _lexical_order(values):
    ascending = sorted(values, key=lambda name: name.encode("utf-16-be"))
    if values == ascending:
        return "ascending"
    if values == ascending[::-1]:
        return "descending"
    return None


def _auxiliary_order(spec, pie):
    rows = _inline(spec)
    if not rows:
        return
    for owner, encoding, unit in _scope(spec):
        order = encoding.get("order", {})
        field = order.get("field")
        if owner is not spec or field not in {"sector_order", "stack_order", "series_order", "path_order"}:
            continue
        if field == "path_order":
            # In a complete native line table, monotone X and the original
            # tuple order already describe the path, including a reversed axis.
            paths = {}
            for row in rows:
                paths.setdefault(row.get("series"), []).append(row)
            if (_mark_type(unit) != "line" or unit.get("encoding", {}).get("order") is not order
                    or not all(_monotone_x(path) for path in paths.values())):
                continue
            del unit["encoding"]["order"]
            unit["mark"]["order"] = False
            _drop_unused_order(spec, rows, field)
            continue
        key = "category" if field == "sector_order" and pie else "series"
        if any(not isinstance(row.get(key), str) or type(row.get(field)) is not int for row in rows):
            continue
        ranks = {row[key]: row[field] for row in rows}
        if any(ranks[row[key]] != row[field] for row in rows) or sorted(ranks.values()) != list(range(len(ranks))):
            continue
        ordered = sorted(ranks, key=ranks.get)
        if direction := _lexical_order(ordered):
            order.update(field=key, type="nominal", sort=direction)
        elif (field == "series_order" and unit.get("encoding", {}).get("order") is order
              and [ranks[row[key]] for row in rows] == sorted(row[field] for row in rows)):
            del unit["encoding"]["order"]
        else:
            continue
        _drop_unused_order(spec, rows, field)


def _monotone_x(rows):
    coordinates = [row.get("x") for row in rows]
    if (not all(_json_number(value) for value in coordinates)
            or [row.get("path_order") for row in rows] != list(range(len(rows)))):
        return False
    pairs = list(zip(coordinates, coordinates[1:]))
    return all(a < b for a, b in pairs) or all(a > b for a, b in pairs)


def _drop_unused_order(spec, rows, field):
    live = _drawing_fields(spec, list(_scope(spec)))
    if live is not None and field not in live.get(id(spec), ()):
        for row in rows:
            row.pop(field)


def finish_precision(spec):
    """Apply the final style pass to the renderer's generated drawing contract."""
    meta = spec.get("usermeta", {})
    if not meta.get("table_export") or meta.get("chartType") or spec.get("datasets"):
        return
    views = [view for _, view in _views(spec)]
    if any(_opaque_view(view) for view in views) or not list(_scope(spec)):
        return
    native = native_axes(spec)
    pie = spec.get("encoding", {}).get("theta", {}).get("field") == "value"
    if native:
        _grouped_errorbar(spec)
        _series_styles(spec)
        _cartesian_labels(spec)
    if pie:
        _pie_labels(spec)
    if native or pie:
        _auxiliary_order(spec, pie)
    _guide_styles(spec, [view for _, view in _views(spec)])
