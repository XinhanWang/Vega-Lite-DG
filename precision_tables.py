"""Recover scientific table semantics from the generated Precision drawing."""
from __future__ import annotations

from generation import extended_specs

from collections import defaultdict
from copy import deepcopy
import re

from drawing_simplify import (_bound_fields, _guide_labels, _inline, _json_number,
                              _opaque_view, _same, _scope, _scoped_fields, _view_fields, _views)
from generation.controls import KINDS
from precision_native import PRIMARY_LAYER, _series_encoding, native_binding, native_category_order
from table_metadata import table_metadata
from workflow.io import serialize

SERIES = re.compile(r"s(\d{3,})")
CATEGORY = re.compile(r"c(\d{4,})")


def _drawing(spec):
    """Recognize the generator's named layers and indexed observation table."""
    meta = spec.get("usermeta", {})
    if {"chartType", "extensionRender", "presentation", "vsr_adapter_version"} & meta.keys():
        return None
    rows = (spec.get("data") or {}).get("values")
    layers = spec.get("layer")
    if not rows or not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows) or not layers:
        return None
    tables = meta.get("table_export", {}).get("tables", ())
    ids = {table["id"] for table in tables if table["path"] == "/data/values"}
    if ("box_plot_summaries" in ids and {"q1", "median", "q3"} <= rows[0].keys()
            and any(layer.get("name") == "boxes" for layer in layers)):
        return "boxplot", rows, spec.get("encoding", {})
    if "data" not in ids:
        return None
    enc = spec.get("encoding")
    if isinstance(enc, dict) and enc.get("theta", {}).get("field") == "value" and any(
            unit.get("name") == "sectors" and unit.get("mark", {}).get("type") == "arc"
            for _, _, unit in _scope(spec)):
        return "pie", rows, enc
    primary = next((layer for layer in layers if PRIMARY_LAYER.fullmatch(layer.get("name", ""))), None)
    if primary is None:
        return None
    if not all("series_id" in row or "series" in row for row in rows):
        indices = {layer["name"].rsplit("_", 1)[1] for layer in layers if PRIMARY_LAYER.fullmatch(layer.get("name", ""))}
        if len(indices) != 1:
            return None
    family = primary["name"].split("_", 1)[0]
    fields = {"category", "value"} if family == "bars" else {"x", "y"}
    if not all(fields <= row.keys() for row in rows):
        return None
    return family, rows, enc if enc is not None else primary.get("encoding", {})


def _matches_category_labels(labels, guide):
    displayed = _guide_labels(guide)
    if displayed.keys() != labels.keys():
        return False
    for position, label in labels.items():
        rendered = displayed[position]
        if rendered == label:
            continue
        # Display-only wrapping splits words or CJK text into multiple lines.
        if (not isinstance(rendered, list) or not all(isinstance(line, str) for line in rendered)
                or label not in (" ".join(rendered), "".join(rendered))):
            return False
    return True


def _category_positions(rows, encoding, family):
    if family == "line":
        return {row["x"]: int(row["plot_x"]) for row in rows
                if isinstance(row["x"], str) and _json_number(row.get("plot_x"))
                and row["plot_x"] == int(row["plot_x"])}
    if family != "bars":
        return {}
    labels = {row["category"] for row in rows}
    for axis in ("x", "y"):
        lookup = _guide_labels(encoding.get(axis, {}).get("axis"))
        positions = {}
        for key, label in lookup.items():
            if not re.fullmatch(r"0|[1-9]\d*", key):
                break
            if isinstance(label, str):
                choices = [label]
            elif isinstance(label, list) and all(isinstance(line, str) for line in label):
                choices = [" ".join(label), "".join(label)]
            else:
                break
            matching = labels.intersection(choices)
            if len(matching) == 1:
                positions[matching.pop()] = int(key)
        if positions.keys() == labels and len(set(positions.values())) == len(lookup) == len(labels):
            return positions
    return {}


