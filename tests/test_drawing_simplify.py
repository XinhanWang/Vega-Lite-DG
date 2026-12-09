"""Precision scope, dependencies and structure regressions."""

from copy import deepcopy
import json
import unittest

from adapter import build_pair
from drawing_precision import precision_spec
from precision_tables import table_owner
from drawing_simplify import simplify_drawing
from precision_structure import normalize_drawing_structure
from render_support import render_specs
from test_adapter import fixture
from workflow.io import serialize


def point(data=None, **encoding):
    view = {"mark": "point", "encoding": encoding}
    if data is not None:
        view["data"] = {"values": data}
    return view


def field(name):
    return {"field": name, "type": "quantitative"}


class DrawingSimplifyTests(unittest.TestCase):
    def test_data_scopes_use_effective_encodings_conditions_sorts_and_tooltips(self):
        full = {
            "data": {"values": [{"x": 1, "ranking": 2, "condition": 3, "shown": 4, "unused": 5}]},
            "encoding": {"x": {**field("x"), "sort": {"field": "ranking"}}},
            "layer": [
                point(color={"condition": {"test": 'datum["condition"] > 0', "value": "red"},
                             "value": "blue"}, tooltip=[field("shown")]),
                point([{"x": 6, "ranking": 7, "y": 8, "condition": 9}], y=field("y")),
            ],
        }
        result = precision_spec(full)
        self.assertEqual(result["data"]["values"], [{"x": 1, "ranking": 2, "condition": 3, "shown": 4}])
        self.assertEqual(result["layer"][1]["data"]["values"], [{"x": 6, "ranking": 7, "y": 8}])

    def test_opaque_dependencies_keep_rows_intact(self):
        for mark, props in (
            ({"type": "point", "tooltip": {"content": "data"}}, {}),
            ({"type": "point", "opacity": {"expr": "datum[item().name]"}}, {}),
            ("point", {"transform": [{"calculate": "datum.other", "as": "output"}]}),
        ):
            with self.subTest(mark=mark, props=props):
                source = {**point([{"x": 1, "other": 2}], x=field("x")), **props, "mark": mark}
                self.assertEqual(precision_spec(source)["data"], source["data"])

    def test_common_bindings_do_not_override_a_missing_channel_or_independent_y(self):
        source = {"layer": [
            point([{"x": 1, "y": 10}], x=field("x"), y={**field("y"), "axis": {"orient": "left"}}),
            point([{"x": 1, "y": 200}], x=field("x"), y={**field("y"), "axis": {"orient": "right"}}),
            point([{"y": 0}], y=field("y")),
        ], "resolve": {"scale": {"y": "independent"}}}
        result = precision_spec(source)
        self.assertEqual(result, precision_spec(result))
        self.assertEqual(result["resolve"], source["resolve"])
        self.assertNotIn("encoding", result)
        self.assertNotIn("x", result["layer"][2]["encoding"])

    def test_empty_wrapper_updates_table_pointer_and_keeps_named_layers(self):
        original = point([{"x": 1, "y": 2, "exported": 3}], x=field("x"), y=field("y"))
        full = {"layer": [{"layer": [original]}, {"name": "keep", "layer": [point(x=field("x"))]}],
                "usermeta": {"table_export": {"tables": [{"id": "points", "path": "/layer/0/layer/0/data/values"}]}}}
        result = precision_spec(full)
        self.assertEqual(result["layer"][1]["name"], "keep")
        pointer = result["usermeta"]["table_export"]["tables"][0]["path"]
        self.assertEqual(pointer, "/layer/0/data/values")
        self.assertEqual(table_owner(result, pointer)["data"], original["data"])

    def test_hatch_removal_preserves_shared_fields_and_reindexes_core_tables(self):
        intervals = [{"x": 1, "upper": 2}]
        spec = {
            "data": {"values": [{"x": 1, "y": 2, "hx": 3}]},
            "layer": [
                {"name": "__vsr_decoration_hatch_symbols_0", **point(x=field("hx"), y=field("y"))},
                point(x=field("x"), y=field("y")),
                {"name": "error_interval_0", "mark": "rule", "data": {"values": intervals},
                 "encoding": {"x": field("x"), "x2": {"field": "upper"}}},
            ],
            "usermeta": {"table_export": {"tables": [{"id": "intervals", "path": "/layer/2/data/values"}]}},
        }
        result = precision_spec(spec)
        self.assertEqual(len(result["layer"]), 2)
        self.assertEqual(result["layer"][1]["name"], "error_interval_0")
        self.assertEqual(result["data"]["values"], [{"x": 1, "y": 2}])
        pointer = result["usermeta"]["table_export"]["tables"][0]["path"]
        self.assertEqual(pointer, "/layer/1/data/values")
        self.assertEqual(table_owner(result, pointer)["data"]["values"], intervals)

    def test_promotes_equal_data_and_encodings_and_preserves_png_inputs(self):
        x, y = field("x"), field("y")
        rows = [{"x": 1, "y": 2}, {"x": 1, "y": 2}, {"x": 2, "y": 4}]
        old = {"layer": [point(rows, x=x, y=y), {
            **point(deepcopy(rows), x=x, y=y), "mark": {"type": "line", "color": "red"},
        }]}
        new = precision_spec(old)
        self.assertEqual(new["data"]["values"], rows)
        self.assertEqual(new["encoding"], {"x": x, "y": y})
        self.assertTrue(all("encoding" not in child and "data" not in child for child in new["layer"]))
        snapshot = serialize(new)
        simplify_drawing(new)
        self.assertEqual(serialize(new), snapshot)
        before, after = render_specs([old, new])
        self.assertEqual(before["labels"], after["labels"])
        self.assertEqual(before["warnings"], after["warnings"])

    def test_full_ordered_projection_inherits_data_but_subsets_and_reorders_keep_their_rows(self):
        rows = [{"x": x, "y": y, "note": str(x)} for x, y in ((1, 3), (1, 3), (2, 7), (3, 5))]
        projected = [{"plot_x": row["x"], "plot_y": row["y"]} for row in rows]
        encoding = {"x": {**field("plot_x"), "title": "Actual X"}, "y": {**field("plot_y"), "title": "Actual Y"}}
        source = {"data": {"values": rows},
                  "layer": [point(projected, **encoding), point(projected[1:], **encoding),
                            point(projected[::-1], **encoding)],
                  "usermeta": {"table_export": {"tables": [{"id": "observations", "path": "/data/values"}]}}}
        normalize_drawing_structure(source)
        self.assertIs(table_owner(source, "/data/values")["data"]["values"], rows)
        self.assertNotIn("data", source["layer"][0])
        self.assertEqual(source["layer"][0]["encoding"]["x"]["field"], "x")
        self.assertEqual(source["layer"][1]["data"]["values"], projected[1:])
        self.assertEqual(source["layer"][2]["data"]["values"], projected[::-1])

    def test_interval_and_caps_share_projected_rows_without_publishing_auxiliary_fields(self):
        intervals = [{"category": i, "lower": i - 1, "upper": i + 1} for i in range(10)]
        lower = [{"category": r["category"], "lower": r["lower"]} for r in intervals]
        upper = [{"category": r["category"], "upper": r["upper"]} for r in intervals]
        plot = {"data": {"values": intervals}, "mark": "rule",
                "encoding": {"x": field("category"), "y": field("lower"), "y2": {"field": "upper"}}}
        exported = point([{"category": 0, "value": 1}], x=field("category"), y=field("value"))
        source = {"layer": [plot, point(lower, x=field("category"), y=field("lower")),
                            point(upper, x=field("category"), y=field("upper")), exported],
                  "usermeta": {"table_export": {"tables": [{"id": "observations", "path": "/layer/3/data/values"}]}}}
        normalize_drawing_structure(source)
        wrapper = source["layer"][0]
        self.assertEqual(wrapper["data"]["values"], intervals)
        self.assertTrue(all("data" not in child for child in wrapper["layer"]))
        self.assertEqual(source["usermeta"]["table_export"]["tables"][0]["path"], "/layer/1/data/values")
        self.assertIs(table_owner(source, "/layer/1/data/values"), exported)
        self.assertEqual(precision_spec(source), precision_spec(precision_spec(source)))

    def test_same_mark_series_share_full_data_and_preserve_series_order(self):
        by_series = [[{"x": i, "y": i + n, "series": label} for i in range(12)]
                     for n, label in enumerate(("Second", "First"))]
        rows = by_series[0] + by_series[1]
        source = {"data": {"values": rows}, "encoding": {
            "x": field("x"), "y": field("y"),
            "color": {"field": "series", "type": "nominal",
                      "scale": {"domain": ["Second", "First"], "range": ["#234567", "#cf4122"]}, "legend": None},
        }, "layer": [{"data": {"values": records}, "mark": {"type": "point", "size": size}}
                     for records, size in zip(by_series, (10, 20))]}
        independent = deepcopy(source)
        independent["resolve"] = {"scale": {"y": "independent"}}
        normalize_drawing_structure(source)
        self.assertEqual(len(source["layer"]), 1)
        self.assertNotIn("data", source["layer"][0])
        self.assertEqual(source["layer"][0]["encoding"]["size"]["scale"]["range"], [10, 20])
        self.assertEqual(source["data"]["values"], rows)
        normalize_drawing_structure(independent)
        self.assertEqual(len(independent["layer"]), 2)

    def test_constant_only_replaces_a_safe_coordinate_and_respects_axis_defaults(self):
        spec = {"data": {"values": [{"reference_value": 1}, {"reference_value": 1}]},
                "mark": "rule", "encoding": {"x": {**field("reference_value"), "title": "Reference",
                    "scale": {"domain": [0, 3], "type": "linear", "reverse": False},
                    "axis": {"grid": False, "gridColor": "red", "labelExpr": "datum.label"}}}}
        protected = deepcopy(spec)
        protected["config"] = {"scale": {"xReverse": True}}
        protected["usermeta"] = {"table_export": {"tables": [{"id": "observations", "path": "/data/values"}]}}
        normalize_drawing_structure(spec)
        channel = spec["encoding"]["x"]
        self.assertEqual(channel["datum"], 1)
        self.assertEqual(channel["scale"], {"domain": [0, 3]})
        self.assertEqual(channel["axis"], {"grid": False})
        self.assertEqual(spec["data"]["values"], [{}, {}])
        normalize_drawing_structure(protected)
        self.assertEqual(protected["encoding"]["x"]["field"], "reference_value")
        self.assertIs(protected["encoding"]["x"]["scale"]["reverse"], False)

    def test_only_inactive_unit_grid_style_and_view_title_are_removed(self):
        full = point([{"x": 1, "y": 2}],
                     x={**field("x"), "axis": {"grid": False, "gridColor": "red", "title": None}},
                     y={**field("y"), "axis": None, "scale": {"zero": False, "domain": [1, 3]}})
        full.update(title=None, config={}, transform=[])
        result = precision_spec(full)
        self.assertNotIn("title", result)
        self.assertNotIn("config", result)
        self.assertNotIn("transform", result)
        self.assertEqual(result["encoding"]["x"]["axis"], {"grid": False, "title": None})
        self.assertEqual(result["encoding"]["y"], full["encoding"]["y"])

    def test_legend_literals_preserve_per_series_styles(self):
        config = fixture("scatter_n")
        config["show_legend"] = True
        source, _, _ = build_pair("scatter_n", config)
        for layer in source["layer"]:
            color = layer["encoding"].get("color")
            if not color or not isinstance(color.get("legend"), dict):
                continue
            entries = color["scale"]["domain"]
            legend = color["legend"]
            legend["symbolDash"] = {"expr": "(" + json.dumps(dict.fromkeys(entries, [4, 3])) +
                                    ")[isObject(datum) ? datum.value : datum]"}
            legend["symbolSize"] = {"expr": "(" + json.dumps(dict(zip(entries, (40, 50), strict=True))) +
                                    ")[isObject(datum) ? datum.value : datum]"}
        result = precision_spec(source)
        enc = result.get("encoding") or result["layer"][0]["encoding"]
        legend = enc["color"]["legend"]
        self.assertEqual(legend["symbolDash"], [4, 3])
        self.assertIsInstance(legend["symbolSize"], dict)
        self.assertEqual(serialize(precision_spec(result)), serialize(result))

    def test_scatter_keeps_row_identity_when_tooltip_uses_it(self):
        full = build_pair("scatter_1", fixture("scatter_1"))[0]
        primary = full["layer"][0]["encoding"]
        primary["tooltip"] = {"field": "row_id", "type": "nominal"}
        current = precision_spec(full)
        self.assertIn("row_id", current["data"]["values"][0])
        encoding = current.get("encoding") or current["layer"][0]["encoding"]
        self.assertEqual(encoding["tooltip"]["field"], "row_id")
