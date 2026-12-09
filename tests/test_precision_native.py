"""Keep native layouts, observations and standalone table projection in agreement."""

import copy
import unittest

from adapter import build_pair, scientific_rows
from drawing_precision import precision_spec
from drawing_simplify import _scope
from export_precision_tables import table_export_spec
from precision_native import native_axes, native_category_order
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
                self.assertNotIn(value + "2", encoding)
                units = list(_scope(precision))
                self.assertEqual([unit["mark"]["type"] for _, _, unit in units], ["bar", "errorbar"])
                self.assertEqual(units[1][1][category + "Offset"], encoding[category + "Offset"])
                self.assertEqual(units[1][1][value + "2"], {"field": "upper"})
                self.assertTrue(all(owner is precision for owner, _, _ in units))
                self.assertEqual(len(precision["data"]["values"]), 6)
                self.assertTrue(all(set(row) == {"category", "series", "value", "lower", "upper"}
                                    for row in precision["data"]["values"]))

    def test_default_bar_baseline_preserves_explicit_zero_outside_domain(self):
        cfg = fixture("barv_1")
        cfg.update(labels=["A", "B", "C"], yerr=None)
        _, precision = self.build("barv_1", cfg)
        encoding = precision["encoding"]
        encoding["y"]["scale"]["domain"] = [1, 10]
        encoding["y2"] = {"datum": 0}
        self.assertEqual(native_axes(precision_spec(precision))["y2"], {"datum": 0})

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

    def test_irregular_slots_fall_back_even_with_distinct_category_ids(self):
        cfg = fixture("barv_n")
        cfg.update(labels=["A", "B", "C"], series_names=["West", "East"], offsets=[-.3, .1])
        _, precision = self.build("barv_n", cfg)
        self.assertIsNone(native_axes(precision))
        cfg["labels"] = ["A", "A", "C"]
        _, precision = self.build("barv_n", cfg)
        self.assertIsNone(native_axes(precision))

    def test_repeated_bar_categories_use_the_compact_identities(self):
        for kind in ("barh_1", "barv_1", "barh_n", "barv_n", "barh_stack", "barv_stack"):
            with self.subTest(kind=kind):
                cfg = fixture(kind)
                cfg.update(labels=["A", "B", "A"], series_names=["West", "East"])
                category, value = ("y", "x") if kind.startswith("barh") else ("x", "y")
                cfg[category + "lim"] = [-1, 3]
                stacked = kind.endswith("_stack")
                if stacked:
                    cfg["matrix"][1][1] = -5
                for errors in (False, True) if not stacked else (False,):
                    cfg["show_error"] = errors
                    if not errors and kind.endswith("_1"):
                        cfg[value + "err"] = None
                    elif errors and kind.endswith("_1"):
                        cfg[value + "err"] = [.2, .5, .1]
                    full, precision = self.build(kind, cfg)
                    encoding = native_axes(precision)
                    self.assertEqual(encoding[category]["field"], "category_id")
                    self.assertEqual(encoding[category]["type"], "nominal")
                    self.assertIn("labelExpr", encoding[category]["axis"])
                    rows = precision["data"]["values"]
                    self.assertEqual({r["category_id"] for r in rows}, {"C1", "C2", "C3"})
                    self.assertEqual(len({r["category_id"] for r in rows if r["category"] == "A"}), 2)
                    if kind.endswith("_n"):
                        self.assertEqual(encoding[category + "Offset"]["field"], "series")
                    if stacked:
                        self.assertEqual(encoding[value]["stack"], "zero")
                    if errors:
                        owner, bounds, _ = next(x for x in _scope(precision) if x[2]["mark"]["type"] == "errorbar")
                        self.assertIs(owner, precision)
                        self.assertEqual(bounds[value + "2"], {"field": "upper"})
                        self.assertEqual([(r["lower"], r["upper"]) for r in rows],
                                         [(r["error_lower"], r["error_upper"]) for r in full["data"]["values"]])

    def test_nominal_line_uses_labels_and_retains_selected_points(self):
        cfg = fixture("line_1")
        cfg.update(x_mode="categorical", x_labels=["C", "B", "A"], markevery=[2])
        _, precision = self.build("line_1", cfg)
        encoding = native_axes(precision)
        self.assertIsNone(encoding["x"]["sort"])
        self.assertEqual(native_category_order(encoding["x"], precision["data"]["values"]), ["C", "B", "A"])
        self.assertEqual(encoding["x"]["field"], "x")
        self.assertNotIn("labelExpr", encoding["x"]["axis"])
        point = next(unit for _, _, unit in _scope(precision) if unit["mark"]["type"] == "point")
        self.assertEqual([row["x"] for row in point["data"]["values"]], ["C", "A"])

    def test_repeated_line_categories_keep_path_retreat_and_repeated_coordinate(self):
        cfg = fixture("line_1")
        cfg.update(x_mode="categorical", x_labels=["A", "B", "A"], markevery=[2],
                   sampling={"value_labels": True})
        cfg["style"]["text_color"] = "#123456"
        source = scientific_rows("line_1", cfg, precision=True)
        repeated = {**source[2], "row_id": "r000003", "row_index": 3, "point_index": 3}
        source[1]["point_index"], source[2]["point_index"] = 2, 1
        full, compact, _ = build_pair("line_1", cfg, precision_v1=True, observation_rows=[*source, repeated])
        precision = precision_spec(full)
        encoding = native_axes(precision)
        self.assertEqual(encoding["x"]["field"], "x_id")
        self.assertEqual(encoding["order"]["field"], "path_order")
        self.assertEqual(table_export_spec(precision), compact)
        self.assertEqual(precision_spec(precision), precision)
        rows = precision["data"]["values"]
        self.assertEqual([row["x"] for row in rows], ["A", "A", "B", "A"])
        self.assertEqual([row["path_order"] for row in rows], [0, 1, 2, 3])
        self.assertNotEqual(rows[0]["x_id"], rows[1]["x_id"])
        self.assertEqual(rows[1]["x_id"], rows[3]["x_id"])
        point = next(unit for _, _, unit in _scope(precision) if unit["mark"]["type"] == "point")
        self.assertEqual([row["x_id"] for row in point["data"]["values"]], [rows[0]["x_id"], rows[2]["x_id"]])

        source[-1]["plot_x"] = 2.6
        irregular, _, _ = build_pair("line_1", cfg, precision_v1=True, observation_rows=source)
        self.assertIsNone(native_axes(precision_spec(irregular)))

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
        self.assertEqual(units[1]["encoding"]["size"], {
            "field": "series", "type": "ordinal",
            "scale": {"type": "ordinal", "domain": ["West", "East"], "range": [36, 81]},
            "legend": None,
        })
        self.assertEqual(units[1]["encoding"]["shape"]["scale"]["domain"], ["West", "East"])
        self.assertIsNone(units[1]["encoding"]["shape"]["legend"])
        self.assertEqual(precision["resolve"]["legend"], {"shape": "independent", "size": "independent"})
        self.assertEqual(render_specs([precision])[0]["warnings"], [])

    def test_complete_bar_labels_inherit_observations_and_format_values(self):
        cfg = fixture("barv_1")
        cfg.update(labels=["A", "B", "C"], values=[1, 2, 3.25], yerr=None,
                   sampling={"value_labels": True})
        cfg["style"]["text_color"] = "#123456"
        full, precision = self.build("barv_1", cfg)
        owner, encoding, labels = next(item for item in _scope(precision) if item[2]["mark"]["type"] == "text")
        self.assertIs(owner, precision)
        self.assertNotIn("data", labels)
        self.assertNotIn("name", labels)
        self.assertEqual(encoding["text"], {"field": "value", "type": "quantitative", "format": "~f"})
        self.assertTrue(any(layer.get("name") == "__vsr_decoration_value_labels_2" for layer in full["layer"]))
        self.assertEqual(precision_spec(precision), precision)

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
