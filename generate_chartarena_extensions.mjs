import assert from 'node:assert/strict';
import {exportTables, writeTables} from './export_tables.mjs';
import {combinationDrawing, combinationTarget, sampleCombination} from './combination.mjs';
import {extensionVersions, renderExtension} from './extension_render.mjs';
import {isRadar, radarLayout, radarTarget} from './radar_render.mjs';
import {spawnSync} from 'node:child_process';
import {createHash} from 'node:crypto';
import fs from 'node:fs';
import path from 'node:path';
import {fileURLToPath} from 'node:url';

const [configFile, output, startArg = '0'] = process.argv.slice(2);
const firstIndex = Number(startArg);
if (!configFile || !output) {
  throw new Error('Usage: node generate_chartarena_extensions.mjs CONFIG OUTPUT [START_INDEX]');
}
const read = file => JSON.parse(fs.readFileSync(file, 'utf8'));
const write = (file, value) => fs.writeFileSync(file, JSON.stringify(value, null, 2) + '\n');
const config = read(configFile);
const {extension_raster_mode: rasterMode = 'canvas'} = config;
assert(['canvas', 'fit'].includes(rasterMode), 'extension_raster_mode must be canvas or fit');
const root = path.dirname(fileURLToPath(import.meta.url));
const fontName = 'Noto Sans CJK SC';
const fontFile = path.join(root, 'assets/fonts/NotoSansCJKsc-Regular.otf');
const batchSize = 128;

function planBatch(kind, start, count) {
  const planning = spawnSync('python3', ['-B', '-c', `
import json, sys
from generation.sampling_policy import EXTENSIONS, RADAR_THEMES, plan, validate
from generation.chart_text import sample_chart_text
from workflow.config import task_seed
cfg = json.load(sys.stdin)
policy = cfg.get('sampling', {})
validate(policy, EXTENSIONS)
overrides = cfg.get('controls', {})
if not isinstance(overrides, dict) or set(overrides) - {'all', *EXTENSIONS} or not all(isinstance(x, dict) for x in overrides.values()):
    raise ValueError('Extension controls must be objects keyed by all, radar or combination')
kind, start, count = sys.argv[1], int(sys.argv[2]), int(sys.argv[3])
output = []
for index in range(start, start + count):
    seed = task_seed(cfg['seed'], kind, index)
    explicit = {**overrides.get('all', {}), **overrides.get(kind, {})}
    sample, choices = plan(kind, seed, policy, controls=explicit, target_side=cfg['target_side'])
    theme = sample.get('theme', 0)
    item = dict(sample=sample, choices=choices)
    if kind == 'radar':
        item['radar'] = RADAR_THEMES[theme % len(RADAR_THEMES)]
        if sample.get('text_profile') == 'expanded-v1':
            item['words'] = sample_chart_text(kind, seed, sample['language'],
                                             max(12, choices['category_count']), choices['series_count'])
    elif kind == 'combination':
        sample.setdefault('language', 'en')
        sample['text_profile'] = 'expanded-v1'
        item['words'] = sample_chart_text(kind, seed, sample['language'], choices['category_count'],
                                         choices['bar_series_count'] + choices['line_series_count'])
    output.append(item)
json.dump(output, sys.stdout, ensure_ascii=False)
`, kind, String(start), String(count)], {cwd: root, input: JSON.stringify(config),
                                       encoding: 'utf8', maxBuffer: 16 * 1024 * 1024});
  assert.equal(planning.status, 0, planning.stderr || String(planning.error));
  const items = JSON.parse(planning.stdout);
  if (items.some(isChinese)) {
    assert(fs.existsSync(fontFile), 'Chinese font missing. Run python bootstrap.py --with-cjk');
  }
  return items;
}

