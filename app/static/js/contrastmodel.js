// Contrast of faint pages as pure functions (no DOM), testable with node --test.
//
// A faint page carries the measurements of the preparation: faint = { black, paper: [r, g, b], white: [r, g, b] }
// (all 0–255) and the chosen kind: contrast = 'white' (paper becomes white, the default), 'paper' (paper colour
// stays) or 'off'. The server does the same calculation for the AI image and the PDF (app/imaging/contrast.py: levels, decode).

import { t } from './i18n.js';

export const KINDS = ['white', 'paper', 'off'];

/** Name of a kind for buttons and the large view. */
export function name(kind) {
  return t(`contrast.name.${kind}`);
}

/** The kind with which the page is shown and imported. */
export function kind(page) {
  return KINDS.includes(page.contrast) ? page.contrast : 'white';
}

/** Is the contrast of the page raised? */
export function isEnhanced(page) {
  return !!page.faint && kind(page) !== 'off';
}

/** The kind the K key switches to from this one. */
export function nextKind(current) {
  return KINDS[(KINDS.indexOf(current) + 1) % KINDS.length];
}

/**
 * [black, white_r, white_g, white_b] for the stretch, or null (not faint or switched off).
 * Per channel: out = (in - black) / (white - black), clamped to 0 to 1.
 */
export function levels(page) {
  if (!isEnhanced(page)) return null;
  const { black, paper, white } = page.faint;
  if (kind(page) === 'white') return [black, ...white];
  // Paper colour stays: the white point is so far above the paper that the paper maps onto itself
  return [black, ...paper.map((p) => Math.round((black + ((p - black) * 255) / p) * 10) / 10)];
}

/**
 * Slope and offset per channel for an SVG filter (feFuncR/G/B type="linear", colour values 0 to 1):
 * out = slope * in + offset. null if there is nothing to raise.
 */
export function filterValues(page) {
  const values = levels(page);
  if (!values) return null;
  const [black, ...white] = values;
  return white.map((w) => {
    const span = Math.max(1e-6, w - black);
    return { gradient: 255 / span, offset: -black / span };
  });
}

/** Text for the line in the preview. */
export function description(page) {
  if (!page.faint) return '';
  if (kind(page) === 'off') return t('contrast.off');
  return kind(page) === 'paper' ? t('contrast.paper') : t('contrast.white');
}
