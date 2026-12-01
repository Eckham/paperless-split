// Crop of a page as pure functions (no DOM), testable with node --test.
//
// A crop is [left, top, right, bottom] in fractions 0..1 of the page as the preview image shows it, i.e.
// before the user's rotation. null means "whole page". The server does the same validation
// (app/models.py: validate_crop).

export const MIN = 0.05; // smallest width and height
export const START = [0.04, 0.04, 0.96, 0.96]; // frame when cropping for the first time: just inside the page

const roundTo = (value) => Math.round(value * 10000) / 10000;
const between = (value, from_page, to_page) => Math.min(to_page, Math.max(from_page, value));

export function isWhole(crop) {
  return !crop || (crop[0] <= 0.001 && crop[1] <= 0.001 && crop[2] >= 0.999 && crop[3] >= 0.999);
}

/**
 * Drags one handle of the frame. handle: n, s, w, e, nw, ne, sw, se or middle (move).
 * dx, dy: distance in fractions of the page, in its own orientation. The frame stays within the page and
 * at least MIN in size.
 */
export function drag(crop, handle, dx, dy) {
  let [left, top, right, bottom] = crop;
  if (handle === 'middle') {
    const width = right - left;
    const height = bottom - top;
    left = between(left + dx, 0, 1 - width);
    top = between(top + dy, 0, 1 - height);
    return [left, top, left + width, top + height].map(roundTo);
  }
  if (handle.includes('w')) left = between(left + dx, 0, right - MIN);
  if (handle.includes('e')) right = between(right + dx, left + MIN, 1);
  if (handle.includes('n')) top = between(top + dy, 0, bottom - MIN);
  if (handle.includes('s')) bottom = between(bottom + dy, top + MIN, 1);
  return [left, top, right, bottom].map(roundTo);
}

/**
 * Converts a point on the screen into fractions of the page, even if it is displayed rotated.
 * frame: getBoundingClientRect() of the rotated element; turn: 0, 90, 180 or 270 degrees clockwise.
 */
export function local(x, y, frame, turn) {
  const sx = x - (frame.left + frame.width / 2);
  const sy = y - (frame.top + frame.height / 2);
  const landscape = turn === 90 || turn === 270;
  const width = landscape ? frame.height : frame.width;
  const height = landscape ? frame.width : frame.height;
  let lx = sx;
  let ly = sy;
  if (turn === 90) [lx, ly] = [sy, -sx];
  else if (turn === 180) [lx, ly] = [-sx, -sy];
  else if (turn === 270) [lx, ly] = [-sy, sx];
  return [lx / width + 0.5, ly / height + 0.5];
}

const percent = (ratio) => `${roundTo(ratio * 100)}%`;

/** CSS value for clip-path that shows only the cutout. Empty if there is no crop. */
export function clipShape(crop) {
  if (isWhole(crop)) return '';
  const [left, top, right, bottom] = crop;
  return `inset(${percent(top)} ${percent(1 - right)} ${percent(1 - bottom)} ${percent(left)})`;
}

/** Position of the crop frame over the page as CSS values. */
export function frameStyle(crop) {
  const [left, top, right, bottom] = crop;
  return { left: percent(left), top: percent(top), width: percent(right - left), height: percent(bottom - top) };
}

/** What is saved: null for the whole page, otherwise the rounded crop. */
export function toSave(crop) {
  return isWhole(crop) ? null : crop.map(roundTo);
}
