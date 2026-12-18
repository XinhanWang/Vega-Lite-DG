"""Control domains for the native Studio chart families."""

DISTRIBUTIONS = (
    "normal",
    "uniform",
    "lognormal",
    "exponential",
    "skewed",
    "bimodal",
    "multimodal",
    "heavy_tail",
)
AREAS = ("area_1", "area_n", "area_stack")
HISTOGRAMS = tuple(f"histogram_{axis}_{mode}" for axis in "vh" for mode in ("1", "n", "stack"))
HEATMAPS = tuple("heatmap_" + s for s in ("dd", "cc", "dc", "cd"))
BUBBLES = tuple("bubble_" + s for s in ("qq", "nq", "nn", "n"))
MATRICES = (
    "random",
    "correlation",
    "confusion",
    "diagonal",
    "cluster",
    "gradient",
    "hotspots",
    "upper",
    "lower",
    "periodic",
)
COLORS = ("none", "series", "continuous")
VIOLINS = ("violin_1", "violin_split", "violin_n")
CANDLES = ("candlestick", "candlestick_line", "candlestick_smooth")
EXTENDED = AREAS + HISTOGRAMS + HEATMAPS + BUBBLES + VIOLINS + CANDLES
VIOLIN_STAT_WEIGHTS = {
    "none": 25,
    "median": 15,
    "mean": 10,
    "quartiles": 10,
    "simple_box": 15,
    "box": 20,
    "bounds": 4,
    "partial": 1,
}
VIOLIN_STYLES = {
    "box_style": ("line", "hollow", "filled"),
    "median_style": ("tick", "point"),
    "mean_style": ("circle", "diamond"),
    "whisker_style": ("solid", "dashed"),
}
MODES = {
    "candlestick": dict(
        x_mode=("nominal", "temporal", "quantitative"),
        body_mode=("solid", "hollow", "mixed"),
        percent=(True, False),
        integer=(True, False),
    ),
    "violin": dict(
        **VIOLIN_STYLES,
        orientation=("horizontal", "vertical"),
        distribution=DISTRIBUTIONS,
        percent=(True, False),
        statistics_mode=tuple(VIOLIN_STAT_WEIGHTS),
    ),
    "heatmap": dict(matrix_mode=MATRICES, show_values=(False, True), empty_axis=("x", "y", "none")),
    "bubble": dict(color_mode=COLORS, show_values=(False, True), show_size_legend=(False, True)),
    "area": dict(x_mode=("nominal", "quantitative"), baseline_mode=("zero", "nonzero", "dynamic")),
    "histogram": dict(
        bin_mode=("equal", "unequal"),
        value_mode=("count", "frequency", "density", "percent"),
        distribution=DISTRIBUTIONS,
        show_values=(False, True),
    ),
}


def ranges(kind):
    result = {}
    if kind in CANDLES:
        result["candle_count"] = (12, 60, True)
        if kind != "candlestick":
            result.update(series_count=(1, 3, True), period=(2, 5, True))
    if kind in AREAS:
        result["point_count"] = (5, 24, True)
    if kind in HISTOGRAMS:
        result["bin_count"] = (4, 24, True)
    if kind == "violin_n" or (kind in AREAS + HISTOGRAMS and not kind.endswith("_1")):
        result["series_count"] = (2, 4, True)
    if kind in HEATMAPS:
        result.update(row_count=(3, 10, True), column_count=(3, 10, True), missing_rate=(0, 0.6, False))
    if kind == "bubble_qq":
        result["point_count"] = (4, 30, True)
    elif kind in BUBBLES:
        result["category_count"] = (4, 9, True)
    if kind in VIOLINS:
        result.update(category_count=(1, 8, True), contour_points=(12, 24, True))
    return result


def validate(kind, c, families, profiles):
    options = dict(MODES[kind.split("_")[0]], family=families, profile=profiles)
    if kind == "violin_n":
        options.update(
            missing_series=(True, False), repeat_series=(True, False), repeat_category=(True, False)
        )
        if c.get("category_count") == 1 and (c.get("missing_series") or c.get("repeat_category")):
            raise ValueError("Missing series and repeated categories require at least two categories")
    if kind in ("violin_1", "violin_n"):
        options["side"] = ("left", "right", "both")
    if kind in HEATMAPS:
        for a, mode in zip("xy", kind[-2:]):
            options["repeat_" + a if mode == "d" else "bin_mode"] = (
                (False, True) if mode == "d" else ("equal", "unequal")
            )
    if kind in BUBBLES:
        if kind in ("bubble_nq", "bubble_n"):
            options["orientation"] = ("vertical", "horizontal")
            if (
                ("repeat_x" in c and ("repeat_y" in c or c.get("orientation") == "vertical"))
                or "repeat_y" in c
                and c.get("orientation") == "horizontal"
            ):
                raise ValueError("Repeated labels require a nominal axis")
        if kind != "bubble_qq":
            options.update(missing_category=(False, True), repeat_x=(False, True), repeat_y=(False, True))
        if c.get("show_values") is False and c.get("show_size_legend") is False:
            raise ValueError("Bubble sizes need labels or a size legend")
    limits = ranges(kind)
    for key, value in c.items():
        if key in limits:
            low, high, integer = limits[key]
            if type(value) in ((int,) if integer else (int, float)) and low <= value <= high:
                continue
        elif key in options:
            if any(type(v) is type(value) and value == v for v in options[key]):
                continue
        elif key == "style" and isinstance(value, dict):
            continue
        raise ValueError(f"Invalid control {kind}.{key}={value!r}")
    for alias in ("distribution", "matrix_mode", "color_mode"):
        if alias in c and c.get("family", c[alias]) != c[alias]:
            raise ValueError(f"Conflicting {alias} and family")
    return c
