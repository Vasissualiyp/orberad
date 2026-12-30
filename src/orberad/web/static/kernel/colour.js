// Colours as the server sends them: indices of the 256-colour terminal palette.

const LEVELS = [0, 95, 135, 175, 215, 255];

/** The RGB of an xterm-256 colour of the cube or the grey ramp. @param {number} index */
export function hexOf(index) {
  const cube = Math.max(index - 16, 0);
  const rgb =
    index >= 232
      ? [1, 1, 1].map(() => 8 + (index - 232) * 10)
      : [36, 6, 1].map((step) => LEVELS[Math.floor(cube / step) % 6]);
  return `#${rgb.map((v) => v.toString(16).padStart(2, '0')).join('')}`;
}
