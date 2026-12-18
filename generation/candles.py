"""Native OHLC drawings with optional independently tabulated moving averages."""

from calendar import isleap
from collections import Counter
from copy import deepcopy
from datetime import date, datetime, timedelta, timezone
from math import cos, isfinite, pi

from precision import PERCENT_FORMAT, quantize
from table_metadata import attach_tables
from workflow.io import observation_key

from .calendar_axis import normalize_daily_axis


def sample_candles(rng, kind, family, c, count):
    n = c.get("candle_count", rng.randint(15, 48))
    mode = c.get("x_mode", rng.choice(("nominal", "nominal", "temporal", "quantitative")))
    percent = c.get("percent", rng.random() < 0.15)
    integer = c.get("integer", rng.random() < 0.3)
    day = date(rng.randint(2017, 2025), rng.randint(1, 9), rng.randint(1, 25))
    level = rng.choice((36, 55, 75) if percent else (65, 140, 360, 1200))
    step = level * rng.uniform(0.009, 0.021)
    if integer:
        step = max(step, 1)
    divisor = 100 if percent else 1

    def price(v):
        return quantize((round(v) if integer else v) / divisor, percent=percent, fraction=percent)

    phase = rng.random() * 2 * pi
    rows = []
    previous = level
    special = dict(zip(rng.sample(range(n), 4), ("doji", "flat", "upper", "lower")))
    if n < 24:
        special = {i: shape for i, shape in special.items() if shape != "flat"}
    for i in range(n):
        while day.weekday() >= 5:
            day += timedelta(days=1)
        x = i + 1 if mode == "quantitative" else day.isoformat()
        day += timedelta(days=1)
        gap = rng.gauss(0, 1.4 if rng.random() < 0.09 else 0.2)
        opening = max(3 * step, previous + gap * step)
        drift = {
            "rising": 0.53,
            "falling": -0.53,
            "sideways": 0.15 * (level - opening) / step,
            "oscillating": 1.35 * cos(phase + 4 * pi * i / n),
        }[family]
        closing = max(3 * step, opening + step * rng.gauss(drift, 0.92))
        shape = special.get(i)
        if shape in ("flat", "doji"):
            closing = opening
        high = max(opening, closing)
        low = min(opening, closing)
        if shape not in ("flat", "lower"):
            high += step * rng.uniform(0.55 if shape else 0, 1.45)
        if shape not in ("flat", "upper"):
            low -= step * rng.uniform(0.55 if shape else 0, 1.45)
        rows.append(dict(x=x, open=price(opening), close=price(closing), high=price(high), low=price(low)))
        previous = rows[-1]["close"] * divisor

    if mode == "temporal":
        start, end = (date.fromisoformat(r["x"]) for r in (rows[0], rows[-1]))
        # Yearless parsing uses a non-leap reference calendar. Display the year
        # explicitly when the interval needs it to preserve calendar distances.
        leap_day = isleap(start.year) and start <= date(start.year, 2, 29) <= end
        if start.year == end.year and not leap_day:
            for row in rows:
                row["x"] = row["x"][5:]
    lines = []
    if kind != "candlestick":
        base = c.get("period", rng.randint(2, 5))
        for period in range(base, base + 3 * count, 3):
            for i in range(period, n + 1):
                mean = sum(r["close"] for r in rows[i - period : i]) / period
                point = dict(x=rows[i - 1]["x"], y=quantize(mean, percent=percent, fraction=percent))
                if count > 1:
                    point["series"] = f"MA {period}"
                lines.append(point)
    return (
        rows,
        {},
        dict(
            x_mode=mode,
            percent=percent,
            integer=integer,
            lines=lines,
            body_mode=c.get("body_mode", rng.choice(("mixed", "solid", "hollow"))),
            direction_colors=rng.choice(
                (("#008364", "#cd3944"), ("#237933", "#b32753"), ("#007c78", "#d04726"))
            ),
            label_count=rng.randint(5, 9),
        ),
    )


def candle_spec(rows, mode, percent, title, lines, smooth):
    x = dict(field="x", type=mode, title="Session" if mode == "quantitative" else "Date")
    if mode == "nominal":
        x["sort"] = None
    low = dict(field="low", type="quantitative")
    if percent:
        low["axis"] = dict(format=PERCENT_FORMAT)
    layers = [
        dict(mark=dict(type="rule"), encoding=dict(y=low, y2=dict(field="high"))),
        dict(
            mark=dict(type="bar"),
            encoding=dict(y=dict(field="open", type="quantitative"), y2=dict(field="close")),
        ),
    ]
    if lines:
        enc = dict(y=dict(field="y", type="quantitative"))
        if "series" in lines[0]:
            enc["color"] = dict(field="series", type="nominal", sort=None)
        mark = dict(type="line")
        if smooth:
            mark["interpolate"] = "monotone"
        layers.append(dict(data=dict(values=lines), mark=mark, encoding=enc))
    result = dict(title=title) if title else {}
    result.update(data=dict(values=rows), encoding=dict(x=x), layer=layers)
    return attach_tables(result)


