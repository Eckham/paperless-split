// State logic of the scan view as pure functions (no DOM), so that it can be tested with node --test.
// The rules for when a bundle is complete are also on the server (app/models.py: Bundle, scan_begin).

import { t } from './i18n.js';

// Outcome of a pass → kind of hint. Title and advice are in the catalogue (scan.disturbance.<outcome>.title/advice).
const DISTURBANCE = { empty: 'error', jam: 'pending', cancelled: 'pending', limit: 'pending', busy: 'error', unreachable: 'error', error: 'error' };

/** Derives from the server's state which bundle is being worked on and what condition it is in. */
export function situation(batch, nextRequested) {
  const two_pass = batch.mode === 'two_pass';
  const allBundles = batch.scan.bundles;
  const run = batch.scan.run;
  const latest = allBundles[allBundles.length - 1];
  // A bundle from the flatbed keeps its pages in reading order and needs no back sides
  const isComplete = (b) => b.front > 0 && (!two_pass || !!b.flatbed || b.back === b.front);
  // "Next bundle" is only a view: on the server the bundle only comes into being with the next scan
  const newBundle = !latest || (nextRequested && !run.running && isComplete(latest));
  const current = newBundle ? { front: 0, back: 0, flatbed: false } : latest;
  const completeBundles = newBundle ? allBundles : allBundles.slice(0, -1);
  const no = newBundle ? allBundles.length + 1 : allBundles.length;
  const disturbance = !newBundle && !run.running && run.outcome ? run : null;

  let condition;
  if (run.running) condition = 'scanning_now';
  else if (current.front === 0) condition = 'ready';
  else if (current.flatbed) condition = 'flatbed';
  else if (!two_pass || current.back === current.front) condition = 'complete';
  else if (current.back === 0) condition = 'flip';
  else if (current.back > current.front) condition = 'too_many';
  else condition = 'mismatch';
  const flatbed = run.running ? run.source === 'flatbed' : !!current.flatbed && current.front > 0;
  return { two_pass, completeBundles, current, no, newBundle, condition, disturbance, side: run.side, flatbed };
}

/** Title and text of the hint for a problem. pages: page count of the affected side. */
export function disturbanceText(disturbance, pages) {
  const key = DISTURBANCE[disturbance.outcome] ? disturbance.outcome : 'error';
  const kind = DISTURBANCE[key];
  const title = t(`scan.disturbance.${key}.title`);
  const advice = t(`scan.disturbance.${key}.advice`);
  const withCount = ['jam', 'cancelled'].includes(disturbance.outcome) && pages > 0;
  const header = withCount ? t('scan.disturbance_after', { title, n: pages }) : title;
  // Show the server's message (already in the interface language) only if it says more than the title
  const message = (disturbance.message || '').trim();
  const doubled = message.replace(/\.$/, '') === title || message === t('scan.cancelled');
  return { kind, title: header, text: [doubled ? '' : message, advice].filter(Boolean).join(' ') };
}

/**
 * Large view of a scanned page: title and neighbours for browsing.
 * The location is { bundleNo, side, page }. Browsing stays within the side (front or back sides of a bundle).
 * Returns null if the page does not exist (any more).
 */
export function largeView(batch, place) {
  const bundle = batch.scan.bundles[place.bundleNo - 1];
  const count = bundle ? bundle[place.side] : 0;
  if (!count || place.page < 1 || place.page > count) return null;
  let side = place.side === 'front' ? t('scan.side.front') : t('scan.side.back');
  if (bundle.flatbed) side = t('scan.side.flatbed');
  else if (batch.mode !== 'two_pass') side = t('scan.side.pages');
  return {
    title: t('scan.lightbox_title', { bundleNo: place.bundleNo, side, page: place.page, count }),
    prev: place.page > 1 ? { ...place, page: place.page - 1 } : null,
    next: place.page < count ? { ...place, page: place.page + 1 } : null,
  };
}
