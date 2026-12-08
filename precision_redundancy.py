"""Elide duplicate drawing bindings with explicit Vega-Lite scope checks."""

from drawing_simplify import _field_dependencies, _inline, _json_number, _opaque_view, _same, _scope, _views

POSITIONS = ("x", "y")
DERIVED_FIELDS = {"aggregate", "bin", "timeUnit", "condition"}
LEGEND_STYLE = ("labelExpr", "symbolType", "symbolDash", "symbolStrokeWidth", "symbolSize",
                "labelFontSize", "labelColor", "labelLimit", "labelOverlap",
                "titleLimit", "titleFont", "symbolLimit")


def _contains_key(value, names):
    if isinstance(value, dict):
        return bool(names & value.keys()) or any(_contains_key(item, names) for item in value.values())
    return isinstance(value, list) and any(_contains_key(item, names) for item in value)


def _bound_fields(spec, views, units, *, ignore_guide_value=False):
    global_fields = set()
    for view in views:
        props = {key: value for key, value in view.items()
                 if key not in {"data", "layer", "encoding", "usermeta"}}
        if not _field_dependencies(props, global_fields, ignore_guide_value=ignore_guide_value):
            return None
    by_owner = {}
    for owner, encoding, _ in units:
        used = by_owner.setdefault(id(owner), set(global_fields))
        if not _field_dependencies(encoding, used, ignore_guide_value=ignore_guide_value):
            return None
    return by_owner


def _mark_type(unit):
    mark = unit.get("mark")
    return mark.get("type") if isinstance(mark, dict) else mark


def _unstacked_item(encoding, unit):
    mark = _mark_type(unit)
    if mark not in ("bar", "point") or _contains_key(encoding, DERIVED_FIELDS):
        return False
    if mark == "point":
        return all(not isinstance(encoding.get(axis), dict) or encoding[axis].get("stack") is None
                   for axis in POSITIONS)
    return all(isinstance(encoding.get(axis), dict) and "stack" in encoding[axis]
               and encoding[axis]["stack"] is None and axis + "2" in encoding for axis in POSITIONS)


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
    for axis in POSITIONS:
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
        live = _bound_fields(spec, views, units)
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
        for axis in POSITIONS:
            start, end = "h" + axis, "h" + axis + "2"
            if (enc.get(axis, {}).get("field") != start or enc.get(axis + "2") != {"field": end}
                    or not all(start in row and end in row and _same(row[start], row[end]) for row in rows)):
                continue
            secondary = enc.pop(axis + "2")
            used = _bound_fields(spec, views, _scope(spec))
            if used is None or end in used.get(id(view), ()):
                enc[axis + "2"] = secondary
                continue
            for row in rows:
                del row[end]


def _axis_bindings(units, channel):
    bindings = {}
    for _, encoding, _ in units:
        if channel not in encoding:
            continue
        definition = encoding[channel]
        if (not isinstance(definition, dict) or "field" not in definition
                or DERIVED_FIELDS & definition.keys()):
            return []
        bindings[id(definition)] = definition
    return list(bindings.values())


def _remove_axis_titles(views):
    for view in views:
        for channel in POSITIONS:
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
        if all(not set(POSITIONS) & enc.keys() for _, enc, _ in units):
            config = spec.get("config", {})
            config.pop("axis", None)
            if "view" in spec and _same(config.get("view"), spec["view"]):
                config.pop("view", None)
            if not config:
                spec.pop("config", None)
        return True

    tables = spec.get("usermeta", {}).get("table_export", {}).get("tables")
    if (kind != "boxplot" and tables == [{"id": "data", "path": "/data/values"}]
            and not any(_contains_key(view.get(key), {"tooltip"})
                        for view in views for key in ("config", "encoding", "mark"))):
        live = _bound_fields(spec, views, units)
        if live is not None:
            if _remove_item_detail(views, units):
                units = list(_scope(spec))
                live = _bound_fields(spec, views, units)
                for view in views:
                    rows = _inline(view)
                    if rows and "row_id" not in live.get(id(view), ()):
                        for row in rows:
                            row.pop("row_id", None)
            if kind.startswith(("line", "scatter")):
                _prefer_observed_positions(spec, views, units)
            elif kind.startswith("bar"):
                _trim_hatch_endpoints(spec, views)
    _remove_axis_titles(views)
    for channel in POSITIONS:
        _share_position_guides(_axis_bindings(units, channel))
    _share_legend_style(units)
    return True
