import assert from 'node:assert/strict';

const value = x => ({value: x});
const field = x => ({field: x});
const color = {scale: 'color', field: '__series'};
const roundingError = domain => Math.max(...domain.map(Math.abs)) * Number.EPSILON * 8;
const measure = text => Array.from(String(text)).reduce((sum, ch) =>
  sum + (/\p{Script=Han}/u.test(ch) ? 1 : .65), 0);

const NUMBER_SIZE = 9;
const NUMBER_OFFSET = -7;

export const RADAR_RENDER_VERSION = 1;

function fitValueLabels(observations, ticks) {
  // Keep labels at their owning data points and give radial ticks priority.
  const bounds = (x, y, label, centered) => {
    const width = measure(label) * NUMBER_SIZE;
    const left = centered ? x - width / 2 : x;
    return {left: left - 1, right: left + width + 1, top: y - NUMBER_SIZE - 2, bottom: y + 2};
  };
  const occupied = ticks.map(({x, y, label}) => bounds(x, y, label, false));
  for (const row of observations) {
    const box = bounds(row.__px, row.__py + NUMBER_OFFSET, row.__label, true);
    if (occupied.some(other => box.left < other.right && other.left < box.right
        && box.top < other.bottom && other.top < box.bottom)) {
      row.__label = null;
    } else {
      occupied.push(box);
    }
  }
}

export const isRadar = spec => ['radar', 'polar_bar'].includes(spec.usermeta?.chartType);

export function validateRadarTarget(spec) {
  const polar = spec.usermeta?.chartType === 'polar_bar';
  assert(isRadar(spec), 'Unknown radar chart type');
  const {x, y, color, order} = spec.encoding;
  const stacked = y.stack === 'zero';
  const legacyStack = stacked && !polar;
  assert.deepEqual(spec.mark, {type: polar ? 'bar' : 'line'});
  assert.equal(x.field, 'category');
  assert.equal(x.type, 'nominal');
  const categories = x.sort;
  const validName = name => typeof name === 'string' && name.trim();
  assert(Array.isArray(categories) && categories.length >= 3 &&
    categories.every(validName) && new Set(categories).size === categories.length, 'Invalid radar category order');
  assert.equal(y.field, 'value');
  assert.equal(y.type, 'quantitative');
  assert(y.title == null || validName(y.title), 'Invalid radial axis title');
  const domain = y.scale?.domain;
  assert(Array.isArray(domain) && domain.length === 2 && domain.every(Number.isFinite) &&
    Number.isFinite(domain[1] - domain[0]) && domain[0] < domain[1] &&
    (!(polar || stacked) || domain[0] === 0), 'Invalid radial domain');
  if (color) {
    assert.equal(color.field, 'series');
    assert.equal(color.type, 'nominal');
    assert(color.legend === undefined || color.legend === null, 'Invalid radar legend');
  }
  if (stacked) {
    assert(color, 'Stacked polar bars require a series encoding');
    if (!legacyStack || order) assert.deepEqual(order, {field: 'stack_order', type: 'quantitative'});
  } else {
    assert(y.stack === undefined && order === undefined, 'Unexpected radar stack encoding');
  }
  const tables = spec.usermeta.table_export;
  if (tables) assert.deepEqual(tables.tables, [{id: 'data', path: '/data/values'}]);

  const fields = ['category', 'value', ...(color ? ['series'] : []), ...(stacked ? ['stack_order'] : [])].sort();
  const rows = spec.data.values;
  assert(Array.isArray(rows) && rows.length, 'Missing radar observations');
  const groups = new Map(categories.map(category => [category, []]));
  for (const row of rows) {
    assert.deepEqual(Object.keys(row).sort(), fields);
    assert(groups.has(row.category), 'Unknown radar category');
    assert(!color || validName(row.series), 'Invalid radar series');
    assert(Number.isFinite(row.value) && row.value >= domain[0] && row.value <= domain[1], 'Radar value exceeds its domain');
    groups.get(row.category).push(row);
  }
  const seriesCount = new Set(rows.map(row => row.series)).size;
  for (const group of groups.values()) {
    assert.equal(new Set(group.map(row => row.series)).size, group.length, 'Duplicate radar category/series observation');
    if (!polar && !stacked) assert.equal(group.length, seriesCount, 'Each radar series requires all dimensions');
    if (stacked) {
      const ranks = group.map(row => row.stack_order).sort((a, b) => a - b);
      assert.deepEqual(ranks, group.map((_, i) => i + 1), 'Stack order must be consecutive from 1 in each category');
      assert(group.reduce((total, row) => total + row.value, 0) <= domain[1] + roundingError(domain), 'Radar stack exceeds its domain');
    }
  }
}

