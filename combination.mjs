import assert from 'node:assert/strict';

const percentFormat = '.4~p';
const metric = (unit, range, digits) => ({unit, range, digits});

// Preserve the numeric ranges, units and their sampling order.
const themes = [
  {bar: metric('', [320, 1450], 0), right: metric('%', [73, 99.5], 1)},
  {bar: metric('MWh', [16, 93], 1), right: metric('kW', [50, 215], 1)},
  {bar: metric('thousand', [180, 980], 1), right: metric('%', [-24, 24], 2)},
  {bar: metric('kg', [5, 36], 2), right: metric('%', [14, 41], 1)},
  {bar: metric('m³/s', [9, 88], 1), right: metric('m', [.7, 4.9], 2)},
  {bar: metric('%', [54, 99.9], 1), right: metric('', [6, 95], 0)},
  {bar: metric('units', [-400, 400], 0), right: metric('cycles', [1.2, 8.5], 2)},
];
const zhUnits = {thousand: '千次', units: '件', cycles: '周期'};

const patterns = {
  rising: (t, p) => .12 + .76 * t ** p.curve,
  falling: (t, p) => .88 - .76 * t ** p.curve,
  cyclical: (t, p) => .5 + .32 * Math.sin(2 * Math.PI * p.cycles * t + p.phase),
  peak: (t, p) => .19 + .67 * Math.exp(-((t - p.change) ** 2) / .022),
  shift: (t, p) => t < p.change ? .23 + .07 * t : .74 + .08 * t,
  steady: (t, p) => p.level,
  crossing: (t, p) => p.direction > 0 ? .12 + .76 * t : .88 - .76 * t,
};
const positivePatterns = Object.keys(patterns).filter(name => name !== 'crossing');
const choose = (rand, values) => values[rand(0, values.length - 1)];

function seriesValues(rand, descriptor, count, pattern) {
  const [low, high] = descriptor.range;
  const options = {
    curve: rand(6, 19) / 10, phase: rand(0, 62) / 10, cycles: rand(1, 2),
    level: rand(34, 67) / 100, change: rand(32, 68) / 100, direction: choose(rand, [-1, 1]),
  };
  const offset = rand(-12, 12) / 100;
  const noise = pattern === 'steady' ? 2 : rand(2, 7);
  return Array.from({length: count}, (_, i) => {
    const fraction = patterns[pattern](i / (count - 1), options) + offset + rand(-noise, noise) / 100;
    return low + Math.max(0, Math.min(1, fraction)) * (high - low);
  });
}

function axis(descriptor, title, chinese) {
  const {unit} = descriptor;
  const suffix = chinese ? zhUnits[unit] ?? unit : unit;
  return {field: 'value', type: 'quantitative', title: unit ? `${title} (${suffix})` : title,
    ...(unit === '%' ? {axis: {format: percentFormat}} : {})};
}