const isChinese = item => item?.sample.language === 'zh';
const appearances = {
  publication_clean: {background: '#ffffff', text: '#20252b', grid: '#e2e5e7', colors: ['#4074a7','#bf6725','#418766','#a45382']},
  compact_report: {background: '#fafbf8', text: '#23392f', grid: '#d4ded8', colors: ['#367459','#a57136','#4b659e','#ac5755']},
  monochrome_minimal: {background: '#ffffff', text: '#242424', grid: '#dedede', colors: ['#37506a','#777777','#161616','#8d7866']},
  colorful_analytic: {background: '#ffffff', text: '#252131', grid: '#e8e3ed', colors: ['#755497','#ce6956','#2b867f','#a57722']},
  editorial: {background: '#faf6ee', text: '#382a22', grid: '#e9dfd1', colors: ['#ad5446','#497389','#8f7743','#65547d']},
  dark_contrast: {background: '#242831', text: '#f1f0eb', grid: '#555962', colors: ['#78aeed','#f1a463','#7dc7a2','#d5a4cd']},
};
const appearance = item => appearances[item?.choices.profile] ?? appearances.publication_clean;
const {radar, combination} = config.counts;
for (const value of [config.seed, radar, combination, config.target_side, firstIndex]) {
  assert(Number.isSafeInteger(value) && value >= 0, 'Expected nonnegative integer counts');
}
assert(config.target_side >= 64, 'target_side must be at least 64');
assert.deepEqual(Object.keys(config.counts).sort(), ['combination', 'radar']);

function randomSource(kind, index) {
  let counter = 0;
  return (min, max) => {
    const key = `${config.seed}:${kind}:${index}:${counter++}`;
    const number = createHash('sha256').update(key).digest().readUInt32BE();
    return min + Math.floor(number / 2 ** 32 * (max - min + 1));
  };
}

const radarThemes = [
  ['Model evaluation', ['Accuracy', 'Stability', 'Efficiency', 'Coverage', 'Robustness', 'Clarity', 'Latency', 'Recall']],
  ['Service survey', ['Speed', 'Support', 'Access', 'Usability', 'Quality', 'Trust', 'Value', 'Reliability']],
  ['Site assessment', ['Transit', 'Safety', 'Capacity', 'Amenities', 'Cost', 'Access', 'Noise', 'Location']],
  ['Product testing', ['Design', 'Handling', 'Power', 'Durability', 'Comfort', 'Setup', 'Precision', 'Finish']],
];

function radarSpec(index, item, rand) {
  const [baseTitle, pool] = isChinese(item) ? item.radar : radarThemes[index % radarThemes.length];
  const choices = item.choices;
  const dimensionCount = choices.category_count;
  const categories = Array.from({length: dimensionCount}, (_, i) =>
    item?.words?.categories[i] ?? pool[i] ?? (isChinese(item) ? `指标${i+1}` : `Measure ${i+1}`));
  const groupNames = Array.from({length: 8}, (_, i) => isChinese(item)
    ? `方案${'甲乙丙丁戊己庚辛'[i]}` : `Group ${'ABCDEFGH'[i]}`);
  const seriesCount = choices.series_count;
  const names = (item?.words?.series ?? groupNames).slice(0, seriesCount);
  assert.equal(names.length, seriesCount);
  const multiple = names.length > 1;
  const {radial_max: radialMax, variant, data_pattern: dataPattern} = choices;
  const baselines = categories.map(() => rand(30, 80));
  const fractions = categories.map((category, i) => names.map((_, s) => {
    const angle = i / categories.length * Math.PI * 2;
    const patterns = {
      random: () => rand(5, 98),
      correlated: () => Math.max(2, Math.min(98, baselines[i] + s * 4 + rand(-12, 12))),
      peaked: () => Math.max(2, Math.min(98, 8 + 85 * Math.exp(-Math.pow((i - categories.length * .25) / (categories.length * .15), 2)) + rand(-4, 4))),
      spiky: () => rand(0, 3) === 0 ? rand(65, 98) : rand(3, 30),
      smooth: () => Math.max(2, Math.min(98, 50 + 35 * Math.sin(angle + s * .6) + rand(-6, 6))),
      flat: () => 58 + s * 4 + rand(-8, 8),
    };
    return patterns[dataPattern]();
  }));
  const stacked = variant === 'stacked_polar_bar';
  const polar = variant === 'polar_bar' || stacked;
  const rows = categories.flatMap((category, i) => names.map((series, s) => {
    const divisor = stacked ? fractions[i].reduce((a, b) => a + b, 0) / (.15 + .8 * Math.max(...fractions[i]) / 100) : 100;
    return {category, value: fractions[i][s] * radialMax / divisor,
      ...(stacked ? {stack_order: s + 1} : {}), ...(multiple ? {series} : {})};
  }));
  const style = appearance(item);
  const radius = dimensionCount > 20 ? 240 : 205;
  const {width, height} = radarLayout(radius, multiple ? names : [''], multiple);
  const ratio = item.sample.aspect_ratio;
  const horizontal = 30 + Math.max(0, Math.round(((height + 60) * ratio - (width + 60)) / 2));
  const vertical = 30 + Math.max(0, Math.round(((width + 60) / ratio - (height + 60)) / 2));
  const full = {
    $schema: 'https://vega.github.io/schema/vega-lite/v6.json',
    title: item?.words?.title ?? baseTitle,
    width, height, background: style.background,
    padding: {top: vertical, bottom: vertical, left: horizontal, right: horizontal},
    data: {values: rows},
    mark: polar ? {type: 'bar', fillOpacity: .8, stroke: '#ffffff', strokeWidth: .5} : {
      type: 'line', interpolate: choices.closed === false ? 'linear' : 'linear-closed',
      fillOpacity: variant === 'filled' ? .22 : 0, point: choices.point ?? false,
      strokeWidth: choices.stroke_width ?? 2, strokeDash: choices.dashed ? [6, 3] : [],
    },
    encoding: {
      x: {field: 'category', type: 'nominal', sort: categories},
      y: {field: 'value', type: 'quantitative', scale: {domain: [0, radialMax]},
        ...(stacked ? {stack: 'zero'} : {})},
      ...(multiple ? {color: {field: 'series', type: 'nominal', legend: {title: null}}} : {}),
      ...(stacked ? {order: {field: 'stack_order', type: 'quantitative'}} : {}),
    },
    config: {text: {fill: style.text, ...(isChinese(item) ? {font: fontName} : {})},
      range: {category: {scheme: 'tableau10'}}},
    usermeta: {
      chartType: polar ? 'polar_bar' : 'radar',
      radarRender: {
        version: 1, variant, radius, grid: choices.grid ?? 'polygon', rotation: choices.rotation ?? -90,
        tickCount: choices.tick_count ?? 5, valueLabels: Boolean(item.sample.value_labels),
        gridColor: style.grid,
      },
    },
  };
  return {full};
}

