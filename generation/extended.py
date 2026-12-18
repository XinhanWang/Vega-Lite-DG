"""Sample scientific rows once, then compile native Vega-Lite drawings."""

from copy import deepcopy
from random import Random

import numpy as np

from precision import PERCENT_FORMAT, percentage_fraction, percentage_parts, quantize
from presentation import selected_font

from . import GENERATOR_VERSION
from .common import RandomSource
from .controls import FAMILIES
from .distributions import edges, observations
from .extended_controls import (
    AREAS,
    BUBBLES,
    CANDLES,
    HEATMAPS,
    HISTOGRAMS,
    VIOLIN_STYLES,
    VIOLINS,
)
from .matrices import bubble, heatmap
from .styles import canvas
from .violins import sample_violin, violin_spec
from .vsr_runtime import parameter_namespace


def quantitative(field, **kwargs):
    return dict(field=field, type="quantitative", **kwargs)


def series_encoding(enc, count, stack):
    if count > 1:
        enc["color"] = dict(field="series", type="nominal", sort=None)
    if stack:
        enc["order"] = quantitative("stack_order")


def area(rng, seed, kind, family, c, count):
    n = c.get("point_count", rng.py.randint(7, 18))
    mode = c.get("x_mode", rng.py.choice(("nominal", "quantitative")))
    baseline = c.get("baseline_mode", rng.py.choice(("zero", "nonzero", "dynamic")))
    stack = kind == "area_stack"
    nominal = mode == "nominal"
    field = "category" if nominal else "x"
    enc = dict(
        x=dict(field=field, type="nominal", sort=None, title="Period")
        if nominal
        else quantitative("x", title="Time"),
        y=quantitative("y", title="Level", stack=None),
        y2=dict(field="baseline"),
    )
    series_encoding(enc, count, stack)
    t = np.linspace(0, 1, n)
    if family in ("single_peak", "multi_peak"):
        peaks = [0.5] if family == "single_peak" else [0.2, 0.5, 0.84]
        curves = np.array(
            [
                sum(np.exp(-(((t - p - rng.py.uniform(-0.07, 0.07)) / 0.1) ** 2)) for p in peaks)
                for _ in range(count)
            ]
        )
    else:
        namespace, _ = parameter_namespace("line_n" if count > 1 else "line_1", seed)
        curves = np.asarray(namespace["generate_matrix"](count, n, family))
    scale = rng.py.choice((2, 15, 80, 500))
    curves = (0.12 + (curves - curves.min()) / max(float(np.ptp(curves)), 1e-9)) * scale
    rows = []
    step = rng.py.choice((1, 5, 10))
    for i in range(n):
        base = {"zero": 0, "nonzero": 0.24, "dynamic": 0.3 + 0.2 * np.sin(7 * t[i])}[baseline]
        lower = quantize(base * scale)
        for j in range(count):
            if not stack and baseline != "zero":
                lower = quantize((base + j * 0.12) * scale)
            upper = quantize(lower + curves[j, i])
            row = {field: f"P{i + 1}" if nominal else i * step, "y": upper, "baseline": lower}
            if count > 1:
                row["series"] = f"Series {j + 1}"
            if stack:
                row["stack_order"] = j
                lower = upper
            rows.append(row)
    return rows, enc, dict(x_mode=mode, baseline_mode=baseline)


def histogram(rng, kind, family, c, count):
    n = c.get("bin_count", rng.py.randint(7, 16))
    mode = c.get("bin_mode", rng.py.choice(("equal", "unequal")))
    value = c.get("value_mode", rng.py.choice(("count", "frequency", "density", "percent")))
    stack = kind.endswith("_stack")
    scale = rng.py.choice((1, 5, 12))
    samples = [
        (observations(rng.np, family, rng.py.randint(100, 600)) + j * 0.85) * scale for j in range(count)
    ]
    low = int(np.floor(min(map(min, samples))))
    high = int(np.ceil(max(map(max, samples))))
    if mode == "equal":
        high = low + n * np.ceil((high - low) / n * 10) / 10
    bins = edges(rng.np, low, high, n, mode)
    counts = np.array([np.histogram(s, bins)[0] for s in samples])
    totals = counts.sum(axis=1, keepdims=True)
    if stack:
        totals = counts.sum()
    values = counts if value == "count" else counts / totals
    if value == "density":
        values /= np.diff(bins)
    if value == "percent":
        parts = [counts.ravel()] if stack else counts
        values = np.array([percentage_parts(group) for group in parts]).reshape(counts.shape)
    rows = []
    for i in range(n):
        for j in range(count):
            if count > 1 and not counts[j, i] and counts[:, i].any() and rng.py.random() < 0.55:
                continue
            v = values[j, i]
            row = dict(
                bin_start=quantize(bins[i]),
                bin_end=quantize(bins[i + 1]),
                value=percentage_fraction(v) if value == "percent" else quantize(v),
            )
            if stack:
                row["stack_order"] = j
            if count > 1:
                row["series"] = f"Series {j + 1}"
            rows.append(row)
    b, v = "xy" if "_v_" in kind else "yx"
    enc = {
        b: quantitative("bin_start", bin="binned", title="Measurement"),
        b + "2": dict(field="bin_end"),
        v: quantitative("value", title=value.capitalize()),
    }
    if count > 1:
        enc[v]["stack"] = "zero" if stack else None
    if value == "percent":
        enc[v]["axis"] = dict(format=PERCENT_FORMAT)
    series_encoding(enc, count, stack)
    return (
        rows,
        enc,
        dict(
            bin_mode=mode,
            value_mode=value,
            show_values=c.get("show_values", count == 1 and n <= 12 and rng.py.random() < 0.5),
        ),
    )