export function sampleCombination(item, rand) {
  const choices = item.choices;
  const chinese = item.sample.language === 'zh';
  const words = item.words;
  const barCount = choices.bar_series_count;
  const lineCount = choices.line_series_count;
  const dual = choices.dual_axis;
  const errors = choices.error_bars;
  const categoryCount = choices.category_count;
  const theme = choose(rand, themes);
  const {bar} = theme;
  const line = dual ? theme.right : bar;
  // The old calendar labels used one draw. Retain its slot so the same seed
  // still produces the same observations and intervals.
  rand(2018, 2023);
  const categories = words.categories;
  assert.equal(categories.length, categoryCount);
  const barPatterns = [];
  const linePatterns = [];
  function makeRows(descriptor, names, sampledPatterns, intervals) {
    const series = names.map((name, i) => {
      const pattern = descriptor.range[0] < 0 && i === 0 ? 'crossing' : choose(rand, positivePatterns);
      sampledPatterns.push(pattern);
      return {name, values: seriesValues(rand, descriptor, categoryCount, pattern)};
    });
    return categories.flatMap((category, index) => series.map(({name, values}) => {
      const value = values[index];
      const delta = (descriptor.range[1] - descriptor.range[0]) / 100;
      const bounds = intervals ? {
        lower: Math.max(descriptor.range[0], value - rand(2, 6) * delta),
        upper: Math.min(descriptor.range[1], value + rand(2, 6) * delta),
      } : {};
      return {category, value, ...bounds, series: name};
    }));
  }
  const bars = makeRows(bar, words.series.slice(0, barCount), barPatterns, errors);
  const lines = makeRows(line, words.series.slice(barCount, barCount + lineCount), linePatterns, false);
  const x = {field: 'category', type: 'nominal', sort: null, title: words.category_axis};
  const y = axis(bar, words.value_axis, chinese);
  const color = {field: 'series', type: 'nominal', sort: null};
  const offset = barCount > 1 ? {xOffset: {...color}} : undefined;
  const barLayer = {mark: {type: 'bar'}};
  const errorLayer = errors ? {mark: {type: 'errorbar'}, encoding: {
    y: {field: 'lower', type: 'quantitative'}, y2: {field: 'upper'},
  }} : undefined;
  const barLayers = errorLayer ? [barLayer, errorLayer] : [barLayer];
  const groupBars = dual && errors;
  if (!groupBars && offset) {
    barLayer.encoding = offset;
    if (errorLayer) Object.assign(errorLayer.encoding, offset);
  }
  // Independent Y scales are resolved per top-level layer. The bar and
  // its intervals need a single layer group to share their Y scale.
  const layer = groupBars ? [{layer: barLayers, ...(offset ? {encoding: offset} : {})}] : barLayers;
  layer.push({data: {values: lines}, mark: {type: 'line'},
    ...(dual ? {encoding: {y: axis(line, words.second_measure_axis, chinese)}} : {})});
  const source = {
    title: words.title, data: {values: bars}, encoding: {x, y, color}, layer,
    ...(dual ? {resolve: {scale: {y: 'independent'}}} : {}),
  };
  const sampling = {bar_series_count: barCount, line_series_count: lineCount, dual_axis: dual,
    error_bars: errors, bar_patterns: barPatterns, line_patterns: linePatterns};
  return {source, sampling, places: [bar.digits, line.digits]};
}

const observationTables = (bars, lines) => ({
  tables: [{id: 'bars', path: bars}, {id: 'lines', path: lines}],
});

export function combinationTarget(source) {
  const compact = structuredClone(source);
  if (compact.resolve?.scale?.y === 'independent') {
    const right = compact.layer.at(-1).encoding.y;
    // An omitted axis inherits the parent format even with independent scales.
    const leftFormat = compact.encoding.y.axis?.format;
    if (/[p%]$/.test(leftFormat ?? '') && right.axis === undefined) right.axis = {};
  }
  compact.usermeta = {table_export: observationTables('/data/values', `/layer/${compact.layer.length - 1}/data/values`)};
  validateCombination(compact);
  return compact;
}