const tableRows = spec => exportTables(spec).flatMap(table => table.rows);

function auditCombinationMarks(view, compiled, compact, nodes) {
  const bars = compact.data.values;
  const lines = compact.layer.at(-1).data.values;
  const intervals = bars.filter(row => Object.hasOwn(row, 'lower'));
  const visibleAxes = compiled.axes.filter(axis => !axis.grid);
  const yScales = new Set(visibleAxes.filter(axis => ['left', 'right'].includes(axis.orient)).map(axis => axis.scale));
  assert.equal(yScales.size, compact.resolve ? 2 : 1, 'Rendered number of Y scales differs from Compact');
  const axes = Object.fromEntries(visibleAxes.map(axis => [axis.orient, axis.scale]));
  const left = view.scale(axes.left);
  const right = view.scale(axes.right ?? axes.left);
  const x = view.scale(axes.bottom);
  const offset = new Set(bars.map(row => row.series)).size > 1 ? view.scale('xOffset') : null;
  const categoryCenter = row => x(row.category) + x.bandwidth() / 2;
  const barCenter = row => offset ? x(row.category) + offset(row.series) + offset.bandwidth() / 2 : categoryCenter(row);
  const kinds = [
    [bars, node => node.mark?.name === 'combination_bars_marks', left, row => [0, row.value], barCenter],
    [lines, node => node.mark?.name === 'combination_lines_marks', right, row => [row.value], categoryCenter],
    [intervals, node => node.mark?.marktype === 'rule' && node.mark.name.startsWith('combination_intervals_'),
      left, row => [row.lower, row.upper], barCenter],
  ];
  for (const [rows, match, y, values, center] of kinds) {
    const fields = Object.keys(rows[0] ?? {});
    const keys = records => records.map(row => JSON.stringify(fields.map(field => row[field]))).sort();
    const marks = nodes.filter(match);
    assert.deepEqual(keys(marks.map(mark => mark.datum)), keys(rows), 'Rendered observations differ from Compact');
    for (const mark of marks) {
      const expected = values(mark.datum).map(y).sort((a, b) => a - b);
      const actual = expected.length === 1 ? [mark.y] : [mark.y, mark.y2].sort((a, b) => a - b);
      assert(actual.every((pixel, i) => Math.abs(pixel - expected[i]) < 1e-6),
        'Rendered Y positions differ from Compact');
      const renderedCenter = mark.x + (mark.width ?? 0) / 2;
      assert(Math.abs(renderedCenter - center(mark.datum)) < 1e-6, 'Rendered X positions differ from Compact');
    }
  }
  assert.equal(axes.right !== undefined, Boolean(compact.resolve), 'Rendered Y axes differ from Compact');
  assert.deepEqual(x.domain(), [...new Set(bars.map(row => row.category))]);
}

