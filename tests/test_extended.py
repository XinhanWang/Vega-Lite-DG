"""Native scientific charts against Chart-Annotation-Studio main ea04ea7."""

import json
import os
import shutil
import subprocess
import unittest
from pathlib import Path

from render_support import render_specs

from adapter import build_pair, normalize
from compact import validate_target
from compact_display import render_spec
from drawing_precision import precision_spec
from export_precision_tables import table_export_spec
from generation.core import sample_config
from generation.extended_controls import (
    AREAS,
    BUBBLES,
    CANDLES,
    EXTENDED,
    HEATMAPS,
    HISTOGRAMS,
    VIOLIN_STAT_WEIGHTS,
    VIOLINS,
)
from generation.sampling_policy import plan
from generation.violins import FIELDS, STATS

ROOT = Path(__file__).resolve().parents[1]


def pair(kind, seed=18, **controls):
    cfg = sample_config(kind, seed, controls)
    return build_pair(kind, cfg, precision_v1=True)[:2]


class ScientificCharts(unittest.TestCase):
    def test_projection_and_preview(self):
        for kind in EXTENDED:
            with self.subTest(kind=kind):
                full, compact = pair(kind)
                validate_target(compact)
                precision = precision_spec(full)
                self.assertEqual(json.dumps(precision_spec(precision)), json.dumps(precision))
                prefix = ["$schema", "title", "width", "height", "data"]
                self.assertEqual(
                    list(precision)[: list(precision).index("data") + 1],
                    [key for key in prefix if key in precision],
                )
                self.assertEqual(list(precision)[-2:], ["config", "usermeta"])
                self.assertEqual(list(precision["data"]["values"][0]), list(compact["data"]["values"][0]))
                self.assertEqual(table_export_spec(precision), compact)
                tables = [{"id": "data", "path": "/data/values"}]
                if kind in CANDLES[1:]:
                    tables.append({"id": "lines", "path": "/layer/2/data/values"})
                self.assertEqual(compact["usermeta"]["table_export"]["tables"], tables)
                for view in (compact, full, precision, render_spec(compact)):
                    self.assertNotIn('"transform":', json.dumps(view))
                    self.assertEqual(view["data"]["values"], compact["data"]["values"])
                    self.assertEqual(normalize(view), compact)
                    json.dumps(view, allow_nan=False)

    def test_area(self):
        for kind in AREAS:
            for mode in ("nominal", "quantitative"):
                for baseline in ("zero", "nonzero", "dynamic"):
                    _, gt = pair(kind, x_mode=mode, baseline_mode=baseline)
                    enc = gt["encoding"]
                    field = "category" if mode == "nominal" else "x"
                    self.assertEqual(enc["x"]["field"], field)
                    self.assertIsNone(enc["y"]["stack"])
                    self.assertEqual(enc["y2"], {"field": "baseline"})
                    last = {}
                    for row in gt["data"]["values"]:
                        self.assertEqual(list(row)[:3], [field, "y", "baseline"])
                        if row.get("stack_order"):
                            self.assertEqual(last[row[field]], row["baseline"])
                        elif baseline == "zero":
                            self.assertEqual(row["baseline"], 0)
                        last[row[field]] = row["y"]

    def test_histogram(self):
        for kind in HISTOGRAMS:
            for value in ("density", "frequency", "percent", "count"):
                for bins in ("equal", "unequal"):
                    _, gt = (
                        pair(kind, bin_mode=bins, value_mode=value, series_count=2, bin_count=10)
                        if not kind.endswith("_1")
                        else pair(kind, bin_mode=bins, value_mode=value, bin_count=10)
                    )
                    rows = gt["data"]["values"]
                    b, v = "xy" if "_v_" in kind else "yx"
                    self.assertEqual(gt["encoding"][b]["bin"], "binned")
                    bounds = sorted(set((r["bin_start"], r["bin_end"]) for r in rows))
                    self.assertEqual(len(bounds), 10)
                    self.assertEqual(len({round(y - x, 6) for x, y in bounds}) == 1, bins == "equal")
                    self.assertTrue(all(a[1] == b[0] for a, b in zip(bounds, bounds[1:])))
                    if value == "percent":
                        self.assertEqual(gt["encoding"][v]["axis"]["format"], ".4~p")
                    if value == "count":
                        self.assertTrue(all(type(r["value"]) is int for r in rows))
                    else:
                        mass = sum(
                            r["value"] * (r["bin_end"] - r["bin_start"] if value == "density" else 1)
                            for r in rows
                        )
                        self.assertAlmostEqual(mass, 2 if kind.endswith("_n") else 1, delta=0.002)
                    if kind.endswith("_stack"):
                        self.assertEqual(
                            list(rows[0]), ["bin_start", "bin_end", "value", "stack_order", "series"]
                        )

    def test_native_grid_labels(self):
        for kind in HISTOGRAMS + HEATMAPS:
            for show in (True, False):
                with self.subTest(kind=kind, show=show):
                    opts = dict(bin_mode="unequal") if kind != "heatmap_dd" else {}
                    if kind in HISTOGRAMS:
                        opts.update(bin_count=7, value_mode="percent")
                    else:
                        opts.update(row_count=6, column_count=6, missing_rate=0.35)
                    full, gt = pair(kind, 12, show_values=show, **opts)
                    precision = precision_spec(full)
                    self.assertEqual(table_export_spec(precision), gt)
                    self.assertEqual(precision_spec(precision), precision)
                    rows = gt["data"]["values"]
                    for view in (full, precision, gt, render_spec(gt)):
                        self.assertNotIn('"transform":', json.dumps(view))
                        self.assertEqual(view["data"]["values"], rows)
                    if kind in HEATMAPS:
                        missing = [r for r in rows if r["value"] is None]
                        self.assertTrue(missing)
                        layer = precision["layer"][1]
                        text = layer["encoding"]["text"]
                        if show:
                            self.assertNotIn("data", layer)
                            self.assertEqual(
                                text["condition"], dict(test="!isValid(datum.value)", value="NA")
                            )
                        else:
                            self.assertEqual(text, dict(value="NA"))
                            self.assertEqual(len(layer["data"]["values"]), len(missing))
                    elif not show:
                        self.assertNotIn("layer", precision)
                    elif kind.endswith("_stack"):
                        labels = precision["layer"][1]["data"]["values"]
                        self.assertEqual(len(labels), sum(r["value"] > 0 for r in rows))
                        for point, row in zip(labels, (r for r in rows if r["value"] > 0), strict=True):
                            low = sum(
                                r["value"]
                                for r in rows
                                if r["bin_start"] == row["bin_start"]
                                and r["stack_order"] < row["stack_order"]
                            )
                            self.assertAlmostEqual(point["center"], low + row["value"] / 2)
                            self.assertAlmostEqual(point["mid"], (row["bin_start"] + row["bin_end"]) / 2)
                            self.assertEqual(point["value"], row["value"])
                    else:
                        self.assertNotIn("data", precision["layer"][1])

    def test_legacy_grid_label_projection(self):
        for kind in ("histogram_v_1", "heatmap_cc"):
            with self.subTest(kind=kind):
                opts = dict(missing_rate=0) if kind == "heatmap_cc" else {}
                full, gt = pair(kind, show_values=True, **opts)
                expected = precision_spec(full)
                layer = full["layer"][1]
                if kind == "histogram_v_1":
                    layer["transform"] = [{"calculate": "(datum.bin_start + datum.bin_end)/2", "as": "mid"}]
                    layer["encoding"]["x"] = dict(field="mid", type="quantitative")
                else:
                    layer["transform"] = [{"filter": "isValid(datum.value)"}]
                    for axis in "xy":
                        layer["transform"].append(
                            {"calculate": f"(datum.{axis}+datum.{axis}2)/2", "as": axis + "_mid"}
                        )
                        layer["encoding"][axis] = dict(field=axis + "_mid", type="quantitative")
                self.assertEqual(precision_spec(full), expected)
                self.assertEqual(normalize(full), gt)
                layer["transform"].append({"filter": "datum.value > 5"})
                self.assertEqual(precision_spec(full)["layer"][1]["transform"], layer["transform"])

    def test_sparse_axes(self):
        for kind in HEATMAPS:
            _, gt = pair(kind, matrix_mode="periodic", row_count=8, column_count=8, missing_rate=0.4)
            values = [r["value"] for r in gt["data"]["values"]]
            self.assertIn(0, values)
            self.assertIn(None, values)
            self.assertLess(len(values), 64)
        _, gt = pair("heatmap_dd", repeat_x=True, repeat_y=False, empty_axis="x", missing_rate=0)
        self.assertEqual(gt["encoding"]["x"]["field"], "x_id")
        self.assertEqual(gt["encoding"]["y"]["field"], "y")
        self.assertEqual(gt["encoding"]["x"]["scale"]["domain"][0], "X1")
        self.assertEqual(gt["data"]["values"][0]["x_id"], "X2")
        _, gt = pair("heatmap_cc", empty_axis="y", missing_rate=0, row_count=6)
        self.assertEqual(len(gt["encoding"]["y"]["axis"]["values"]), 12)
        self.assertEqual(gt["encoding"]["y"]["scale"]["domain"], [0, 30])

    def test_bubbles(self):
        for kind in BUBBLES:
            with self.assertRaises(ValueError):
                pair(kind, show_size_legend=False, show_values=False)
            for mode in ("continuous", "series", "none"):
                for legend in (True, False):
                    full, gt = pair(kind, color_mode=mode, show_size_legend=legend, show_values=not legend)
                    enc = full.get("layer", [full])[0]["encoding"]
                    self.assertEqual(
                        enc["size"]["scale"], dict(type="linear", domain=[0, 100], range=[0, 1444])
                    )
                    if legend:
                        self.assertTrue(enc["size"]["legend"]["values"])
                    else:
                        self.assertEqual(full["layer"][1]["encoding"]["text"]["field"], "size")
                    for view in (full, precision_spec(full), gt, render_spec(gt)):
                        self.assertNotIn('"transform":', json.dumps(view))
                    self.assertNotIn("size_relative", json.dumps(gt))
                    self.assertEqual("color" in enc, mode != "none")
        for orientation, axis in (("horizontal", "x"), ("vertical", "y")):
            _, gt = pair("bubble_n", orientation=orientation, missing_category=True)
            self.assertIn("domain", gt["encoding"][axis]["scale"])
            self.assertNotIn("y" if axis == "x" else "x", gt["encoding"])

    def test_legacy_bubble_label_filter(self):
        full, gt = pair("bubble_nq", show_values=True, show_size_legend=True)
        expected = precision_spec(full)
        label = full["layer"][1]
        label["transform"] = [{"filter": "isValid(datum.size)"}]
        self.assertEqual(precision_spec(full), expected)
        self.assertEqual(table_export_spec(expected), gt)
        self.assertIn("transform", label)
        label["transform"] = [{"filter": "datum.size > 50"}]
        self.assertEqual(precision_spec(full)["layer"][1]["transform"], label["transform"])

    def test_contours(self):
        for kind in VIOLINS:
            for direction in ("horizontal", "vertical"):
                for mode in (*STATS, "partial"):
                    controls = dict(
                        category_count=3, orientation=direction, statistics_mode=mode, contour_points=18
                    )
                    if kind == "violin_n":
                        controls.update(series_count=3, missing_series=False)
                    _, gt = pair(kind, **controls, percent=True)
                    _, raw = pair(kind, **controls, percent=False)
                    self.assertEqual(
                        gt["usermeta"]["chartType"], "violin_grouped" if kind == "violin_n" else "violin"
                    )
                    self.assertEqual("facet" in gt, mode != "none")
                    rows = gt["data"]["values"]
                    self.assertEqual(
                        sum("value" in r for r in rows),
                        18 * 3 * {"violin_n": 3, "violin_split": 2, "violin_1": 1}[kind],
                    )
                    for row in rows:
                        if "value" in row:
                            self.assertTrue(0 <= row["value"] <= 1)
                            self.assertTrue(-0.5 <= row["width_left"] <= row["width_right"] <= 0.5)
                            if kind != "violin_n":
                                self.assertTrue(row["width_left"] <= 0 <= row["width_right"])
                            if kind == "violin_split":
                                self.assertEqual(row["width_left"] * row["width_right"], 0)
                        elif mode != "partial":
                            self.assertEqual(set(row) & set(FIELDS), set(STATS[mode]))
                    self.assertEqual(len(rows), len(raw["data"]["values"]))

    def test_violin_drawing_styles_preserve_compact(self):
        for kind in VIOLINS:
            for orientation, axis in (("horizontal", "x"), ("vertical", "y")):
                controls = dict(orientation=orientation, category_count=3, statistics_mode="box")
                _, reference = pair(kind, **controls)
                for box, median in (
                    ("line", "tick"),
                    ("hollow", "point"),
                    ("filled", "point"),
                ):
                    with self.subTest(kind=kind, orientation=orientation, box=box):
                        full, gt = pair(
                            kind,
                            **controls,
                            box_style=box,
                            median_style=median,
                            whisker_style="dashed",
                        )
                        self.assertEqual(json.dumps(gt), json.dumps(reference))
                        for view in (full, precision_spec(full)):
                            marks = {
                                layer["encoding"][axis]["field"]: layer["mark"]
                                for layer in view["spec"]["layer"][1:]
                            }
                            self.assertEqual(marks["q1"]["type"], "rule" if box == "line" else "bar")
                            if box != "line":
                                self.assertEqual(marks["q1"]["orient"], orientation)
                                self.assertEqual(marks["q1"]["color"] == "white", box == "hollow")
                            self.assertEqual(marks["median"]["type"], median)
                            whiskers = [
                                layer["mark"]
                                for layer in view["spec"]["layer"][1:]
                                if {
                                    layer["encoding"][axis]["field"],
                                    layer["encoding"].get(axis + "2", {}).get("field"),
                                }
                                == {"upper", "lower"}
                            ]
                            self.assertTrue(whiskers)
                            for mark in whiskers:
                                self.assertEqual(mark["strokeDash"], [4, 2])
                            self.assertIn("median", view["title"]["subtitle"])
                            self.assertEqual(normalize(view), gt)
                        self.assertEqual(table_export_spec(precision_spec(full)), gt)

                for shape in ("diamond", "circle"):
                    full, gt = pair(kind, orientation=orientation, statistics_mode="bounds", mean_style=shape)
                    for view in (full, precision_spec(full)):
                        self.assertEqual(view["spec"]["layer"][-1]["mark"]["shape"], shape)
                        self.assertIn("mean", view["title"]["subtitle"])
                        self.assertEqual(normalize(view), gt)

    def test_violin_statistics_policy(self):
        self.assertEqual(
            VIOLIN_STAT_WEIGHTS,
            dict(none=25, median=15, mean=10, quartiles=10, simple_box=15, box=20, bounds=4, partial=1),
        )
        for kind in VIOLINS:
            policy = {"weighted": {kind: {"statistics_mode": [{"value": "partial", "weight": 1}]}}}
            _, controls = plan(kind, 7, policy)
            self.assertEqual(sample_config(kind, 7, controls)["statistics_mode"], "partial")
            _, controls = plan(kind, 7, policy, controls={"statistics_mode": "none"})
            self.assertEqual(sample_config(kind, 7, controls)["statistics_mode"], "none")

    def test_partial_omits_one_statistic_only(self):
        for kind in VIOLINS:
            for n in (1, 4):
                controls = dict(category_count=n)
                if kind == "violin_n":
                    controls.update(series_count=3, missing_series=n > 1)
                _, complete = pair(kind, statistics_mode="box", **controls)
                _, partial = pair(kind, statistics_mode="partial", **controls)
                omitted = []
                for before, after in zip(complete["data"]["values"], partial["data"]["values"], strict=True):
                    omitted.extend(before.keys() - after.keys())
                    self.assertEqual(after, {k: before[k] for k in after})
                self.assertEqual(len(omitted), 1)
                self.assertIn(omitted[0], ("lower", "upper", "median"))
                self.assertNotIn('"range": [1, 1]', json.dumps(partial))
                self.assertEqual(normalize(render_spec(partial)), partial)

    def test_grouped_offsets_sparse_ids_and_series_order(self):
        for direction in ("horizontal", "vertical"):
            for count in (2, 3, 4):
                full, gt = pair(
                    "violin_n",
                    category_count=3,
                    series_count=count,
                    orientation=direction,
                    statistics_mode="box",
                    percent=True,
                    side="both",
                    missing_series=True,
                    repeat_series=True,
                    repeat_category=True,
                )
                enc = gt["spec"]["layer"][0]["encoding"]
                domain = [f"S{i + 1}" for i in range(count)]
                self.assertEqual(enc["color"]["scale"]["domain"], domain)
                self.assertEqual(enc["color"]["field"], "series_id")
                facet = "row" if direction == "horizontal" else "column"
                self.assertEqual(gt["facet"][facet]["field"], "category_id")
                self.assertEqual(normalize(full), gt)
                self.assertEqual(normalize(render_spec(gt)), gt)
                self.assertEqual(table_export_spec(precision_spec(full)), gt)
                rows = gt["data"]["values"]
                self.assertFalse(any(r["category_id"] == "C1" and r["series_id"] == "S1" for r in rows))
                for row in rows:
                    center = (domain.index(row["series_id"]) - (count - 1) / 2) * 0.96 / count
                    if "value" in row:
                        self.assertNotIn("center", row)
                        self.assertAlmostEqual(
                            (row["width_left"] + row["width_right"]) / 2, center, delta=0.0001
                        )
                    else:
                        self.assertEqual("center" in row, center != 0)
                        self.assertAlmostEqual(row.get("center", 0), center)
        for kind in ("violin_split", "violin_n"):
            controls = {"missing_series": False} if kind == "violin_n" else {}
            _, gt = pair(kind, statistics_mode="none", **controls)
            self.assertNotIn("scale", gt["encoding"]["color"])
        for count in (1, 5):
            with self.assertRaises(ValueError):
                pair("violin_n", series_count=count)

    def test_condition_sampling(self):
        policy = {
            "ranges": {"violin_split": {"category_count": [4, 4]}},
            "weighted": {"violin_split": {"statistics_mode": [{"value": "box", "weight": 1}]}},
        }
        _, c = plan("violin_split", 5, policy)
        self.assertEqual(c, dict(category_count=4, statistics_mode="box"))

    @unittest.skipUnless(shutil.which("node"), "Node required")
    def test_table_exports(self):
        script = """
import {exportTables} from './export_tables.mjs';
import fs from 'node:fs';
import assert from 'node:assert/strict';
for (const [gt, projection] of JSON.parse(fs.readFileSync(0,'utf8'))) {
  const [table] = exportTables(gt);
  assert.equal(table.path,'/data/values');
  assert.deepEqual(table.rows,gt.data.values);
  assert(table.markdown.length && table.csv.length);
  assert.deepEqual(exportTables(gt), exportTables(projection));
}"""
        cases = [[c, table_export_spec(precision_spec(f))] for f, c in map(pair, EXTENDED)]
        subprocess.run(
            ["node", "--input-type=module", "-e", script],
            cwd=ROOT,
            text=True,
            input=json.dumps(cases),
            check=True,
        )

    def test_native_rendering(self):
        specs = []
        for kind in EXTENDED:
            f, c = pair(kind)
            specs.extend((f, precision_spec(f), render_spec(c)))
        for result in render_specs(specs):
            self.assertEqual(result["warnings"], [])
            self.assertIn("<svg", result["svg"])

    @unittest.skipUnless(os.getenv("STUDIO_ROOT"), "Set STUDIO_ROOT to a read-only Studio checkout")
    def test_studio_roundtrip(self):
        root = Path(os.environ["STUDIO_ROOT"])
        examples = json.loads((root / "tests/fixtures/area-nominal.json").read_text())
        cases = list(examples.values())
        for c in cases:
            c["usermeta"] = {"table_export": {"tables": [{"id": "data", "path": "/data/values"}]}}
        for name in (
            "heatmap/continuous-sparse-reversed",
            "bubble/sparse-matrix",
            "bubble/mixed-axes",
            "bubble/multi-calibrated",
        ):
            cases.append(json.loads((root / "examples" / (name + ".gt.json")).read_text()))
        for c in cases:
            self.assertEqual(normalize(render_spec(c)), c)
        cases.extend(pair(k, s)[1] for k in EXTENDED if k not in CANDLES for s in range(3))
        cases.append(
            pair(
                "violin_n",
                series_count=3,
                category_count=3,
                repeat_series=True,
                repeat_category=True,
                missing_series=True,
                statistics_mode="partial",
                percent=True,
            )[1]
        )
        script = r"""
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const app=fs.readFileSync('index.html','utf8').split('<script type="module">')[1].split('const $=id=>')[0];
const ctx=vm.createContext({console,performance,structuredClone,setTimeout,clearTimeout});
vm.runInContext(app+'globalThis.api={importSpec,makeSpec};',ctx);
for(const gt of JSON.parse(fs.readFileSync(0,'utf8'))) {
  const result=ctx.api.makeSpec(ctx.api.importSpec(gt));
  assert.equal(JSON.stringify(result),JSON.stringify(gt));
}"""
        subprocess.run(["node", "-e", script], cwd=root, text=True, input=json.dumps(cases), check=True)
