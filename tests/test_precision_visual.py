"""The visual pass can simplify appearance without projecting data again."""

from copy import deepcopy
from pathlib import Path
import shutil
import subprocess
import unittest

from drawing_precision import precision_spec
from precision_structure import merge_value_label_layers
from precision_visual import (minimize_visual_information, normalize_label_expressions, prune_visual_defaults,
                              refine_defaults, share_layer_axes, simplify_series_styles, simplify_sorts)
from workflow.io import serialize


def drawing():
    return {
        "$schema": "https://vega.github.io/schema/vega-lite/v6.json",
        "width": 707.74, "height": 426.75,
        "title": {"text": "Response", "fontSize": 14.6, "fontWeight": 400, "fontStyle": "normal"},
        "autosize": {"type": "pad", "contains": "content", "resize": True},
        "data": {"values": [{"category": "B", "value": .01234567}, {"category": "A", "value": 2}]},
        "mark": {"type": "point", "size": 19.48, "strokeWidth": .56, "opacity": .897, "shape": "diamond"},
        "encoding": {
            "x": {"field": "category", "type": "nominal", "sort": ["B", "A"],
                  "scale": {"paddingOuter": .123},
                  "axis": {"labelAngle": 0, "labelPadding": 3, "tickSize": {"expr": "-5"}}},
            "y": {"field": "value", "type": "quantitative", "scale": {"domain": [0, 2.01234567]},
                  "axis": {"format": ".4~p", "values": [.01234567, 2], "grid": True, "gridWidth": .82}},
        },
        "usermeta": {"table_export": {"tables": [{"id": "data", "path": "/data/values"}]}},
    }


class MinimumVisualTests(unittest.TestCase):
    def test_secondary_defaults_preserve_multiline_and_config_overrides(self):
        spec = drawing()
        spec["config"] = {"axisY": {"ticks": False}}
        spec["title"].update(anchor="middle", frame="bounds", lineHeight=20, offset=7)
        spec["encoding"]["x"]["axis"].update(ticks=True, tickBand="center", labelBound=False, labelLineHeight=18)
        spec["encoding"]["y"]["axis"]["ticks"] = True
        refine_defaults(spec, standardize=True)
        x = spec["encoding"]["x"]["axis"]
        self.assertFalse({"ticks", "tickBand", "labelBound", "labelLineHeight"} & x.keys())
        self.assertTrue(spec["encoding"]["y"]["axis"]["ticks"])
        self.assertFalse({"anchor", "frame", "lineHeight", "offset"} & spec["title"].keys())
        spec["title"].update(text=["First", "Second"], lineHeight=19)
        refine_defaults(spec, standardize=True)
        self.assertEqual(spec["title"]["lineHeight"], 19)

    def test_inactive_axis_style_and_constant_ticks_keep_effective_overrides(self):
        spec = drawing()
        spec["config"] = {"axis": {"grid": False, "gridWidth": 2, "domain": False, "domainColor": "#000"},
                          "axisY": {"domain": True}}
        spec["encoding"]["x"]["axis"]["tickSize"] = {"expr": "-5.0"}
        spec["encoding"]["y"]["axis"].update(grid=False, tickSize={"expr": "9.0"})
        refine_defaults(spec)
        self.assertNotIn("gridWidth", spec["config"]["axis"])
        self.assertEqual(spec["config"]["axis"]["domainColor"], "#000")
        self.assertEqual(spec["encoding"]["x"]["axis"]["tickSize"], {"expr": "-5.0"})
        self.assertEqual(spec["encoding"]["y"]["axis"]["tickSize"], 9)

    def test_guide_title_styles_and_grid_alignment_obey_effective_defaults(self):
        spec = drawing()
        spec["config"] = {"axis": {"titleLimit": 0}, "axisY": {"titleLimit": 120}}
        spec["encoding"]["x"]["axis"].update(title=None, titleLimit=0, titleColor="#111")
        spec["encoding"]["y"]["axis"]["titleLimit"] = 0
        spec["encoding"]["color"] = {"field": "category", "type": "nominal", "legend": {
            "orient": "none", "legendX": 5, "gridAlign": "each", "padding": 12,
            "title": None, "titleFontSize": 13,
        }}
        minimize_visual_information(spec)
        self.assertNotIn("titleLimit", spec["encoding"]["x"]["axis"])
        self.assertNotIn("titleColor", spec["encoding"]["x"]["axis"])
        self.assertIsNone(spec["encoding"]["x"]["axis"]["title"])
        self.assertEqual(spec["encoding"]["y"]["axis"]["titleLimit"], 0)
        self.assertEqual(spec["encoding"]["color"]["legend"], {
            "orient": "none", "legendX": 5, "padding": 12, "title": None,
        })
        spec["config"]["legend"] = {"gridAlign": "all"}
        spec["encoding"]["color"]["legend"]["gridAlign"] = "each"
        minimize_visual_information(spec)
        self.assertEqual(spec["encoding"]["color"]["legend"]["gridAlign"], "each")

    def test_rounding_and_defaults_leave_scientific_values_and_reversed_ticks_alone(self):
        spec = drawing()
        before = deepcopy(spec)
        minimize_visual_information(spec)
        self.assertEqual((spec["width"], spec["height"]), (708, 427))
        self.assertEqual(spec["mark"], {"type": "point", "size": 19, "strokeWidth": .6, "opacity": .9, "shape": "diamond"})
        self.assertEqual(spec["data"], before["data"])
        self.assertEqual(spec["encoding"]["y"]["scale"], before["encoding"]["y"]["scale"])
        self.assertEqual(spec["encoding"]["y"]["axis"]["values"], before["encoding"]["y"]["axis"]["values"])
        self.assertEqual(spec["encoding"]["x"]["axis"]["tickSize"], {"expr": "-5"})
        self.assertEqual(spec["encoding"]["x"]["sort"], None)
        self.assertNotIn("labelPadding", spec["encoding"]["x"]["axis"])
        self.assertNotIn("autosize", spec)
        self.assertEqual(spec["title"]["fontWeight"], 400)

    def test_a_partial_layer_prevents_implicit_positional_order(self):
        spec = drawing()
        mark = spec.pop("mark")
        spec["layer"] = [{"mark": mark}, {"mark": mark, "data": {"values": [spec["data"]["values"][1]]}}]
        minimize_visual_information(spec)
        self.assertEqual(spec["encoding"]["x"]["sort"], ["B", "A"])

    def test_floating_legend_layout_and_distinct_style_values_survive(self):
        spec = drawing()
        for row in spec["data"]["values"]:
            row["series"] = row["category"]
        legend = {"orient": "none", "legendX": 5.25, "legendY": 18.5, "labelOffset": 5.7,
                  "padding": 3.6, "columnPadding": 9.2, "rowPadding": 2.9}
        spec["encoding"]["color"] = {"field": "series", "type": "nominal", "legend": legend.copy()}
        spec["encoding"]["size"] = {"field": "series", "type": "ordinal",
                                     "scale": {"domain": ["B", "A"], "range": [19.2, 19.4]}, "legend": None}
        minimize_visual_information(spec)
        self.assertEqual(spec["encoding"]["color"]["legend"], legend)
        self.assertEqual(spec["encoding"]["size"]["scale"]["range"], [19.2, 19.4])


