// View 3: read a batch at the scanner, in bundles. From the feeder first the front sides of each bundle, then
// (two-sided) the back sides; from the flatbed page by page in reading order. Only the last bundle can still
// be changed. Pages can be cropped in the large view.

import { api } from '../api.js';
import { fmt, appendTo, h, hint, clear, icon, backLink } from '../dom.js';
import { buildLightbox } from '../lightbox.js';
import { largeView, situation, disturbanceText } from '../scanmodel.js';
import { clipShape } from '../cropmodel.js';
import { feederText, deviceBadge } from '../scanner.js';
import { t } from '../i18n.js';

const SCAN_INTERVAL_MS = 1000;
const DEVICE_INTERVAL_MS = 4000;

function dot(kind, no) {
  if (kind === 'good') return h('span', { class: 'dot good' }, icon('tick', { label: t('scanning.done') }));
  if (kind === 'running') return h('span', { class: 'dot running' }, icon('running', { label: t('scanning.running'), cssClass: 'spinning' }));
  if (kind === 'error' || kind === 'warn') return h('span', { class: `dot ${kind}` }, icon('exclamation', { label: t('scanning.attention') }));
  return h('span', { class: 'dot pending' }, String(no));
}

export async function showScan(container, context, start) {
  let batch = start;
  let device = null;
  let nextRequested = false;
  let busy = false;
  let timer = null;
  let drawn = ''; // state the left column was last drawn with
  let large = null; // page in the large view: { bundleNo, side, page }
  const expanded = new Set(); // finished bundles whose pages are shown
  const images = new Map(); // reuse thumbnails: they should not be reloaded when redrawing

  const message = h('div', {});
  const left = h('div', { class: 'primary stack-v' });
  const deviceCard = h('section', { class: 'card stack-v', 'aria-label': t('scanning.scanner'), style: 'gap: 10px' });
  const stateCard = h('section', { class: 'card stack-v', 'aria-label': t('scanning.state') });
  const guide = h('section', { class: 'card stack-v', 'aria-label': t('scanning.guide') });
  const color = batch.scan.color ? t('upload.color') : t('upload.gray');
  const mode = batch.mode === 'two_pass' ? t('scanning.mode_two_pass') : t('scanning.mode_single');
  container.append(h('div', { class: 'page' },
    h('div', { class: 'titleblock' },
      backLink('#/', t('general.to_overview')),
      h('h1', {}, batch.name),
      h('p', { class: 'muted' }, t('scanning.subtitle', { mode, color, dpi: batch.scan.dpi }))),
    message,
    h('div', { class: 'two-columns' }, left, h('aside', { class: 'beside stack-v' }, deviceCard, stateCard, guide))));

  // --- Large view of a page ---
  const cropOf = (place) => batch.scan.crops[`${place.bundleNo}/${place.side}/${place.page}`] || null;
  const lightbox = buildLightbox(t('scanning.lightbox_keys'), {
    save: async (crop) => {
      batch = await api.setScanCrop(batch.id, large.bundleNo, large.side, large.page, crop);
      draw();
    },
    detect: async () => (await api.scanContent(batch.id, large.bundleNo, large.side, large.page)).crop,
  });
  const lightboxPrev = h('button', { type: 'button', class: 'button', onclick: () => browse('prev') }, t('scanning.previous'));
  const lightboxNext = h('button', { type: 'button', class: 'button', style: 'margin-left: auto', onclick: () => browse('next') }, t('scanning.next'));
  appendTo(lightbox.footer, lightboxPrev, lightbox.cropButton, lightboxNext);
  lightbox.dialog.addEventListener('close', () => { large = null; });
  lightbox.dialog.addEventListener('keydown', (e) => {
    if (lightbox.inCrop()) return; // no browsing while cropping
    if (e.key === 'ArrowLeft') { e.preventDefault(); browse('prev'); }
    if (e.key === 'ArrowRight') { e.preventDefault(); browse('next'); }
  });
  container.append(lightbox.dialog);

  function showLightbox(place) {
    const screen = largeView(batch, place);
    if (!screen) { lightbox.closeIt(); return; }
    large = place;
    lightboxPrev.disabled = !screen.prev;
    lightboxNext.disabled = !screen.next;
    lightbox.show({
      titleText: screen.title,
      source: api.scanImageUrl(batch.id, place.bundleNo, place.side, place.page, true),
      crop: cropOf(place),
    });
  }

  function browse(situation) {
    const screen = large && largeView(batch, large);
    if (screen && screen[situation]) showLightbox(screen[situation]);
  }

  function sheet() {
    return (device && device.capacity) || 50;
  }

  function miniature(no, side, page) {
    const key = `${no}/${side}/${page}`;
    if (!images.has(key)) {
      images.set(key, h('button', {
        type: 'button', class: 'scanimage', 'aria-label': t('scanning.enlarge_page', { page }), title: t('scanning.enlarge'),
        onclick: () => showLightbox({ bundleNo: no, side, page }),
      },
      h('img', { src: api.scanImageUrl(batch.id, no, side, page), alt: '', loading: 'lazy', width: 56, height: 79 }),
      String(page)));
    }
    const button = images.get(key);
    button.firstChild.style.clipPath = clipShape(cropOf({ bundleNo: no, side, page })); // the thumbnail shows the cutout
    return button;
  }

  function divideRow(l, side, step, title) {
    const n = l.current[side];
    const active = l.condition === 'scanning_now' && l.side === side;
    const interrupted = l.disturbance && l.side === side && n > 0 && ['jam', 'cancelled', 'limit'].includes(l.disturbance.outcome);
    const wrong = side === 'back' && (l.condition === 'mismatch' || l.condition === 'too_many') && !interrupted;
    let kind = 'pending';
    let status = side === 'front' ? t('scanning.not_yet') : t('scanning.follows');
    const quantityText = l.flatbed ? t('scanning.in_reading_order', { pages: fmt.pages(n) }) : fmt.pages(n);
    if (active) { kind = 'running'; status = t('scanning.page_running', { page: n + 1 }); }
    else if (interrupted) { kind = 'warn'; status = t('scanning.interrupted', { pages: fmt.pages(n) }); }
    else if (wrong) {
      const interval = Math.abs(l.current.front - n);
      kind = 'error';
      status = t(l.condition === 'too_many' ? 'scanning.too_many' : 'scanning.missing', { pages: fmt.pages(n), n: interval });
    }
    else if (n > 0) { kind = 'good'; status = quantityText; }
    return h('li', {}, dot(kind, step), h('div', { class: `text${kind === 'pending' ? ' waiting' : ''}`, style: 'gap: 10px' },
      h('div', { class: 'parthead' }, h('strong', {}, title), h('span', { class: kind === 'error' ? 'errortext small' : 'muted small' }, status)),
      n ? pageRow(l.no, side, n) : null,
      n && side === 'back' ? orderHint() : null));
  }

  function box(l) {
    const a = l.current;
    if (l.disturbance) {
      const text = disturbanceText(l.disturbance, a[l.side]);
      return hint(text.kind, h('strong', {}, text.title), text.text ? h('span', {}, text.text) : null);
    }
    if (l.condition === 'ready') {
      const feeder = l.two_pass ? t('scanning.ready_two_pass') : t('scanning.ready_single');
      return hint('quiet', h('span', {}, withFlatbed() ? `${feeder} ${t('scanning.ready_flatbed')}` : feeder));
    }
    if (l.condition === 'flatbed') {
      return hint('flatbed', h('strong', {}, t('scanning.flatbed_title', { pages: fmt.pages(a.front) })),
        h('span', {}, t('scanning.flatbed_text')));
    }
    if (l.condition === 'flip') {
      return hint('flip', h('strong', {}, t('scanning.flip_title', { pages: fmt.pages(a.front) })),
        h('span', {}, t('scanning.flip_text')));
    }
    if (l.condition === 'mismatch') {
      return hint('error', h('strong', {}, t('upload.mismatch')),
        h('span', {}, t('scanning.mismatch_text', { front: a.front, back: a.back })));
    }
    if (l.condition === 'too_many') {
      return hint('error', h('strong', {}, t('scanning.too_many_title')),
        h('span', {}, t('scanning.too_many_text', { front: a.front, back: a.back })));
    }
    if (l.condition === 'complete') {
      const text = l.two_pass
        ? [t('scanning.done_two_pass', { n: a.front, pages: fmt.pages(a.front + a.back) }), t('scanning.done_two_pass_text')]
        : [t('scanning.done_single', { pages: fmt.pages(a.front) }), t('scanning.done_single_text')];
      return hint('good', h('strong', {}, text[0]), h('span', {}, text[1]));
    }
    return null;
  }

  // --- Actions ---

  async function perform(action) {
    if (busy) return;
    busy = true;
    clear(message);
    try {
      await action();
    } catch (error) {
      if (context.current()) clear(message).append(hint('error', h('strong', {}, error.message)));
    }
    busy = false;
    if (context.current()) { draw(); beat(); }
  }

  const doScan = (side, source = 'feeder') => perform(async () => {
    batch = await api.startScan(batch.id, side, source);
    nextRequested = false;
  });
  const scanFlatbed = () => doScan('front', 'flatbed');
  // The flatbed is offered as long as the device does not report that it has none
  const withFlatbed = () => !device || !device.reachable || device.flatbed !== false;
  const discard = (what, question) => perform(async () => {
    if (!confirm(question)) return;
    batch = await api.discardScan(batch.id, what);
    images.clear();
  });
  const rescanBack = () => perform(async () => {
    if (!confirm(t('scanning.confirm_back_rescan'))) return;
    batch = await api.discardScan(batch.id, 'back');
    images.clear();
    batch = await api.startScan(batch.id, 'back');
  });
  const abort = () => perform(async () => { batch = await api.cancelScan(batch.id); });
  const finish = () => perform(async () => {
    await api.finishScan(batch.id);
    context.reload();
  });

  function button(text, onClick, cssClass = '') {
    return h('button', { type: 'button', class: `button ${cssClass}`.trim(), style: cssClass ? null : 'padding: 0 18px', onclick: onClick }, text);
  }

  function actions(l) {
    const bundleRemoved = button(l.two_pass ? t('scanning.bundle_discard') : t('scanning.pass_discard'),
      () => discard('bundle', t('scanning.confirm_bundle', { no: l.no })), 'plain-danger');
    const backRemoved = button(t('scanning.back_discard'), () => discard('back', t('scanning.confirm_back')), 'plain-danger');
    const complete = (cssClass) => button(t('scanning.finish'), finish, cssClass);
    const frontText = l.two_pass ? t('scanning.front_scan') : t('scanning.scan');

    const flatbedButton = withFlatbed() ? button(t('scanning.flatbed_scan'), scanFlatbed) : null;
    if (l.condition === 'scanning_now') {
      if (l.flatbed) return [h('span', { class: 'muted small' }, t('scanning.flatbed_running'))];
      const waiting = batch.scan.run.cancel;
      return [
        h('button', { type: 'button', class: 'button', style: 'padding: 0 18px', disabled: waiting, onclick: abort }, waiting ? t('scanning.cancelling') : t('general.cancel')),
        h('span', { class: 'muted small' }, t('scanning.feeding'))];
    }
    if (l.condition === 'ready') return [button(frontText, () => doScan('front'), 'primary'), flatbedButton, l.completeBundles.length ? complete('') : null];
    if (l.condition === 'flatbed') {
      return [
        button(t('scanning.next_page'), scanFlatbed, 'primary'),
        complete(''),
        button(t('scanning.next_bundle'), () => { nextRequested = true; clear(message); draw(); }),
        button(t('scanning.last_discard'), () => discard('page', t('scanning.confirm_page', { page: l.current.front, no: l.no })), 'plain-danger'),
        bundleRemoved];
    }
    const interrupted = l.disturbance && ['jam', 'cancelled'].includes(l.disturbance.outcome);
    if (l.condition === 'flip') {
      // After an interruption the front sides continue first
      return interrupted
        ? [button(t('batches.continue_scan'), () => doScan('front'), 'primary'), button(t('scanning.back_scan'), () => doScan('back')), bundleRemoved]
        : [button(t('scanning.back_scan'), () => doScan('back'), 'primary'), button(t('scanning.more_front'), () => doScan('front')), bundleRemoved];
    }
    if (l.condition === 'mismatch') {
      return interrupted
        ? [button(t('batches.continue_scan'), () => doScan('back'), 'primary'), backRemoved, bundleRemoved]
        : [button(t('scanning.back_rescan'), rescanBack, 'primary'), button(t('scanning.more_back'), () => doScan('back')), bundleRemoved];
    }
    if (l.condition === 'too_many') return [button(t('scanning.back_rescan'), rescanBack, 'primary'), bundleRemoved];
    // done
    if (!l.two_pass) {
      return [complete('primary'), button(interrupted ? t('batches.continue_scan') : t('scanning.more_sheets'), () => doScan('front')), flatbedButton, bundleRemoved];
    }
    return [complete('primary'), button(t('scanning.next_bundle'), () => { nextRequested = true; clear(message); draw(); }), bundleRemoved];
  }

  // --- Drawing ---

  function orderHint() {
    return batch.back_reversed
      ? h('span', { class: 'muted tiny' }, t('scanning.order'))
      : null;
  }

  function pageRow(no, side, count) {
    const pages = [];
    for (let page = 1; page <= count; page++) pages.push(miniature(no, side, page));
    return h('div', { class: 'scanimages' }, pages);
  }

  function quantityOf(l, b) {
    if (b.flatbed) return t('scanning.quantity_flatbed', { pages: fmt.pages(b.front) });
    return l.two_pass ? t('scanning.quantity_two_pass', { n: b.front, pages: fmt.pages(b.front + b.back) }) : fmt.pages(b.front);
  }

  function completeBundle(l, b, no) {
    if (b.front + b.back === 0) return null;
    const pending = expanded.has(no);
    const switchTo = () => {
      if (pending) expanded.delete(no); else expanded.add(no);
      draw();
    };
    return h('section', { class: 'card stack-v', style: 'gap: 14px; padding: 14px 24px' },
      h('div', { class: 'bundlerow' },
        h('div', { class: 'line', style: 'gap: 4px 12px; align-items: baseline' },
          h('h2', { style: 'font-size: 17px' }, t('scanning.bundle', { no })),
          h('span', { class: 'muted small' }, quantityOf(l, b))),
        h('div', { class: 'line', style: 'gap: 8px 12px' },
          h('span', { class: 'status-badge good' }, icon('tick', { size: 14 }), t('scanning.finished')),
          h('button', { type: 'button', class: 'button', 'aria-expanded': pending ? 'true' : 'false', onclick: switchTo }, pending ? t('scanning.hide') : t('scanning.show')))),
      pending ? h('div', { class: 'bundlepages' },
        b.flatbed ? h('strong', { class: 'small' }, t('scanning.pages_reading_order')) : (l.two_pass ? h('strong', { class: 'small' }, t('scan.side.front')) : null),
        pageRow(no, 'front', b.front)) : null,
      pending && l.two_pass && !b.flatbed ? h('div', { class: 'bundlepages' }, h('strong', { class: 'small' }, t('scan.side.back')), pageRow(no, 'back', b.back), orderHint()) : null);
  }

  /** Redraws. The left column only if its state has changed: otherwise focus and clicks would get lost. */
  function draw() {
    const l = situation(batch, nextRequested);
    const k = batch.metrics;
    if (large) showLightbox(large); // the page count in the title and the buttons follow the state
    const state = JSON.stringify([batch.scan, nextRequested, busy, [...expanded], sheet(), withFlatbed()]);
    if (state !== drawn) {
      drawn = state;
      drawLeft(l);
    }
    drawBorder(l, k);
  }

  function drawLeft(l) {
    appendTo(clear(left),
      l.completeBundles.map((b, i) => completeBundle(l, b, i + 1)),
      h('section', { class: 'card stack-v', 'aria-label': t('scanning.current'), style: 'gap: 16px' },
        h('div', { class: 'parthead' },
          h('h2', { style: 'font-size: 20px' }, t('scanning.bundle', { no: l.no })),
          h('span', { class: 'muted small' }, l.flatbed ? t('scanning.from_flatbed') : t('scanning.at_most', { n: sheet() }))),
        box(l),
        h('ol', { class: 'steps top-line' },
          divideRow(l, 'front', 1, l.flatbed ? t('scanning.flatbed_pages') : (l.two_pass ? t('scan.side.front') : t('scan.side.pages'))),
          l.two_pass && !l.flatbed ? divideRow(l, 'back', 2, t('scan.side.back')) : null),
        h('div', { class: 'line' }, actions(l))));
    for (const el of left.querySelectorAll('button')) if (busy) el.disabled = true;
  }

  function drawBorder(l, k) {
    const scanningHere = l.condition === 'scanning_now';
    let feeder = device && device.reachable ? feederText(device.feeder) : '';
    if (scanningHere) feeder = l.flatbed ? '' : t('scanner.feeder.running');
    const foreign = device && device.scanning_batch && device.scanning_batch !== batch.id;
    appendTo(clear(deviceCard),
      h('div', { class: 'parthead', style: 'align-items: center' }, h('h2', { style: 'font-size: 17px' }, t('scanning.scanner')), deviceBadge(device, scanningHere)),
      h('span', { class: 'small', style: 'color: var(--text-2)' }, (device && device.model) || t('scanning.scanner')),
      feeder ? h('span', { class: 'small', style: 'color: var(--text-2)' }, t('scanning.feeder', { feeder })) : null,
      scanningHere && l.flatbed ? h('span', { class: 'small', style: 'color: var(--text-2)' }, t('scanning.scanning_flatbed')) : null,
      device && !device.reachable ? h('span', { class: 'errortext small' }, device.message) : null,
      foreign ? h('span', { class: 'small muted' }, t('scanning.other_batch')) : null);

    appendTo(clear(stateCard),
      h('h2', { style: 'font-size: 17px' }, t('scanning.so_far')),
      h('dl', { class: 'values' },
        h('dt', {}, t('scanning.completed')), h('dd', {}, String(k.bundles)),
        h('dt', {}, t('scanning.pages_in_batch')), h('dd', {}, t('scanning.of_at_most', { n: k.pages_total, max: context.config.max_pages }))));

    appendTo(clear(guide),
      h('h2', { style: 'font-size: 17px' }, t('scanning.guide_title')),
      h('ol', { class: 'stack-v', style: 'padding-left: 22px; gap: 10px; color: var(--text-2)' },
        h('li', {}, t('scanning.step1', { n: sheet() })),
        h('li', {}, l.two_pass ? t('scanning.step2_two_pass') : t('scanning.step2_single')),
        l.two_pass ? h('li', {}, t('scanning.step3')) : null,
        h('li', {}, l.two_pass ? t('scanning.step4_two_pass') : t('scanning.step4_single'))),
      l.two_pass ? h('p', { class: 'muted small' }, t('scanning.empty_hint')) : null,
      withFlatbed() ? h('p', { class: 'muted small' }, t('scanning.flatbed_hint')) : null);
  }

  // --- Polling: the batch during the scan, otherwise the state of the device ---

  async function beat() {
    clearTimeout(timer);
    if (!context.current() || busy) return;
    const scanRunning = batch.scan.run.running;
    try {
      if (scanRunning) {
        const fresh = await api.batch(batch.id);
        if (!context.current() || busy) return;
        if (fresh.status !== 'scan') { context.reload(); return; }
        batch = fresh;
      } else {
        device = await api.scanner();
      }
    } catch (error) {
      if (!context.current()) return;
      if (error.status === 404) { context.reload(); return; }
      if (!scanRunning) device = null;
    }
    if (!context.current() || busy) return;
    draw();
    timer = setTimeout(beat, batch.scan.run.running ? SCAN_INTERVAL_MS : DEVICE_INTERVAL_MS);
  }

  draw();
  beat();
  return () => {
    clearTimeout(timer);
    lightbox.closeIt();
  };
}