const training = [];
const manifest = [];
fs.mkdirSync(output);
write(path.join(output, 'config.json'), config);

function auditImage(view, compiled, compact, id) {
  const radar = isRadar(compact);
  const unwrapped = value => (Array.isArray(value) ? value.join('') : value).replace(/\s+/gu, '');
  const visible = new Set();
  const observations = [];
  function collect(node) {
    if (compact.layer && node.datum?.category && node.datum?.series) observations.push(node);
    if (node.mark?.marktype === 'text' && node.opacity !== 0
        && (typeof node.text === 'string' || Array.isArray(node.text))) {
      visible.add(unwrapped(node.text));
    }
    for (const child of node.items ?? []) collect(child);
  }
  collect(view.scenegraph().root);
  if (compact.layer) auditCombinationMarks(view, compiled, compact, observations);
  const expected = new Set([compact.title,
    ...tableRows(compact).flatMap(row => [row.category, row.series]).filter(Boolean)]);
  if (compact.layer) {
    expected.add(compact.encoding.x.title);
    expected.add(compact.encoding.y.title);
    const right = compact.layer.at(-1).encoding?.y;
    if (right) expected.add(right.title);
  }
  if (radar) {
    const ticks = compiled.data.find(source => source.name === 'ticks').values;
    for (const tick of ticks) expected.add(tick.label);
    const rows = compiled.data.find(source => source.name === 'observations').values;
    const keys = rows => rows.map(({category, value, series, stack_order}) =>
      JSON.stringify([category, value, series, stack_order])).sort();
    assert.deepEqual(keys(rows), keys(compact.data.values));
  }
  for (const text of expected) assert(visible.has(unwrapped(text)), `Visible text missing for ${id}: ${text}`);
}

async function render(kind, index, compact, full, preview, item, sampling) {
  const id = `${kind}-${String(index).padStart(6, '0')}`;
  const relative = `samples/${id}`;
  const directory = path.join(output, relative);
  fs.mkdirSync(directory, {recursive: true});
  const saveRenderable = (filename, spec) => {
    const file = path.join(directory, filename);
    const saved = rasterMode === 'fit'
      ? {...spec, usermeta: {...spec.usermeta, extensionRender: {targetSide: config.target_side}}}
      : spec;
    write(file, saved);
    return read(file);
  };
  const fullName = 'full.vl.json';
  const {compiled, svg, png} = await renderExtension(saveRenderable(fullName, full),
    {audit: (view, compiled) => auditImage(view, compiled, compact, id)});
  const compactImage = await renderExtension(saveRenderable('compact.preview.vl.json', preview),
    {audit: (view, compiled) => auditImage(view, compiled, compact, id + ' preview')});
  if (kind === 'radar') write(path.join(directory, 'full.vega.json'), compiled);
  write(path.join(directory, 'compact.vl.json'), compact);
  write(path.join(directory, 'compact.preview.vega.json'), compactImage.compiled);
  writeTables(directory, compact);
  fs.writeFileSync(path.join(directory, 'chart.svg'), svg);
  fs.writeFileSync(path.join(directory, 'chart.png'), png);
  fs.writeFileSync(path.join(directory, 'compact.svg'), compactImage.svg);
  fs.writeFileSync(path.join(directory, 'compact.png'), compactImage.png);
  const entry = {id, kind, status: 'accepted', sample: relative, image: `${relative}/chart.png`,
    full: `${relative}/${fullName}`, compact: `${relative}/compact.vl.json`,
    precision: `${relative}/precision.vl.json`,
    ...(kind === 'radar' ? {full_vega: `${relative}/full.vega.json`,
      compact_preview_vega: `${relative}/compact.preview.vega.json`} : {}),
    compact_image: `${relative}/compact.png`,
    observations: tableRows(compact).length, svg_sha256: createHash('sha256').update(svg).digest('hex'),
    png_sha256: createHash('sha256').update(png).digest('hex')};
  if (item || sampling) entry.sampling = {...item?.sample, ...item?.choices, ...sampling};
  manifest.push(entry);
  training.push({id, image: entry.image, messages: [
    {role: 'user', content: '将图表转换为精简 Vega-Lite JSON。'},
    {role: 'assistant', content: JSON.stringify(compact)},
  ]});
}