def sample(kind, seed, c, sampling):
    rng = RandomSource(seed)
    family = c.get("distribution", c.get("matrix_mode", c.get("family", rng.py.choice(FAMILIES[kind]))))
    count = c.get("series_count", 1 if kind.endswith("_1") else rng.py.randint(2, 4))
    if kind in CANDLES:
        from .candles import sample_candles

        count = 1 if kind == "candlestick" else c.get("series_count", rng.py.randint(1, 3))
        rows, enc, options = sample_candles(rng.py, kind, family, c, count)
        titles = ("Market activity", "Daily trading range", "Trading sessions")
    elif kind in AREAS:
        rows, enc, options = area(rng, seed, kind, family, c, count)
        titles = ("Activity over time", "Changes in demand", "Production by period")
    elif kind in HISTOGRAMS:
        rows, enc, options = histogram(rng, kind, family, c, count)
        titles = ("Distribution of measurements", "Sample distribution", "Observed variation")
    elif kind in HEATMAPS:
        count = 1
        rows, enc, options = heatmap(
            rng,
            kind,
            family,
            dict({"row_count": rng.py.randint(4, 8), "column_count": rng.py.randint(4, 8)}, **c),
        )
        titles = ("Response matrix", "Measurements by location", "Signal intensity")
    elif kind in BUBBLES:
        family = c.get("color_mode", family)
        count = 3 if family == "series" else 1
        rows, enc, options = bubble(rng, kind, family, c)
        titles = ("Activity by group", "Sample comparison", "Survey results")
    elif kind in VIOLINS:
        if kind != "violin_n":
            count = 2 if kind == "violin_split" else 1
        rows, enc, options = sample_violin(rng, kind, family, c, count)
        # Drawing choices must not perturb the observations or the shared canvas.
        visual = Random(f"violin:{seed}")
        for name, choices in VIOLIN_STYLES.items():
            options[name] = c.get(name, visual.choice(choices))
        titles = ("Distribution by cohort", "Response across trials", "Variation by group")
    style = canvas(rng, kind, count, len(rows), c)
    ratio = (sampling or {}).get("aspect_ratio", style["figsize"][0] / style["figsize"][1])
    width, height = round(340 * ratio), 340
    if kind in CANDLES:
        width = max(560, 13 * len(rows), width)
    if kind in BUBBLES:
        width = max(width, 470)
        if kind == "bubble_n":
            width, height = (width, 90) if "x" in enc else (90, 460)
        elif kind == "bubble_nq" and enc["y"]["type"] == "nominal":
            height = 460
    if kind in HISTOGRAMS and options["show_values"]:
        if "_v_" in kind:
            width = max(width, 60 * len({r["bin_start"] for r in rows}))
        else:
            height = max(height, 28 * len({r["bin_start"] for r in rows}))
    if kind in HEATMAPS and options["show_values"]:
        width = max(width, 600)
        height = 420
    return dict(
        kind=kind,
        generator_version=GENERATOR_VERSION,
        family=family,
        style=style,
        n_series=count,
        sampling=sampling,
        _render_axes={},
        title=rng.py.choice(titles),
        width=width,
        height=height,
        rows=rows,
        encoding=enc,
        outline=rng.py.choice((False, True)),
        opacity=rng.py.choice((0.65, 0.78, 0.9)),
        legend_position=rng.py.choice(("right", "bottom", "top")),
        **options,
    )


def build(kind, cfg, observation_rows=None):
    from .extended_specs import drawing, table_meta

    rows = deepcopy(cfg["rows"] if observation_rows is None else observation_rows)
    if kind in CANDLES:
        from .candles import candle_spec

        compact = candle_spec(
            rows, cfg["x_mode"], cfg["percent"], cfg["title"], cfg["lines"], kind == "candlestick_smooth"
        )
    elif kind in VIOLINS:
        compact = violin_spec(
            rows,
            cfg["orientation"] == "horizontal",
            cfg["percent"],
            cfg["title"],
            grouped=kind == "violin_n",
            series_order=cfg.get("series_order"),
        )
    else:
        mark = {"area": "area", "histogram": "bar", "heatmap": "rect", "bubble": "point"}[kind.split("_")[0]]
        compact = dict(
            title=cfg["title"],
            data=dict(values=rows),
            mark=dict(type=mark),
            encoding=deepcopy(cfg["encoding"]),
            usermeta=table_meta(),
        )
    full = drawing(compact, cfg)
    font = selected_font(cfg)
    full["usermeta"]["presentation"] = dict(font=font)
    unit = full.get("spec", full)
    size = [unit["width"], unit["height"]]
    if kind in VIOLINS:
        size[int(cfg["orientation"] == "horizontal")] *= len(
            {r.get("category_id", r["category"]) for r in rows}
        )
    layout = dict(final_plot_size=size, source="native_statistical")
    return full, compact, dict(kind=kind, rows=rows, row_count=len(rows), plot_layout=layout)