def _bar_kind(rows, encoding):
    endpoints = {"value_lower", "value_upper"}
    stacked = all(endpoints <= row.keys() for row in rows)
    if not stacked and any(endpoints & row.keys() for row in rows):
        return None
    axes = ("x", "y")
    value_axes = [axis for axis in axes if encoding.get(axis + "2", {}).get("field") == "value"]
    if not stacked and len(value_axes) == 1:
        category = "y" if value_axes[0] == "x" else "x"
    else:
        labels = {}
        for row in rows:
            match = CATEGORY.fullmatch(str(row["category_id"]))
            if not match:
                return None
            label = row["category"]
            position = str(int(match[1]))
            if labels.setdefault(position, label) != label:
                return None
        candidates = [axis for axis in axes
                      if _matches_category_labels(labels, encoding.get(axis, {}).get("axis"))]
        if len(candidates) != 1:
            return None
        category = candidates[0]
    direction = "barh" if category == "y" else "barv"
    multiple = len({row["series_id"] for row in rows}) > 1
    return direction + ("_stack" if stacked else "_n" if multiple else "_1")


def _pie_format(spec, encoding):
    from precision import PERCENT_SPECIFIER
    from statistical import _pie_percent_format

    if fmt := _pie_percent_format(encoding["theta"]):
        return fmt
    for _, enc, unit in _scope(spec):
        tooltip = enc.get("tooltip")
        if unit.get("name") == "sectors" and isinstance(tooltip, dict) and tooltip.get("field") == "value":
            fmt = tooltip.get("format")
            if tooltip.get("formatType", "number") == "number" and isinstance(fmt, str) and PERCENT_SPECIFIER.fullmatch(fmt):
                return fmt
    return None


def _semantic(family, rows, encoding, saved, spec):
    """Fill only semantics that can be read from the drawing or encoded rows."""
    semantic = dict(saved)
    kind = semantic.get("kind")
    if family == "pie":
        fmt = _pie_format(spec, encoding)
        options = dict(semantic.get("options", {}))
        options.setdefault("value_mode", "percent" if fmt or "percent_format" in options else "absolute")
        if fmt:
            options.setdefault("percent_format", fmt)
        semantic.update(kind="pie", options=options)
    elif family == "boxplot":
        options = dict(semantic.get("options", {}))
        if encoding.get("y", {}).get("field") == "category":
            options.setdefault("orientation", "horizontal")
        elif encoding.get("x", {}).get("field") == "category":
            options.setdefault("orientation", "vertical")
        if "orientation" in options:
            semantic.update(kind="boxplot", options=options)
    elif family in ("line", "scatter"):
        multiple = len({row["series_id"] for row in rows}) > 1
        semantic.setdefault("kind", f"{family}_{'n' if multiple else '1'}")
        if family == "line":
            for axis in ("x", "y"):
                data = [row.get(axis) for row in rows]
                if all(isinstance(value, str) for value in data):
                    semantic.setdefault(axis + "_mode", "categorical")
                elif all(type(value) in (int, float) for value in data):
                    semantic.setdefault(axis + "_mode", "numeric")
    elif family == "bars" and not kind:
        if inferred := _bar_kind(rows, encoding):
            semantic["kind"] = inferred
    return semantic