export function radarTarget(full) {
  const {x, y, color, order} = full.encoding;
  const compact = {
    title: full.title,
    data: {values: structuredClone(full.data.values)},
    mark: {type: full.mark.type},
    encoding: {
      x: structuredClone(x), y: structuredClone(y),
      ...(color ? {color: {field: color.field, type: color.type}} : {}),
      ...(order ? {order: structuredClone(order)} : {}),
    },
    usermeta: {chartType: full.usermeta.chartType, table_export: {tables: [{id: 'data', path: '/data/values'}]}},
  };
  if (compact.encoding.y.title == null) delete compact.encoding.y.title;
  validateRadarTarget(compact);
  return compact;
}

export function radarPreview(compact) {
  validateRadarTarget(compact);
  const variant = compact.encoding.y.stack === 'zero' ? 'stacked_polar_bar'
    : compact.usermeta.chartType === 'polar_bar' ? 'polar_bar' : 'line';
  return renderRadarSource(compact, {variant, grid: 'polygon', rotation: -90, tickCount: 5,
    closed: true, point: false, strokeWidth: 2, strokeDash: []});
}

// Preserve relative slot order when a grouped category is missing a series.
function seriesOrder(rows, groups, stacked) {
  const names = [...new Set(rows.map(row => row.series ?? ''))];
  if (stacked) return names;
  const before = new Map(names.map(name => [name, new Set()]));
  for (const group of groups.values()) {
    group.slice(1).forEach((row, i) => before.get(row.series ?? '').add(group[i].series ?? ''));
  }
  const remaining = new Set(names);
  const ordered = [];
  while (remaining.size) {
    const next = names.find(name => remaining.has(name) && [...before.get(name)].every(prev => !remaining.has(prev)));
    if (next === undefined) return names;
    ordered.push(next);
    remaining.delete(next);
  }
  return ordered;
}

export function radarLayout(radius, series, showLegend) {
  const center = radius + 35;
  const legendWidth = Math.max(120, ...series.map(name => measure(name) * 12 + 30));
  const legendColumns = Math.max(1, Math.min(3, Math.floor(center * 2 / legendWidth)));
  const legendCount = showLegend ? series.filter(Boolean).length : 0;
  return {legendWidth, legendColumns, width: Math.max(center * 2 + 25, legendColumns * legendWidth + 25),
    height: center * 2 + 35 + Math.ceil(legendCount / legendColumns) * 23};
}

