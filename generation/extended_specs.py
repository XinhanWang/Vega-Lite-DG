"""Compact grammar and display-only styling for native scientific tables."""

import math
from collections import Counter
from copy import deepcopy
from decimal import Decimal

from workflow.io import observation_key


def table_meta():
    return dict(table_export=dict(tables=[dict(id="data", path="/data/values")]))


def primary(spec):
    unit = spec.get("spec", spec)
    return (unit.get("layer") or [unit])[0]


def family(spec):
    if not isinstance(spec, dict):
        return
    if spec.get("usermeta", {}).get("chartType") in ("violin", "violin_grouped"):
        return "violin"
    if not isinstance(spec.get("spec", spec), dict):
        return
    unit = primary(spec)
    if not isinstance(unit, dict):
        return
    mark = unit.get("mark")
    if (
        isinstance(mark, dict)
        and mark.get("type") == "rule"
        and len(spec.get("layer", [])) >= 2
        and (unit.get("encoding", {}).get("y") or {}).get("field") == "low"
        and (unit.get("encoding", {}).get("y2") or {}).get("field") == "high"
        and (spec["layer"][1].get("encoding", {}).get("y") or {}).get("field") == "open"
        and (spec["layer"][1].get("encoding", {}).get("y2") or {}).get("field") == "close"
    ):
        return "candlestick"
    enc = unit.get("encoding") or {}
    if isinstance(mark, dict) and mark.get("type") == "area":
        if enc.get("y2", {}).get("field") == "baseline":
            return "area"
    if (
        isinstance(mark, dict)
        and mark.get("type") == "rect"
        and enc.get("color", {}).get("field") == "value"
        and enc["color"].get("type") == "quantitative"
    ):
        return "heatmap"
    if isinstance(mark, dict) and mark.get("type") == "point" and enc.get("size", {}).get("field") == "size":
        return "bubble"
    if (
        isinstance(mark, dict)
        and mark.get("type") == "bar"
        and any(enc.get(a, {}).get("field") == "bin_start" for a in "xy")
    ):
        return "histogram"


def project(spec):
    if family(spec) == "candlestick":
        from .candles import project_candles

        return project_candles(spec)
    if family(spec) == "violin":
        from .violins import project_violin

        return project_violin(spec)
    unit = primary(spec)
    result = {key: deepcopy(spec[key]) for key in ("title", "data") if key in spec}
    enc = deepcopy(unit["encoding"])
    for key, d in enc.items():
        if key == "size":
            d.pop("scale", None)
            if isinstance(d.get("legend"), dict):
                d["legend"].pop("values", None)
                if not d["legend"]:
                    del d["legend"]
        if key in ("x", "y") and family(spec) in ("heatmap", "bubble"):
            scale = d.get("scale", {})
            for attr in ("padding", "zero"):
                scale.pop(attr, None)
            if not scale:
                d.pop("scale", None)
            axis = d.get("axis", {})
            if "labelExpr" in axis:
                import json

                labels = json.loads(axis.pop("labelExpr").removesuffix("[datum.value]"))
                if "domain" in scale:
                    if family(spec) == "heatmap":
                        axis["values"] = [labels[i] for i in scale["domain"]]
                    else:
                        seen = {row[d["field"]] for row in result["data"]["values"]}
                        extra = {i: v for i, v in labels.items() if i not in seen and i != v}
                        if extra:
                            axis["labelExpr"] = json.dumps(extra, separators=(",", ":")) + "[datum.value]"
                if not axis:
                    d.pop("axis", None)
        if key == "color":
            d.pop("scale", None)
    result.update(mark=dict(type=unit["mark"]["type"]), encoding=enc, usermeta=table_meta())
    validate(result)
    return result