function fitCombinationXAxis(spec) {
  const categories = [...new Set(tableRows(spec).map(row => row.category))];
  const {labelFontSize} = spec.config.axis;
  const measure = text => Array.from(text).reduce((width, char) =>
    width + (/\p{Script=Han}/u.test(char) ? labelFontSize : .72 * labelFontSize), 0);
  const x = spec.encoding.x;
  const angle = x.axis.labelAngle * Math.PI / 180;
  const longest = Math.max(...categories.map(measure)) * Math.cos(angle);
  spec.width = Math.max(spec.width, Math.ceil(categories.length * (longest + 9)));
  x.axis.values = categories;
}

const previewStyle = {
  font: 'sans-serif', width: 520, height: 290, legend: 'top', ticks: true,
  grid: true, gridDash: [], axisDomain: true, barWidth: .85, categoryGap: .24,
  groupGap: .1, lineWidth: 2, lineDash: [], point: false, labels: false, labelSize: 11,
  titleSize: 16, titleAnchor: 'middle', barOpacity: .9, colorAxes: false, rotation: 0,
};

function sampleCombinationStyle(index, item) {
  const rand = randomSource('combination-style', index);
  const choose = values => values[rand(0, values.length - 1)];
  const profile = item.choices.profile;
  const palette = appearances[profile];
  const extra = profile === 'dark_contrast' ? ['#fbda79', '#a2b6fa'] : ['#5a6834', '#866658'];
  const colors = [...palette.colors, ...extra];
  const shift = rand(0, colors.length - 1);
  const height = choose([245, 275, 320, 365]);
  const aspect = item.sample.aspect_ratio;
  const labelSize = choose([10, 11, 12, 13]);
  const point = item.choices.point ? {filled: choose([true, false]),
    shape: choose(['circle', 'square', 'diamond', 'triangle-up']), size: choose([26, 40, 56])} : false;
  return {
    style: {...palette, colors: [...colors.slice(shift), ...colors.slice(0, shift)]},
    profile, aspect,
    options: {
      ...previewStyle,
      width: Math.round(height * aspect), height,
      font: isChinese(item) ? fontName : choose(['DejaVu Sans', 'DejaVu Serif', 'Nimbus Sans']),
      grid: rand(1, 5) !== 1, gridDash: choose([[], [], [4, 3], [2, 3]]), ticks: rand(1, 4) !== 1,
      axisDomain: rand(1, 4) !== 1, colorAxes: rand(1, 3) === 1,
      barWidth: choose([.65, .8, .95]), categoryGap: choose([.12, .22, .33, .43]),
      groupGap: rand(5, 23) / 100, barOpacity: item.choices.opacity,
      lineWidth: item.choices.stroke_width, lineDash: item.choices.dashed ? choose([[6, 3], [2, 3]]) : [], point,
      legend: choose(['top', 'top', 'bottom', 'bottom', 'right', 'left']),
      labels: item?.sample.value_labels ?? rand(1, 4) === 1, labelSize,
      titleSize: labelSize + choose([4, 6, 7]), titleAnchor: choose(['start', 'middle']),
      rotation: item.choices.rotation,
    },
  };
}

