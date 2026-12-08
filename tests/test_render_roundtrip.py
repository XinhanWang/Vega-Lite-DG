"""Render training PNGs again from standalone full JSON files."""
from concurrent.futures import ThreadPoolExecutor
import copy
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from xml.etree import ElementTree

from jsonschema import Draft7Validator
from PIL import Image

from adapter import build_pair
from compact import normalize, validate_target
from compact_display import render_spec
from generation.core import sample_config
from statistical import outlier_rows
from test_adapter import fixture
from workflow.io import dump, read

ROOT = Path(__file__).resolve().parents[1]


class RenderRoundtripTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.node = shutil.which('node')
        schema = ROOT / 'node_modules/vega-lite/build/vega-lite-schema.json'
        if not cls.node or not schema.is_file() or not (ROOT / 'assets/fonts/DejaVuSans.ttf').is_file():
            raise unittest.SkipTest('Requires Node, the pinned Vega-Lite runtime and project fonts')
        cls.validator = Draft7Validator(read(schema))

    def run_node(self, *args, success=(0,)):
        result = subprocess.run([self.node, *map(str, args)], cwd=ROOT, text=True,
                                capture_output=True, timeout=150)
        self.assertIn(result.returncode, success, result.stdout + result.stderr)
        return result.stdout

    def replay(self, source, original, destination):
        destination.mkdir(parents=True)
        saved = destination / 'full.vl.json'
        shutil.copyfile(source, saved)
        self.assertEqual(read(source), read(saved))
        recovered = destination / 'chart.png'
        self.run_node('render.mjs', '--full-spec', saved, '--out', recovered)
        self.assertEqual(hashlib.sha256(original.read_bytes()).hexdigest(),
                         hashlib.sha256(recovered.read_bytes()).hexdigest(), source.as_posix())

    def test_radar_variants_and_combination_render_from_saved_full_specs(self):
        cases = [('line', 1), ('line', 3), ('filled', 2), ('polar_bar', 1),
                 ('polar_bar', 3), ('stacked_polar_bar', 3)]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for index, (variant, series) in enumerate(cases):
                with self.subTest(variant=variant, series=series):
                    polar = 'polar_bar' in variant
                    stacked = variant == 'stacked_polar_bar'
                    controls = {'variant': variant, 'series_count': series, 'category_count': 5,
                                'grid': 'circle', 'rotation': 45, 'radial_max': 10,
                                'profile': 'dark_contrast'}
                    if not polar:
                        controls.update(point=True, dashed=True, stroke_width=3, closed=variant == 'filled')
                    sampling = {'label_probability': {'radar': 1}}
                    if index == 2 and (ROOT / 'assets/fonts/NotoSansCJKsc-Regular.otf').is_file():
                        sampling['zh_probability'] = 1
                    config, output = root / f'{index}.json', root / f'run-{index}'
                    fit = index == 1
                    options = {'extension_raster_mode': 'fit'} if fit else {}
                    dump(config, {'seed': 457, 'counts': {'radar': 1, 'combination': int(index < 2)},
                                  'target_side': 380, 'controls': {'radar': controls},
                                  'sampling': sampling, **options})
                    self.run_node('generate_chartarena_extensions.mjs', config, output)
                    entries = [json.loads(line) for line in (output / 'manifest.jsonl').read_text().splitlines()]
                    for entry in entries:
                        sample = output / entry['sample']
                        source = output / entry['full']
                        self.assertEqual(source.name, 'full.vl.json')
                        self.validator.validate(read(source))
                        self.validator.validate(read(sample / 'compact.preview.vl.json'))
                        self.assertEqual(entry['png_sha256'], hashlib.sha256((sample / 'chart.png').read_bytes()).hexdigest())
                        self.replay(source, sample / 'chart.png', root / 'replay' / str(index) / entry['id'])
                        precision_path = output / entry['precision']
                        precision = read(precision_path)
                        self.validator.validate(precision)
                        self.assertEqual(list(precision)[:4], ['$schema', 'title', 'width', 'height'])
                        self.assertEqual(list(precision)[-1], 'usermeta')
                        expected_meta = {'extensionRender': {'targetSide': 380}} if fit else {}
                        for name in ('chart', 'compact'):
                            with Image.open(sample / f'{name}.png') as png:
                                if fit:
                                    self.assertEqual(max(png.size), 380)
                                else:
                                    canvas = ElementTree.parse(sample / f'{name}.svg').getroot().attrib
                                    self.assertEqual(png.size, tuple(round(float(canvas[axis])) for axis in ('width', 'height')))
                        self.assertEqual(read(source)['usermeta'].get('extensionRender'),
                                         expected_meta.get('extensionRender'))
                        if entry['kind'] == 'radar':
                            radar = read(source)['usermeta']['radarRender']
                            self.assertNotIn('version', precision['usermeta']['radarRender'])
                            expected_meta.update(read(sample / 'compact.vl.json')['usermeta'],
                                                 radarRender={key: value for key, value in radar.items()
                                                              if key not in ('version', 'radius')})
                            self.assertEqual(precision['data'], read(source)['data'])
                        else:
                            expected_meta['table_export'] = read(source)['usermeta']['table_export']
                        self.assertEqual(precision['usermeta'], expected_meta)
                        preview_png = root / f'{entry["id"]}-{index}-precision.png'
                        standalone = root / 'standalone' / str(index) / entry['id']
                        standalone.mkdir(parents=True)
                        saved = standalone / 'drawing.json'
                        shutil.copyfile(precision_path, saved)
                        self.run_node('render.mjs', '--precision-spec', saved, '--out', preview_png)
                        self.assertGreater(preview_png.stat().st_size, 1024)
                        if entry['kind'] == 'radar':
                            reference_png = sample / 'chart.png'
                            if variant == 'filled':
                                # The visual projection rounds the fill opacity.
                                # Check that no other raster content changes.
                                reference = read(source)
                                self.assertEqual(reference['mark']['fillOpacity'], .22)
                                self.assertEqual(precision['mark']['fillOpacity'], .2)
                                reference['mark']['fillOpacity'] = .2
                                reference_spec = standalone / 'full-with-rounded-fill.json'
                                reference_png = standalone / 'full-with-rounded-fill.png'
                                dump(reference_spec, reference)
                                self.run_node('render.mjs', '--full-spec', reference_spec, '--out', reference_png)
                            self.assertEqual(preview_png.read_bytes(), reference_png.read_bytes())
                            if index == 0:
                                # Fail even if the original companion is available for an old file.
                                del precision['usermeta']['radarRender']
                                dump(standalone / 'full.vl.json', read(source))
                                dump(saved, precision)
                                failed = subprocess.run(
                                    [self.node, 'render.mjs', '--precision-spec', str(saved),
                                     '--out', str(standalone / 'missing.png')],
                                    cwd=ROOT, text=True, capture_output=True, timeout=30)
                                self.assertEqual(failed.returncode, 3)
                                self.assertIn('requires a valid usermeta.radarRender', failed.stderr)
                                self.assertFalse((standalone / 'missing.png').exists())
                    sample = output / entries[0]['sample']
                    full = read(sample / 'full.vl.json')
                    compact = read(sample / 'compact.vl.json')
                    preview = read(sample / 'compact.preview.vl.json')
                    self.assertEqual(compact['mark'], {'type': 'bar' if polar else 'line'})
                    self.assertEqual(compact['usermeta']['chartType'], 'polar_bar' if polar else 'radar')
                    self.assertEqual(full['usermeta']['radarRender']['variant'], variant)
                    self.assertEqual(full['usermeta']['radarRender']['rotation'], 45)
                    self.assertEqual(full['usermeta']['radarRender']['grid'], 'circle')
                    self.assertTrue(full['usermeta']['radarRender']['valueLabels'])
                    if sampling.get('zh_probability'):
                        self.assertEqual(full['config']['text']['font'], 'Noto Sans CJK SC')
                    self.assertEqual(full['data'], compact['data'])
                    self.assertEqual(preview['data'], compact['data'])
                    self.assertEqual(preview['mark'], compact['mark'])
                    self.assertNotIn('title', compact['encoding']['y'])
                    self.assertEqual(compact['encoding']['y']['scale']['domain'], [0, 10])
                    for filename, image in (('full.vega.json', 'chart.png'),
                                            ('compact.preview.vega.json', 'compact.png')):
                        spec = sample / filename
                        self.assertTrue(read(spec)['$schema'].endswith('/vega/v6.json'))
                        self.replay(spec, sample / image, root / 'vega-replay' / str(index) / filename)
                    self.assertEqual(compact['encoding']['y'].get('stack'), 'zero' if stacked else None)
                    self.assertEqual(compact['encoding'].get('order'),
                                     {'field': 'stack_order', 'type': 'quantitative'} if stacked else None)
                    categories = compact['encoding']['x']['sort']
                    rows = compact['data']['values']
                    self.assertEqual(len(rows), 5 * series)
                    self.assertEqual(compact['encoding'].get('color'),
                                     {'field': 'series', 'type': 'nominal'} if series > 1 else None)
                    for category in categories:
                        group = [row for row in rows if row['category'] == category]
                        self.assertEqual(len({row.get('series') for row in group}), series)
                        if stacked:
                            self.assertEqual([row['stack_order'] for row in group], [1, 2, 3])
                            self.assertLessEqual(sum(row['value'] for row in group), 10)
                    # Compile the actual preview file and audit both geometry and the isolated GT projection.
                    self.run_node('--input-type=module', '-e', """
import assert from 'node:assert/strict';
import fs from 'node:fs';
import {compileExtension} from './extension_render.mjs';
import {radarTarget} from './radar_render.mjs';
const [sample, variant] = process.argv.slice(1);
const load = name => JSON.parse(fs.readFileSync(sample + '/' + name + '.vl.json'));
const full = load('full'), gt = load('compact'), preview = load('compact.preview');
const precision = load('precision');
assert.doesNotThrow(() => compileExtension(precision, {precision: true}));
assert.throws(() => compileExtension(precision), /Unsupported radar renderer version/);
const future = structuredClone(precision);
future.usermeta.radarRender.version = 2;
assert.throws(() => compileExtension(future, {precision: true}), /Unsupported radar renderer version/);
const original = structuredClone(full);
const projection = radarTarget(full);
assert.deepEqual(projection, gt);
projection.data.values[0].value = -1;
projection.encoding.x.sort.reverse();
assert.deepEqual(full, original);
const polar = variant.includes('polar_bar');
for (const [source, isPreview] of [[full, false], [preview, true]]) {
  const compiled = compileExtension(source);
  const dataArc = compiled.marks.find(mark => mark.type === 'arc' && mark.from?.data === 'observations');
  assert.equal(Boolean(dataArc), polar);
  assert.equal(Boolean(compiled.marks.find(mark => mark.from?.facet?.name === 'series')), !polar);
  if (!polar) {
    const outline = compiled.marks.find(mark => mark.from?.facet?.name === 'series').marks[0];
    assert.equal(outline.encode.enter.fillOpacity.value, !isPreview && variant === 'filled' ? .22 : 0);
  }
  const points = compiled.data.find(data => data.name === 'observations').values;
  const {radius} = compiled.usermeta.radarGeometry;
  for (const category of gt.encoding.x.sort) {
    let lower = 0;
    for (const row of points.filter(row => row.category === category)) {
      assert(Math.abs(row.__inner - lower / 10 * radius) < 1e-8);
      assert(Math.abs(row.__outer - (lower + row.value) / 10 * radius) < 1e-8);
      if (variant === 'stacked_polar_bar') lower += row.value;
    }
  }
}
""", sample, variant)

    def test_native_training_images_and_full_spec_integrity(self):
        cases = []
        line_controls = {
            'line-continuous': {}, 'line-discrete-x': {'x_mode': 'categorical'},
            'line-discrete-y': {'y_mode': 'categorical', 'matrix': [['Idle', 'Run', 'Idle']]},
            'line-repeat-label': {'x_mode': 'categorical', 'x_labels': ['A', 'A', 'B']},
            'line-retreat': {'x_values': [1, 3, 2]},
            'line-single': {'matrix': [[2]], 'x_values': [1], 'x_labels': ['Only'], 'markevery': [None]},
            'line-monotone': {},
        }
        for name, controls in line_controls.items():
            cfg = fixture('line_1')
            cfg.update(controls)
            full, gt, _ = build_pair('line_1', cfg)
            if name == 'line-monotone':
                next(layer for layer in full['layer'] if layer['name'] == 'line_0')['mark']['interpolate'] = 'monotone'
                gt = normalize(full)
                self.assertEqual(gt['mark']['interpolate'], 'monotone')
            else:
                self.assertNotIn('interpolate', gt['mark'])
            if name in {'line-discrete-y', 'line-retreat'}:
                self.assertEqual(gt['encoding']['order']['field'], 'path_order')
            elif name != 'line-monotone':
                self.assertNotIn('order', gt['mark'])
            if name == 'line-single':
                self.assertNotIn('point', gt['mark'])
                self.assertIs(render_spec(gt)['mark']['point'], True)
            if name == 'line-repeat-label':
                self.assertEqual(gt['encoding']['x']['field'], 'x_id')
                self.assertEqual([row['x_id'] for row in gt['data']['values']], ['X1', 'X2', 'X3'])
            cases.append((name, full, gt))

        for name, stats, outliers in [
            ('box-five-numbers', (1, 2, 3, 4, 5), []),
            ('box-measured', (-1, 4, 5, 6, 12), [8]),
            ('box-outliers', (1, 2, 3, 4, 5), [-8, 12, 12]),
        ]:
            cfg = sample_config('boxplot', 53, {'category_count': 3})
            fields = ('lower', 'q1', 'median', 'q3', 'upper')
            rows = [dict(category=category, outliers=outliers, **dict(zip(fields, stats)))
                    for category in cfg['categories']]
            full, gt, _ = build_pair('boxplot', cfg, observation_rows=rows)
            self.assertEqual(gt['data']['values'], [{key: value for key, value in row.items() if key != 'outliers'} for row in rows])
            self.assertEqual([row['value'] for row in outlier_rows(gt)], outliers * 3)
            cases.append((name, full, gt))

        for name, mode, values in [
            ('pie-absolute', 'absolute', (5, 15, 30)),
            ('pie-percent', 'percent', (.1, .2, .7)),
            ('pie-percent-rounded', 'percent', (.3333, .3333, .3333)),
        ]:
            cfg = sample_config('pie', 53, {'value_mode': mode, 'category_count': 3})
            rows = [dict(category=category, value=value) for category, value in zip(cfg['categories'], values)]
            full, gt, _ = build_pair('pie', cfg, observation_rows=rows)
            self.assertEqual(gt['data']['values'], rows)
            self.assertEqual(gt['encoding']['theta'].get('format'), '.4~p' if mode == 'percent' else None)
            if name == 'pie-percent-rounded':
                too_precise = copy.deepcopy(gt)
                too_precise['encoding']['theta']['format'] = '.5~p'
                with self.assertRaisesRegex(ValueError, 'display rounding'):
                    validate_target(too_precise)
            cases.append((name, full, gt))

        for kind in ('barv_n', 'barv_stack', 'barh_stack', 'scatter_n'):
            cfg = fixture(kind)
            if kind.endswith('_stack'):
                cfg.update(matrix=[[1, 2, 3], [4, 5, 6]], bottoms=[[0, 0, 0], [1, 2, 3]])
            full, gt, _ = build_pair(kind, cfg)
            cases.append((kind, full, gt))
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            jobs = []
            for name, full, gt in cases:
                with self.subTest(name=name):
                    directory = root / name
                    source = directory / 'full.vl.json'
                    preview = directory / 'compact.preview.vl.json'
                    dump(source, full)
                    snapshot = copy.deepcopy(full)
                    self.assertEqual(normalize(full), gt)
                    display = render_spec(gt)
                    dump(preview, display)
                    self.assertEqual(full, snapshot)
                    self.assertEqual(read(source), snapshot)
                    self.assertEqual(display['data'], gt['data'])
                    self.validator.validate(read(source))
                    self.validator.validate(read(preview))
                    jobs.append({'id': name, 'full': str(source), 'compact': str(preview), 'output': str(directory)})
            dump(root / 'jobs.json', jobs)
            self.run_node('render.mjs', '--input', root / 'jobs.json', '--out', root / 'report.json',
                          '--size', 0, '--in-process', success=(0, 2))
            records = read(root / 'report.json')['records']
            self.assertEqual(len(records), len(cases))
            for record in records:
                self.assertNotEqual(record['status'], 'rejected', record)
            for kind in ('barv_stack', 'barh_stack'):
                geometry = read(root / kind / 'compact.geometry.json')
                groups = {}
                for element in geometry['elements']:
                    if element['mark_type'] == 'rect':
                        datum = element['datum']
                        groups.setdefault(datum['category_id'], []).append(element)
                self.assertEqual(len(groups), 3)
                for group in groups.values():
                    inner, outer = sorted(group, key=lambda element: element['datum']['stack_order'])
                    self.assertEqual([inner['datum']['stack_order'], outer['datum']['stack_order']], [0, 1])
                    if kind == 'barv_stack':
                        self.assertAlmostEqual(inner['bbox'][1], outer['bbox'][3])
                        self.assertGreater(inner['center'][1], outer['center'][1])
                    else:
                        self.assertAlmostEqual(inner['bbox'][2], outer['bbox'][0])
                        self.assertLess(inner['center'][0], outer['center'][0])
            with ThreadPoolExecutor(max_workers=2) as pool:
                replays = [pool.submit(self.replay, root / name / 'full.vl.json',
                                       root / name / 'chart.png', root / 'replay' / name)
                           for name, _, _ in cases]
                for replay in replays:
                    replay.result()