def _reconstruct_rows(family, rows, encoding, spec=None):
    color = encoding.get("color", {})
    labels = _guide_labels(color.get("legend"))
    names = {}
    if spec is not None and any("series_id" not in row for row in rows):
        for owner, enc, unit in _scope(spec):
            match = PRIMARY_LAYER.fullmatch(unit.get("name", ""))
            if match:
                index = int(unit["name"].rsplit("_", 1)[1])
                local_color = enc.get("color", {})
                if owner is not None and owner is not spec and local_color.get("field") == "series":
                    members = {row["series"] for row in (_inline(owner) or []) if "series" in row}
                    if len(members) == 1:
                        names[members.pop()] = index
        if not names:
            names = {name: i for i, name in enumerate(dict.fromkeys(row.get("series") for row in rows))}
        else:
            missing = dict.fromkeys(row.get("series") for row in rows if row.get("series") not in names)
            occupied = set(names.values())
            remaining = (i for i in range(len(names) + len(missing)) if i not in occupied)
            names.update(zip(missing, remaining))
    positions = _category_positions(rows, encoding, family) if any("category_id" not in row for row in rows) else {}
    paths = defaultdict(int)
    reconstructed = []
    for row in rows:
        fields = {}
        name = row.get("series")
        key = row.get("series_id")
        if key is None:
            key = f"s{names.get(name, 0):03d}"
            fields["series_id"] = key
        series = SERIES.fullmatch(key)
        if series:
            fields["series_index"] = int(series[1])
        if isinstance(label := labels.get(key, name), str):
            fields["series_name"] = label
        category = row.get("category_id")
        label = row.get("category", row.get("x"))
        if category is None and label in positions:
            category = fields["category_id"] = f"c{positions[label]:04d}"
        if family == "bars":
            match = CATEGORY.fullmatch(str(category))
            if match:
                position = int(match[1])
                fields.update(category_position=position, category_index=position,
                              plot_category=row.get("category_position", position))
        else:
            for axis in ("x", "y"):
                if type(row.get(axis)) in (int, float):
                    fields["plot_" + axis] = row[axis]
            if isinstance(row.get("x"), str):
                fields["category"] = row["x"]
            if family == "line":
                fields["point_index"] = paths[key]
                paths[key] += 1
        reconstructed.append(fields)
    return reconstructed


def _restore_native(spec, kind, encoding):
    """Provide the Compact table projector with ordering aliases in memory."""
    rows = spec["data"]["values"]
    meta = spec["usermeta"]
    meta = {**meta, "semantic": {**meta.get("semantic", {}), "kind": kind}}
    bar = kind.startswith("bar")
    line = kind.startswith("line")
    category = next((axis for axis in ("x", "y") if encoding[axis]["type"] == "nominal"), None)
    # The drawing sort is expressed in source coordinate order. Nominal Y
    # starts at the top, whereas the geometric table projector starts at zero.
    category_field = encoding[category]["field"] if category else None
    positions = {key: i for i, key in enumerate(native_category_order(encoding[category], rows))} if category else {}
    source_encoding = deepcopy(encoding)
    if category == "y":
        source_encoding["y"]["scale"]["reverse"] = not encoding["y"]["scale"].get("reverse", False)
    if line and category:
        meta = {**meta, "semantic": {**meta["semantic"], category + "_mode": "categorical"}}
    names = list(dict.fromkeys(row.get("series") for row in rows))
    stack = encoding.get("order", {})
    if kind.endswith("_stack") and stack.get("field") == "series":
        names.sort(key=lambda name: name.encode("utf-16-be"), reverse=stack.get("sort") == "descending")
    order = {name: i for i, name in enumerate(names)}
    offset = encoding.get((category or "") + "Offset")
    if offset:
        slots = offset["scale"]["domain"]
        if encoding[category]["scale"].get("reverse"):
            slots = slots[::-1]
        slots = {name: i for i, name in enumerate(slots)}
    paths = defaultdict(int)
    totals = defaultdict(float)
    result = []
    for row in rows:
        name = row.get("series")
        index = row.get("stack_order", order[name])
        restored = {**row, "series_id": f"s{index:03d}", "series_index": index, "series_name": name}
        position = positions[row[category_field]] if category_field else None
        if bar:
            restored.update(category_id=f"c{position:04d}", category_index=position,
                            category_position=position, plot_category=position)
            if offset:
                restored["plot_category"] += slots[name] / len(slots)
            if "lower" in row:
                restored.update(error_lower=row["lower"], error_upper=row["upper"])
        else:
            for axis in ("x", "y"):
                restored["plot_" + axis] = position if axis == category else row[axis]
            if category == "x":
                restored.update(category_id=f"c{position:04d}", category=row["x"])
            if line:
                restored["point_index"] = row.get("path_order", paths[name])
                paths[name] += 1
        result.append(restored)
    if kind.endswith("_stack"):
        for row in sorted(result, key=lambda item: (item["category_index"], item["series_index"])):
            key = (row["category_index"], row["value"] < 0)
            start = totals[key]
            end = totals[key] = start + row["value"]
            row.update(value_lower=start, value_upper=end)
    return {**spec, "encoding": source_encoding, "data": {"values": result}, "usermeta": meta}