export function validateCombination(spec) {
  const [first] = spec.layer;
  const lineIndex = spec.layer.length - 1;
  const line = spec.layer[lineIndex];
  const grouped = Array.isArray(first.layer);
  const barLayers = grouped ? first.layer : spec.layer.slice(0, lineIndex);
  const [bar, error] = barLayers;
  const dual = spec.resolve?.scale?.y === 'independent';
  assert.deepEqual(barLayers.map(node => node.mark.type), error ? ['bar', 'errorbar'] : ['bar']);
  assert.equal(line.mark.type, 'line');
  assert.equal(grouped, dual && Boolean(error));
  if (grouped) assert.equal(lineIndex, 1);
  assert.deepEqual(spec.usermeta.table_export.tables, [
    {id: 'bars', path: '/data/values'}, {id: 'lines', path: `/layer/${lineIndex}/data/values`},
  ]);
  assert.deepEqual(Object.keys(spec.encoding).sort(), ['color', 'x', 'y']);
  assert.equal(spec.encoding.x.type, 'nominal');
  assert.equal(spec.encoding.x.sort, null);
  assert.equal(spec.encoding.y.field, 'value');
  assert.notEqual(spec.encoding.y.scale?.type, 'linear');
  assert.equal(spec.encoding.color.field, 'series');
  const series = new Set(spec.data.values.map(row => row.series));
  const offset = series.size > 1 ? {xOffset: {...spec.encoding.color}} : undefined;
  if (grouped) assert.deepEqual(first.encoding, offset);
  assert.deepEqual(bar.encoding, grouped ? undefined : offset);
  if (dual) {
    assert.deepEqual(Object.keys(line.encoding), ['y']);
    assert.equal(line.encoding.y.field, 'value');
    assert.notEqual(line.encoding.y.scale?.type, 'linear');
  } else {
    assert.equal(line.encoding, undefined);
  }
  if (error) {
    assert.deepEqual(error.encoding, {
      ...(grouped ? undefined : offset), y: {field: 'lower', type: 'quantitative'}, y2: {field: 'upper'},
    });
  }
  for (const node of [...spec.layer, ...barLayers]) {
    assert.equal(Object.hasOwn(node, 'layer'), grouped && node === first);
    assert.equal(Object.hasOwn(node, 'data'), node === line);
    assert(!Object.hasOwn(node, 'transform'));
  }
  for (const [table, interval] of [[spec, Boolean(error)], [line, false]]) {
    assert(table.data.values.length);
    for (const row of table.data.values) {
      assert.deepEqual(Object.keys(row).sort(), interval
        ? ['category', 'lower', 'series', 'upper', 'value'] : ['category', 'series', 'value']);
      assert(typeof row.category === 'string' && typeof row.series === 'string' && Number.isFinite(row.value));
      if (interval) assert(Number.isFinite(row.lower) && Number.isFinite(row.upper) && row.lower <= row.value && row.value <= row.upper);
    }
  }
  assert(!Object.hasOwn(spec, 'transform'));
}