/** Compile the inline observations and saved polar presentation into Vega. */
export function renderRadarSource(spec, options) {
  const rows = spec.data.values;
  const categories = spec.encoding.x.sort === null
    ? [...new Set(rows.map(row => row.category))]
    : spec.encoding.x.sort;
  const domain = spec.encoding.y.scale.domain;
  const count = categories.length;
  const radius = options.radius ?? (count > 20 ? 240 : 205);
  const center = radius + 35;
  const rotation = options.rotation * Math.PI / 180;
  const angleFor = i => rotation + i * Math.PI * 2 / count;
  const [minimum, maximum] = domain;
  const tolerance = roundingError(domain);
  const radialPosition = number => {
    assert(number >= minimum - tolerance && number <= maximum + tolerance, 'Radar data exceeds its domain');
    return radius * (number - minimum) / (maximum - minimum);
  };
  const observations = [];
  const stacked = options.variant === 'stacked_polar_bar';
  const polarBar = options.variant === 'polar_bar' || stacked;
  const groups = new Map(categories.map(category => [category, []]));
  rows.forEach(row => groups.get(row.category).push(row));
  const series = seriesOrder(rows, groups, stacked);
  if (stacked && spec.usermeta?.radarRender) assert(series.length >= 2, 'Stacked source requires at least two series');
  if (options.variant === 'filled') {
    assert(series.length <= 4 && options.closed !== false, 'Filled radar requires a closed outline and at most four series');
  }
  for (let i = 0; i < count; i++) {
    let cumulative = 0;
    const group = [...groups.get(categories[i])].sort((a, b) => stacked ? a.stack_order - b.stack_order
      : series.indexOf(a.series ?? '') - series.indexOf(b.series ?? ''));
    for (const row of group) {
      const name = row.series ?? '';
      const outerValue = stacked ? cumulative + row.value : row.value;
      const outer = radialPosition(outerValue);
      const inner = stacked ? radialPosition(cumulative) : 0;
      const angle = angleFor(i);
      const halfWidth = Math.PI / count * .78;
      const groupedWidth = halfWidth * 2 / series.length;
      const arcStart = angle + Math.PI / 2 - halfWidth + (stacked ? 0 : series.indexOf(name) * groupedWidth);
      const arcEnd = stacked ? angle + Math.PI / 2 + halfWidth : arcStart + groupedWidth * .9;
      const labelAngle = polarBar ? (arcStart + arcEnd) / 2 - Math.PI / 2 : angle;
      observations.push({...row, __series: name, __order: i,
        __px: center + outer * Math.cos(labelAngle), __py: center + outer * Math.sin(labelAngle),
        __inner: inner, __outer: outer, __start: arcStart, __end: arcEnd,
        __label: String(row.value)});
      cumulative += row.value;
    }
  }
  const gridColor = options.gridColor ?? '#dddddd';
  const spokeColor = options.gridColor ?? '#cccccc';
  const tickColor = spec.config?.text?.fill ?? '#666666';
  const spokes = categories.map((category, i) => ({
    x: center, y: center, x2: center + radius * Math.cos(angleFor(i)),
    y2: center + radius * Math.sin(angleFor(i)),
  }));
  const rings = [];
  for (let ring = 1; ring <= options.tickCount; ring++) {
    for (let i = 0; i < count; i++) {
      const r = radius * ring / options.tickCount;
      rings.push({ring, order: i, x: center + r * Math.cos(angleFor(i)), y: center + r * Math.sin(angleFor(i))});
    }
  }
  const fontSize = count > 20 ? 10 : 12;
  const labels = categories.map((category, i) => {
    const angle = angleFor(i);
    const cos = Math.cos(angle);
    const dense = count > 16;
    const degrees = angle * 180 / Math.PI;
    const left = cos < -.1;
    return {label: category, x: center + (radius + 18) * cos,
      y: center + (radius + 18) * Math.sin(angle),
      align: Math.abs(cos) < .1 ? 'center' : left ? 'right' : 'left',
      angle: dense ? degrees + (left ? 180 : 0) : 0};
  });
  const ticks = Array.from({length: options.tickCount}, (_, i) => {
    const fraction = (i + 1) / options.tickCount;
    const r = radius * fraction;
    return {x: center + r * Math.cos(rotation) + 5, y: center + r * Math.sin(rotation) - 3,
      number: minimum + (maximum - minimum) * fraction,
      label: String(Number((minimum + (maximum - minimum) * fraction).toPrecision(4)))};
  });
  const showLegend = spec.encoding.color?.legend !== null;
  const layout = radarLayout(radius, series, showLegend);
  const {legendWidth, legendColumns} = layout;
  const legend = (showLegend ? series.filter(Boolean) : []).map((name, i) => ({__series: name, label: name,
    x: 15 + i % legendColumns * legendWidth,
    y: center * 2 + 42 + Math.floor(i / legendColumns) * 23}));
  const gridMarks = options.grid === 'circle'
    ? [{type: 'arc', from: {data: 'gridCircles'}, encode: {enter: {
      x: value(center), y: value(center), startAngle: value(0), endAngle: value(Math.PI * 2),
      innerRadius: field('radius'), outerRadius: field('radius'), stroke: value(gridColor), strokeWidth: value(.8)}}}]
    : [{type: 'group', from: {facet: {name: 'ring', data: 'rings', groupby: 'ring'}}, marks: [
      {type: 'line', from: {data: 'ring'}, sort: {field: 'order'}, encode: {enter: {
        x: field('x'), y: field('y'), interpolate: value('linear-closed'), stroke: value(gridColor)}}}]}];
  const dataMarks = polarBar
    ? [{type: 'arc', from: {data: 'observations'}, encode: {enter: {
      x: value(center), y: value(center), innerRadius: field('__inner'), outerRadius: field('__outer'),
      startAngle: field('__start'), endAngle: field('__end'), fill: color, fillOpacity: value(spec.mark.fillOpacity ?? .8),
      stroke: value(spec.mark.stroke ?? '#ffffff'), strokeWidth: value(spec.mark.strokeWidth ?? .5)}}}]
    : [{type: 'group', from: {facet: {name: 'series', data: 'observations', groupby: '__series'}}, marks: [
      {type: 'line', from: {data: 'series'}, sort: {field: '__order'}, encode: {enter: {
        x: field('__px'), y: field('__py'), interpolate: value(options.closed === false ? 'linear' : 'linear-closed'), stroke: color,
        strokeWidth: value(options.strokeWidth), strokeDash: value(options.strokeDash),
        fill: color, fillOpacity: value(spec.mark.fillOpacity ?? (options.variant === 'filled' ? .22 : 0))}}}]}];
  if (options.point && !polarBar) dataMarks.push({type: 'symbol', from: {data: 'observations'}, encode: {enter: {
    x: field('__px'), y: field('__py'), fill: color, size: value(count > 20 ? 18 : 35)}}});
  if (options.valueLabels) {
    fitValueLabels(observations, ticks);
    dataMarks.push({type: 'text', from: {data: 'valueLabels'}, encode: {enter: {
      x: field('__px'), y: field('__py'), dy: value(NUMBER_OFFSET), text: field('__label'),
      fill: color, fontSize: value(NUMBER_SIZE), align: value('center'), baseline: value('bottom')}}});
  }
  const width = spec.width ?? layout.width;
  const height = spec.height ?? layout.height;
  const format = spec.encoding.y.axis?.format;
  const text = spec.config?.text ?? (spec.config?.font ? {font: spec.config.font} : undefined);
  const result = {
    $schema: 'https://vega.github.io/schema/vega/v6.json', width, height, padding: spec.padding ?? 35,
    title: spec.title,
    ...(spec.background ? {background: spec.background} : {}),
    ...(text ? {config: {text}} : {}),
    data: [{name: 'observations', values: observations}, {name: 'spokes', values: spokes},
      {name: 'rings', values: rings}, {name: 'gridCircles', values: Array.from({length: options.tickCount}, (_, i) =>
        ({radius: radius * (i + 1) / options.tickCount}))},
      {name: 'labels', values: labels}, {name: 'ticks', values: ticks}, {name: 'legend', values: legend},
      ...(options.valueLabels ? [{name: 'valueLabels', source: 'observations',
        transform: [{type: 'filter', expr: 'datum.__label !== null'}]}] : [])],
    scales: [{name: 'color', type: 'ordinal', domain: series, range: spec.encoding.color?.scale?.range ?? spec.config?.range?.category ?? {scheme: 'tableau10'}}],
    marks: [...gridMarks, {type: 'rule', from: {data: 'spokes'}, encode: {enter: {
      x: field('x'), y: field('y'), x2: field('x2'), y2: field('y2'), stroke: value(spokeColor), strokeWidth: value(.8)}}},
      ...dataMarks,
      {type: 'text', from: {data: 'ticks'}, encode: {enter: {
        x: field('x'), y: field('y'), text: format ? {signal: 'format(datum.number,' + JSON.stringify(format) + ')'} : field('label'), fontSize: value(9), fill: value(tickColor)}}},
      {type: 'symbol', from: {data: 'legend'}, encode: {enter: {
        x: field('x'), y: field('y'), fill: color, size: value(55)}}},
      {type: 'text', from: {data: 'legend'}, encode: {enter: {
        x: {field: 'x', offset: 12}, y: field('y'), text: field('label'), baseline: value('middle'), fontSize: value(12)}}},
      {type: 'text', from: {data: 'labels'}, encode: {enter: {
        x: field('x'), y: field('y'), text: field('label'), align: field('align'), angle: field('angle'),
        baseline: value('middle'), fontSize: value(fontSize)}}}],
    usermeta: {radarGeometry: {center, radius}},
  };
  return result;
}