def restore_table_input(spec):
    """Give the existing Compact normalizer the columns and hints it consumes."""
    if extended_specs.family(spec):
        return spec
    if binding := native_binding(spec):
        return _restore_native(spec, *binding)
    drawing = _drawing(spec)
    if drawing is None:
        return spec
    family, rows, encoding = drawing
    meta = spec["usermeta"]
    saved = meta.get("semantic", {})
    if family in {"pie", "boxplot"}:
        reconstructed = rows
    else:
        pairs = zip(rows, _reconstruct_rows(family, rows, encoding, spec), strict=True)
        reconstructed = [{**row, **{k: aliases[k] for k in aliases if k not in row}}
                         if aliases.keys() - row.keys() else row for row, aliases in pairs]
    semantic = _semantic(family, reconstructed, encoding, saved, spec)
    if "kind" not in semantic:
        return spec
    if semantic == saved and all(a is b for a, b in zip(rows, reconstructed, strict=True)):
        return spec
    return {**spec, "usermeta": {**meta, "semantic": semantic},
            "data": {**spec["data"], "values": reconstructed}}


def standardize_table_hints(spec):
    """Use drawing encodings for semantics that can be recovered losslessly."""
    meta = spec.get("usermeta", {})
    saved = meta.get("semantic")
    if not saved:
        return
    if native_binding(spec):
        del meta["semantic"]
        inferred = native_binding(spec)
        if inferred is None or inferred[0] != saved.get("kind"):
            meta["semantic"] = saved
        return
    drawing = _drawing(spec)
    if drawing and drawing[0] == "pie" and set(saved) == {"options"}:
        from precision import PERCENT_SPECIFIER

        fmt = saved["options"].get("percent_format")
        if isinstance(fmt, str) and PERCENT_SPECIFIER.fullmatch(fmt):
            for _, enc, unit in _scope(spec):
                if unit.get("name") == "sectors" and "tooltip" not in enc:
                    unit.setdefault("encoding", {})["tooltip"] = {
                        "field": "value", "type": "quantitative", "format": fmt}
                    del meta["semantic"]
                    break


def _root_render_fields(spec):
    # The scientific root table does not own encodings using separate data.
    common = _view_fields(view for _, view in _views(spec))
    if common is None:
        return None
    fields = _scoped_fields((scope for scope in _scope(spec) if scope[0] is spec), common)
    return None if fields is None else fields.get(id(spec), common)


def _trim_rows(candidate, family, rows, encoding):
    if (candidate["data"].keys() != {"values"} or candidate.get("datasets")
            or any(_opaque_view(view) for _, view in _views(candidate))):
        return
    fields = _root_render_fields(candidate)
    if fields is None:
        return
    # Reconstructible columns must match in every row. Tie breakers may also
    # be removed when Compact normalization proves the output order is identical.
    aliases = _reconstruct_rows(family, rows, encoding, candidate)
    columns = set.intersection(*(set(row) & set(backup) for row, backup in zip(rows, aliases, strict=True)))
    columns = {key for key in columns if all(_same(row[key], backup[key])
                for row, backup in zip(rows, aliases, strict=True))}
    columns.add("row_index")
    if family == "line":
        columns.discard("point_index")
    else:
        columns.add("point_index")
    if encoding.get("color", {}).get("legend") in (None, False):
        columns.add("series_name")
    columns -= fields
    candidate["data"]["values"] = [{k: v for k, v in row.items() if k not in columns} for row in rows]


