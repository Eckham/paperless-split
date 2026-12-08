import assert from 'node:assert/strict';
import { test } from 'node:test';

import './locales.mjs';
import { MIN, clipShape, isWhole, local, frameStyle, drag, toSave } from '../../app/static/js/cropmodel.js';
import { setLanguage } from '../../app/static/js/i18n.js';

// The assertions below check the German texts
setLanguage('de');

const R = [0.2, 0.2, 0.8, 0.8];

test('detect the whole page', () => {
  assert.equal(isWhole(null), true);
  assert.equal(isWhole([0, 0, 1, 1]), true);
  assert.equal(isWhole([0.0005, 0, 0.9995, 1]), true);
  assert.equal(isWhole(R), false);
  assert.equal(toSave([0, 0, 1, 1]), null);
  assert.deepEqual(toSave([0.123456, 0.2, 0.8, 0.9]), [0.1235, 0.2, 0.8, 0.9]);
});

test('drag handles: edges and corners', () => {
  assert.deepEqual(drag(R, 'w', 0.1, 0.3), [0.3, 0.2, 0.8, 0.8]); // only the left edge, dy does not count
  assert.deepEqual(drag(R, 'e', -0.1, 0), [0.2, 0.2, 0.7, 0.8]);
  assert.deepEqual(drag(R, 'n', 0, -0.1), [0.2, 0.1, 0.8, 0.8]);
  assert.deepEqual(drag(R, 's', 0, 0.1), [0.2, 0.2, 0.8, 0.9]);
  assert.deepEqual(drag(R, 'nw', -0.1, 0.1), [0.1, 0.3, 0.8, 0.8]);
  assert.deepEqual(drag(R, 'se', 0.1, 0.1), [0.2, 0.2, 0.9, 0.9]);
});

test('the frame stays within the page and at least MIN in size', () => {
  assert.deepEqual(drag(R, 'w', -0.9, 0), [0, 0.2, 0.8, 0.8]);
  assert.deepEqual(drag(R, 'se', 0.9, 0.9), [0.2, 0.2, 1, 1]);
  const narrow = drag(R, 'w', 0.9, 0); // left beyond right
  assert.ok(Math.abs(narrow[2] - narrow[0] - MIN) < 1e-9);
  const shallow = drag(R, 's', 0, -0.9);
  assert.ok(Math.abs(shallow[3] - shallow[1] - MIN) < 1e-9);
});

test('moving keeps the size', () => {
  assert.deepEqual(drag(R, 'middle', 0.1, -0.1), [0.3, 0.1, 0.9, 0.7]);
  assert.deepEqual(drag(R, 'middle', 0.9, 0.9), [0.4, 0.4, 1, 1]);
  assert.deepEqual(drag(R, 'middle', -0.9, -0.9), [0, 0, 0.6, 0.6]);
});

function near(is, wanted) {
  assert.ok(Math.abs(is[0] - wanted[0]) < 1e-9 && Math.abs(is[1] - wanted[1]) < 1e-9, `${is} statt ${wanted}`);
}

test('screen point → fraction of the page, also when rotated', () => {
  // Page 200 x 300, unrotated at (100, 50)
  const high = { left: 100, top: 50, width: 200, height: 300 };
  near(local(100, 50, high, 0), [0, 0]);
  near(local(300, 350, high, 0), [1, 1]);
  near(local(150, 200, high, 0), [0.25, 0.5]);
  near(local(100, 50, high, 180), [1, 1]);
  near(local(150, 200, high, 180), [0.75, 0.5]);

  // Rotated clockwise by 90°, the page takes up 300 x 200 on the screen.
  // Its top left corner is then at the top right, its bottom left corner at the top left.
  const landscape = { left: 100, top: 50, width: 300, height: 200 };
  near(local(400, 50, landscape, 90), [0, 0]);
  near(local(100, 50, landscape, 90), [0, 1]);
  near(local(400, 250, landscape, 90), [1, 0]);
  // At 270° the top left corner is at the bottom left
  near(local(100, 250, landscape, 270), [0, 0]);
  near(local(400, 250, landscape, 270), [0, 1]);
  near(local(100, 50, landscape, 270), [1, 0]);
});

test('dragging on a rotated page follows the finger', () => {
  // Page rotated by 90°: a movement to the right on the screen is "upwards" for the page
  const landscape = { left: 0, top: 0, width: 300, height: 200 };
  const a = local(100, 100, landscape, 90);
  const b = local(130, 100, landscape, 90);
  near([b[0] - a[0], b[1] - a[1]], [0, -0.1]);
});

test('CSS for cutout and frame', () => {
  assert.equal(clipShape(null), '');
  assert.equal(clipShape([0, 0, 1, 1]), '');
  assert.equal(clipShape([0.1, 0.2, 0.6, 0.9]), 'inset(20% 40% 10% 10%)');
  assert.deepEqual(frameStyle([0.1, 0.2, 0.6, 0.9]), { left: '10%', top: '20%', width: '50%', height: '70%' });
});