def validate(spec):
    if family(spec) == "candlestick":
        from .candles import validate_candles

        return validate_candles(spec)
    if family(spec) == "violin":
        from .violins import validate_rows

        validate_rows(spec["data"]["values"], grouped=spec["usermeta"]["chartType"] == "violin_grouped")
        if project(spec) != spec:
            raise ValueError("Noncanonical violin")
        return
    if spec.get("usermeta") != table_meta() or set(spec) - {"title", "data", "mark", "encoding", "usermeta"}:
        raise ValueError("Invalid Studio metadata or view")
    rows = spec["data"]["values"]
    enc = spec["encoding"]
    fields = [d["field"] for d in enc.values()]
    fields.extend(a for a in "xy" if a + "_id" in fields)
    if not rows or any(set(row) != set(fields) for row in rows):
        raise ValueError("Unexpected observation fields")
    if family(spec) == "heatmap":
        for a in "xy":
            if a + "2" in enc and any(r[a] >= r[a + "2"] for r in rows):
                raise ValueError("Invalid heatmap interval")
    if family(spec) == "bubble":
        if enc["size"]["type"] != "quantitative" or any(
            type(r["size"]) not in (int, float) or r["size"] <= 0 for r in rows
        ):
            raise ValueError("Expected positive absolute sizes")
    if family(spec) == "area":
        if enc["y"].get("stack", False) is not None or spec["mark"] != {"type": "area"}:
            raise ValueError("Expected explicit area bounds")
        if "order" in enc:
            upper = {}
            for row in rows:
                x = row[enc["x"]["field"]]
                if x in upper and upper[x] != row["baseline"]:
                    raise ValueError("Discontinuous area stack")
                upper[x] = row["y"]
    elif family(spec) == "histogram":
        b, v = "xy" if "x2" in enc else "yx"
        if enc[b].get("bin") != "binned" or enc[b + "2"] != {"field": "bin_end"}:
            raise ValueError("Expected materialized bin boundaries")
        if ("stack" in enc[v]) != ("color" in enc) or enc[v].get("stack") != (
            "zero" if "order" in enc else None
        ):
            raise ValueError("Incorrect histogram stacking")
        if spec["mark"] != {"type": "bar"} or any(r["bin_start"] >= r["bin_end"] for r in rows):
            raise ValueError("Invalid histogram intervals")


def drawing(target, cfg=None):
    from presentation import selected_font

    result = deepcopy(target)
    cfg = cfg or {}
    style = cfg.get("style", {})
    ink = style.get("text_color", "#293241")
    colors = style.get("series_colors", ["#3479a9", "#da7651", "#50a276", "#9873b7"])
    result["$schema"] = "https://vega.github.io/schema/vega-lite/v6.json"
    result.update(
        width=cfg.get("width", 480), height=cfg.get("height", 320), background=style.get("facecolor", "white")
    )
    result["config"] = dict(
        font=selected_font(cfg)["family"],
        view=dict(stroke=None, fill=style.get("axes_face", "white")),
        axis=dict(
            grid=style.get("grid_visible", True),
            gridColor=style.get("grid_color", "#ddd"),
            labelColor=ink,
            labelFontSize=max(10, style.get("tick_size", 11)),
            titleColor=ink,
        ),
        legend=dict(orient=cfg.get("legend_position", "right"), labelColor=ink, titleColor=ink),
        title=dict(color=ink, fontSize=style.get("title_size", 16)),
    )
    if style:
        font = selected_font(cfg)
        for role in ("axis", "legend", "header"):
            guide = result["config"].setdefault(role, {})
            for prefix in ("title", "label"):
                guide[prefix + "FontWeight"] = font["weight"]
                guide[prefix + "FontStyle"] = font["style"]
        for role in ("title", "text"):
            result["config"].setdefault(role, {}).update(fontWeight=font["weight"], fontStyle=font["style"])
    if family(target) != "violin":
        result["config"].pop("header", None)
    if family(target) == "violin":
        from .violins import style_violin

        style_violin(result, cfg, ink, colors)
        return result
    if family(target) == "candlestick":
        from .candles import style_candles

        style_candles(result, cfg, colors)
        return result
    enc, mark = result["encoding"], result["mark"]
    if family(target) in ("heatmap", "bubble"):
        decorate_grid(result, cfg, family(target) == "bubble", ink, colors)
        return result
    if "color" in enc:
        enc["color"]["scale"] = dict(range=colors)
    else:
        mark["color"] = colors[0]
    mark["fillOpacity"] = 0.46 if "color" in enc and "order" not in enc else cfg.get("opacity", 0.8)
    if family(target) == "area":
        mark["line"] = cfg.get("outline", True)
    else:
        mark.update(binSpacing=0, stroke=ink if cfg.get("outline") else None, strokeWidth=0.6)
        if cfg.get("show_values"):
            b, v = "xy" if "x2" in enc else "yx"
            label = dict(type="text", color=ink, fontSize=10)
            label.update(dict(dy=-7) if v == "y" else dict(dx=5, align="left"))
            text = dict(field="value", type="quantitative", format=enc[v].get("axis", {}).get("format", "~g"))
            if "order" in enc:
                label.update(dx=0, dy=0, align="center")
            elif "color" in enc:
                label.pop("color")
            result["layer"] = [
                dict(mark=result.pop("mark"), encoding=result.pop("encoding")),
                dict(mark=label),
            ]
            histogram_labels(result, text)
    return result


