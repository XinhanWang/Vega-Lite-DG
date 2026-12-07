"""Precision scope, dependencies and structure regressions."""

from copy import deepcopy
import json
import unittest

from adapter import build_pair
from drawing_precision import precision_spec, table_owner
from drawing_simplify import simplify_drawing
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
