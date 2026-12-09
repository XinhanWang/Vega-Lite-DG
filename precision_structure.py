"""Normalize inline drawing scopes after the Precision numeric and table passes."""

from collections import defaultdict
from copy import deepcopy
import json
import re

from drawing_simplify import (_bound_fields, _field_dependencies, _inline, _json_number, _mark_type,
                              _opaque_view, _same, _scope, _scoped_fields, _views)
from precision_native import PRIMARY_LAYER
from precision_tables import _drawing
from precision_visual import (_unfiltered_domain_rows, label_format, share_redundant_guides,
                              simplify_pie_config, simplify_scope_styles)
from workflow.io import serialize

POSITION = ("x", "y")
HYPHEN_FORMAT = re.compile(r'replace\(format\(datum\[("(?:[^"\\]|\\.)*")\], "(~f|~%|\.0%)"\), "−", "-"\)')
DERIVED_FIELDS = {"aggregate", "bin", "timeUnit", "condition"}
DERIVED = DERIVED_FIELDS | {"impute"}
POSITION_ALIASES = {"plot_x": "x", "plot_y": "y"}
LAYOUT_CONSTANT = re.compile(r"plot_[xy][01]|reference_value")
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


def _share_data(spec, views, units, pinned, live, *, merge_siblings=False):
    owners = _owner_map(spec)
    encodings = {id(unit): enc for _, enc, unit in units}
    for view in reversed(views.values()):
        _share_parent_data(view, owners, pinned, encodings, live)
        if merge_siblings:
            _share_sibling_data(view, pinned, live)


def _unindexed_sibling_rows(child, pinned):
    # Native export reads these primary units at their original view depth.
    if "mark" in child and id(child) not in pinned and not PRIMARY_LAYER.fullmatch(child.get("name", "")):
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
                ("name" in child and not PRIMARY_LAYER.fullmatch(child["name"]))):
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
    """Treat guide values as local, and check each unit's style in its own scope."""
    config = set()
    if not _field_dependencies(spec.get("config", {}), config, ignore_guide_value=True):
        return None
    return _scoped_fields(units, config, guide_values_are_local=True, unit_styles=True)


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
    _share_data(spec, views, units, pinned, live)


def omit_empty_box_outliers(spec):
    """Remove the generated empty drawing layer after its table index is gone."""
    layers = spec.get("layer", [])
    if not layers or layers[-1].get("name") != "outliers" or spec.get("resolve"):
        return
    unit = layers[-1]
    if (_mark_type(unit) != "point" or _inline(unit) != [] or _opaque_view(unit)
            or unit.keys() - {"name", "data", "mark", "encoding"}):
        return
    tables = spec.get("usermeta", {}).get("table_export", {}).get("tables", ())
    if not any(t["id"] == "box_plot_summaries" and t["path"] == "/data/values" for t in tables):
        return
    path = f"/layer/{len(layers) - 1}/"
    if any(t["path"].startswith(path) for t in tables):
        return
    enc = unit.get("encoding", {})
    if len(enc) == 1 and next(iter(enc)) in {"x", "y"} and next(iter(enc.values())) == {
            "field": "value", "type": "quantitative"}:
        layers.pop()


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
    _share_data(spec, views, units, pinned, live, merge_siblings=True)
    if not any(view.get("resolve") for view in views.values()):
        # Keep the same native table projection if coalescing series changes
        # the generator's per-layer identity hints.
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
        simplify_scope_styles(spec, units)
    paths = {id(view): path for path, view in _views(spec)}
    for table, owner in tables:
        table["path"] = paths[id(owner)] + "/data/values"


def _contains_key(value, names):
    if isinstance(value, dict):
        return bool(names & value.keys()) or any(_contains_key(item, names) for item in value.values())
    return isinstance(value, list) and any(_contains_key(item, names) for item in value)


def _unstacked_item(encoding, unit):
    mark = _mark_type(unit)
    if mark not in ("bar", "point") or _contains_key(encoding, DERIVED_FIELDS):
        return False
    if mark == "point":
        return all(not isinstance(encoding.get(axis), dict) or encoding[axis].get("stack") is None
                   for axis in POSITION)
    return all(isinstance(encoding.get(axis), dict) and "stack" in encoding[axis]
               and encoding[axis]["stack"] is None and axis + "2" in encoding for axis in POSITION)


def _remove_item_detail(views, units):
    # An unaggregated point or ranged bar already emits one item per tuple.
    removed = False
    for view in views:
        encoding = view.get("encoding", {})
        binding = encoding.get("detail")
        if binding != {"field": "row_id", "type": "nominal"}:
            continue
        users = [(enc, unit) for _, enc, unit in units if enc.get("detail") is binding]
        if users and all(_unstacked_item(enc, unit) for enc, unit in users):
            del encoding["detail"]
            if not encoding:
                del view["encoding"]
            removed = True
    return removed


