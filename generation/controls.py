"""Supported chart families and explicit generation controls."""
from __future__ import annotations

from . import extended_controls as extended

KINDS = ("barh_1", "barh_n", "barv_1", "barv_n", "barv_stack", "barh_stack", "line_1", "line_n", "scatter_1", "scatter_n", "pie", "boxplot")
BAR_SINGLE_FAMILIES = ("balanced", "heavy_tail", "ordered", "signed_mix", "sparse", "log_spread", "clustered", "alternating", "bimodal", "staircase", "plateau")
BAR_MULTI_FAMILIES = ("parallel", "crossing", "dominant", "mixed_scale", "composition", "sparse", "signed", "alternating", "bimodal", "staircase", "plateau")
STACK_FAMILIES = ("balanced", "dominant", "sparse", "layered", "front_loaded", "back_loaded", "switchback", "fragmented")
LINE_FAMILIES = ("parallel_trend", "crossing", "oscillating", "piecewise", "random_walk", "spike_event", "decay", "seasonal", "mean_reverting", "logistic", "sawtooth")
SCATTER_FAMILIES = ("clustered", "multi_cluster", "correlated", "curved", "ring", "heteroskedastic", "fan", "stripe", "stepwise", "bimodal", "outliers", "spiral", "crescent", "grid", "bridge", "hourglass")
PROFILES = ("chromatic", "publication_clean", "colorful_analytic", "presentation_emphasis", "dashboard_dense", "monochrome_minimal", "editorial", "compact_report", "dark_contrast", "dense_scatter_family")
FAMILIES = {kind: (STACK_FAMILIES if kind in {"barv_stack", "barh_stack"} else BAR_SINGLE_FAMILIES if kind.startswith("bar") and kind.endswith("_1") else BAR_MULTI_FAMILIES if kind.startswith("bar") else LINE_FAMILIES if kind.startswith("line") else SCATTER_FAMILIES) for kind in KINDS}
FAMILIES.update(pie=("balanced", "dominant", "long_tail", "bimodal"),
                boxplot=("normal", "uniform", "skewed", "bimodal", "heavy_tail"))
ORIGINAL_KINDS = KINDS
KINDS += extended.EXTENDED
FAMILIES.update(dict.fromkeys(extended.CANDLES, ("rising", "falling", "sideways", "oscillating")))
FAMILIES.update(dict.fromkeys(extended.AREAS, LINE_FAMILIES + ("single_peak", "multi_peak")))
FAMILIES.update(dict.fromkeys(extended.HISTOGRAMS, extended.DISTRIBUTIONS))
FAMILIES.update(dict.fromkeys(extended.HEATMAPS, extended.MATRICES))
FAMILIES.update(dict.fromkeys(extended.BUBBLES, extended.COLORS))
FAMILIES.update(dict.fromkeys(extended.VIOLINS, extended.DISTRIBUTIONS))
PIE_LABEL_MODES = {"legend_value", "value", "category_value", "category", "none"}
HATCHES = (None, "/", "\\", "|", "-", "+", "x", "o", "O", ".", "*")