class ExactRedundancyTests(unittest.TestCase):
    def line(self, end=7):
        spec = drawing()
        spec.update(width=400, height=300, autosize="pad",
                    data={"values": [{"x": 4, "y": 5}, {"x": end, "y": 8}]},
                    mark={"type": "line", "clip": True, "interpolate": "linear", "strokeWidth": 1},
                    encoding={
                        "x": {"field": "x", "type": "quantitative", "stack": None,
                              "scale": {"type": "linear", "domain": [2, 10], "nice": False,
                                        "zero": False, "reverse": False},
                              "axis": {"grid": True, "orient": "bottom", "domain": True,
                                       "formatType": "number", "labels": True, "labelOffset": 0}},
                        "y": {"field": "y", "type": "quantitative",
                              "scale": {"domain": [3, 10], "zero": False}},
                    })
        return spec

    def test_exact_defaults(self):
        spec = self.line()
        spec["mark"]["clip"] = False
        prune_visual_defaults(spec)
        x = spec["encoding"]["x"]
        self.assertEqual(x, {"field": "x", "type": "quantitative", "scale": {"domain": [2, 10]}})
        self.assertEqual(spec["mark"], {"type": "line", "strokeWidth": 1})
        saved = serialize(spec)
        prune_visual_defaults(spec)
        self.assertEqual(serialize(spec), saved)

    def test_clip_and_scale_overrides_survive(self):
        spec = self.line(end=12)
        spec["config"] = {"scale": {"xReverse": True}, "axisX": {"labels": False, "orient": "top"}}
        x = spec["encoding"]["x"]
        x["scale"]["domain"] = [-1, 10]
        y = spec["encoding"]["y"]
        y["scale"] = {"zero": False, "nice": False}
        prune_visual_defaults(spec)
        self.assertTrue(spec["mark"]["clip"])
        self.assertIs(x["scale"]["reverse"], False)
        self.assertIs(x["scale"]["zero"], False)
        self.assertEqual(y["scale"], {"zero": False, "nice": False})
        self.assertTrue(x["axis"]["labels"])
        self.assertEqual(x["axis"]["orient"], "bottom")

    def test_stroke_style_depends_on_the_marks_effective_fill(self):
        spec = self.line()
        spec["mark"] = {"type": "bar", "stroke": None, "strokeWidth": 3, "strokeDash": [3, 2]}
        filled = deepcopy(spec)
        prune_visual_defaults(filled)
        self.assertEqual(filled["mark"], {"type": "bar", "stroke": None})
        spec["config"] = {"bar": {"filled": False}, "mark": {"color": "#261c11"}}
        before = deepcopy(spec["mark"])
        prune_visual_defaults(spec)
        self.assertEqual(spec["mark"], before)

    def test_equivalent_titles_mark_defaults_and_fixed_colors_converge(self):
        a = self.line()
        a["mark"] = {"type": "line", "color": "#123456", "strokeDash": [], "point": False}
        a["encoding"]["x"]["axis"]["title"] = "Position"
        b = deepcopy(a)
        del b["mark"]["strokeDash"], b["mark"]["point"], b["mark"]["color"]
        b["encoding"]["color"] = {"value": "#123456"}
        b["encoding"]["x"]["title"] = b["encoding"]["x"]["axis"].pop("title")
        self.assertEqual(serialize(precision_spec(a)), serialize(precision_spec(b)))
        b["encoding"]["shape"] = {"value": "square"}
        b["mark"]["point"] = False
        self.assertIs(precision_spec(b)["mark"]["point"], False)

    def test_first_seen_order_accounts_for_local_scale_domains(self):
        a = self.line()
        a["data"]["values"] = [{"x": key, "y": 2 + index} for index, key in enumerate(("Q4", "A86", "Q2"))]
        a["encoding"]["x"] = {"field": "x", "type": "nominal", "sort": ["Q4", "A86", "Q2"]}
        line = {"mark": a.pop("mark")}
        partial = {"mark": {"type": "point"}, "data": {"values": [{**a["data"]["values"][1], "symbol_size": 15}]},
                   "encoding": {"size": {"field": "symbol_size", "type": "quantitative", "legend": None}}}
        a["layer"] = [line, partial]
        b = deepcopy(a)
        b["encoding"]["x"]["sort"] = None
        self.assertEqual(serialize(precision_spec(a)), serialize(precision_spec(b)))
        # The audit's counterexample has an independently authored X
        # binding in a local-data consumer of the shared scale.
        partial["encoding"]["x"] = {**a["encoding"]["x"], "axis": {"labelAngle": 0}}
        saved = precision_spec(a)
        self.assertEqual(saved["encoding"]["x"]["sort"], ["Q4", "A86", "Q2"])
        self.assertEqual(saved["layer"][1]["encoding"]["x"]["sort"], ["Q4", "A86", "Q2"])

    def test_reverse_sort_cancels_without_changing_labels_or_legend(self):
        spec = self.line()
        spec["mark"] = {"type": "bar"}
        spec["data"]["values"] = [{"category_id": "C1", "x": 4}, {"category_id": "C2", "x": 6}]
        spec["encoding"]["x"]["axis"] = {"grid": False}
        spec["encoding"]["y"] = {"field": "category_id", "type": "nominal",
                                 "sort": ["C2", "C1"], "scale": {"paddingInner": .2, "reverse": True},
                                 "axis": {"labelExpr": '({"C1":"Same","C2":"Same"})[datum.value]'}}
        spec["encoding"]["color"] = {"field": "category_id", "type": "nominal",
                                     "scale": {"domain": ["C2", "C1"], "range": ["blue", "orange"]}}
        expected = deepcopy(spec)
        expected["encoding"]["y"]["sort"] = None
        del expected["encoding"]["y"]["scale"]["reverse"]
        simplify_sorts(spec, effective_domains=True)
        self.assertEqual(serialize(spec), serialize(expected))
        self.assertEqual(serialize(precision_spec(spec)), serialize(precision_spec(expected)))

    def test_reverse_sort_is_retained_for_cross_grid_or_different_local_domain(self):
        spec = self.line()
        spec["mark"] = {"type": "bar"}
        spec["data"]["values"] = [{"category": "A", "x": 4}, {"category": "B", "x": 6}]
        spec["encoding"]["y"] = {"field": "category", "type": "nominal", "sort": ["B", "A"],
                                 "scale": {"paddingInner": .2, "reverse": True}}
        spec["encoding"]["x"]["axis"] = {"grid": True, "gridDash": [6, 3]}
        before = serialize(spec)
        simplify_sorts(spec, effective_domains=True)
        self.assertEqual(serialize(spec), before)
        spec["encoding"]["x"]["axis"]["grid"] = False
        spec["layer"] = [{"mark": spec.pop("mark")}, {
            "mark": {"type": "text"}, "data": {"values": [{"category": "C", "x": 4}]}}]
        before = serialize(spec)
        simplify_sorts(spec, effective_domains=True)
        self.assertEqual(serialize(spec), before)

    def test_series_condition_and_scale_converge_without_a_visible_legend(self):
        a = self.line()
        a["mark"] = {"type": "line"}
        for row, name in zip(a["data"]["values"], ("A", "B")):
            row["series"] = name
        a["encoding"]["color"] = {"field": "series", "type": "nominal",
                                   "scale": {"domain": ["A", "B"], "range": ["#000", "#777"]}, "legend": None}
        a["encoding"]["strokeDash"] = {"value": [2, 3], "condition": [
            {"test": 'datum.series === "B"', "value": [6, 3]}]}
        b = deepcopy(a)
        b["encoding"]["strokeDash"] = {"field": "series", "type": "nominal",
                                        "scale": {"type": "ordinal", "domain": ["A", "B"],
                                                  "range": [[2, 3], [6, 3]]}, "legend": None}
        self.assertEqual(serialize(precision_spec(a)), serialize(precision_spec(b)))
        a["encoding"]["color"]["legend"] = {
            "symbolDash": {"expr": '({"A":[2,3],"B":[6,3]})[isObject(datum) ? datum.value : datum]'}}
        b["encoding"]["color"]["legend"] = {}
        del b["encoding"]["strokeDash"]["legend"]
        self.assertEqual(serialize(precision_spec(a)), serialize(precision_spec(b)))
        a["encoding"]["color"]["legend"] = None
        b["encoding"]["color"]["legend"] = None
        b["encoding"]["strokeDash"]["legend"] = None
        b["encoding"]["strokeDash"]["scale"]["range"] = [[2, 3], [2, 3]]
        a["encoding"].pop("strokeDash")
        a["mark"]["strokeDash"] = [2, 3]
        self.assertEqual(serialize(precision_spec(a)), serialize(precision_spec(b)))

    def test_grouped_numeric_format_uses_rounded_display_text(self):
        spec = self.line()
        spec["mark"] = {"type": "text"}
        spec["encoding"]["text"] = {"field": "y", "type": "quantitative", "format": ",~f"}
        spec["data"]["values"][0]["y"] = 999.9999997
        clone = deepcopy(spec)
        prune_visual_defaults(clone, canonical_expressions=True)
        self.assertEqual(clone["encoding"]["text"]["format"], ",~f")
        spec["data"]["values"][0]["y"] = 999.9999994
        clone = deepcopy(spec)
        clone["encoding"]["text"]["format"] = "~f"
        self.assertEqual(serialize(precision_spec(clone)), serialize(precision_spec(spec)))

    def test_dual_axis_hoists_shared_x_with_ticks_and_keeps_bar_unstacked(self):
        spec = self.line()
        del spec["mark"], spec["encoding"]
        x = {"field": "x", "type": "nominal", "sort": None,
             "axis": {"values": ["甲", "乙"], "labelExpr": 'datum.label + "组"', "title": None}}
        y = {"field": "y", "type": "quantitative", "stack": None, "axis": {"title": "Response"}}
        spec["layer"] = [
            {"mark": "bar", "encoding": {"x": x, "y": y}},
            {"mark": "line", "encoding": {"x": deepcopy(x), "y": deepcopy(y)}},
        ]
        spec["resolve"] = {"axis": {"x": "shared"}, "scale": {"x": "shared", "y": "independent"}}
        expected_axis = deepcopy(x["axis"])
        share_layer_axes(spec, share_encodings=True)
        prune_visual_defaults(spec)
        self.assertEqual(spec["encoding"]["x"]["axis"], expected_axis)
        self.assertTrue(all("x" not in layer["encoding"] for layer in spec["layer"]))
        self.assertIsNone(spec["encoding"]["x"]["sort"])
        self.assertEqual(spec["resolve"], {"scale": {"y": "independent"}})
        self.assertIsNone(spec["layer"][0]["encoding"]["y"]["stack"])
        self.assertEqual(spec["layer"][1]["encoding"]["y"]["axis"], {"title": "Response"})

    def test_errorbar_title_and_real_text_limits_survive(self):
        spec = self.line()
        spec["config"] = {"title": {"limit": 50}, "axis": {"labelLimit": 42, "titleLimit": 53}}
        spec["title"] = "需要保留实际生效的标题截断"
        del spec["mark"], spec["encoding"]
        x = {"field": "category", "type": "nominal"}
        def y(field):
            return {"field": field, "type": "quantitative", "title": "需要保留的量测指标"}
        spec["layer"] = [
            {"mark": "bar", "encoding": {"x": x, "y": y("y")}},
            {"mark": "errorbar", "encoding": {"x": deepcopy(x), "y": y("lower"), "y2": {"field": "upper"}}},
            {"mark": "text", "encoding": {"x": deepcopy(x), "y": y("upper"), "text": {"field": "y"}}},
        ]
        share_layer_axes(spec, share_encodings=True)
        prune_visual_defaults(spec)
        self.assertEqual(spec["layer"][1]["encoding"]["y"]["title"], "需要保留的量测指标")
        self.assertNotIn("title", spec["layer"][2]["encoding"]["y"])
        self.assertEqual(spec["config"]["title"]["limit"], 50)
        self.assertEqual(spec["config"]["axis"]["labelLimit"], 42)
        self.assertEqual(spec["config"]["axis"]["titleLimit"], 53)

    def test_radial_specs_keep_the_extension_contract(self):
        for chart_type in ("radar", "polar_bar"):
            with self.subTest(chart_type=chart_type):
                spec = self.line()
                spec["usermeta"]["chartType"] = chart_type
                spec["usermeta"]["radarRender"] = {"rotation": 45, "tickCount": 5}
                before = serialize(spec)
                prune_visual_defaults(spec)
                self.assertEqual(serialize(spec), before)

    def test_table_views_keep_their_local_encodings(self):
        spec = self.line()
        encoding = spec.pop("encoding")
        del spec["mark"]
        spec["usermeta"]["table_export"]["tables"] = [{"id": "series", "path": "/layer/1/data/values"}]
        spec["layer"] = [
            {"mark": "point", "encoding": encoding},
            {"mark": "point", "encoding": deepcopy(encoding), "data": deepcopy(spec["data"])},
        ]
        share_layer_axes(spec, share_encodings=True)
        self.assertEqual(spec["layer"][1]["encoding"], encoding)
        self.assertNotIn("encoding", spec)

    def test_png_keeps_real_clipping_and_truncation(self):
        root = Path(__file__).resolve().parents[1]
        node = shutil.which("node")
        if not node or not (root / "node_modules/vega-lite").is_dir():
            self.skipTest("Vega-Lite renderer is unavailable")
        clipped = self.line(end=13)
        clipped["encoding"]["x"]["scale"]["reverse"] = True
        long_labels = self.line()
        long_labels["mark"]["clip"] = False
        if (root / "assets/fonts/NotoSansCJKsc-Regular.otf").is_file():
            long_labels["config"] = {"font": "Noto Sans CJK SC", "title": {"limit": 82}}
        long_labels["title"] = "跨年度复合材料质量指标与长期耐久性测试"
        long_labels["data"]["values"][0]["x"] = "跨年度复合材料测试第一组"
        long_labels["data"]["values"][1]["x"] = "跨年度复合材料测试第二组"
        long_labels["encoding"]["x"] = {"field": "x", "type": "nominal", "scale": {"type": "point"},
                                        "axis": {"labelAngle": 0, "labelLimit": 62, "grid": False}}
        pairs = []
        for before in (clipped, long_labels):
            after = deepcopy(before)
            prune_visual_defaults(after)
            self.assertNotEqual(serialize(before), serialize(after))
            pairs.append([before, after])
        script = """
import assert from 'node:assert/strict';
import fs from 'node:fs';
import {renderExtension} from './extension_render.mjs';
for (const [before, after] of JSON.parse(fs.readFileSync(0, 'utf8'))) {
  const a = await renderExtension(before, {precision: true});
  const b = await renderExtension(after, {precision: true});
  assert.ok(a.png.equals(b.png));
}
"""
        run = subprocess.run([node, "--input-type=module", "-e", script], cwd=root, input=serialize(pairs),
                             text=True, capture_output=True, timeout=30)
        self.assertEqual(run.returncode, 0, run.stderr)

    def test_reverse_sort_handles_solid_grid_and_stripped_errorbar_axis(self):
        spec = self.line()
        del spec["mark"], spec["encoding"]
        spec["data"]["values"] = [
            {"category": "A", "value": 4, "lower": 3, "upper": 5},
            {"category": "B", "value": 6, "lower": 5, "upper": 7},
        ]
        spec["encoding"] = {
            "y": {"field": "category", "type": "nominal", "sort": ["B", "A"],
                  "scale": {"reverse": True, "paddingInner": .2}},
        }
        spec["layer"] = [
            {"mark": {"type": "bar"}, "encoding": {
                "x": {"field": "value", "type": "quantitative", "axis": {"grid": False}},
            }},
            {"mark": {"type": "errorbar"}, "encoding": {
                "x": {"field": "lower", "type": "quantitative", "title": "Value"},
                "x2": {"field": "upper"},
            }},
        ]
        # No cross-grid (errorbar omits axis, bar explicitly disables grid) -> cancels.
        no_grid = deepcopy(spec)
        simplify_sorts(no_grid, effective_domains=True)
        self.assertIsNone(no_grid["encoding"]["y"]["sort"])
        self.assertNotIn("reverse", no_grid["encoding"]["y"]["scale"])

        # Solid cross-grid (gridDash: []) -> cancels.
        solid = deepcopy(spec)
        solid["layer"][0]["encoding"]["x"]["axis"] = {"grid": True, "gridDash": []}
        simplify_sorts(solid, effective_domains=True)
        self.assertIsNone(solid["encoding"]["y"]["sort"])
        self.assertNotIn("reverse", solid["encoding"]["y"]["scale"])

        # Dashed cross-grid (gridDash: [6, 3]) -> retains reverse & explicit sort.
        dashed = deepcopy(spec)
        dashed["layer"][0]["encoding"]["x"]["axis"] = {"grid": True, "gridDash": [6, 3]}
        before = serialize(dashed)
        simplify_sorts(dashed, effective_domains=True)
        self.assertEqual(serialize(dashed), before)

    def test_consecutive_sublayer_and_nominal_dedup_never_leak_into_rule(self):
        spec = self.line()
        del spec["mark"], spec["encoding"]
        spec["data"]["values"] = [
            {"category": "A", "value": -4, "lower": -5, "upper": -3},
            {"category": "B", "value": 6, "lower": 5, "upper": 7},
        ]
        y_full = {"field": "category", "type": "nominal", "sort": ["A", "B"], "title": "Cat",
                  "scale": {"paddingInner": .3}, "axis": {"domain": False, "labelExpr": '({"A":"A","B":"B"})[datum.value]'}}
        y_err = {"field": "category", "type": "nominal", "sort": ["A", "B"], "title": "Cat",
                 "scale": {"paddingInner": .3}, "axis": {"domain": False}}
        y_txt = {"field": "category", "type": "nominal", "sort": ["A", "B"],
                 "scale": {"paddingInner": .3}, "axis": {"domain": False}}
        spec["layer"] = [
            {"mark": {"type": "bar"}, "encoding": {"y": y_full, "x": {"field": "value", "type": "quantitative"}}},
            {"mark": {"type": "errorbar"}, "encoding": {"y": y_err, "x": {"field": "lower", "type": "quantitative"}, "x2": {"field": "upper"}}},
            {"data": {"values": [{}]}, "mark": {"type": "rule"}, "encoding": {"x": {"datum": 0, "type": "quantitative"}}},
            {"mark": {"type": "text"}, "encoding": {"y": y_txt, "x": {"field": "value", "type": "quantitative"}, "text": {"field": "value", "type": "quantitative"}}},
        ]
        share_layer_axes(spec, share_encodings=True, canonical_expressions=True)
        simplify_sorts(spec, effective_domains=True)
        # bar + errorbar share one sublayer encoding; rule stays outside without y; text keeps minimal y.
        self.assertEqual(len(spec["layer"]), 3)
        self.assertIn("y", spec["layer"][0]["encoding"])
        self.assertIsNone(spec["layer"][0]["encoding"]["y"]["sort"])
        self.assertNotIn("y", spec["layer"][1]["encoding"])
        self.assertEqual(spec["layer"][2]["encoding"]["y"], {"field": "category", "type": "nominal", "sort": None})
        self.assertEqual(serialize(precision_spec(spec)), serialize(precision_spec(precision_spec(spec))))

    def test_shared_sort_keeps_explicit_order_when_first_layer_filters_a_category(self):
        spec = self.line()
        del spec["mark"], spec["encoding"]
        spec["data"]["values"] = [{"category": "B", "value": None}, {"category": "A", "value": 2},
                                  {"category": "C", "value": 3}]
        encoding = {"x": {"field": "category", "type": "nominal", "sort": ["B", "A", "C"]},
                    "y": {"field": "value", "type": "quantitative"}}
        spec["layer"] = [
            {"mark": "bar", "encoding": deepcopy(encoding)},
            {"mark": "point", "encoding": deepcopy(encoding), "data": {"values": [
                {"category": "C", "value": 3}, {"category": "B", "value": 1},
            ]}},
        ]
        before = deepcopy(spec)
        minimize_visual_information(spec)
        simplify_sorts(spec, effective_domains=True)
        self.assertEqual([layer["encoding"]["x"] for layer in spec["layer"]],
                         [layer["encoding"]["x"] for layer in before["layer"]])

    def test_grouping_keeps_missing_sort_distinct_from_null(self):
        spec = self.line()
        del spec["mark"], spec["encoding"]
        spec["data"]["values"] = [{"category": "B", "value": 1}, {"category": "A", "value": 2}]
        category = {"field": "category", "type": "nominal"}
        spec["layer"] = [
            {"mark": "bar", "encoding": {"x": {**category, "sort": None},
                                        "y": {"field": "value", "type": "quantitative"}}},
            {"mark": "point", "encoding": {"x": deepcopy(category),
                                          "y": {"field": "value", "type": "quantitative"}}},
            {"mark": "rule", "encoding": {"y": {"datum": 0, "type": "quantitative"}}},
        ]
        share_layer_axes(spec, share_encodings=True, canonical_expressions=True)
        layers = spec["layer"][0].get("layer", spec["layer"][:2])
        self.assertEqual(layers[0]["encoding"]["x"], {**category, "sort": None})
        self.assertEqual(layers[1]["encoding"]["x"], category)

    def test_signed_text_layers_merge_with_exprref_and_inherit_complete_data(self):
        spec = self.line()
        del spec["mark"], spec["encoding"]
        spec["data"]["values"] = [
            {"category": "A", "value": -5},
            {"category": "C", "value": -2},
            {"category": "B", "value": 8},
        ]
        enc = {"x": {"field": "category", "type": "nominal", "sort": None},
               "y": {"field": "value", "type": "quantitative"},
               "text": {"field": "value", "type": "quantitative", "format": "~f"}}
        spec["layer"] = [
            {"mark": {"type": "bar"}, "encoding": {"x": deepcopy(enc["x"]), "y": deepcopy(enc["y"])}},
            {"data": {"values": [{}]}, "mark": {"type": "rule"}, "encoding": {"y": {"datum": 0, "type": "quantitative"}}},
            {"data": {"values": [{"category": "A", "value": -5}, {"category": "C", "value": -2}]},
             "mark": {"type": "text", "baseline": "top", "dy": 5, "fontSize": 10}, "encoding": deepcopy(enc)},
            {"data": {"values": [{"category": "B", "value": 8}]},
             "mark": {"type": "text", "baseline": "bottom", "dy": -5, "fontSize": 10}, "encoding": deepcopy(enc)},
        ]
        merge_value_label_layers(spec)
        self.assertEqual(len(spec["layer"]), 3)
        merged = spec["layer"][2]
        self.assertNotIn("data", merged)
        self.assertEqual(merged["mark"]["baseline"], {"expr": "datum.value < 0 ? 'top' : 'bottom'"})
        self.assertEqual(merged["mark"]["dy"], {"expr": "datum.value < 0 ? 5 : -5"})
        # Partial coverage merges layers while retaining combined local data subset.
        partial = self.line()
        del partial["mark"], partial["encoding"]
        partial["data"]["values"] = [
            {"category": "A", "value": -5}, {"category": "B", "value": 8}, {"category": "C", "value": 3},
        ]
        partial["layer"] = [
            {"mark": {"type": "bar"}, "encoding": {"x": deepcopy(enc["x"]), "y": deepcopy(enc["y"])}},
            {"data": {"values": [{"category": "A", "value": -5}]},
             "mark": {"type": "text", "align": "right", "dx": -5}, "encoding": deepcopy(enc)},
            {"data": {"values": [{"category": "B", "value": 8}]},
             "mark": {"type": "text", "align": "left", "dx": 5}, "encoding": deepcopy(enc)},
        ]
        merge_value_label_layers(partial)
        self.assertEqual(len(partial["layer"]), 2)
        self.assertEqual(len(partial["layer"][1]["data"]["values"]), 2)
        self.assertEqual(partial["layer"][1]["mark"]["align"], {"expr": "datum.value < 0 ? 'right' : 'left'"})
        self.assertEqual(partial["layer"][1]["mark"]["dx"], {"expr": "datum.value < 0 ? -5 : 5"})

    def test_signed_text_merge_keeps_local_rows_in_paint_order(self):
        spec = self.line()
        del spec["mark"], spec["encoding"]
        positive, negative = {"category": "A", "value": 1}, {"category": "B", "value": -.1}
        spec["data"]["values"] = [positive, negative]
        encoding = {"x": {"field": "category", "type": "nominal", "sort": None},
                    "y": {"field": "value", "type": "quantitative"},
                    "text": {"field": "category"}}
        spec["layer"] = [
            {"data": {"values": [negative]}, "mark": {"type": "text", "dy": -3},
             "encoding": deepcopy(encoding)},
            {"data": {"values": [positive]}, "mark": {"type": "text", "dy": 3},
             "encoding": deepcopy(encoding)},
        ]
        ordered = deepcopy(spec)
        ordered["encoding"] = {"order": {"field": "value", "type": "quantitative"}}
        merge_value_label_layers(ordered)
        self.assertEqual(len(ordered["layer"]), 2)
        merge_value_label_layers(spec)
        self.assertEqual(len(spec["layer"]), 1)
        self.assertEqual(spec["layer"][0]["data"]["values"], [negative, positive])
        self.assertEqual(spec["data"]["values"], [positive, negative])

    def test_axis_wrap_label_expr_normalizes_and_guards_prototype_keys(self):
        spec = self.line()
        spec["data"]["values"] = [{"category": "O'Neil Long Label", "y": 1}, {"category": "Short", "y": 2}]
        spec["encoding"]["x"] = {
            "field": "category", "type": "nominal", "sort": None,
            "axis": {"labelExpr": 'indexof(["O\'Neil Long Label"], datum.value) < 0 ? datum.value : [["O\'Neil","Long Label"]][indexof(["O\'Neil Long Label"], datum.value)]'},
        }
        normalize_label_expressions(spec)
        self.assertEqual(
            spec["encoding"]["x"]["axis"]["labelExpr"],
            "datum.value === 'O\\'Neil Long Label' ? ['O\\'Neil','Long Label'] : datum.value",
        )
        # Multi-entry converts to dict lookup when domain has no Object.prototype keys.
        multi = self.line()
        multi["data"]["values"] = [{"category": "Alpha Beta", "y": 1}, {"category": "Gamma Delta", "y": 2}]
        multi["encoding"]["x"] = {
            "field": "category", "type": "nominal", "sort": None,
            "axis": {"labelExpr": 'indexof(["Alpha Beta","Gamma Delta"], datum.value) < 0 ? datum.value : [["Alpha","Beta"],["Gamma","Delta"]][indexof(["Alpha Beta","Gamma Delta"], datum.value)]'},
        }
        normalize_label_expressions(multi)
        self.assertEqual(
            multi["encoding"]["x"]["axis"]["labelExpr"],
            '({"Alpha Beta":["Alpha","Beta"],"Gamma Delta":["Gamma","Delta"]})[datum.value] || datum.value',
        )
        # Prototype key in axis domain forces conservative indexof fallback.
        unsafe = deepcopy(multi)
        unsafe["data"]["values"].append({"category": "toString", "y": 3})
        normalize_label_expressions(unsafe)
        self.assertTrue(unsafe["encoding"]["x"]["axis"]["labelExpr"].startswith("indexof("))

    def test_label_wrap_falls_back_for_explicit_or_unresolved_scale_domain(self):
        spec = self.line()
        spec["data"]["values"] = [{"category": "A", "y": 1}, {"category": "B", "y": 2}]
        original = 'indexof(["A","B"], datum.value) < 0 ? datum.value : [["Alpha"],["Beta"]][indexof(["A","B"], datum.value)]'
        for domain in (["B", "A", "constructor"], {"unionWith": ["constructor"]}):
            with self.subTest(domain=domain):
                candidate = deepcopy(spec)
                candidate["encoding"]["x"] = {
                    "field": "category", "type": "nominal", "scale": {"domain": domain},
                    "axis": {"labelExpr": original},
                }
                normalize_label_expressions(candidate)
                self.assertEqual(candidate["encoding"]["x"]["axis"]["labelExpr"], original)

    def test_radial_sort_normalizes_to_null_only_when_order_preserved(self):
        spec = {
            "$schema": "https://vega.github.io/schema/vega-lite/v6.json",
            "width": 500, "height": 500,
            "data": {"values": [
                {"category": "C", "value": 1, "series": "S1"},
                {"category": "A", "value": 2, "series": "S1"},
                {"category": "B", "value": 3, "series": "S1"},
                {"category": "C", "value": 4, "series": "S2"},
                {"category": "A", "value": 5, "series": "S2"},
                {"category": "B", "value": 6, "series": "S2"},
            ]},
            "mark": {"type": "line", "interpolate": "linear-closed"},
            "encoding": {
                "x": {"field": "category", "type": "nominal", "sort": ["C", "A", "B"]},
                "y": {"field": "value", "type": "quantitative", "scale": {"domain": [0, 10]}},
                "color": {"field": "series", "type": "nominal"},
            },
            "usermeta": {
                "chartType": "radar",
                "table_export": {"tables": [{"id": "data", "path": "/data/values"}]},
                "radarRender": {"variant": "line", "rotation": -90, "tickCount": 5},
            },
        }
        projected = precision_spec(spec)
        self.assertIsNone(projected["encoding"]["x"]["sort"])
        self.assertEqual(serialize(precision_spec(projected)), serialize(projected))
        # Different explicit sort is preserved.
        reordered = deepcopy(spec)
        reordered["encoding"]["x"]["sort"] = ["A", "B", "C"]
        self.assertEqual(precision_spec(reordered)["encoding"]["x"]["sort"], ["A", "B", "C"])

    def test_layered_series_styles_convert_safely_with_visible_legend(self):
        spec = self.line()
        del spec["mark"]
        spec["data"]["values"] = [
            {"x": 1, "y": 2, "series": "A"},
            {"x": 2, "y": 4, "series": "A"},
            {"x": 1, "y": 3, "series": "B"},
            {"x": 2, "y": 5, "series": "B"},
        ]
        spec["encoding"]["color"] = {
            "field": "series", "type": "nominal",
            "scale": {"domain": ["A", "B"], "range": ["#111", "#222"]},
            "legend": {
                "title": None, "symbolType": "stroke", "symbolSize": 100,
                "symbolDash": {"expr": '({"A":[],"B":[6,3]})[isObject(datum) ? datum.value : datum]'},
                "symbolStrokeWidth": {"expr": '({"A":1.5,"B":2.5})[isObject(datum) ? datum.value : datum]'},
            },
        }
        spec["layer"] = [
            {"mark": {"type": "line"}, "encoding": {
                "strokeDash": {"value": [], "condition": [{"test": 'datum.series === "B"', "value": [6, 3]}]},
                "strokeWidth": {"value": 1.5, "condition": [{"test": 'datum.series === "B"', "value": 2.5}]},
                "opacity": {"value": 0.9, "condition": [{"test": 'datum.series === "B"', "value": 0.7}]},
            }},
            {"mark": {"type": "point", "filled": True}, "encoding": {
                "shape": {"value": "circle", "condition": [{"test": 'datum.series === "B"', "value": "square"}]},
                "size": {"value": 20, "condition": [{"test": 'datum.series === "B"', "value": 40}]},
            }},
        ]
        simplify_series_styles(spec, canonical=True)
        legend = spec["encoding"]["color"]["legend"]
        self.assertNotIn("symbolDash", legend)
        self.assertNotIn("symbolStrokeWidth", legend)
        self.assertEqual(spec["layer"][0]["encoding"]["strokeDash"]["scale"]["range"], [[], [6, 3]])
        self.assertEqual(spec["layer"][0]["encoding"]["strokeWidth"]["scale"]["range"], [1.5, 2.5])
        self.assertIn("condition", spec["layer"][0]["encoding"]["opacity"])
        self.assertEqual(spec["layer"][1]["encoding"]["shape"]["scale"]["range"], ["circle", "square"])
        self.assertIsNone(spec["layer"][1]["encoding"]["shape"]["legend"])
        self.assertEqual(spec["layer"][1]["encoding"]["size"]["scale"]["range"], [20, 40])
        self.assertIsNone(spec["layer"][1]["encoding"]["size"]["legend"])
        self.assertEqual(spec["resolve"]["legend"], {"shape": "independent", "size": "independent"})

    def test_layered_series_styles_keep_conditions_under_independent_resolution(self):
        base = self.line()
        del base["mark"]
        base["data"]["values"] = [{"x": 1, "y": 2, "series": "A"}, {"x": 2, "y": 3, "series": "B"}]
        base["encoding"]["color"] = {
            "field": "series", "type": "nominal", "scale": {"domain": ["A", "B"], "range": ["red", "blue"]},
            "legend": {"symbolStrokeWidth": {"expr": '({"A":1,"B":3})[isObject(datum) ? datum.value : datum]'}},
        }
        style = {"value": 1, "condition": {"test": 'datum.series === "B"', "value": 3}}
        for part, channel in (("scale", "color"), ("scale", "strokeWidth"), ("legend", "color"),
                              ("legend", "strokeWidth")):
            for nested in (False, True):
                with self.subTest(part=part, channel=channel, nested=nested):
                    spec = deepcopy(base)
                    layers = [{"mark": {"type": "line"}, "encoding": {"strokeWidth": deepcopy(style)}},
                              {"mark": {"type": "point"}}]
                    resolve = {"resolve": {part: {channel: "independent"}}}
                    if nested:
                        spec["layer"] = [{**resolve, "layer": layers}, {"mark": "point"}]
                    else:
                        spec.update(resolve, layer=layers)
                    before = deepcopy(spec)
                    simplify_series_styles(spec, canonical=True)
                    self.assertEqual(spec, before)
