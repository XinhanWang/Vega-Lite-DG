"""Normalize displayed percentages on generated Cartesian axes."""
from copy import deepcopy
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import json
import re

from drawing_simplify import _inline, _json_number, _scope
from precision import PERCENT_SPECIFIER, percentage_fraction

_SUFFIX = re.compile(r'''(?:datum\.value|datum\.label|format\(\s*datum\.value\s*,\s*(['"])~g\1\s*\))\s*\+\s*(['"])%\2''')
_FORMAT = re.compile(r"""format\(\s*datum\.value\s*,\s*(['"])([^'"]+)\1\s*\)""")
_LOOKUP = re.compile(r"\((\{.*\})\)\[toString\(datum\.value\)\]", re.DOTALL)
_LABEL = re.compile(r"([+\-−]?)(\d+(?:,\d{3})*(?:\.\d+)?|\.\d+)%")
_BAR_VALUES = {"value", "value_lower", "value_upper", "start", "end", "lower", "upper",
               "error_lower", "error_upper", "error_minus", "error_plus"}


def percentage_ticks(ticks, labels):
    """Read a literal tick mapping as (Vega format, source is percentage points)."""
    if not ticks or len(ticks) != len(labels) or not all(_json_number(tick) for tick in ticks):
        return None
    units = {1, 100}
    places = set()
    grouping = False
    for tick, label in zip(ticks, labels):
        match = _LABEL.fullmatch(label.strip()) if isinstance(label, str) else None
        if match is None:
            return None
        sign, digits = match.groups()
        displayed = Decimal(sign.replace("−", "-") + digits.replace(",", ""))
        step = Decimal(1).scaleb(displayed.as_tuple().exponent)
        try:
            units = {unit for unit in units if
                     (Decimal(str(tick)) * unit).quantize(step, rounding=ROUND_HALF_UP) == displayed}
        except InvalidOperation:
            return None
        places.add(-step.as_tuple().exponent)
        grouping |= "," in digits
    if not units:
        return None
    grouping = "," if grouping else ""
    trim = "~" if len(places) > 1 else ""
    # Zero ticks alone cannot distinguish fractions from percentage points.
    return f"{grouping}.{max(places)}{trim}%", units == {1}


def axis_percentage(definition):
    """Recognize visible native percent formats and the adapter's legacy labels."""
    guide = definition.get("axis", {})
    if (definition.get("type") != "quantitative" or not isinstance(guide, dict)
            or not guide.get("labels", True) or guide.get("formatType", "number") != "number"):
        return None
    fmt = guide.get("format")
    native = isinstance(fmt, str) and PERCENT_SPECIFIER.fullmatch(fmt)
    expr = guide.get("labelExpr")
    if isinstance(expr, str) and expr not in {"datum.label", "datum.value"}:
        if _SUFFIX.fullmatch(expr.strip()):
            return "~%", True
        match = _FORMAT.fullmatch(expr.strip())
        if match and PERCENT_SPECIFIER.fullmatch(match[2]):
            return match[2], False
        match = _LOOKUP.fullmatch(expr)
        if match:
            try:
                labels = json.loads(match[1])
                ticks = [float(key) for key in labels]
            except (ValueError, TypeError):
                return None
            return percentage_ticks(ticks, list(labels.values()))
        return None
    if expr != "datum.value" and native:
        return fmt, False
    return None


def _axis_groups(spec, axis):
    if spec.get("resolve", {}).get("scale", {}).get(axis) == "independent" and spec.get("layer"):
        return [list(_scope(child, spec, spec.get("encoding"))) for child in spec["layer"]]
    return [list(_scope(spec))]


def _is_category_axis(semantic, axis):
    kind = semantic.get("kind", "")
    if kind.startswith("bar"):
        return axis == ("y" if kind.startswith("barh") else "x")
    return semantic.get(axis + "_mode") in {"categorical", "temporal"}


def _axis_plans(spec):
    semantic = spec.get("usermeta", {}).get("semantic", {})
    for axis in ("x", "y"):
        if _is_category_axis(semantic, axis):
            continue
        groups = _axis_groups(spec, axis)
        for scopes in groups:
            bindings = [enc.get(axis, {}) for _, enc, _ in scopes]
            recognized = [(binding["axis"], value) for binding in bindings if (value := axis_percentage(binding))]
            percentages = [value for _, value in recognized]
            legacy = any(guide.get("labelExpr") not in {None, "datum.label"} for guide, _ in recognized)
            if legacy and percentages and len({points for _, points in percentages}) == 1:
                yield axis, scopes, percentages[0][1], len(groups) == 1


def _rescale(binding, keys):
    for key in keys & binding.keys():
        value = binding[key]
        if isinstance(value, list) and all(_json_number(part) for part in value):
            binding[key] = [percentage_fraction(part) for part in value]
        elif _json_number(value):
            binding[key] = percentage_fraction(value)


def normalize_percent_axes(spec):
    """Return a fractional drawing when a saved Cartesian axis uses percent labels."""
    if spec.get("usermeta", {}).get("chartType") or not list(_axis_plans(spec)):
        return spec
    result = deepcopy(spec)
    plans = list(_axis_plans(result))
    row_updates = {}
    binding_updates = {}
    kind = result.get("usermeta", {}).get("semantic", {}).get("kind", "")
    for axis, scopes, points, shared in plans:
        owners = {}
        for owner, enc, _ in scopes:
            for channel in (axis, axis + "2"):
                if not isinstance(binding := enc.get(channel), dict):
                    continue
                binding_updates[id(binding)] = (binding, points)
                if owner is not None and isinstance(field := binding.get("field"), str):
                    owners.setdefault(id(owner), (owner, set()))[1].add(field)
        if shared and _inline(result):
            owners.setdefault(id(result), (result, set()))
        aliases = {axis, "plot_" + axis, "plot_" + axis + "0", "plot_" + axis + "1"}
        if kind.startswith("bar"):
            aliases |= _BAR_VALUES
        elif kind.startswith("line") and axis == "y":
            aliases.add("value")
        for owner, fields in owners.values():
            for row in (_inline(owner) or ()):
                if points:
                    update = row_updates.setdefault(id(row), (row, set()))[1]
                    update.update(fields)
                    if owner is result or "row_id" in row:
                        update.update(aliases)
    for binding, points in binding_updates.values():
        if points:
            _rescale(binding, {"datum"})
            if isinstance(scale := binding.get("scale"), dict):
                binding["scale"] = scale = dict(scale)
                if scale.get("type") == "symlog":
                    scale.setdefault("constant", 1)
                _rescale(scale, {"domain", "domainMin", "domainMax", "domainMid", "constant"})
        guide = binding.get("axis")
        if isinstance(guide, dict):
            binding["axis"] = guide = dict(guide)
            if percentage := axis_percentage(binding):
                guide.pop("labelExpr", None)
                guide["format"] = percentage[0]
            if points:
                _rescale(guide, {"values", "tickMinStep"})
    for row, fields in row_updates.values():
        _rescale(row, fields)
    return result
