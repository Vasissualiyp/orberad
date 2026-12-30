// The sizes of the Screen tab, from what the pane says of itself: never from its longest line.

const MIN_FONT = 6;

/** How many cells of `cell` pixels fit into `px`, within the limits. */
export function cellsThatFit(px, cell, [min, max]) {
  const count = cell > 0 ? Math.floor(px / cell) : min;
  return Math.min(max, Math.max(min, count));
}

/**
 * The font size at which all columns of the pane fit the width; never larger than `base`.
 * @param {{cols: number, rows?: number}} cells @param {number} width of the box, pixels
 * @param {number} cellWidth pixels of one column at the size `base`
 * @param {number} base the normal font size
 */
export function fitFont(cells, width, cellWidth, base) {
  const wanted = cells.cols * cellWidth;
  if (!(wanted > 0 && width > 0)) return base;
  const size = Math.floor(((base * width) / wanted) * 10) / 10;
  return Math.min(base, Math.max(MIN_FONT, size));
}

/**
 * "80×24 · fitted · scaled 80 % · 12:00:00"
 * @param {{cols: number, rows: number, fit?: boolean, why?: string}} pane the server's answer
 * @param {{scale: number}} drawn `scale` of 1 is the normal size
 * @param {{fitting: boolean, time: string}} opts `fitting`: Fit to screen was asked for
 */
export function infoLine(pane, { scale }, { fitting, time }) {
  const fitted = pane.fit ? 'fitted' : `not fitted: ${pane.why || 'unsupported'}`;
  const scaled = scale < 0.995 ? `scaled ${Math.round(scale * 100)} %` : '';
  return [`${pane.cols}×${pane.rows}`, fitting && fitted, scaled, time].filter(Boolean).join(' · ');
}
