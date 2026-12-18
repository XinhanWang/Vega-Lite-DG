"""Contract checks for shared OHLC axes and independent overlays."""

import json
import unittest
from copy import deepcopy
from datetime import date

from adapter import build_pair, normalize
from compact import validate_target
from compact_display import render_spec
from drawing_precision import precision_spec
from export_precision_tables import table_export_spec
from generation.core import sample_config
from generation.extended_controls import CANDLES
from generation.sampling_policy import plan
from precision import PERCENT_FORMAT, quantize


class Candles(unittest.TestCase):
    def test_contract(self):
        for kind, mode, body in zip(
            CANDLES, ("nominal", "temporal", "quantitative"), ("solid", "hollow", "mixed")
        ):
            with self.subTest(kind=kind):
                controls = dict(x_mode=mode, body_mode=body, candle_count=24, percent=True)
                if kind != "candlestick":
                    controls.update(series_count=1 if kind == "candlestick_line" else 3, period=4)
                cfg = sample_config(kind, 19, controls)
                full, gt, _ = build_pair(kind, cfg, precision_v1=True)
                validate_target(gt)
                precision = precision_spec(full)
                self.assertEqual(table_export_spec(precision), gt)
                self.assertEqual(normalize(render_spec(gt)), gt)
                self.assertEqual(precision["layer"][1]["encoding"], full["layer"][1]["encoding"])
                self.assertEqual(gt["encoding"]["x"]["type"], mode)
                layers = gt["layer"]
                marks = ["rule", "bar"] + (["line"] if kind != "candlestick" else [])
                self.assertEqual([u["mark"]["type"] for u in layers], marks)
                self.assertEqual(layers[0]["encoding"]["y"]["axis"]["format"], PERCENT_FORMAT)
                for key in ("condition", "transform", "chartType", "fill", "stroke"):
                    self.assertNotIn(json.dumps(key) + ":", json.dumps(gt))
                for unit in layers:
                    self.assertNotIn("layer", unit)
                rows = gt["data"]["values"]
                self.assertEqual(len(rows), 24)
                self.assertTrue(any(r["close"] == r["open"] for r in rows))
                if kind == "candlestick":
                    continue
                line = layers[2]
                multi = controls["series_count"] > 1
                self.assertEqual(
                    line["mark"], {"type": "line", "interpolate": "monotone"} if multi else {"type": "line"}
                )
                self.assertEqual("color" in line["encoding"], multi)
                expected = []
                for period in [4, 7, 10] if multi else [4]:
                    for i in range(period, 25):
                        value = sum(r["close"] for r in rows[i - period : i]) / period
                        point = dict(x=rows[i - 1]["x"], y=quantize(value, percent=True, fraction=True))
                        if multi:
                            point["series"] = f"MA {period}"
                        expected.append(point)
                self.assertEqual(line["data"]["values"], expected)

    def test_visible_calendar_and_archived_full(self):
        kind = "candlestick_smooth"
        cfg = sample_config(kind, 19, dict(x_mode="temporal", series_count=2, candle_count=24))
        full, gt, _ = build_pair(kind, cfg, precision_v1=True)
        self.assertEqual(full["encoding"]["x"]["axis"]["format"], "%b %d")
        self.assertEqual(gt["encoding"]["x"], dict(field="x", type="temporal", title="Date"))
        self.assertNotIn("parse", json.dumps(gt))
        for spec in (full, precision_spec(full), render_spec(gt)):
            for view, target in zip((spec, spec["layer"][2]), (gt, gt["layer"][2])):
                self.assertEqual(view["data"]["format"]["parse"], {"x": "utc:'%m-%d'"})
                self.assertEqual(list(target["data"]), ["values"])
                self.assertEqual(view["data"]["values"], target["data"]["values"])
                for row in target["data"]["values"]:
                    self.assertRegex(row["x"], r"^\d{2}-\d{2}$")
            self.assertEqual(normalize(spec), gt)
        for old_format in ("%Y-%m-%d", "%b %d"):
            old = deepcopy(full)
            for view in (old, old["layer"][2]):
                view["data"].pop("format")
                for row in view["data"]["values"]:
                    row["x"] = date.fromisoformat("2022-" + row["x"]).strftime(old_format)
            original = deepcopy(old)
            self.assertEqual(normalize(old), gt)
            self.assertEqual(precision_spec(old), precision_spec(full))
            self.assertEqual(old, original)

    def test_date_looking_categories_are_literal(self):
        kind = "candlestick_line"
        cfg = sample_config(kind, 19, dict(x_mode="nominal", series_count=1))
        full, gt, _ = build_pair(kind, cfg)
        for spec in (gt, full, precision_spec(full), render_spec(gt)):
            self.assertEqual(spec["data"]["values"], cfg["rows"])
            self.assertEqual(spec["layer"][2]["data"]["values"], cfg["lines"])
            self.assertNotIn("parse", json.dumps(spec))

    def test_leap_interval_shows_year(self):
        kind = "candlestick_line"
        cfg = sample_config(kind, 5, dict(x_mode="temporal", candle_count=60))
        full, gt, _ = build_pair(kind, cfg, precision_v1=True)
        self.assertEqual(full["encoding"]["x"]["axis"]["format"], "%Y-%m-%d")
        self.assertEqual(precision_spec(full)["data"], gt["data"])
        self.assertIn("2020-02-28", [r["x"] for r in gt["data"]["values"]])

    def test_controls(self):
        kind = "candlestick_line"
        policy = dict(
            ranges={kind: dict(candle_count=[15, 17])},
            weighted={kind: dict(body_mode=[dict(value="mixed", weight=1)])},
        )
        _, controls = plan(kind, 10, policy, controls=dict(series_count=3))
        self.assertEqual(controls["body_mode"], "mixed")
        self.assertEqual(controls["series_count"], 3)
        self.assertIn(controls["candle_count"], range(15, 18))
        with self.assertRaises(ValueError):
            sample_config("candlestick", 2, dict(series_count=1))
        with self.assertRaises(ValueError):
            sample_config(kind, 2, dict(period=0))
