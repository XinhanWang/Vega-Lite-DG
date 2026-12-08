"""Scientific units survive projection without rescaling observations."""
import copy
import unittest

from adapter import _label_expr, build_pair, normalize
from compact import project_rows, semantic_rows, validate_target
from compact_display import render_spec
from drawing_precision import precision_spec
from drawing_simplify import _scope
from export_precision_tables import table_export_spec
from generation.core import sample_config
from test_adapter import fixture
from render_support import render_specs


class SemanticUnitTests(unittest.TestCase):
    def assert_fidelity(self, full, target):
        self.assertEqual(project_rows(full), semantic_rows(target))
        self.assertEqual(normalize(target), target)
        self.assertEqual(render_spec(target)['data'], target['data'])
        validate_target(target)

    def test_stack_units_depend_on_visible_ticks_in_both_directions(self):
        for kind, axis in (("barh_stack", "x"), ("barv_stack", "y")):
            for suffix in ("", "%"):
                with self.subTest(kind=kind, ticks=suffix):
                    cfg = sample_config(kind, 81, {"category_count": 4, "series_count": 2, "stack_mode": "percent"})
                    ticks = [0, 20, 50, 100]
                    cfg["_render_axes"].update({axis + "ticks": ticks,
                        axis + "ticklabels": [f"{value}{suffix}" for value in ticks]})
                    cfg.setdefault("sampling", {})["value_labels"] = True
                    full, target, source = build_pair(kind, cfg, precision_v1=True)
                    precision = precision_spec(full)
                    measure = next(enc[axis] for _, enc, unit in _scope(precision)
                                   if unit["mark"]["type"] == "bar")
                    divisor = 100 if suffix else 1
                    self.assertEqual(measure["axis"]["values"], [value / divisor for value in ticks])
                    self.assertEqual(measure["axis"].get("format"), ".0%" if suffix else "d")
                    self.assertAlmostEqual(sum(row["value"] for row in target["data"]["values"]
                                               if row["category"] == target["data"]["values"][0]["category"]),
                                           100 / divisor)
                    self.assertEqual(source["rows"], full["data"]["values"])
                    self.assertEqual(table_export_spec(precision), target)
                    self.assertEqual(precision_spec(precision), precision)
                    labels = {label["text"] for label in render_specs([precision])[0]["labels"]}
                    self.assertTrue({f"{value}{suffix}" for value in ticks} <= labels)

    def test_fractional_stack_input_is_not_scaled_twice(self):
        kind = "barv_stack"
        cfg = sample_config(kind, 81, {"category_count": 4, "series_count": 2, "stack_mode": "percent"})
        for key in ("matrix", "bottoms"):
            cfg[key] = [[value / 100 for value in series] for series in cfg[key]]
        axes = cfg["_render_axes"]
        axes.update(ylim=[value / 100 for value in axes["ylim"]],
                    yticks=[0, .2, .5, 1], yticklabels=["0%", "20%", "50%", "100%"])
        full, target, _ = build_pair(kind, cfg, precision_v1=True)
        precision = precision_spec(full)
        rows = target["data"]["values"]
        self.assertAlmostEqual(sum(row["value"] for row in rows if row["category"] == rows[0]["category"]), 1)
        self.assertEqual(table_export_spec(precision), target)

    def test_legacy_independent_axes_scale_only_the_percent_table_and_bound_positions(self):
        def axis(field, values, fmt=None):
            return {"field": field, "type": "quantitative", "scale": {"domain": [0, 100]},
                    "axis": {"values": values, **(fmt or {})}}

        for ratio_input in (False, True):
            main = [.2, .5, 1] if ratio_input else [20, 50, 100]
            bar_y = axis("value", main,
                         {"labelExpr": _label_expr(main, ["20%", "50%", "100%"])})
            if ratio_input:
                bar_y["scale"]["domain"] = [0, 1]
            bar_rows = [{"category": "A", "value": main[1], "lower": main[0], "upper": main[-1]}]
            text_rows = [{"category": "A", "y": main[1], "label": "50%"}]
            spec = {"$schema": "https://vega.github.io/schema/vega-lite/v6.json",
                    "width": 300, "height": 200,
                    "encoding": {"x": {"field": "category", "type": "nominal"}},
                    "layer": [
                        {"data": {"values": bar_rows}, "layer": [
                            {"name": "combination_bars", "mark": {"type": "bar"}, "encoding": {"y": bar_y}},
                            {"mark": {"type": "errorbar"},
                             "encoding": {"y": {"field": "lower", "type": "quantitative"},
                                          "y2": {"field": "upper"}}},
                            {"data": {"values": text_rows}, "mark": {"type": "text"},
                             "encoding": {"y": {"field": "y", "type": "quantitative"},
                                          "text": {"field": "label"}}}]},
                        {"data": {"values": [{"category": "A", "value": 50}]}, "mark": {"type": "line"},
                         "encoding": {"y": axis("value", [20, 50, 100], {"orient": "right"})}}],
                    "resolve": {"scale": {"y": "independent"}},
                    "usermeta": {"table_export": {"tables": [
                        {"id": "bars", "path": "/layer/0/data/values"},
                        {"id": "lines", "path": "/layer/1/data/values"}]}}}
            precision = precision_spec(spec)
            export = table_export_spec(precision)
            self.assertEqual(export["layer"][0]["data"]["values"],
                             [{"category": "A", "value": .5, "lower": .2, "upper": 1}])
            self.assertEqual(export["layer"][1]["data"]["values"][0]["value"], 50)
            self.assertEqual(precision["layer"][0]["layer"][2]["data"]["values"][0]["y"], .5)
            self.assertEqual(precision_spec(precision), precision)
            labels = {label["text"] for label in render_specs([precision])[0]["labels"]}
            self.assertTrue({"20%", "50%", "100%", "20", "50", "100"} <= labels)

    def test_percent_format_inside_legacy_axis_expression_keeps_fractional_values(self):
        cfg = fixture("line_1")
        full = build_pair("line_1", cfg)[0]
        for _, enc, _ in _scope(full):
            enc["x"]["axis"]["labelExpr"] = "format(datum.value, '.1%')"
        compact = normalize(full)
        self.assertEqual([row["x"] for row in compact["data"]["values"]], [.2, 1.7, 2])
        self.assertEqual(compact["encoding"]["x"]["axis"], {"format": ".1%"})
        self.assertEqual(table_export_spec(precision_spec(full)), compact)

    def test_legacy_percent_line_matches_compact_and_preserves_numeric_other_axis(self):
        cfg = fixture("line_1")
        cfg.update(x_values=[20, 50, 100], x_labels=["20", "50", "100"])
        full = build_pair("line_1", cfg)[0]
        for _, enc, _ in _scope(full):
            enc["x"]["axis"].update(values=[20, 50, 100], labelExpr="datum.value + '%'")
        target = normalize(full)
        precision = precision_spec(full)
        self.assertEqual([row["x"] for row in target["data"]["values"]], [.2, .5, 1])
        self.assertEqual([row["y"] for row in target["data"]["values"]], [1, -2, 3])
        self.assertEqual(table_export_spec(precision), target)
        self.assertEqual(precision_spec(precision), precision)

    def test_legacy_percent_bar_preserves_intervals_and_symlog_range(self):
        kind = "barv_1"
        cfg = fixture(kind)
        full = build_pair(kind, cfg)[0]
        for _, enc, _ in _scope(full):
            if "y" in enc:
                enc["y"]["axis"].update(values=[-5, 0, 5], labelExpr="datum.value + '%'")
                enc["y"]["scale"].update(type="symlog", constant=2)
        target = normalize(full)
        precision = precision_spec(full)
        original = next(row for row in full["data"]["values"] if row["value"] == 1)
        projected = next(row for row in target["data"]["values"] if row["value"] == .01)
        self.assertAlmostEqual(projected["lower"], original["error_lower"] / 100)
        self.assertAlmostEqual(projected["upper"], original["error_upper"] / 100)
        self.assertEqual(target["encoding"]["y"]["scale"], {"type": "symlog", "constant": .02})
        self.assertEqual(table_export_spec(precision), target)

    def test_pie_percent_uses_explicit_full_title_without_percent_format(self):
        cfg = sample_config('pie', 51, {'category_count': 2, 'value_mode': 'percent', 'value_title': 'Observed share (%)'})
        cfg['rows'] = [dict(category=cfg['categories'][0], value=54),
                       dict(category=cfg['categories'][1], value=46)]
        full, target, source = build_pair('pie', cfg)
        full['usermeta']['semantic']['options']['value_mode'] = 'absolute'
        before = copy.deepcopy(full)
        target = normalize(full)
        self.assertEqual(target['encoding']['theta'],
                         {'field': 'value', 'type': 'quantitative', 'title': 'Observed share (%)'})
        self.assertEqual(target['data']['values'][0]['value'], .54)
        self.assertNotIn('format', str(target['encoding']['theta']))
        self.assertEqual(full, before)
        self.assert_fidelity(full, target)

    def test_sum_100_never_implies_percentage(self):
        cfg = sample_config('pie', 51, {'category_count': 2, 'value_mode': 'absolute'})
        cfg['rows'] = [dict(category=category, value=value) for category, value in zip(cfg['categories'], (54, 46))]
        full, target, source = build_pair('pie', cfg)
        self.assertNotIn('title', target['encoding']['theta'])
        self.assertNotIn('%', str(target))
        self.assert_fidelity(full, target)

    def test_box_titles_come_from_actual_full_axes(self):
        for orientation in ('horizontal', 'vertical'):
            for title in ('Latency (ms)', 'Temperature (°C)', 'Cost ($)'):
                full, _, _ = build_pair('boxplot', sample_config('boxplot', 42, {'orientation': orientation}))
                axis = 'x' if orientation == 'horizontal' else 'y'
                full['usermeta']['semantic']['options']['value_title'] = 'Stale title'
                for layer in full['layer']:
                    layer['encoding'][axis]['axis']['title'] = title
                before = copy.deepcopy(full)
                target = normalize(full)
                self.assertEqual(target['layer'][0]['encoding'][axis]['title'], title)
                self.assertEqual(full, before)
                self.assert_fidelity(full, target)

    def test_axis_unit_formats_survive_box_and_legacy_charts(self):
        for kind in ('boxplot', 'barv_1', 'line_1', 'scatter_1'):
            for fmt in ('$,.2f', '.0%', '.2p'):
                if kind == 'boxplot':
                    full, _, _ = build_pair(kind, sample_config(kind, 42, {'orientation': 'vertical'}))
                    definitions = [layer['encoding']['y'] for layer in full['layer']]
                else:
                    full, _, _ = build_pair(kind, fixture(kind))
                    definitions = [(full.get('encoding') or full['layer'][0]['encoding'])['y']]
                for definition in definitions:
                    definition.setdefault('axis', {})['format'] = fmt
                before = copy.deepcopy(full)
                target = normalize(full)
                value = target['layer'][0]['encoding']['y'] if kind == 'boxplot' else target['encoding']['y']
                self.assertEqual(value['axis'], {'format': fmt})
                self.assertEqual(full, before)
                self.assert_fidelity(full, target)

    def test_absent_units_and_precision_only_formats_are_not_invented(self):
        full, _, _ = build_pair('boxplot', sample_config('boxplot', 42, {'orientation': 'vertical'}))
        for layer in full['layer']:
            layer['encoding']['y']['axis'] = {'format': '.2f', 'grid': True}
        target = normalize(full)
        value = target['layer'][0]['encoding']['y']
        self.assertNotIn('title', value)
        self.assertNotIn('axis', value)
        self.assert_fidelity(full, target)

    def test_actual_chart_title_units_are_preserved(self):
        full, _, _ = build_pair('pie', sample_config('pie', 51))
        full['title']['text'] = 'Revenue ($)'
        self.assertEqual(normalize(full)['title'], 'Revenue ($)')

    def test_category_and_legend_titles_keep_explicit_units(self):
        full, _, _ = build_pair('boxplot', sample_config('boxplot', 42, {'orientation': 'vertical'}))
        full['encoding']['x']['axis']['title'] = 'Dose (mg)'
        target = normalize(full)
        self.assertEqual(target['encoding']['x']['title'], 'Dose (mg)')
        self.assert_fidelity(full, target)
        full, _, _ = build_pair('pie', sample_config('pie', 42, {'show_legend': True}))
        full['encoding']['color']['legend']['title'] = 'Dose (mg)'
        target = normalize(full)
        self.assertEqual(target['encoding']['color']['title'], 'Dose (mg)')
        self.assert_fidelity(full, target)

    def test_time_format_percent_tokens_do_not_invent_percentage_units(self):
        full, _, _ = build_pair('line_1', fixture('line_1'))
        enc = full.get('encoding') or full['layer'][0]['encoding']
        enc['y']['axis'] = {'format': '%p', 'formatType': 'time'}
        target = normalize(full)
        self.assertNotIn('axis', target['encoding']['y'])
        self.assert_fidelity(full, target)

    def test_real_unit_format_rendering_keeps_original_values(self):
        full, _, _ = build_pair('line_1', fixture('line_1'))
        enc = full.get('encoding') or full['layer'][0]['encoding']
        enc['y'].setdefault('axis', {})['format'] = '$,.2f'
        target = normalize(full)
        result = render_specs([target])[0]
        self.assertEqual(result['warnings'], [])
        self.assertTrue(any('$' in str(label['text']) for label in result['labels']))
        self.assert_fidelity(full, target)


if __name__ == '__main__':
    unittest.main()