def _prefer_observed_positions(spec, views, units):
    rows = _inline(spec)
    if not rows:
        return
    for axis in POSITION:
        field = "plot_" + axis
        if not all(axis in row and field in row and _json_number(row[axis])
                   and _same(row[axis], row[field]) for row in rows):
            continue
        bindings = {id(enc[axis]): enc[axis] for owner, enc, _ in units
                    if owner is spec and isinstance(enc.get(axis), dict) and enc[axis].get("field") == field}
        if not bindings or any(owner is not spec and id(enc.get(axis)) in bindings for owner, enc, _ in units):
            continue
        if any(not isinstance(binding.get("title"), (str, list)) or DERIVED_FIELDS & binding.keys()
               for binding in bindings.values()):
            continue
        for binding in bindings.values():
            binding["field"] = axis
        live = _bound_fields(views, units)
        if live is None or field in live.get(id(spec), ()):
            for binding in bindings.values():
                binding["field"] = field
        else:
            for row in rows:
                del row[field]


def _trim_hatch_endpoints(spec, views):
    for view in views:
        if not view.get("name", "").startswith("__vsr_decoration_hatch_rules_") or _mark_type(view) != "rule":
            continue
        rows = _inline(view)
        enc = view.get("encoding", {})
        if not rows:
            continue
        for axis in POSITION:
            start, end = "h" + axis, "h" + axis + "2"
            if (enc.get(axis, {}).get("field") != start or enc.get(axis + "2") != {"field": end}
                    or not all(start in row and end in row and _same(row[start], row[end]) for row in rows)):
                continue
            secondary = enc.pop(axis + "2")
            used = _bound_fields(views, _scope(spec))
            if used is None or end in used.get(id(view), ()):
                enc[axis + "2"] = secondary
                continue
            for row in rows:
                del row[end]


def reduce_drawing_redundancy(spec):
    """Simplify the generated drawing after the standard Precision projection."""
    kind = spec.get("usermeta", {}).get("semantic", {}).get("kind", "")
    if kind not in ("pie", "boxplot") and not kind.startswith(("bar", "line", "scatter")):
        return
    views = [view for _, view in _views(spec)]
    if spec.get("datasets") or any(_opaque_view(view) or "resolve" in view for view in views):
        return
    if not spec.get("layer") or not all("mark" in child for child in spec["layer"]):
        return

    units = list(_scope(spec))
    if kind == "pie":
        simplify_pie_config(spec, units)
        return True

    tables = spec.get("usermeta", {}).get("table_export", {}).get("tables")
    if (kind != "boxplot" and tables == [{"id": "data", "path": "/data/values"}]
            and not any(_contains_key(view.get(key), {"tooltip"})
                        for view in views for key in ("config", "encoding", "mark"))):
        live = _bound_fields(views, units)
        if live is not None:
            if _remove_item_detail(views, units):
                units = list(_scope(spec))
                live = _bound_fields(views, units)
                for view in views:
                    rows = _inline(view)
                    if rows and "row_id" not in live.get(id(view), ()):
                        for row in rows:
                            row.pop("row_id", None)
            if kind.startswith(("line", "scatter")):
                _prefer_observed_positions(spec, views, units)
            elif kind.startswith("bar"):
                _trim_hatch_endpoints(spec, views)
    share_redundant_guides(views, units)
    return True