def project_candles(spec):
    spec = deepcopy(spec)
    normalize_daily_axis(spec)
    layers = spec["layer"]
    line = next((v for v in layers if v["mark"]["type"] == "line"), {})
    y = layers[0]["encoding"]["y"]
    return candle_spec(
        spec["data"]["values"],
        spec["encoding"]["x"]["type"],
        y.get("axis", {}).get("format") == PERCENT_FORMAT,
        spec.get("title"),
        line.get("data", {}).get("values", []),
        line.get("mark", {}).get("interpolate") == "monotone",
    )


def validate_candles(spec):
    rows = spec["data"]["values"]
    mode = spec["encoding"]["x"]["type"]
    if not rows or mode not in ("nominal", "temporal", "quantitative") or project_candles(spec) != spec:
        raise ValueError("Invalid Compact candlestick structure")
    xs = [r["x"] for r in rows]
    if sorted(set(xs)) != xs:
        raise ValueError("Expected ordered unique trading sessions")
    for r in rows:
        if list(r) != ["x", "open", "close", "high", "low"] or not (
            r["low"] <= min(r["open"], r["close"]) <= max(r["open"], r["close"]) <= r["high"]
        ):
            raise ValueError("Invalid OHLC observation")
    if len(spec["layer"]) == 3:
        points = spec["layer"][2]["data"]["values"]
        fields = ["x", "y"] + (["series"] if "series" in points[0] else [])
        for p in points:
            if list(p) != fields or p["x"] not in xs or not isfinite(p["y"]):
                raise ValueError("Invalid overlay observation")


def style_candles(spec, cfg, colors):
    rows = spec["data"]["values"]
    n = len(rows)
    x = spec["encoding"]["x"]
    ticks = cfg.get("label_count", 6)
    spacing = spec["width"] / n
    if x["type"] == "nominal":
        x["axis"] = dict(values=[r["x"] for r in rows[:: max(1, round(n / ticks))]], labelAngle=-35)
    else:
        x["scale"] = dict(padding=spacing / 2, nice=False)
        x["axis"] = dict(tickCount=ticks)
        if x["type"] == "temporal":
            spacing *= 0.68
            normalize_daily_axis(spec, drawing=True)
        else:
            x["scale"]["zero"] = False
            x["axis"]["tickMinStep"] = 1
    wick, body, *overlay = spec["layer"]
    for unit in spec["layer"]:
        unit["encoding"]["y"].update(scale=dict(zero=False), title=None)
    up, down = cfg.get("direction_colors", ("#008364", "#cd3944"))
    stroke = dict(condition=dict(test="datum.close >= datum.open", value=up), value=down)
    wick["encoding"]["stroke"] = stroke
    wick["mark"]["strokeWidth"] = 1.3
    body["mark"].update(size=max(3, round(spacing * 0.61)), strokeWidth=1.5, orient="vertical")
    body["encoding"]["stroke"] = deepcopy(stroke)
    background = spec["config"]["view"]["fill"]
    fill = deepcopy(stroke)
    mode = cfg.get("body_mode", "mixed")
    if mode != "solid":
        fill["condition"]["value"] = background
    body["encoding"]["fill"] = dict(value=background) if mode == "hollow" else fill
    if overlay:
        line = overlay[0]
        line["mark"]["strokeWidth"] = 2
        if "color" in line["encoding"]:
            line["encoding"]["color"].update(scale=dict(range=colors), legend=dict(title=None))
        else:
            line["mark"]["color"] = colors[0]


def audit_candles(rows, observations, spec):
    expected = {"rule": rows, "rect": rows}
    if len(spec["layer"]) == 3:
        expected["line"] = spec["layer"][2]["data"]["values"]
    for mark, table in expected.items():
        actual = []
        for item in observations:
            if item["mark_type"] == mark:
                row = {key: item["datum"].get(key) for key in table[0]}
                if spec["encoding"]["x"]["type"] == "temporal":
                    value = row["x"]
                    day = (
                        date.fromisoformat(value[:10])
                        if isinstance(value, str)
                        else datetime.fromtimestamp(value / 1000, timezone.utc).date()
                    )
                    row["x"] = day.isoformat()[5:] if len(table[0]["x"]) == 5 else day.isoformat()
                actual.append(row)
        if Counter(map(observation_key, actual)) != Counter(map(observation_key, table)):
            return [f"Incorrect {mark} coverage in OHLC drawing"]
    return []
