"""KDE contours and the Studio violin facet/statistics grammar."""

import json
from copy import deepcopy

import numpy as np

from precision import PERCENT_FORMAT, percentage_fraction, quantize

from .distributions import observations
from .extended_controls import VIOLIN_STAT_WEIGHTS
from .summaries import tukey_summary

FIELDS = ("lower", "q1", "median", "q3", "upper", "mean")
STATS = {
    "none": (),
    "median": ("median",),
    "mean": ("mean",),
    "quartiles": ("q1", "q3"),
    "simple_box": ("q1", "median", "q3"),
    "box": FIELDS[:5],
    "bounds": ("lower", "mean", "upper"),
}


def contour(samples, count, peak):
    """Preserve endpoints and turning points, then split the worst linear residual."""
    n = len(samples)
    spread = min(np.std(samples), np.ptp(np.percentile(samples, [25, 75])) / 1.349)
    bandwidth = max(0.9 * spread * n ** (-0.2), 0.01)
    x = np.linspace(min(samples), max(samples), 257)
    density = np.exp(-0.5 * ((x[:, None] - samples) / bandwidth) ** 2).mean(axis=1)
    y = density * peak / density.max()
    turns = np.flatnonzero(np.diff(np.sign(np.diff(y)))) + 1
    selected = [0, len(x) - 1]
    for _ in range(count - 2):
        residual = abs(y - np.interp(x, x[selected], y[selected]))
        candidates = np.setdiff1d(turns, selected)
        index = candidates[residual[candidates].argmax()] if len(candidates) else residual.argmax()
        selected.append(int(index))
        selected.sort()
    return [(x[i], quantize(y[i])) for i in selected]


def sample_violin(rng, kind, family, c, count):
    grouped = kind == "violin_n"
    split = kind == "violin_split"
    # Consume the same draw for fixed and random modes so overrides preserve contours.
    default_mode = rng.py.choices(tuple(VIOLIN_STAT_WEIGHTS), weights=tuple(VIOLIN_STAT_WEIGHTS.values()))[0]
    mode = c.get("statistics_mode", default_mode)
    fields = STATS["box" if mode == "partial" else mode]
    side = c.get("side", rng.py.choice(("both", "both", "both", "left", "right")))
    percent = c.get("percent", rng.py.random() < 0.2)
    orientation = c.get("orientation", rng.py.choice(("horizontal", "vertical")))
    rows = []

    def measure(x):
        return percentage_fraction(quantize(x, percent=True)) if percent else quantize(x)

    scale = rng.py.choice((2, 5, 12))
    categories = c.get("category_count", rng.py.randint(3, 6))
    options = dict(orientation=orientation, statistics_mode=mode, percent=percent)
    if grouped:
        labels = ["Control", "Low", "High", "Recovery"][:count]
        if c.get("repeat_series"):
            labels[-1] = labels[0]
        options["series_order"] = [f"S{j + 1}" for j in range(count)] if c.get("repeat_series") else labels
        # Keep each slot fixed even when another series is missing.
        sparse = c.get("missing_series", categories > 1 and rng.py.random() < 0.25)
    for i in range(categories):
        for j in range(count):
            if grouped and sparse and categories > 1 and i == 0 and j == 0:
                continue
            raw = observations(rng.np, family, rng.py.randint(100, 240))
            if percent:
                raw = (10 if grouped else 15) + 5 * i + j * 3 + 45 * (raw - raw.min()) / np.ptp(raw)
            else:
                raw = scale * (raw * rng.py.uniform(0.65, 1.35) + i * 0.7 + j * 0.4) + rng.py.randint(12, 35)
            raw = np.round(raw, 2)
            keys = dict(category=chr(65 + i))
            names = dict(series=("Control", "Treatment")[j]) if split else {}
            if grouped:
                if c.get("repeat_category"):
                    keys.update(
                        category="A" if i == categories - 1 else keys["category"], category_id=f"C{i + 1}"
                    )
                names = dict(series=labels[j])
                if c.get("repeat_series"):
                    names["series_id"] = f"S{j + 1}"
                # Position is measured from the category center in units of category pitch.
                center = quantize((j - (count - 1) / 2) * 0.96 / count)
            flank = ("left", "right")[j] if split else side
            n = c.get("contour_points", rng.py.randint(12, 24))
            peak = rng.py.uniform(0.31, 0.47)
            for v, width in contour(raw, n, peak / count if grouped else peak):
                left = 0 if flank == "right" else -width
                right = 0 if flank == "left" else width
                if grouped:
                    left, right = quantize(center + left), quantize(center + right)
                rows.append(
                    dict(
                        **keys,
                        value=measure(v),
                        width_left=left,
                        width_right=right,
                        **names,
                    )
                )
            if fields:
                stats = tukey_summary(raw)
                stats["mean"] = raw.mean()
                summary = {k: measure(stats[k]) for k in FIELDS if k in fields}
                if grouped and center:
                    summary["center"] = center
                if split:
                    summary["center"] = -0.11 if j == 0 else 0.11
                rows.append(dict(**keys, **summary, **names))
    if mode == "partial":
        # Pick from actual observations after sparse series have been skipped.
        # Preserve the IQR and omit just one whisker endpoint or median.
        summaries = [r for r in rows if "value" not in r]
        missing_row = summaries[rng.np.integers(len(summaries))]
        del missing_row[rng.np.choice(("lower", "upper", "median"))]
    return rows, {}, options