def interval_position(axis, start, end):
    # These flat layers share the primary view's linear x and y scales.
    return dict(value=dict(expr=f"scale('{axis}', (datum.{start} + datum.{end}) / 2)"))


def histogram_labels(spec, text):
    bars, labels = spec["layer"]
    enc = bars["encoding"]
    b, v = "xy" if "x2" in enc else "yx"
    positions = {
        b: interval_position(b, "bin_start", "bin_end"),
        v: deepcopy(enc[v]),
        "text": text,
    }
    if "order" in enc:
        # A text mark cannot read the stack computed by its sibling bar layer.
        # Keep only the visible labels and their coordinates in a local table.
        totals = Counter()
        points = []
        rows = spec["data"]["values"]
        for row in sorted(rows, key=lambda r: (r["bin_start"], r["bin_end"], r["stack_order"])):
            start, end, value = row["bin_start"], row["bin_end"], row["value"]
            if value <= 0:
                continue
            low = totals[start, end]
            totals[start, end] += Decimal(str(value))
            mid = (Decimal(str(start)) + Decimal(str(end))) / 2
            points.append(dict(mid=float(mid), center=float((low + totals[start, end]) / 2), value=value))
        positions[b] = dict(field="mid", type="quantitative", title=enc[b].get("title"))
        positions[v].update(field="center", stack=None)
        labels["data"] = dict(values=points)
    elif "color" in enc:
        positions["color"] = enc["color"]
    labels["encoding"] = positions


def grid_labels(spec, bubble, show):
    marks, labels = spec["layer"]
    enc = marks["encoding"]
    if bubble:
        text = dict(field="size", type="quantitative", format="~g")
    else:
        text = dict(field="value", type="quantitative", format=".4~g")
        if not show:
            # Structural gaps have no row. Only explicit nulls receive an NA label.
            missing = [r for r in spec["data"]["values"] if r["value"] is None]
            fields = {enc[a]["field"] for a in ("x", "x2", "y", "y2") if a in enc}
            labels["data"] = dict(values=[{k: v for k, v in r.items() if k in fields} for r in missing])
            text = dict(value="NA")
        elif any(r["value"] is None for r in spec["data"]["values"]):
            text["condition"] = dict(test="!isValid(datum.value)", value="NA")
    positions = dict(text=text)
    for a in "xy":
        if a + "2" in enc:
            positions[a] = interval_position(a, a, a + "2")
        elif a in enc:
            positions[a] = enc[a]
    labels["encoding"] = positions


def upgrade_label_layer(spec, kind):
    """Rebuild only the known label transforms in archived generator output."""
    if len(spec.get("layer", [])) != 2:
        return
    labels = spec["layer"][1]
    transforms = labels.get("transform", [])
    if not transforms or "data" in labels:
        return
    enc = spec["layer"][0]["encoding"]
    text = labels.get("encoding", {}).get("text", {})
    if kind == "histogram" and text.get("field") == "value":
        expected = [{"calculate": "(datum.bin_start + datum.bin_end)/2", "as": "mid"}]
        if "order" in enc:
            expected.extend(
                [
                    {
                        "stack": "value",
                        "groupby": ["bin_start", "bin_end"],
                        "sort": [{"field": "stack_order", "order": "ascending"}],
                        "as": ["lo", "hi"],
                    },
                    {"calculate": "(datum.lo+datum.hi)/2", "as": "center"},
                    {"filter": "datum.value > 0"},
                ]
            )
        if transforms == expected:
            del labels["transform"]
            histogram_labels(spec, text)
    elif kind == "heatmap" and text.get("field") in ("value", "label"):
        show = {"filter": "!isValid(datum.value)"} not in transforms
        expected = [{"filter": "isValid(datum.value)"}]
        if text["field"] == "label":
            expected = [
                {"calculate": "isValid(datum.value) ? format(datum.value, '.4~g') : 'NA'", "as": "label"}
            ]
            if not show:
                expected.append({"filter": "!isValid(datum.value)"})
        expected.extend(
            {"calculate": f"(datum.{a}+datum.{a}2)/2", "as": a + "_mid"} for a in "xy" if a + "2" in enc
        )
        if transforms == expected:
            del labels["transform"]
            grid_labels(spec, False, show)