def _compact_projection(spec):
    """Return the serialized table contract when a drawing can be projected."""
    from compact import normalize

    try:
        return serialize(normalize(spec))
    except (ValueError, TypeError, KeyError):
        return None


def trim_table_input(spec):
    """Omit only table hints and aliases that reproduce the original Compact projection."""
    drawing = _drawing(spec)
    if drawing is None:
        return spec
    family, rows, encoding = drawing
    semantic = spec["usermeta"].get("semantic", {})
    if "kind" not in semantic:
        return spec

    expected = _compact_projection(spec)
    if expected is None:
        return spec
    result = {**spec, "usermeta": deepcopy(spec["usermeta"]), "data": dict(spec["data"])}
    meta = result["usermeta"]
    lean = {}
    if family == "pie":
        from precision import PERCENT_FORMAT
        options = semantic.get("options", {})
        if options.get("value_mode") == "percent" and not _pie_format(spec, encoding):
            lean["options"] = {"percent_format": options.get("percent_format", PERCENT_FORMAT)}
    if lean:
        meta["semantic"] = lean
    else:
        meta.pop("semantic")
    if _compact_projection(result) != expected:
        meta["semantic"] = semantic

    for axis in ("x_title", "y_title"):
        labels = meta.get("semantic_labels", {})
        if axis in labels:
            previous = dict(labels)
            labels.pop(axis)
            if not labels:
                meta.pop("semantic_labels")
            if _compact_projection(result) != expected:
                meta["semantic_labels"] = previous

    if family not in {"pie", "boxplot"}:
        _trim_rows(result, family, rows, encoding)
        if _compact_projection(result) != expected:
            result["data"]["values"] = rows
    return result


def _replace_series(spec, rows, encoding):
    keys = list(dict.fromkeys(row.get("series_id") for row in rows))
    if not keys or not all(isinstance(key, str) and SERIES.fullmatch(key) for key in keys):
        return
    guide = encoding.get("color", {}).get("legend")
    hidden = guide in (None, False)
    names = _guide_labels(guide)
    if hidden:
        names = {key: f"Series {i + 1}" for i, key in enumerate(keys)}
    else:
        names = {row["series_id"]: row.get("series_name", names.get(row["series_id"])) for row in rows}
    if not all(isinstance(name, str) for name in names.values()) or len(set(names.values())) != len(keys):
        return
    if any(("series" in row and row["series"] != names[row["series_id"]])
           or (not hidden and row.get("series_name", names[row["series_id"]]) != names[row["series_id"]])
           for row in rows):
        return
    views = [view for _, view in _views(spec)]
    units = list(_scope(spec))
    for view in views:
        enc = view.get("encoding", {})
        for channel in ("color", "detail"):
            binding = enc.get(channel)
            if not isinstance(binding, dict) or binding.get("field") != "series_id":
                continue
            owners = [owner for owner, effective, _ in units if effective.get(channel) is binding]
            members = {row.get("series_id") for owner in owners if owner is not None for row in (_inline(owner) or ())}
            fixed = next(iter(members)) if len(members) == 1 and members <= names.keys() else None
            if channel == "color":
                if not _series_encoding(binding, names, fixed):
                    return
            elif fixed and binding == {"field": "series_id", "type": "nominal"}:
                del enc[channel]
    live = _bound_fields(views, list(_scope(spec)))
    if live is None or any("series_id" in fields for fields in live.values()):
        return
    for view in views:
        for row in _inline(view) or ():
            if "series_id" not in row:
                continue
            key = row.pop("series_id")
            row.pop("series_name", None)
            if (view is spec and len(keys) > 1 or "series" in live.get(id(view), ())) and key in names:
                row["series"] = names[key]
    return True


