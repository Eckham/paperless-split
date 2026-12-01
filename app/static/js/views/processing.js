// View 3: processing of a batch (merging, preview, blank pages, AI analysis).

import { api } from '../api.js';
import { fmt, appendTo, h, hint, clear, icon, backLink } from '../dom.js';
import * as sort from '../sortmodel.js';
import { t } from '../i18n.js';
import { showsCost } from '../aimodel.js';
import { batchName } from '../batchname.js';

const INTERVAL_MS = 1500;

function step(condition, title, detail, bar) {
  const dot = {
    good: () => h('span', { class: 'dot good' }, icon('tick', { label: t('scanning.done') })),
    running: () => h('span', { class: 'dot running' }, icon('running', { label: t('scanning.running'), cssClass: 'spinning' })),
    error: () => h('span', { class: 'dot error' }, icon('cross', { label: t('batches.error') })),
    pending: () => h('span', { class: 'dot pending' }),
  }[condition]();
  return h('li', {}, dot, h('div', { class: `text${condition === 'pending' ? ' waiting' : ''}` },
    h('strong', {}, title),
    bar || null,
    detail ? h('span', { class: condition === 'error' ? 'errortext small' : 'muted small' }, detail) : null));
}

function progressBar(name, done, total) {
  const width = total ? Math.round((done / total) * 100) : 0;
  return h('div', { class: 'bar', role: 'progressbar', 'aria-label': name, 'aria-valuemin': 0, 'aria-valuemax': total, 'aria-valuenow': done },
    h('div', { style: `width: ${width}%` }));
}

function steps(s, config) {
  const k = s.metrics;
  const p = s.progress || {};
  const preparation = s.status === 'preparing';
  const together = preparation && p.step !== 'preview';
  const preview = preparation && p.step === 'preview';
  // Sort and analysis share the status "analyzing": while sorting, the analysis is still to come
  const sorted = sort.sortingNow(s);
  const analysis = s.status === 'analyzing' && !sorted;
  const complete = s.status === 'review';
  const total = k.pages_total;
  const sources = s.source_pages || [];

  const scanner = s.source === 'scanner';
  const folder = s.source === 'inbox';
  let origin;
  if (folder) origin = step('good', t('processing.from_inbox'), `${s.source_file || t('origin.file_scanner')} · ${fmt.pages(total)}`);
  else if (scanner) origin = step('good', t('origin.scanned'), t('processing.bundles_together', { n: sources.length, pages: fmt.pages(total) }));
  else {
    origin = step('good', t('origin.uploaded'), s.mode === 'two_pass'
      ? t('processing.two_files', { front: fmt.pages(sources[0] || 0), back: fmt.pages(sources[1] || 0) })
      : t('processing.files_together', { n: sources.length, pages: fmt.pages(total) }));
  }
  let togetherTitle = t('processing.files_joined');
  if (folder) togetherTitle = t('processing.pages_taken');
  else if (s.mode === 'two_pass') togetherTitle = t('processing.merge_done');
  else if (scanner) togetherTitle = t('processing.bundles_adjoining');
  let togetherText = t('scanning.in_reading_order', { pages: fmt.pages(total) });
  if (folder) togetherText = t('processing.from_device', { pages: fmt.pages(total) });
  const listing = [
    origin,
    step(together ? 'running' : 'good', togetherTitle, together ? t('processing.running') : togetherText),
  ];
  if (together) listing.push(step('pending', t('processing.preview_done'), t('processing.pending')));
  else if (preview) listing.push(step('running', t('processing.preview_running'), t('processing.of_pages', { done: p.done, total: p.total }), progressBar(t('processing.previews'), p.done, p.total)));
  else listing.push(step('good', t('processing.preview_done'), t('processing.of_pages', { done: total, total })));

  if (config.contrast) {
    const faintPages = (s.pages || []).filter((page) => page.faint);
    if (preparation) listing.push(step('pending', t('processing.faint'), t('processing.pending')));
    else if (faintPages.length) listing.push(step('good', t('processing.faint'), t('processing.faint_text', { n: faintPages.length, pages: fmt.pages(total) })));
    else listing.push(step('good', t('processing.faint'), t('processing.faint_none')));
  }

  if (config.deskew) {
    const skewed = (s.pages || []).filter((page) => page.skew);
    const largest = Math.max(0, ...skewed.map((page) => Math.abs(page.skew)));
    if (preparation) listing.push(step('pending', t('processing.skewed'), t('processing.pending')));
    else if (skewed.length) listing.push(step('good', t('processing.skewed'), t('processing.skew_text', { n: skewed.length, pages: fmt.pages(total), degrees: fmt.degrees(largest) })));
    else listing.push(step('good', t('processing.skewed'), t('processing.skew_none')));
  }

  listing.push(preparation
    ? step('pending', t('processing.blank_detected'), t('processing.pending'))
    : step('good', t('processing.blank_detected'), t('processing.blank_text', { n: s.blank_detected })));

  // The sort never runs by itself: the step only appears if it was started in the review
  // If only a range was sorted, the AI reads only its pages and afterwards judges the split points only there
  const onlyRange = sort.isRange(s.sort);
  if (sorted) {
    listing.push(step('running', sort.stepTitle(s.sort), sort.progressText(p, config.model, onlyRange),
      progressBar(t('processing.sort'), p.done, p.total)));
  } else if (sort.isApplied(s.sort)) {
    listing.push(step('good', sort.stepTitle(s.sort, true), showsCost(config, s.sort.cost_usd) ? `${sort.tally(s.sort)} · ${t('batches.ai_cost', { amount: fmt.usd(s.sort.cost_usd) })}` : sort.tally(s.sort)));
  }

  const inRange = onlyRange && s.sort.analysis_pending;
  if (preparation) listing.push(step('pending', t('processing.analysis'), t('processing.pending')));
  else if (sorted) {
    listing.push(step('pending', t('processing.analysis'),
      onlyRange ? t('processing.follows_range') : t('processing.follows_sort')));
  } else if (analysis) {
    listing.push(step('running', inRange ? t('processing.analysis_range') : t('processing.analysis'),
      p.total ? t('processing.analysis_page', { done: p.done, total: p.total, model: config.model }) : t('sort.starting', { model: config.model }),
      progressBar(t('processing.ai_analysis'), p.done, p.total)));
  } else if (s.ai.error) listing.push(step('error', t('processing.analysis_error'), t('processing.analysis_error_text', { error: s.ai.error })));
  else {
    listing.push(step('good', t('processing.analysis'),
      showsCost(config, s.ai.cost_usd)
        ? t('processing.analysis_text', { documents: fmt.documents(k.documents), n: k.uncertain, costs: t('batches.ai_cost', { amount: fmt.usd(s.ai.cost_usd) }) })
        : t('processing.analysis_text_free', { documents: fmt.documents(k.documents), n: k.uncertain })));
  }

  if (!s.ai.error || !complete) {
    listing.push(complete
      ? step('good', t('processing.ready'), t('processing.ready_text'))
      : step('pending', t('processing.ready'), t('processing.follows_analysis')));
  }
  return listing;
}