export function combinationDrawing(source, style, options) {
  const spec = structuredClone(source);
  const [first] = spec.layer;
  const [barMark, error] = first.layer ?? spec.layer.slice(0, -1);
  const lines = spec.layer.at(-1);
  const dual = Boolean(spec.resolve);
  const sharedEncoding = first.layer ? first.encoding : undefined;
  barMark.encoding = {...sharedEncoding, ...barMark.encoding, y: {...spec.encoding.y, stack: null}};
  if (error && sharedEncoding) error.encoding = {...sharedEncoding, ...error.encoding};
  const bars = error ? {data: spec.data, layer: [barMark, error]} : {data: spec.data, ...barMark};
  const bar = error ? barMark : bars;
  delete spec.data;
  if (dual) delete spec.encoding.y;
  spec.layer = [bars, lines];
  spec.usermeta = {...spec.usermeta, table_export: observationTables('/layer/0/data/values', '/layer/1/data/values')};
  const {
    font, width, height, legend, ticks, grid, gridDash, axisDomain, barWidth, categoryGap,
    groupGap, lineWidth, lineDash, point, labels, labelSize, colorAxes, rotation,
  } = options;
  spec.$schema = 'https://vega.github.io/schema/vega-lite/v6.json';
  Object.assign(spec, {width, height, background: style.background, padding: 12});
  spec.config = {
    font, view: {stroke: null},
    title: {color: style.text, fontSize: options.titleSize, anchor: options.titleAnchor, offset: 12},
    axis: {labelColor: style.text, titleColor: style.text, gridColor: style.grid, domainColor: style.text,
      tickColor: style.text, labelFontSize: labelSize, titleFontSize: labelSize + 1, labelPadding: 5,
      titlePadding: 8, domain: axisDomain, ticks, labelLimit: 0},
    legend: {labelColor: style.text, labelFontSize: labelSize, labelLimit: 0},
    range: {category: style.colors},
  };
  const names = node => [...new Set(node.data.values.map(row => row.series))];
  const barNames = names(bars);
  const isBar = `indexof(${JSON.stringify(barNames)}, isObject(datum) ? datum.value : datum) >= 0`;
  spec.encoding.color = {...spec.encoding.color, scale: {domain: [...barNames, ...names(lines)]},
    legend: {title: null, orient: legend, columns: ['top', 'bottom'].includes(legend) ? 3 : 1,
      symbolType: {expr: `${isBar} ? "square" : "stroke"`},
      symbolDash: {expr: `${isBar} ? [] : ${JSON.stringify(lineDash)}`},
      symbolStrokeWidth: {expr: `${isBar} ? 1 : ${lineWidth}`},
    }};
  spec.encoding.x.scale = {type: 'band', paddingInner: categoryGap, paddingOuter: .24};
  spec.encoding.x.axis = {grid: false, labelOverlap: false, labelAngle: rotation, labelLimit: 0};
  const y = bar.encoding.y;
  const leftAxis = {...y.axis, grid, ...(gridDash.length ? {gridDash} : {}),
    ...(dual && colorAxes ? {titleColor: style.colors[0]} : {})};
  y.axis = leftAxis;
  if (error) {
    error.name = 'combination_intervals';
    error.mark = {type: 'errorbar', ticks: {size: 10}, color: style.text, opacity: .85};
    error.encoding.y = {...y, field: 'lower'};
  }
  if (bar.encoding.xOffset) {
    bar.encoding.xOffset.scale = {paddingInner: groupGap};
    if (error) error.encoding.xOffset.scale = {paddingInner: groupGap};
  }
  if (dual) {
    lines.encoding.y.axis = {...lines.encoding.y.axis, orient: 'right', grid: false,
      ...(colorAxes ? {titleColor: style.colors[barNames.length]} : {})};
    if (lines.encoding.y.scale?.type !== 'log') {
      lines.encoding.y.scale = {...lines.encoding.y.scale, zero: false};
    }
  } else {
    spec.encoding.y.axis = leftAxis;
  }
  bar.name = 'combination_bars';
  bar.mark = {type: 'bar', opacity: options.barOpacity,
    ...(bar.encoding.xOffset ? {size: {expr: `${barWidth} * bandwidth('xOffset')`}} : {width: {band: barWidth}})};
  lines.name = 'combination_lines';
  lines.mark = {type: 'line', strokeWidth: lineWidth, strokeDash: lineDash, point};
  if (labels) {
    const label = {mark: {type: 'text', dy: {expr: 'datum.value < 0 ? 9 : -9'}, baseline: 'middle',
      color: style.text, fontSize: labelSize},
    encoding: {...(bar.encoding.xOffset ? {xOffset: bar.encoding.xOffset} : {}), y,
      text: {field: 'value', type: 'quantitative', format: y.axis.format ?? ',~f'}}};
    // Dense groups have room for a single readable label per category.
    const longestLabel = Math.max(...bars.data.values.map(row => String(row.value).length + 1));
    const categories = new Set(bars.data.values.map(row => row.category)).size;
    const labelSpace = width * (1 - categoryGap) / (categories * barNames.length);
    if (barNames.length > 1 && labelSpace < .6 * labelSize * longestLabel + 5) {
      label.encoding.opacity = {
        condition: {test: `datum.series === ${JSON.stringify(barNames.at(-1))}`, value: 1}, value: 0,
      };
    }
    if (bars.layer) {
      label.encoding.y = {...y, field: 'upper'};
      bars.layer.push(label);
    } else {
      bars.layer = [{name: bars.name, mark: bars.mark, encoding: bars.encoding}, label];
      delete bars.name;
      delete bars.mark;
      delete bars.encoding;
    }
  }
  return spec;
}