function finalTargets(kind, start, items, build) {
  const targets = [];
  let pending = Array.from(items.keys());
  for (let attempt = 0; pending.length; attempt++) {
    const candidates = pending.map(offset => build(start + offset, items[offset],
      randomSource(attempt ? `${kind}:precision:${attempt}` : kind, start + offset)));
    const input = candidates.map(({source, full, places}) => {
      if (full) return {tables: [{rows: full.data.values, places: places?.[0],
        percent: full.encoding.y.axis?.format?.endsWith('p') ?? false}],
        radial_max: full.encoding.y.scale.domain[1], stacked: full.encoding.y.stack === 'zero'};
      const table = (rows, y, position) => ({rows, places: places?.[position],
        percent: y.axis != null && y.axis.labels !== false &&
          (y.axis.formatType ?? 'number') === 'number' && /[%p]$/.test(y.axis.format ?? '')});
      const line = source.layer.at(-1);
      return {tables: [table(source.data.values, source.encoding.y, 0),
        table(line.data.values, line.encoding?.y ?? source.encoding.y, 1)]};
    });
    const result = spawnSync('python3', ['-B', '-c', `
import json, sys
from precision import PRECISION_ATTEMPTS, PRECISION_VERSION, PrecisionError, extension_observations
results = []
for candidate in json.load(sys.stdin):
    try:
        results.append(dict(tables=extension_observations(**candidate)))
    except PrecisionError as error:
        results.append(dict(error=str(error)))
json.dump(dict(results=results, attempts=PRECISION_ATTEMPTS, version=PRECISION_VERSION), sys.stdout)
`], {cwd: root, input: JSON.stringify(input), encoding: 'utf8', maxBuffer: 16 * 1024 * 1024});
    assert.equal(result.status, 0, result.stderr || String(result.error));
    const {results, attempts, version} = JSON.parse(result.stdout);
    pending = pending.filter((offset, i) => {
      const projected = results[i];
      if (projected.error) {
        assert(attempt + 1 < attempts, `${kind}-${start + offset}: ${projected.error}`);
        return true;
      }
      const target = candidates[i];
      if (target.full) {
        target.full.data.values = projected.tables[0].rows;
      } else {
        target.source.data.values = projected.tables[0].rows;
        target.source.layer.at(-1).data.values = projected.tables[1].rows;
      }
      targets[offset] = {...target, precision: {precision_version: version, precision_attempts: attempt + 1}};
      return false;
    });
  }
  return targets;
}

async function renderCombination(index, item, {source, sampling, precision}) {
  const {style, options, profile, aspect} = sampleCombinationStyle(index, item);
  const full = combinationDrawing(source, style, options);
  const compact = combinationTarget(source);
  const preview = combinationDrawing(compact, appearances.publication_clean, {
    ...previewStyle, font: isChinese(item) ? fontName : previewStyle.font,
  });
  fitCombinationXAxis(full);
  fitCombinationXAxis(preview);
  assert.deepEqual(tableRows(full), tableRows(compact));
  assert.deepEqual(tableRows(preview), tableRows(compact));
  await render('combination', index, compact, full, preview,
    item, {...sampling, ...precision, profile, aspect_ratio: aspect, value_labels: options.labels});
}

function writePrecisionBatch(count) {
  const directories = manifest.slice(-count).map(entry => path.resolve(output, entry.sample));
  const result = spawnSync('python3', ['-B', path.join(root, 'drawing_precision.py')], {
    cwd: root, input: JSON.stringify(directories), encoding: 'utf8',
  });
  assert.equal(result.status, 0, result.stderr || String(result.error));
}

for (let start = firstIndex; start < firstIndex + radar; start += batchSize) {
  const items = planBatch('radar', start, Math.min(batchSize, firstIndex + radar - start));
  const targets = finalTargets('radar', start, items, radarSpec);
  for (const [offset, {full, precision}] of targets.entries()) {
    const item = items[offset];
    const compact = radarTarget(full);
    const preview = structuredClone(compact);
    preview.$schema = full.$schema;
    if (isChinese(item)) preview.config = {font: fontName};
    await render('radar', start + offset, compact, full, preview, item, precision);
  }
  writePrecisionBatch(targets.length);
}
for (let start = firstIndex; start < firstIndex + combination; start += batchSize) {
  const items = planBatch('combination', start, Math.min(batchSize, firstIndex + combination - start));
  const targets = finalTargets('combination', start, items, (_, item, rand) => sampleCombination(item, rand));
  for (const [offset, target] of targets.entries()) {
    await renderCombination(start + offset, items[offset], target);
  }
  writePrecisionBatch(targets.length);
}
for (const [name, records] of [['manifest', manifest], ['train', training]]) {
  fs.writeFileSync(path.join(output, name + '.jsonl'), records.map(record => JSON.stringify(record)).join('\n') + '\n');
}
write(path.join(output, 'validation.json'), {
  requested: radar + combination, accepted: manifest.length, rejected: 0, counts: config.counts,
});
console.log(JSON.stringify({accepted: manifest.length, counts: config.counts, ...extensionVersions}));
