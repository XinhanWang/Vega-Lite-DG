"""Training drawing precision, metadata and serialization order."""
import copy
import math
from pathlib import Path
import tempfile
import unittest

from adapter import build_pair
from compact import normalize
from drawing_precision import matches_precision_spec, precision_spec, write_precision_spec
from generation.core import sample_config
from render_support import render_specs
from test_adapter import fixture
from workflow.io import dump, read


class DrawingPrecisionTests(unittest.TestCase):
    def bar(self):
        cfg = fixture("barh_1")
        cfg["bar_height"] = .5593874263899874
        cfg["style"]["title_pad"] = 23.75934880181837
        cfg["hatch"] = "x"
        full = build_pair("barh_1", cfg)[0]
        return full

    def test_only_drawing_values_are_shortened(self):
        full = self.bar()
        before = copy.deepcopy(full)
        target = precision_spec(full)
        self.assertEqual(full, before)
        self.assertEqual(target["title"]["offset"], 23.76)
        original_row = full["data"]["values"][0]
        row = target["data"]["values"][0]
        self.assertEqual(set(row), set(original_row))
        self.assertNotEqual(row["category_lower"], original_row["category_lower"])
        self.assertEqual(row["category_lower"], row["plot_y0"])
        self.assertEqual(row["category_upper"], row["plot_y1"])
        self.assertEqual(row["value"], original_row["value"])
        self.assertEqual(row["plot_x0"], original_row["plot_x0"])
        self.assertEqual(row["plot_x1"], original_row["plot_x1"])
        hatches = [layer for layer in full["layer"] if layer.get("name", "").startswith("__vsr_decoration_hatch_")]
        self.assertTrue(hatches)
        target_hatches = [layer for layer in target["layer"] if layer.get("name", "").startswith("__vsr_decoration_hatch_")]
        for source, updated in zip(hatches, target_hatches, strict=True):
            self.assertEqual(source["name"], updated["name"])
            self.assertEqual(len(source["data"]["values"]), len(updated["data"]["values"]))
        self.assertEqual(precision_spec(target), target)

    def test_axis_positions_that_would_merge_keep_more_digits(self):
        raw = self.bar()
        first = raw["data"]["values"][0]
        first["category_upper"] = first["category_lower"] + 1e-7
        first["plot_y1"] = first["category_upper"]
        target = precision_spec(raw)
        projected = target["data"]["values"][0]
        self.assertLess(projected["category_lower"], projected["category_upper"])

    def test_exact_observations_survive_pie_and_boxplot(self):
        for kind, control in (("pie", {"value_mode": "percent", "donut": True}),
                              ("boxplot", {"outlier_mode": "injected"})):
            with self.subTest(kind=kind):
                full, _, _ = build_pair(kind, sample_config(kind, 53, control))
                target = precision_spec(full)
                self.assertEqual(target["data"], full["data"])
                if kind == "pie":
                    start, end = target["encoding"]["theta"]["scale"]["range"]
                    self.assertAlmostEqual(end - start, math.tau, delta=.0001)
                for left, right in zip(target["layer"], full["layer"], strict=True):
                    self.assertEqual(left.get("data"), right.get("data"))

    def test_axis_limits_and_generated_numeric_aliases_are_shortened(self):
        full = build_pair("line_1", fixture("line_1"))[0]
        label = "1.0781166348899054"
        row = full["data"]["values"][0]
        row.update(x=1.08, x_label=label, category=label)
        x = full["layer"][0]["encoding"]["x"]
        x["scale"]["domain"] = [-1.6209670541984014, 1.4139960400787526]
        x["axis"]["values"] = [float(label)]
        x["axis"]["labelExpr"] = '({"' + label + '":"' + label + '"})[toString(datum.value)]'
        full["usermeta"]["plot_layout"]["source_limits"]["x"] = x["scale"]["domain"][:]
        target = precision_spec(full)
        prepared = target["layer"][0]["encoding"]["x"]
        self.assertEqual(target["data"]["values"][0]["x_label"], "1.08")
        self.assertEqual(target["data"]["values"][0]["category"], "1.08")
        self.assertEqual(prepared["scale"]["domain"], [-1.621, 1.414])
        tick = str(prepared["axis"]["values"][0])
        self.assertIn('"' + tick + '":"1.0781"', prepared["axis"]["labelExpr"])
        self.assertNotIn(label, prepared["axis"]["labelExpr"])
        self.assertIn(label, x["axis"]["labelExpr"])

    def test_only_table_semantics_remain_in_native_metadata(self):
        full = build_pair("scatter_1", fixture("scatter_1"))[0]
        full["usermeta"]["chartType"] = "scatter"
        layout = full["usermeta"]["plot_layout"]
        layout["mark_padding"] = [{"mark": "point", "x_px": 5.5952565512, "y_px": 5.5952565512}]
        target = precision_spec(full)
        self.assertEqual(target["usermeta"], {
            "semantic": {"kind": "scatter_1"},
            "semantic_labels": {key: full["usermeta"]["semantic_labels"][key] for key in ("x_title", "y_title")},
            "table_export": full["usermeta"]["table_export"],
        })
        self.assertEqual(layout["mark_padding"][0]["x_px"], 5.5952565512)

    def test_observations_and_sort_positions_keep_exact_precision(self):
        full = build_pair("scatter_1", fixture("scatter_1"))[0]
        first, second = full["data"]["values"][:2]
        first.update(x=1.0000000002, plot_x=1.0000000002)
        second.update(x=1.0000000001, plot_x=1.0000000001)
        expected = normalize(full)
        target = precision_spec(full)
        self.assertEqual(target["data"]["values"][:2], [first, second])
        self.assertEqual(normalize(target)["data"], expected["data"])

    def test_legacy_calendar_rows_can_be_resaved_as_categorical(self):
        cfg = fixture("line_1")
        cfg.update(x_mode="temporal", x_labels=["Jan 2024", "Q2 2024", "2025"])
        full, compact, _ = build_pair("line_1", cfg)
        full["usermeta"]["semantic"].update(x_mode="temporal", temporal_spacing="equal periods")
        for node in [full, *full["layer"]]:
            for row in node.get("data", {}).get("values", []):
                row.update(x_temporal="2024-01-01", temporal_granularity="month")
        before = copy.deepcopy(full)
        projected = precision_spec(full)
        self.assertEqual(full, before)
        self.assertEqual(normalize(projected), compact)
        self.assertEqual(projected["usermeta"]["semantic"]["x_mode"], "categorical")
        self.assertNotIn("x_temporal", str(projected))
        self.assertNotIn("temporal_granularity", str(projected))
        self.assertTrue(matches_precision_spec(full, precision_spec(full, legacy=True)))
        self.assertTrue(matches_precision_spec(full, precision_spec(full, legacy_calendar=True)))

    def test_value_label_positions_use_axis_precision_without_rounding_observations(self):
        full = self.bar()
        original_layer = full["layer"][0]
        value = 5.162708029289815
        label = {
            "name": "__vsr_decoration_value_labels_test",
            "data": {"values": [{"x": 0.6915, "y": value, "label": "0.6915"}]},
            "encoding": {
                "x": {"field": "x", "scale": original_layer["encoding"]["x"]["scale"]},
                "y": {"field": "y", "scale": original_layer["encoding"]["y"]["scale"]},
                "text": {"field": "label"},
            },
            "mark": "text",
        }
        full["layer"].append(label)
        target = precision_spec(full)
        self.assertEqual(target["layer"][-1]["data"]["values"], [{"x": .6915, "y": 5.1627, "label": "0.6915"}])
        self.assertEqual(full["layer"][-1]["data"]["values"][0]["y"], value)

    def test_writes_from_saved_full_without_touching_it(self):
        with tempfile.TemporaryDirectory() as directory:
            sample = Path(directory)
            source = sample / "full.vl.json"
            dump(source, self.bar())
            before = source.read_bytes()
            write_precision_spec(sample)
            self.assertEqual(source.read_bytes(), before)
            saved = read(sample / "precision.vl.json")
            self.assertEqual(saved, precision_spec(read(source)))
            self.assertEqual(list(saved)[:4], ["$schema", "title", "width", "height"])
            self.assertEqual(list(saved)[-1], "usermeta")

    def test_validation_checks_current_key_order_and_accepts_legacy_full_order(self):
        full = self.bar()
        current = precision_spec(full)
        self.assertTrue(matches_precision_spec(full, current))
        reversed_current = dict(reversed(list(current.items())))
        self.assertFalse(matches_precision_spec(full, reversed_current))
        previous = precision_spec(full, legacy=True)
        self.assertTrue(matches_precision_spec(full, previous))
        legacy = {key: previous[key] for key in full}
        legacy["usermeta"] = full["usermeta"]
        self.assertTrue(matches_precision_spec(full, legacy))
        self.assertFalse(matches_precision_spec(full, {**legacy, "width": legacy["width"] + 1}))

    def test_nested_combination_order_on_disk(self):
        bars = [{"Month": "Jan", "Region": "East", "Sales": 55}]
        breakdown = [{"Month": "Jan", "Region": "East", "Channel": "Retail", "Sales": 55}]
        growth = [{"Month": "Jan", "Growth (%)": .1}]
        bar_mark = {"size": 30, "type": "bar"}
        y = {"axis": {"format": ".0f", "values": [0, 100], "title": "Sales", "orient": "left"},
             "scale": {"nice": False, "domain": [0, 100]}, "stack": "zero", "type": "quantitative", "field": "Sales"}
        bar_encoding = {"color": {"legend": {"title": "Channel"}, "type": "nominal", "field": "Channel"}, "y": y}
        group = {
            "layer": [{"encoding": bar_encoding, "mark": bar_mark, "data": {"values": breakdown}},
                      {"encoding": {"y2": {"field": "Sales Upper"}, "y": {"field": "Sales Lower"}}, "mark": {"type": "rule"}}],
            "encoding": {"xOffset": {"type": "nominal", "field": "Region"}},
            "data": {"values": bars},
        }
        spec = {
            "usermeta": {"extensionRender": {"targetSide": 400}, "table_export": {"tables": [
                {"path": "/layer/0/data/values", "id": "sales"},
                {"path": "/layer/0/layer/0/data/values", "id": "sales_breakdown"},
                {"path": "/layer/1/data/values", "id": "growth"},
            ]}},
            "resolve": {"scale": {"y": "independent", "color": "independent"}},
            "layer": [group, {"mark": {"type": "line", "point": True}, "data": {"values": growth}}],
            "encoding": {"x": {"axis": {"title": "Month"}, "sort": ["Jan", "Feb"], "type": "nominal", "field": "Month"}},
            "height": 280, "title": "Monthly Sales and Growth by Region", "width": 420,
            "$schema": "https://vega.github.io/schema/vega-lite/v6.json",
        }
        with tempfile.TemporaryDirectory() as directory:
            sample = Path(directory)
            dump(sample / "full.vl.json", spec)
            write_precision_spec(sample)
            saved = read(sample / "precision.vl.json")
        self.assertEqual(list(saved), ["$schema", "title", "width", "height", "encoding", "layer", "resolve", "usermeta"])
        self.assertEqual(list(saved["encoding"]["x"]), ["field", "type", "sort", "axis"])
        self.assertEqual(list(saved["layer"][0]), ["data", "encoding", "layer"])
        self.assertEqual(list(saved["layer"][1]), ["data", "mark"])
        bar = saved["layer"][0]["layer"][0]
        self.assertEqual(list(bar), ["data", "mark", "encoding"])
        self.assertEqual(list(bar["mark"]), ["type", "size"])
        self.assertEqual(list(bar["encoding"]), ["y", "color"])
        self.assertEqual(list(bar["encoding"]["y"]), ["field", "type", "stack", "scale", "axis"])
        self.assertEqual(list(bar["encoding"]["y"]["scale"]), ["domain", "nice"])
        self.assertEqual(list(bar["encoding"]["y"]["axis"]), ["orient", "title", "values", "format"])
        self.assertEqual(list(bar["data"]["values"][0]), list(breakdown[0]))
        self.assertEqual(list(saved["usermeta"]), ["table_export"])
        for table, expected in zip(saved["usermeta"]["table_export"]["tables"], [bars, breakdown, growth], strict=True):
            self.assertEqual(list(table), ["id", "path"])
            pointer = saved
            for key in table["path"].split("/")[1:]:
                pointer = pointer[int(key)] if isinstance(pointer, list) else pointer[key]
            self.assertEqual(pointer, expected)

    def test_shared_hatch_axis_does_not_acquire_a_compilation_conflict(self):
        full = self.bar()
        for layer in full["layer"]:
            axis = layer.get("encoding", {}).get("x", {}).get("axis")
            if isinstance(axis, dict):
                axis["labelPadding"] = 7.058387626550617
        training = precision_spec(full)
        original, projected = render_specs([full, training])
        self.assertEqual(original["warnings"], projected["warnings"])
        for layer in training["layer"]:
            axis = layer.get("encoding", {}).get("x", {}).get("axis")
            if isinstance(axis, dict):
                self.assertEqual(axis["labelPadding"], 7.06)

    def test_real_vega_bars_draw_with_subpixel_drift(self):
        full = self.bar()
        original, projected = render_specs([full, precision_spec(full)])
        self.assertEqual(original["warnings"], projected["warnings"])
        self.assertEqual([item["text"] for item in original["labels"]],
                         [item["text"] for item in projected["labels"]])
        for left, right in zip(original["marks"], projected["marks"], strict=True):
            self.assertEqual((left["name"], left["row_id"]), (right["name"], right["row_id"]))
            for field in ("x", "y", "width", "height"):
                if field in left:
                    self.assertLessEqual(abs(left[field] - right[field]), .1)
