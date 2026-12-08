"""Keep native layouts, observations and standalone table projection in agreement."""

import copy
import unittest

from adapter import build_pair
from drawing_precision import precision_spec
from drawing_simplify import _scope
from export_precision_tables import table_export_spec
from precision_native import native_axes
from render_support import render_specs
from test_adapter import fixture


class NativePrecisionTests(unittest.TestCase):
    def build(self, kind, cfg):
        full, compact, _ = build_pair(kind, cfg, precision_v1=True)
        original = copy.deepcopy(full)
        precision = precision_spec(full)
        self.assertEqual(full, original)
        self.assertEqual(table_export_spec(precision), compact)
        self.assertEqual(precision_spec(precision), precision)
        return full, precision

    def test_grouped_bars_share_observations_with_interval_and_caps(self):
        for kind, category, value in [("barv_n", "x", "y"), ("barh_n", "y", "x")]:
            with self.subTest(kind=kind):
                cfg = fixture(kind)
                cfg.update(labels=["A", "B", "C"], series_names=["West", "East"],
                           offsets=[-.2, .2], hatches=[None, None])
                cfg[category + "lim"] = [-1, 3]
                _, precision = self.build(kind, cfg)
                encoding = native_axes(precision)
                self.assertEqual(encoding[category]["type"], "nominal")
                self.assertEqual(encoding[category + "Offset"]["field"], "series")
                self.assertEqual(encoding[value + "2"], {"datum": 0})
                units = list(_scope(precision))
                self.assertEqual([unit["mark"]["type"] for _, _, unit in units], ["bar", "errorbar"])
                self.assertEqual(units[1][1][category + "Offset"], encoding[category + "Offset"])
                self.assertEqual(units[1][1][value + "2"], {"field": "upper"})
                self.assertTrue(all(owner is precision for owner, _, _ in units))
                self.assertEqual(len(precision["data"]["values"]), 6)
                self.assertTrue(all(set(row) == {"category", "series", "value", "lower", "upper"}
                                    for row in precision["data"]["values"]))

    def test_single_series_intervals_use_native_errorbar_and_preserve_caps(self):
        cfg = fixture("barv_1")
        cfg.update(labels=["A", "B", "C"], capsize=3.5, error_kw={"elinewidth": 1.5, "capthick": 2})
        _, precision = self.build("barv_1", cfg)
        _, encoding, unit = next(entry for entry in _scope(precision) if entry[2]["mark"]["type"] == "errorbar")
        self.assertEqual(unit["mark"]["ticks"], {"size": 7, "thickness": 2})
        self.assertEqual(unit["mark"]["rule"], {"strokeWidth": 1.5})
        self.assertEqual(encoding["y"]["field"], "lower")
        self.assertEqual(encoding["y2"]["field"], "upper")

    def test_signed_stack_uses_zero_stack_only_for_matching_boundaries(self):
        cfg = fixture("barv_stack")
        cfg.update(labels=["A", "B", "C"], series_names=["Z", "A"],
                   matrix=[[1, -3, 0], [4, -5, 2]], bottoms=[[0, 0, 0], [1, -3, 0]])
        _, precision = self.build("barv_stack", cfg)
        encoding = native_axes(precision)
        self.assertEqual(encoding["y"]["stack"], "zero")
        self.assertEqual(encoding["order"], {"field": "series", "type": "nominal", "sort": "descending"})
        self.assertTrue(all(set(row) == {"category", "series", "value"}
                            for row in precision["data"]["values"]))

        cfg["bottoms"][1][0] = 2
        _, explicit = self.build("barv_stack", cfg)
        self.assertIsNone(native_axes(explicit))
        self.assertTrue(any("value_lower" in row for row in explicit["data"]["values"]))

    def test_irregular_slots_and_distinct_positions_with_the_same_label_fall_back(self):
        cfg = fixture("barv_n")
        cfg.update(labels=["A", "B", "C"], series_names=["West", "East"], offsets=[-.3, .1])
        _, precision = self.build("barv_n", cfg)
        self.assertIsNone(native_axes(precision))
        cfg.update(labels=["A", "A", "C"], offsets=[-.15, .15])
        _, precision = self.build("barv_n", cfg)
        self.assertIsNone(native_axes(precision))

    def test_nominal_line_uses_labels_and_retains_selected_points(self):
        cfg = fixture("line_1")
        cfg.update(x_mode="categorical", x_labels=["C", "B", "A"], markevery=[2])
        _, precision = self.build("line_1", cfg)
        encoding = native_axes(precision)
        self.assertEqual(encoding["x"]["sort"], ["C", "B", "A"])
        self.assertEqual(encoding["x"]["field"], "x")
        self.assertNotIn("labelExpr", encoding["x"]["axis"])
        point = next(unit for _, _, unit in _scope(precision) if unit["mark"]["type"] == "point")
        self.assertEqual([row["x"] for row in point["data"]["values"]], ["C", "A"])

    def test_numeric_path_retreat_and_scatter_repetitions(self):
        cfg = fixture("line_1")
        cfg["x_values"] = [.2, 2, 1.7]
        _, precision = self.build("line_1", cfg)
        self.assertEqual([row["path_order"] for row in precision["data"]["values"]], [0, 1, 2])
        self.assertEqual(native_axes(precision)["order"]["field"], "path_order")

        cfg = fixture("scatter_1")
        full, precision = self.build("scatter_1", cfg)
        self.assertEqual([(r["x"], r["y"]) for r in precision["data"]["values"]],
                         [(r["x"], r["y"]) for r in full["data"]["values"]])
        self.assertEqual(precision["data"]["values"][0], precision["data"]["values"][1])

    def test_visible_legend_is_shared_without_absorbing_local_marker_styles(self):
        cfg = fixture("line_n")
        cfg.update(series_names=["West", "East"], markers=["o", "s"], marker_sizes=[6, 9])
        _, precision = self.build("line_n", cfg)
        units = [unit for _, _, unit in _scope(precision)]
        self.assertEqual([unit["mark"]["type"] for unit in units], ["line", "point"])
        self.assertEqual(units[1]["encoding"]["size"]["condition"][0]["value"], 81)
        self.assertEqual(render_specs([precision])[0]["warnings"], [])

    def test_complete_bar_labels_inherit_observations_and_format_values(self):
        cfg = fixture("barv_1")
        cfg.update(labels=["A", "B", "C"], values=[1, 2, 3.25], yerr=None,
                   sampling={"value_labels": True})
        cfg["style"]["text_color"] = "#123456"
        _, precision = self.build("barv_1", cfg)
        owner, encoding, labels = next(item for item in _scope(precision) if item[2]["mark"]["type"] == "text")
        self.assertIs(owner, precision)
        self.assertNotIn("data", labels)
        self.assertEqual(encoding["text"], {"field": "value", "type": "quantitative", "format": "~f"})

    def test_uniform_font_and_shared_axis_style_are_written_once(self):
        cfg = fixture("scatter_1")
        _, precision = self.build("scatter_1", cfg)
        self.assertIn("font", precision["config"])
        self.assertNotIn("font", precision["title"])
        for axis in ("x", "y"):
            binding = native_axes(precision)[axis]
            self.assertNotIn("labelFont", binding["axis"])
            self.assertFalse("title" in binding and "title" in binding["axis"])

    def test_marker_only_line_keeps_the_hint_that_distinguishes_it_from_scatter(self):
        cfg = fixture("line_1")
        cfg.update(linestyles=["none"], markevery=[None])
        _, precision = self.build("line_1", cfg)
        self.assertEqual(precision["usermeta"]["semantic"], {"kind": "line_1"})