def stat_layers(stats, v, w):
    """Guard missing secondary endpoints and separate offset and centered marks."""
    layers = []

    def add(mark, f, g, rows, unpaired=None):
        for offset in (False, True):
            if not any(("center" in r) == offset for r in rows):
                continue
            enc = {v: dict(field=f, type="quantitative")}
            if offset:
                enc[w] = dict(field="center", type="quantitative")
            if g:
                enc[v + "2"] = dict(field=g)
            guard = (
                dict(field=g, type="quantitative", scale=dict(range=[1, 1]), legend=None)
                if g and unpaired
                else None
            )
            tests = []
            if not g and unpaired:
                tests.append(f"!isValid(datum.{unpaired})")
            if not offset and any(f in r and "center" in r for r in stats):
                tests.append("!isValid(datum.center)")
            if tests:
                enc["opacity"] = dict(
                    condition=dict(test=" && ".join(tests), **(guard or dict(value=1))), value=0
                )
            elif guard:
                enc["opacity"] = guard
            definition = dict(type=mark)
            if offset and mark == "tick" and v == "y":
                definition["orient"] = "horizontal"
            layers.append(dict(mark=definition, encoding=enc))

    for a, b in (("lower", "upper"), ("q1", "q3")):
        pairs = [r for r in stats if a in r and b in r]
        if any(a in r and b not in r for r in stats):
            a, b = b, a
        add("rule", a, b, pairs, b if any(a in r and b not in r for r in stats) else None)
        for f, g in ((a, b), (b, a)):
            add("tick", f, None, [r for r in stats if f in r and g not in r], g if pairs else None)
    for field, mark in (("median", "tick"), ("mean", "point")):
        add(mark, field, None, [r for r in stats if field in r])
    return layers


def dimension(rows, field, order=None):
    key = field + "_id" if field + "_id" in rows[0] else field
    labels = {r[key]: r[field] for r in rows}
    definition = dict(field=key, type="nominal", sort=None)
    if key != field:
        mapping = {k: labels[k] for k in order or labels}
        expr = "(" + json.dumps(mapping, ensure_ascii=False, separators=(",", ":")) + ")[datum.value]"
        definition["legend" if field == "series" else "header"] = dict(labelExpr=expr)
    if order and list(labels) != order:
        definition["scale"] = dict(domain=order)
    return definition


def violin_spec(
    rows, horizontal, percent, title, value_title="Measurement", *, grouped=False, series_order=None
):
    v, w = "xy" if horizontal else "yx"
    facet = "row" if horizontal else "column"
    cat = dimension(rows, "category")
    scale = dict(domain=[-0.5, 0.5])
    if horizontal:
        scale["reverse"] = True
    enc = {
        w: dict(field="width_left", type="quantitative", scale=scale, axis=None),
        v: dict(field="value", type="quantitative"),
        w + "2": dict(field="width_right"),
    }
    if value_title:
        enc[v]["title"] = value_title
    if percent:
        enc[v]["axis"] = dict(format=PERCENT_FORMAT)
    if "series" in rows[0]:
        enc["color"] = dimension(rows, "series", series_order)
    area = dict(mark=dict(type="area"), encoding=enc)
    result = dict(title=title) if title else {}
    result["data"] = dict(values=rows)
    stats = [r for r in rows if "value" not in r]
    if stats:
        area["mark"]["invalid"] = "filter"
        result.update(facet={facet: cat}, spec=dict(layer=[area, *stat_layers(stats, v, w)]))
    else:
        enc[facet] = cat
        result.update(area)
    result["usermeta"] = dict(
        chartType="violin_grouped" if grouped else "violin",
        table_export=dict(tables=[dict(id="data", path="/data/values")]),
    )
    return result


def project_violin(spec):
    unit = spec.get("spec", spec)
    enc = unit.get("layer", [unit])[0]["encoding"]
    horizontal = "row" in spec.get("facet", enc)
    value = enc["x" if horizontal else "y"]
    title = spec.get("title")
    if isinstance(title, dict):
        title = title.get("text")
    return violin_spec(
        deepcopy(spec["data"]["values"]),
        horizontal,
        "format" in value.get("axis", {}),
        title,
        value.get("title"),
        grouped=spec["usermeta"]["chartType"] == "violin_grouped",
        series_order=enc.get("color", {}).get("scale", {}).get("domain"),
    )