def normalize_controls(kind, controls):
    if kind not in KINDS:
        raise ValueError(f"Unknown chart type {kind!r}; expected one of {KINDS}")
    if controls is not None and not isinstance(controls, dict):
        raise ValueError("controls must be an object")
    c = dict(controls or {})
    for old, new in {"n_points": "point_count", "n_categories": "category_count", "n_series": "series_count", "style_profile": "profile"}.items():
        if old in c:
            if new in c and c[old] != c[new]:
                raise ValueError(f"Conflicting controls: {old} and {new}")
            c[new] = c.pop(old)
    if kind in extended.EXTENDED:
        return extended.validate(kind, c, FAMILIES[kind], PROFILES)
    accepted = {"point_count", "category_count", "series_count", "family", "x_mode", "y_mode", "stack_mode", "profile", "style", "show_error", "hatch", "max_attempts", "show_legend", "x_inverted", "y_inverted", "x_scale", "y_scale", "reference_lines"}
    special = {"donut", "value_mode", "value_title", "label_mode", "legend_position", "zero_count"} if kind == "pie" else {"orientation", "outlier_mode", "legend_position"} if kind == "boxplot" else set()
    unknown = set(c) - accepted - special
    if unknown:
        raise ValueError(f"Unknown generation controls: {sorted(unknown)}")
    if "family" in c and c["family"] not in FAMILIES[kind]:
        raise ValueError(f"Invalid family for {kind}: {c['family']!r}")
    if "category_count" in c and not (kind.startswith("bar") or kind in {"pie", "boxplot"}):
        raise ValueError("category_count applies only to bar templates")
    if "point_count" in c and kind.startswith("bar"):
        raise ValueError("Use category_count for bar templates")
    for key in ("point_count", "category_count", "series_count", "max_attempts"):
        if key in c and (isinstance(c[key], bool) or not isinstance(c[key], int) or c[key] <= 0):
            raise ValueError(f"{key} must be a positive integer")
    if kind in {"pie", "boxplot"}:
        unsupported = set(c) & {"point_count", "series_count", "x_scale", "y_scale", "x_inverted", "y_inverted", "reference_lines"}
        if unsupported:
            raise ValueError(f"Unsupported controls for {kind}: {sorted(unsupported)}")
        if not 2 <= c.get("category_count", 2) <= 8:
            raise ValueError("category_count must be in [2, 8]")
        choices = {"value_mode": {"percent", "absolute"}, "label_mode": PIE_LABEL_MODES,
                   "legend_position": {"left", "right", "top", "bottom"},
                   "orientation": {"horizontal", "vertical"}, "outlier_mode": {"none", "natural", "injected"}}
        for key, values in choices.items():
            if key in c and c[key] not in values:
                raise ValueError(f"{key} must be one of {sorted(values)}")
        if "donut" in c and not isinstance(c["donut"], bool):
            raise ValueError("donut must be a boolean")
        if "value_title" in c:
            title = c["value_title"]
            if not isinstance(title, str) and not (isinstance(title, list) and title and all(isinstance(line, str) for line in title)):
                raise ValueError("value_title must be text or a nonempty list of text lines")
        if "zero_count" in c and (type(c["zero_count"]) is not int or not 0 <= c["zero_count"] < c.get("category_count", 8)):
            raise ValueError("zero_count must be a nonnegative integer smaller than category_count (maximum 7)")
    if c.get("max_attempts", 1) > 10000:
        raise ValueError("max_attempts must be in [1, 10000]")
    if "series_count" in c:
        lo, hi = (1, 1) if kind.endswith("_1") else (2, 6 if kind in {"barv_stack", "barh_stack"} else 5)
        if not lo <= c["series_count"] <= hi:
            raise ValueError(f"{kind} requires series_count in [{lo}, {hi}]")
    if kind == "scatter_n" and "point_count" in c:
        minimum = 4 * c.get("series_count", 2) + 4
        if not minimum <= c["point_count"] <= 48:
            raise ValueError(f"scatter_n point_count is the total across series and must be in [{minimum}, 48]")
    if "x_mode" in c and (not kind.startswith("line") or c["x_mode"] not in {"numeric", "categorical", "temporal"}):
        raise ValueError("x_mode is numeric/categorical/temporal and applies only to line templates")
    if "y_mode" in c:
        if not kind.startswith("line") or c["y_mode"] not in {"numeric", "categorical"}:
            raise ValueError("y_mode is numeric/categorical and applies only to line templates")
        if c["y_mode"] == "categorical":
            if c.get("x_mode", "numeric") != "numeric" or c.get("y_scale", "linear") != "linear" or c.get("y_inverted", False):
                raise ValueError("Categorical line Y requires numeric X and a standard category axis")
            c.setdefault("x_mode", "numeric")
    stack_modes = {"barv_stack": ("absolute", "percent"), "barh_stack": ("absolute", "percent")}
    if "stack_mode" in c and c["stack_mode"] not in stack_modes.get(kind, ()):
        raise ValueError("stack_mode accepts absolute or percent for stacked bars")
    if "profile" in c and (c["profile"] not in PROFILES or (c["profile"] == "dense_scatter_family" and not kind.startswith("scatter"))):
        raise ValueError(f"Invalid profile for {kind}")
    if "show_error" in c and (not kind.startswith("bar") or kind in {"barv_stack", "barh_stack"} or not isinstance(c["show_error"], bool)):
        raise ValueError("show_error is a boolean for non-stacked bars")
    if "hatch" in c and (not kind.startswith("bar") or c["hatch"] not in HATCHES):
        raise ValueError("hatch must be a supported bar pattern")
    if "style" in c and not isinstance(c["style"], dict):
        raise ValueError("style must be a dictionary of style overrides")
    for key in ("show_legend", "x_inverted", "y_inverted"):
        if key in c and not isinstance(c[key], bool):
            raise ValueError(f"{key} must be a boolean")
    for axis in ("x", "y"):
        if f"{axis}_scale" in c and c[f"{axis}_scale"] not in {"linear", "log", "symlog", "sqrt"}:
            raise ValueError(f"{axis}_scale must be linear, log, symlog or sqrt")
    if "reference_lines" in c:
        if not isinstance(c["reference_lines"], list):
            raise ValueError("reference_lines must be a list of {axis, value} objects")
        for ref in c["reference_lines"]:
            if not isinstance(ref, dict) or set(ref) != {"axis", "value"} or ref["axis"] not in {"x", "y"} or isinstance(ref["value"], bool) or not isinstance(ref["value"], (int, float)):
                raise ValueError("Each reference line requires axis x/y and numeric value")
    return c