export async function showProcessing(container, context, batch) {
  const subtitle = h('p', { class: 'muted' });
  const listing = h('ol', { class: 'steps' });
  const message = h('div', {});
  const buttons = h('div', { class: 'line' });
  container.append(h('div', { class: 'page narrow' },
    h('div', { class: 'titleblock' }, backLink('#/', t('general.to_overview')), batchName(batch, { onName: setTitle }), subtitle),
    message,
    h('section', { class: 'card', 'aria-label': t('processing.steps'), style: 'padding: 8px 24px' }, listing),
    buttons));

  let timer = null;
  // A sort was started in the review: when it is done, the view goes back there by itself
  let fromReview = !!(batch.sort && (batch.sort.running || sort.isApplied(batch.sort)));

  function setTitle(name) {
    document.title = `${name} – PaperlessSplit`;
  }

  async function deleteBatch() {
    if (!confirm(t('processing.delete_confirm', { name: batch.name }))) return;
    await api.remove(batch.id);
    location.hash = '#/';
  }

  async function startNew() {
    try {
      await api.startAnalysis(batch.id);
      load();
    } catch (error) {
      clear(message).append(hint('error', h('strong', {}, error.message)));
    }
  }

  function draw(s) {
    const overview = h('a', { class: 'button', href: '#/', style: 'padding: 0 18px' }, t('general.to_overview'));
    clear(buttons);
    if (s.status === 'failed') {
      subtitle.textContent = t('processing.not_prepared');
      clear(listing);
      listing.parentElement.hidden = true;
      clear(message).append(hint('error', h('strong', {}, t('processing.preparation_error')), h('span', {}, s.error)));
      buttons.append(
        h('a', { class: 'button primary', href: '#/new' }, s.source === 'scanner' ? t('batches.new_batch') : t('batches.reupload')),
        h('button', { type: 'button', class: 'button danger', onclick: deleteBatch }, t('batches.delete')),
        overview);
      return;
    }
    appendTo(clear(listing), steps(s, context.config));
    if (s.status === 'review') {
      subtitle.textContent = s.ai.error ? t('processing.without_suggestions') : t('processing.ready_sentence');
      if (s.ai.error) {
        buttons.append(
          h('button', { type: 'button', class: 'button primary', onclick: startNew }, t('processing.restart')),
          h('button', { type: 'button', class: 'button', style: 'padding: 0 18px', onclick: context.reload }, t('processing.split_by_hand')));
      } else {
        buttons.append(h('button', { type: 'button', class: 'button primary', onclick: context.reload }, t('processing.review_now')), overview);
      }
    } else {
      subtitle.textContent = sort.sortingNow(s) ? t('processing.being_sorted') : t('processing.being_prepared');
      buttons.append(overview);
    }
  }

  async function load() {
    clearTimeout(timer);
    try {
      const s = await api.batch(batch.id);
      if (!context.current()) return;
      if (s.status === 'importing' || s.status === 'imported') { context.reload(); return; }
      if (sort.sortingNow(s)) fromReview = true;
      if (fromReview && s.status === 'review') { context.reload(); return; }
      clear(message);
      draw(s);
      if (s.status === 'preparing' || s.status === 'analyzing') timer = setTimeout(load, INTERVAL_MS);
    } catch (error) {
      if (!context.current()) return;
      clear(message).append(hint('error', h('strong', {}, error.message)));
      if (error.status !== 404) timer = setTimeout(load, INTERVAL_MS * 2);
    }
  }

  draw(batch);
  if (batch.status === 'preparing' || batch.status === 'analyzing') timer = setTimeout(load, INTERVAL_MS);
  return () => clearTimeout(timer);
}
