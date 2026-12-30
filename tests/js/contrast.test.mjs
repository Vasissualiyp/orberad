/// <reference path="./node-shim.d.ts" />
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import { fileURLToPath } from 'node:url';

const themes = fileURLToPath(
  new URL('../../src/agentctl_core/web/static/css/themes/', import.meta.url),
);

function tokens(theme) {
  const css = readFileSync(`${themes}${theme}.css`, 'utf8');
  return Object.fromEntries(
    [...css.matchAll(/--([\w-]+):\s*(#[0-9a-f]{6})\b/gi)].map((m) => [m[1], m[2]]),
  );
}

function luminance(hex) {
  const [r, g, b] = [1, 3, 5].map((at) => {
    const v = parseInt(hex.slice(at, at + 2), 16) / 255;
    return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4;
  });
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

function ratio(a, b) {
  const [high, low] = [luminance(a), luminance(b)].sort((x, y) => y - x);
  return (high + 0.05) / (low + 0.05);
}

for (const theme of ['light', 'dark']) {
  test(`the ${theme} theme can be read`, () => {
    const t = tokens(theme);
    const weak = [];
    const need = (fore, back, least) => {
      assert.ok(t[fore] && t[back], `${fore} on ${back} is defined`);
      const got = ratio(t[fore], t[back]);
      if (got < least) weak.push(`${fore} on ${back}: ${got.toFixed(2)} < ${least}`);
    };
    for (const back of ['bg', 'surface', 'surface-2']) {
      need('text', back, 4.5);
      need('muted', back, 4.5);
    }
    for (const name of Object.keys(t).filter((n) => n.startsWith('w-'))) need(name, 'surface', 3);
    need('border-control', 'surface', 3);
    need('on-accent', 'accent', 4.5);
    need('text', 'hl', 4.5);
    assert.deepEqual(weak, []);
  });
}
