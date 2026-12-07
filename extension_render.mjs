/** Render saved ChartArena extension specs, including legacy compiled radar sources. */
import assert from 'node:assert/strict';
import {fileURLToPath} from 'node:url';
import {Resvg} from '@resvg/resvg-js';
import * as vega from 'vega';
import * as vl from 'vega-lite';
import {pngAt200Dpi} from './png_metadata.mjs';
import {RADAR_RENDER_VERSION, isRadar, radarPreview, renderRadarSource} from './radar_render.mjs';

export const extensionVersions = {vega: vega.version, vega_lite: vl.version};

const cjkFamily = 'Noto Sans CJK SC';
const cjkFile = fileURLToPath(new URL('./assets/fonts/NotoSansCJKsc-Regular.otf', import.meta.url));

function extensionMetadata(compiled, spec) {
  if (spec.usermeta?.extensionRender !== undefined) {
    compiled.usermeta = {...compiled.usermeta, extensionRender: spec.usermeta.extensionRender};
  }
  return compiled;
}

export function compileExtension(spec, {precision = false} = {}) {
  if (/\/schema\/vega\/v\d+\.json$/.test(spec.$schema ?? '')) return spec;
  const radar = spec.usermeta?.radarRender;
  if (radar) {
    const version = precision && radar.version === undefined ? RADAR_RENDER_VERSION : radar.version;
    assert.equal(version, RADAR_RENDER_VERSION, 'Unsupported radar renderer version');
    const compiled = renderRadarSource(spec, {
      ...radar, closed: spec.mark.interpolate !== 'linear', point: spec.mark.point,
      strokeWidth: spec.mark.strokeWidth, strokeDash: spec.mark.strokeDash,
    });
    return extensionMetadata(compiled, spec);
  }
  if (isRadar(spec)) {
    return extensionMetadata(radarPreview(spec), spec);
  }

  const warnings = [];
  const logger = vega.logger(vega.Warn, (_, level, ...messages) => warnings.push([level, ...messages]));
  const compiled = vl.compile(spec, {logger}).spec;
  assert.deepEqual(warnings, [], 'Vega-Lite reported a compilation diagnostic');
  return extensionMetadata(compiled, spec);
}

export async function renderExtension(spec, {audit, legacyTargetSide, precision = false} = {}) {
  const settings = spec.usermeta?.extensionRender;
  const targetSide = settings === undefined ? legacyTargetSide : settings?.targetSide;
  if (settings !== undefined || (targetSide !== undefined && targetSide !== 0)) {
    assert(Number.isSafeInteger(targetSide) && targetSide >= 64, 'Invalid extension render target side');
  }
  const compiled = compileExtension(spec, {precision});
  const view = new vega.View(vega.parse(compiled), {renderer: 'none', logLevel: vega.Warn});
  let svg;
  try {
    await view.runAsync();
    audit?.(view, compiled);
    svg = await view.toSVG();
  } finally {
    view.finalize();
  }
  const canvas = svg.match(/width="([\d.]+)" height="([\d.]+)"/);
  assert(canvas, 'Vega rendered without canvas dimensions');
  const mode = Number(canvas[1]) >= Number(canvas[2]) ? 'width' : 'height';
  const usesCjk = [spec.config?.font, spec.config?.text?.font].includes(cjkFamily);
  const font = usesCjk ? {fontFiles: [cjkFile], defaultFontFamily: cjkFamily} : undefined;
  if (usesCjk) assert(svg.includes(cjkFamily), 'Missing Chinese face in SVG');
  const fit = targetSide ? {fitTo: {mode, value: targetSide}} : {};
  const png = pngAt200Dpi(new Resvg(svg, {...fit, ...(font ? {font} : {})}).render().asPng());
  return {compiled, svg, png};
}