def audit(kind, rows, observations, texts, spec):
    if kind.startswith("candlestick"):
        from .candles import audit_candles

        return audit_candles(rows, observations, spec)
    if kind.startswith("bubble"):
        size = primary(spec)["encoding"]["size"]
        references = (size.get("legend") or {}).get("values", [])
        visible = {t["text"] for t in texts if t["role"] == "legend-label" and t["drawable"]}
        calibrated = references and all(format(v, "g") in visible for v in references)
        labels = {(tuple(t["anchor"]), t["text"]) for t in texts if t["role"] == "mark" and t["drawable"]}
        domain = size["scale"]["domain"]
        area = size["scale"]["range"]
        for item in observations:
            if item["mark_type"] != "symbol":
                continue
            value = item["datum"]["size"]
            if not calibrated and (tuple(item["anchor"]), str(value)) not in labels:
                return ["Missing numeric size reference or centered size label"]
            expected = value * area[1] / domain[1]
            if not math.isclose(item["style"]["size"], expected):
                return ["Bubble area differs from the calibrated scale"]
    if kind.startswith("violin"):
        for row in rows:
            if "value" not in row and not any(
                all(e["datum"].get(k) == v for k, v in row.items())
                for e in observations
                if e["mark_type"] != "area"
            ):
                return ["Missing violin statistics"]
        rows = [r for r in rows if "value" in r]
    mark = {"violin": "area", "area": "area", "histogram": "rect", "heatmap": "rect", "bubble": "symbol"}[
        kind.split("_")[0]
    ]
    if mark == "rect" and kind.startswith("heatmap"):
        missing = [r for r in rows if r["value"] is None]
        markers = [t for t in texts if t["role"] == "mark" and t["text"] == "NA" and t["drawable"]]
        if len(markers) != 2 * len(missing):
            return ["Missing cell labels do not match explicit nulls"]
        rows = [r for r in rows if r["value"] is not None]
    fields = set().union(*rows)
    actual = Counter(
        observation_key({k: v for k, v in item["datum"].items() if k in fields})
        for item in observations
        if item["mark_type"] == mark
    )
    return [] if actual == Counter(map(observation_key, rows)) else ["Scientific mark coverage mismatch"]


def decorate_grid(result, cfg, bubble, ink, colors):
    import json

    enc, mark = result["encoding"], result["mark"]
    rows = result["data"]["values"]
    for a in "xy":
        if a not in enc:
            continue
        d = enc[a]
        if d["field"] == a + "_id":
            labels = {row[a + "_id"]: row[a] for row in rows}
            axis = d.setdefault("axis", {})
            if "values" in axis:
                labels.update(zip(d["scale"]["domain"], axis.pop("values")))
            if "labelExpr" in axis:
                labels.update(json.loads(axis["labelExpr"].split("[datum.value]")[0]))
            axis["labelExpr"] = json.dumps(labels, separators=(",", ":")) + "[datum.value]"
        if d["type"] == "quantitative":
            d.setdefault("scale", {})["zero"] = False
            if bubble:
                d["scale"]["padding"] = 23
    if "color" in enc:
        enc["color"]["scale"] = (
            dict(range=colors)
            if enc["color"]["type"] == "nominal"
            else dict(scheme=cfg.get("scheme", "viridis"))
        )
    if bubble:
        if "color" not in enc:
            mark["color"] = colors[0]
        mark.update(filled=True, shape="circle", opacity=0.89, stroke=ink, strokeWidth=0.55)
        percent = "format" in (enc["size"].get("legend") or {})
        maximum = max(r["size"] for r in rows)
        limit = max(1 if percent else 100, maximum)
        enc["size"]["scale"] = dict(type="linear", domain=[0, limit], range=[0, 1444])
        if enc["size"].get("legend", {}) is not None:
            enc["size"].setdefault("legend", {})["values"] = [
                limit * p / 100 if limit != 100 else p for p in (10, 40, 90)
            ]
        if "x" not in enc:
            result.update(width=90, height=460)
        if "y" not in enc:
            result.update(height=90)
    elif cfg.get("outline"):
        mark.update(stroke=result["background"], strokeWidth=1)
    show = cfg.get("show_values", bubble and enc["size"].get("legend", {}) is None)
    missing = not bubble and any(row["value"] is None for row in rows)
    if not show and not missing:
        return
    text = dict(type="text", fontSize=11, color="white")
    result["layer"] = [
        dict(mark=result.pop("mark"), encoding=result.pop("encoding")),
        dict(layer=[dict(mark=dict(text, stroke="#242633", strokeWidth=2.5)), dict(mark=text)]),
    ]
    grid_labels(result, bubble, show)
