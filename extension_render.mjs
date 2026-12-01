/** Render saved ChartArena extension specs, including legacy compiled radar sources. */
import assert from 'node:assert/strict';
import {fileURLToPath} from 'node:url';
import {Resvg} from '@resvg/resvg-js';
import * as vega from 'vega';
import * as vl from 'vega-lite';
import {pngAt200Dpi} from './png_metadata.mjs';
import {isRadar, radarPreview, renderRadarSource} from './radar_render.mjs';

export const extensionVersions = {vega: vega.version, vega_lite: vl.version};

const cjkFamily = 'Noto Sans CJK SC';
const cjkFile = fileURLToPath(new URL('./assets/fonts/NotoSansCJKsc-Regular.otf', import.meta.url));

export function compileExtension(spec) {
  if (/\/schema\/vega\/v\d+\.json$/.test(spec.$schema ?? '')) return spec;
  const radar = spec.usermeta?.radarRender;
  if (radar) {
    assert.equal(radar.version, 1, 'Unsupported radar renderer version');
    const compiled = renderRadarSource(spec, {
      ...radar, closed: spec.mark.interpolate !== 'linear', point: spec.mark.point,
      strokeWidth: spec.mark.strokeWidth, strokeDash: spec.mark.strokeDash,
    });
    if (spec.usermeta.extensionRender) compiled.usermeta.extensionRender = spec.usermeta.extensionRender;
    return compiled;
  }
  if (isRadar(spec)) {
    const compiled = radarPreview(spec);
    if (spec.usermeta.extensionRender) compiled.usermeta.extensionRender = spec.usermeta.extensionRender;
    return compiled;
  }

  const warnings = [];
  const logger = vega.logger(vega.Warn, (_, level, ...messages) => warnings.push([level, ...messages]));
  const compiled = vl.compile(spec, {logger}).spec;
  assert.deepEqual(warnings, [], 'Vega-Lite reported a compilation diagnostic');
  return compiled;
}

export async function renderExtension(spec, {audit, legacyTargetSide} = {}) {
  const targetSide = spec.usermeta?.extensionRender?.targetSide ?? legacyTargetSide;
  assert(Number.isSafeInteger(targetSide) && targetSide >= 64, 'Missing or invalid extension render target side');
  const compiled = compileExtension(spec);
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
  const png = pngAt200Dpi(new Resvg(svg, {fitTo: {mode, value: targetSide}, ...(font ? {font} : {})}).render().asPng());
  return {compiled, svg, png};
}
