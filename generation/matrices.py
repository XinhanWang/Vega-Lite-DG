"""Position domains and scientific observations for heatmaps and bubbles."""

import json

import numpy as np

from precision import quantize

from .distributions import edges


def matrix(rng, mode, h, w):
    y, x = np.indices((h, w))
    if mode == "correlation":
        factors = rng.normal(size=(120, 3))
        variables = factors @ rng.normal(size=(3, max(h, w))) + rng.normal(size=(120, max(h, w)))
        return np.corrcoef(variables.T)[:h, :w]
    if mode == "confusion":
        weights = rng.uniform(0.02, 0.2, (h, w)) + (x == y) * 3
        return np.array([rng.multinomial(100, row / row.sum()) for row in weights])
    if mode == "diagonal":
        return np.exp(-abs(x - y) / 1.5)
    if mode == "cluster":
        return rng.uniform(0, 0.3, (h, w)) + (x // 3 == y // 3) * 0.7
    if mode == "gradient":
        return x / w + y / h
    if mode == "hotspots":
        return sum(
            np.exp(-((x - rng.uniform(0, w)) ** 2 + (y - rng.uniform(0, h)) ** 2) / 4) for _ in range(3)
        )
    if mode == "periodic":
        values = np.sin(4 * np.pi * x / w + y * 0.58)
        values[np.abs(values) < 1e-12] = 0
        return values
    return rng.uniform(0, rng.choice([1, 25, 100]), (h, w))


def positions(axis, labels, used, bubble):
    """Studio numbers empty positions differently for the two chart families."""
    repeated = len(set(labels)) < len(labels)
    field = axis + "_id" if repeated else axis
    keys = labels.copy()
    empty = set(range(len(labels))) - set(used)
    extra = {}
    if repeated:
        number = 0
        seen = set()
        for i, label in enumerate(labels):
            if bubble and i in empty and label not in seen:
                seen.add(label)
                continue
            number += 1
            keys[i] = axis.upper() + str(number)
            if bubble and i in empty:
                extra[keys[i]] = label
    order = sorted(set(used))
    sort = [keys[i] for i in order] if (bubble or not empty) and list(dict.fromkeys(used)) != order else None
    definition = dict(field=field, type="ordinal" if repeated and not bubble else "nominal", sort=sort)
    if empty:
        definition["scale"] = dict(domain=keys)
        if extra:
            definition["axis"] = dict(labelExpr=json.dumps(extra, separators=(",", ":")) + "[datum.value]")
        if repeated and not bubble:
            definition["axis"] = dict(values=labels)
    return definition, [{axis: label, field: key} for label, key in zip(labels, keys)]


def heatmap(rng, kind, mode, c):
    h = c["row_count"]
    w = c["column_count"]
    m = matrix(rng.np, mode, h, w)
    rate = c.get("missing_rate", rng.py.choice((0, 0.05, 0.13)))
    blank = c.get("empty_axis", rng.py.choice(("none",) * 7 + ("x", "y")) if rate else "none")
    indices = [
        (i, j)
        for j in range(h)
        for i in range(w)
        if not (
            blank == "x"
            and i == 0
            or blank == "y"
            and j == 0
            or mode == "upper"
            and i < j
            or mode == "lower"
            and i > j
        )
    ]
    cells = {}
    for i, j in indices:
        roll = rng.py.random()
        if roll >= rate or not cells:
            cells[i, j] = quantize(m[j, i])
        elif roll < rate / 2:
            cells[i, j] = None
    enc, coords = {}, {}
    for k, (a, n) in enumerate(zip("xy", (w, h))):
        used = [pair[k] for pair in cells]
        if kind[-2 + k] == "d":
            labels = [chr(65 + i) for i in range(n)]
            if c.get("repeat_" + a, rng.py.random() < 0.2):
                labels[-1] = labels[0]
                if rng.py.random() < 0.15:
                    labels[0] = labels[-1] = ""
            enc[a], coords[a] = positions(a, labels, used, False)
        else:
            ticks = edges(rng.np, 0, n * 5, n, c.get("bin_mode", rng.py.choice(("equal", "unequal"))))
            ticks = [quantize(t) for t in ticks]
            intervals = list(zip(ticks, ticks[1:]))
            if a == "y":
                intervals.reverse()
            coords[a] = [{a: l, a + "2": r} for l, r in intervals]
            enc[a] = dict(field=a, type="quantitative")
            enc[a + "2"] = dict(field=a + "2")
            if len(set(used)) < n:
                if min(used) > 0 or max(used) < n - 1:
                    enc[a]["scale"] = dict(domain=[ticks[0], ticks[-1]])
                enc[a]["axis"] = dict(values=[v for pair in intervals for v in pair])
        enc[a] = {
            **{k: v for k, v in enc[a].items() if k in ("field", "type", "sort")},
            "title": ("Column" if a == "x" else "Row")
            if kind[-2 + k] == "d"
            else ("Distance" if a == "x" else "Depth"),
            **{k: v for k, v in enc[a].items() if k in ("scale", "axis")},
        }
    enc["color"] = dict(field="value", type="quantitative", title=mode.capitalize())
    rows = [{**coords["x"][i], **coords["y"][j], "value": v} for (i, j), v in cells.items()]
    return (
        rows,
        enc,
        dict(
            show_values=c.get("show_values", rng.py.choice((False, True))),
            scheme=rng.py.choice(("redblue", "purpleorange"))
            if m.min() < 0
            else rng.py.choice(("blues", "viridis", "tealblues", "plasma")),
        ),
    )


def bubble(rng, kind, mode, c):
    orientation = c.get("orientation", rng.py.choice(("horizontal", "vertical")))
    if kind in ("bubble_nq", "bubble_n"):
        if "repeat_x" in c:
            orientation = "horizontal"
        elif "repeat_y" in c:
            orientation = "vertical"
    a = "x" if orientation == "horizontal" else "y"
    axes = {"bubble_n": a, "bubble_nn": "xy", "bubble_nq": a, "bubble_qq": ""}[kind]
    n = c.get("category_count", rng.py.randint(5, 8))
    show = c.get("show_values", rng.py.random() < 0.35 or c.get("show_size_legend") is False)
    legend = c.get("show_size_legend", not show or rng.py.choice((True, False)))
    if kind == "bubble_qq":
        length = c.get("point_count", rng.py.randint(8, 20))
        # Stratify centers so numeric labels have unambiguous owners.
        slots = rng.py.sample(range(30), length)
        pairs = sorted(
            (i % 6 * 15 + rng.py.randint(4, 10), i // 6 * 18 + rng.py.randint(4, 11)) for i in slots
        )
        if not show and rng.py.random() < 0.4:
            x, y = pairs[0]
            pairs[1] = (x + 3, y + 3)
            pairs.sort()
    elif kind == "bubble_nn":
        pairs = [(i, j) for j in range(5) for i in range(n) if rng.py.random() > 0.25 or i == j]
    else:
        pairs = [(i, rng.py.randint(1, 100)) if a == "x" else (rng.py.randint(1, 100), i) for i in range(n)]
    enc, coords = {}, {}
    for k, axis in enumerate("xy"):
        if axis in axes and c.get("missing_category", rng.py.random() < 0.18):
            pairs = [pair for pair in pairs if pair[k] != 1]
    for k, axis in enumerate("xy"):
        if axis in axes:
            labels = [chr(65 + i) for i in range(5 if axis == "y" and kind == "bubble_nn" else n)]
            if c.get("repeat_" + axis, rng.py.random() < 0.22):
                labels[-1] = labels[0]
            enc[axis], coords[axis] = positions(axis, labels, [pair[k] for pair in pairs], True)
            enc[axis]["title"] = "Group" if axis == "x" else "Region"
        elif kind != "bubble_n":
            enc[axis] = dict(field=axis, type="quantitative", title="Duration" if k == 0 else "Score")
    if mode == "series":
        enc["color"] = dict(field="series", type="nominal", sort=None)
    if mode == "continuous":
        enc["color"] = dict(field="color", type="quantitative", title="Index")
    enc["size"] = dict(field="size", type="quantitative")
    if not legend:
        enc["size"]["legend"] = None
    else:
        enc["size"]["title"] = rng.py.choice(("Volume", "Count", "Weight"))
    rows = []
    for i, pair in enumerate(pairs):
        row = {}
        for axis, index in zip("xy", pair):
            if axis in coords:
                row.update(coords[axis][index])
            elif axis in enc:
                row[axis] = index
        row["size"] = rng.py.randint(10 if show else 5, 99)
        if mode == "continuous":
            row["color"] = rng.py.randint(1, 100)
        if mode == "series":
            row["series"] = ("North", "South", "West")[i % 3]
        rows.append(row)
    return (
        rows,
        enc,
        dict(
            show_values=show,
            show_size_legend=legend,
            orientation=orientation,
            scheme=rng.py.choice(("viridis", "plasma", "blues")),
        ),
    )