def _replace_path_order(spec):
    units = list(_scope(spec))
    uses = {}
    for owner, enc, _ in units:
        order = enc.get("order")
        if order == {"field": "point_index", "type": "quantitative", "sort": "ascending"}:
            uses.setdefault(id(order), (order, []))[1].append((owner, enc))
    for order, scopes in uses.values():
        for axis in ("x", "y"):
            replacements = set()
            for owner, enc in scopes:
                rows = _inline(owner) or []
                field = enc.get(axis, {}).get("field")
                if not rows or not all(_json_number(row.get(field)) and _json_number(row.get("point_index"))
                                       for row in rows):
                    break
                points = sorted(rows, key=lambda row: row["point_index"])
                coordinates = [row[field] for row in points]
                if all(a < b for a, b in zip(coordinates, coordinates[1:])):
                    replacements.add((field, "ascending"))
                elif all(a > b for a, b in zip(coordinates, coordinates[1:])):
                    replacements.add((field, "descending"))
                else:
                    break
            else:
                if len(replacements) == 1:
                    order["field"], order["sort"] = replacements.pop()
                    break


def reduce_native_identities(spec):
    """Use semantic names and qualify row/coordinate aliases against table export."""
    drawing = _drawing(spec)
    if drawing is None or drawing[0] not in {"bars", "line", "scatter"}:
        return spec
    if spec["usermeta"]["table_export"]["tables"] != [{"id": "data", "path": "/data/values"}]:
        return spec
    if spec.get("datasets") or any(_opaque_view(view) for _, view in _views(spec)):
        return spec

    expected = _compact_projection(spec)
    if expected is None:
        return spec
    family, _, _ = drawing
    candidate = deepcopy(spec)
    _, rows, encoding = _drawing(candidate)
    if _replace_series(candidate, rows, encoding) and _compact_projection(candidate) == expected:
        spec = candidate

    candidate = deepcopy(spec)
    _, rows, encoding = _drawing(candidate)
    if family == "line":
        _replace_path_order(candidate)
    views = [view for _, view in _views(candidate)]
    # datum.value in a guide is its tick or legend entry.
    live = _bound_fields(views, _scope(candidate), guide_values_are_local=True)
    if live is None:
        return spec
    columns = {"row_id", "series_index", "point_index"}
    positions = _category_positions(rows, encoding, family)
    if positions and all((label := row.get("category", row.get("x"))) in positions
                         and row.get("category_id") == f"c{positions[label]:04d}" for row in rows):
        columns.add("category_id")
    for view in views:
        records = _inline(view) or []
        fields = live.get(id(view), ())
        unused = columns - set(fields)
        alias = "y" if view is candidate else "plot_y"
        if family == "line" and "value" not in fields and all(
                "value" in row and alias in row and _same(row["value"], row[alias]) for row in records):
            unused.add("value")
        for row in records:
            for key in unused:
                row.pop(key, None)
    if isinstance(description := candidate.get("description"), str) and description.startswith("VSR-inspired "):
        candidate.pop("description")
    return candidate if _compact_projection(candidate) == expected else spec


def table_owner(spec, pointer):
    """Resolve the view that owns an indexed inline table."""
    owner = spec
    for part in pointer.removesuffix("/data/values").split("/")[1:]:
        key = part.replace("~1", "/").replace("~0", "~")
        owner = owner[int(key)] if isinstance(owner, list) else owner[key]
    return owner


def training_metadata(spec, meta, *, legacy=False, legacy_calendar=False, include_render=False):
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
            {**{key: table[key] for key in ("id", "path") if key in table}, **table} for table in tables["tables"]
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


def protected_observations(spec, training_meta, kind):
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
