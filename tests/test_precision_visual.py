"""The visual pass can simplify appearance without projecting data again."""

from copy import deepcopy
import unittest

from precision_visual import minimize_visual_information, refine_defaults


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