def style_violin(result, cfg, ink, colors):
    unit = result.get("spec", result)
    area = unit.get("layer", [unit])[0]
    enc = area["encoding"]
    horizontal = "row" in result.get("facet", enc)
    v = "x" if horizontal else "y"
    result.pop("width")
    result.pop("height")
    result["spacing"] = 0
    pitch = 92
    if "color" in enc:
        color = enc["color"]
        scale = color.setdefault("scale", {})
        domain = scale.setdefault(
            "domain", list(dict.fromkeys(r[color["field"]] for r in result["data"]["values"]))
        )
        scale["range"] = colors[: len(domain)]
        if result["usermeta"]["chartType"] == "violin_grouped":
            pitch = 48 * len(domain)
    else:
        area["mark"]["color"] = colors[0]
    unit.update(width=400 if horizontal else pitch, height=pitch if horizontal else 340)
    result["config"].setdefault("header", {})["labelColor"] = ink
    area["mark"].update(
        interpolate="monotone", fillOpacity=cfg.get("opacity", 0.7), stroke=ink, strokeWidth=0.65
    )
    enc[v]["scale"] = dict(zero=False)
    layers = unit.get("layer", [])[1:]
    if cfg.get("box_style") and layers:
        _style_statistics(result, cfg, layers, v, enc[v].get("title"), ink)
        return
    for layer in layers:
        mark = layer["mark"]
        pos = layer["encoding"][v]
        pos["title"] = enc[v].get("title")
        mark["color"] = ink
        if mark["type"] == "rule":
            mark["strokeWidth"] = 6 if pos["field"] in ("q1", "q3") else 1.5
        elif mark["type"] == "tick":
            mark.update(size=14, thickness=2)
        else:
            mark.update(filled=True, color="white", stroke=ink)


def _style_statistics(result, cfg, layers, v, title, ink):
    """Change native drawing marks only. The Studio projection uses the original fields."""
    box = cfg["box_style"]
    median = cfg["median_style"]
    mean = cfg["mean_style"]
    labels = {}
    for layer in layers:
        mark = layer["mark"]
        pos = layer["encoding"][v]
        pos["title"] = title
        field = pos["field"]
        mark["color"] = ink
        if mark["type"] == "rule":
            if field in ("lower", "upper"):
                mark["strokeWidth"] = 1.5
                if cfg["whisker_style"] == "dashed":
                    mark["strokeDash"] = [4, 2]
            elif box == "line":
                mark["strokeWidth"] = 6
            else:
                mark.update(
                    type="bar",
                    orient=cfg["orientation"],
                    size=12,
                    color=ink if box == "filled" else "white",
                    stroke=ink if box == "filled" else "#172033",
                    strokeWidth=1.4,
                )
        elif field == "median":
            if median == "point":
                layer["mark"] = dict(
                    type="point",
                    shape="circle",
                    filled=True,
                    size=50,
                    color="white",
                    stroke="#172033",
                    strokeWidth=1.3,
                    opacity=1,
                )
                labels["median"] = "White dot = median"
            else:
                mark.update(size=18, thickness=2.5, opacity=1)
                labels["median"] = "Long tick = median"
                if box == "filled":
                    mark.update(color="white", stroke="#172033", strokeWidth=0.7)
                elif box == "hollow":
                    mark["color"] = "#172033"
        elif field == "mean":
            mark.update(
                shape=mean,
                color="#172033",
                filled=True,
                size=85 if mean == "diamond" else 52,
                stroke="white",
                strokeWidth=1.2,
                opacity=1,
            )
            labels["mean"] = f"Dark {mean} = mean"
        else:
            # A partial whisker or quartile must retain its conditional opacity.
            mark.update(size=9, thickness=1.5)
            labels["partial"] = "Short tick = endpoint"
    if labels:
        result["title"] = dict(
            text=result["title"],
            subtitle="   |   ".join(labels.values()),
            subtitleColor=ink,
            subtitleFontWeight=result["config"]["title"]["fontWeight"],
            subtitleFontStyle=result["config"]["title"]["fontStyle"],
            subtitleFontSize=11,
            subtitlePadding=5,
        )


def validate_rows(rows, *, grouped=False):
    group = None
    for row in rows:
        identity = row.get("category_id", row["category"]), row.get("series_id", row.get("series"))
        if grouped and ("series" not in row or ("center" in row and ("value" in row or row["center"] == 0))):
            raise ValueError("Invalid grouped violin series or offset")
        if identity != group:
            group = identity
            previous = None
            summarized = False
        if summarized:
            raise ValueError("Unexpected row after violin summary")
        if "value" in row:
            left, right = row["width_left"], row["width_right"]
            if left > right or (
                not grouped and (not left <= 0 <= right or ("series" in row and left * right != 0))
            ):
                raise ValueError("Invalid violin widths")
            if previous is not None and row["value"] <= previous:
                raise ValueError("Contour values must be strictly increasing")
            previous = row["value"]
        else:
            ordered = [row[k] for k in FIELDS[:-1] if k in row]
            if previous is None or not (ordered or "mean" in row) or sorted(ordered) != ordered:
                raise ValueError("Invalid violin summary")
            summarized = True