def simplify_value_labels(spec, *, exact_hyphen=False, native_format=False):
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
        fmt = label_format(labels)
        if fmt:
            text = {"field": label_field, "type": "quantitative", "format": fmt}
        elif exact_hyphen and (fmt := label_format(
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


MERGEABLE_TEXT_MARK = frozenset({"align", "baseline", "dx", "dy"})
JS_IDENTIFIER = re.compile(r"[A-Za-z_$][A-Za-z0-9_$]*")


def _js_mark_literal(value):
    if isinstance(value, str):
        escaped = (value.replace("\\", "\\\\").replace("'", "\\'")
                   .replace("\n", "\\n").replace("\r", "\\r").replace("\t", "\\t"))
        return f"'{escaped}'"
    if type(value) is float and value.is_integer():
        return str(int(value))
    return str(value)


def _merge_signed_text_pair(first, second, parent_encoding, inherited_rows):
    if _mark_type(first) != "text" or _mark_type(second) != "text":
        return None
    for unit in (first, second):
        if (not isinstance(unit.get("mark"), dict)
                or unit.keys() - {"name", "data", "mark", "encoding"}
                or not _inline(unit)):
            return None
    enc_a, enc_b = first.get("encoding", {}), second.get("encoding", {})
    if not _same(enc_a, enc_b):
        return None
    mark_a, mark_b = first["mark"], second["mark"]
    diffs = [key for key in (mark_a.keys() | mark_b.keys()) if not _same(mark_a.get(key), mark_b.get(key))]
    if not diffs or any(key not in MERGEABLE_TEXT_MARK or key not in mark_a or key not in mark_b for key in diffs):
        return None
    for key in diffs:
        for val in (mark_a[key], mark_b[key]):
            if not (isinstance(val, str) or _json_number(val)):
                return None

    rows_a, rows_b = _inline(first), _inline(second)
    combined = [*rows_a, *rows_b]
    effective = {**parent_encoding, **enc_a}
    if ("order" in effective or _contains_key(effective, DERIVED)
            or any(isinstance(effective.get(axis), dict) and effective[axis].get("stack") is not None
                   for axis in POSITION)
            or not _unfiltered_domain_rows(combined, effective)):
        return None
    candidates = [effective.get(axis, {}).get("field") for axis in POSITION
                  if isinstance(effective.get(axis), dict) and effective[axis].get("type") == "quantitative"
                  and isinstance(effective[axis].get("field"), str)]
    measure = next((f for f in ("value", "y", "x") if f in candidates), candidates[0] if candidates else None)
    if not measure:
        return None
    if not all(_json_number(row.get(measure)) for row in (*rows_a, *rows_b)):
        return None
    if all(row[measure] < 0 for row in rows_a) and all(row[measure] >= 0 for row in rows_b):
        neg_mark, pos_mark = mark_a, mark_b
    elif all(row[measure] >= 0 for row in rows_a) and all(row[measure] < 0 for row in rows_b):
        neg_mark, pos_mark = mark_b, mark_a
    else:
        return None

    datum = f"datum.{measure}" if JS_IDENTIFIER.fullmatch(measure) else f"datum[{serialize(measure)}]"
    merged = deepcopy(first)
    for key in diffs:
        merged["mark"][key] = {"expr": f"{datum} < 0 ? {_js_mark_literal(neg_mark[key])} : {_js_mark_literal(pos_mark[key])}"}
    cols = frozenset(rows_a[0].keys())
    can_inherit = False
    if (inherited_rows is not None and _projection(combined, inherited_rows)
            and all(row.keys() == cols for row in combined)
            and not mark_a.get("tooltip")):
        used = set()
        can_inherit = (_field_dependencies(effective, used, ignore_guide_value=True)
                       and _field_dependencies(merged["mark"], used) and used <= cols)
    if can_inherit:
        del merged["data"]
    else:
        merged["data"] = {"values": combined}
    return merged


def merge_value_label_layers(spec):
    """Merge adjacent decorative text layers that differ only by sign-driven placement."""
    meta = spec.get("usermeta", {})
    if meta.get("chartType") or spec.get("datasets"):
        return
    views = dict(_views(spec))
    if any(_opaque_view(view) for view in views.values()):
        return
    tables = [(table, views[table["path"].removesuffix("/data/values")])
              for table in meta.get("table_export", {}).get("tables", ())]
    pinned = {id(owner) for _, owner in tables}
    owners = _owner_map(spec)

    def walk(view, inherited_enc):
        enc = {**inherited_enc, **view.get("encoding", {})}
        children = view.get("layer")
        if not children:
            return False
        changed = False
        for child in children:
            changed |= walk(child, enc)
        if view.get("resolve") or len(children) < 2:
            return changed
        inherited = owners[id(view)]
        inherited_rows = _inline(inherited) if inherited is not None else None
        output = []
        i = 0
        while i < len(children):
            if (i + 1 < len(children)
                    and id(children[i]) not in pinned and id(children[i + 1]) not in pinned):
                merged = _merge_signed_text_pair(children[i], children[i + 1], enc, inherited_rows)
                if merged is not None:
                    output.append(merged)
                    changed = True
                    i += 2
                    continue
            output.append(children[i])
            i += 1
        if changed:
            view["layer"] = output
        return changed

    if walk(spec, {}):
        paths = {id(view): path for path, view in _views(spec)}
        for table, owner in tables:
            table["path"] = paths[id(owner)] + "/data/values"


def subset_zero_pie(spec):
    """Replace the generator's zero-sector filters with local drawing data."""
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


def _lexical_order(values):
    ascending = sorted(values, key=lambda name: name.encode("utf-16-be"))
    if values == ascending:
        return "ascending"
    if values == ascending[::-1]:
        return "descending"
    return None


def simplify_auxiliary_order(spec, pie):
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
