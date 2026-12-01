// View 1: batch overview.

import { ApiError, api } from '../api.js';
import { fmt, h, hint, clear, statusBadge, icon } from '../dom.js';
import { inboxHints, origin, originExtra } from '../inboxmodel.js';
import { overviewText } from '../sortmodel.js';
import { t } from '../i18n.js';
import { showsCost } from '../aimodel.js';
import { batchName } from '../batchname.js';

const INTERVAL_MS = 4000;

function row(s, onDelete, nameFieldFor, config) {
  const link = `#/batches/${s.id}`;
  let badge, figures, action;
  const p = s.progress || {};

  if (s.status === 'scan') {
    badge = s.scan_running ? statusBadge('running', t('batches.scanner_running'), 'running') : statusBadge('quiet', t('batches.being_scanned'), 'scanner');
    figures = s.pages_total
      ? [t('batches.pages_so_far', { pages: fmt.pages(s.pages_total) }), h('br'), t('batches.bundles_done', { n: s.bundles })]
      : [t('batches.nothing_scanned')];
    action = h('a', { class: 'button primary wide', href: link }, t('batches.continue_scan'));
  } else if (s.status === 'preparing') {
    badge = statusBadge('running', t('batches.being_prepared'), 'running');
    figures = [fmt.pages(s.pages_total), h('br'), p.step === 'preview' ? t('batches.preview', { done: p.done, total: p.total }) : t('batches.merging')];
    action = h('a', { class: 'button wide', href: link }, t('batches.view'));
  } else if (s.status === 'analyzing') {
    // The AI sort (started in the review) runs in the same status as the analysis
    badge = statusBadge('running', s.sort_running ? t('batches.being_sorted') : t('batches.analysis_running'), 'running');
    const analysis = p.total ? t('batches.analysis_page', { done: p.done, total: p.total }) : t('batches.analysis_starting');
    figures = [fmt.pages(s.pages_total), h('br'), s.sort_running ? overviewText(p) : analysis];
    action = h('a', { class: 'button wide', href: link }, t('batches.view'));
  } else if (s.status === 'review') {
    badge = statusBadge('pending', t('batches.to_review'), 'attention');
    // A model without a price has no cost to show
    const ai = s.ai_error ? t('batches.without_ai') : showsCost(config, s.ai_cost_usd) ? t('batches.ai_cost', { amount: fmt.usd(s.ai_cost_usd) }) : null;
    figures = [`${fmt.pages(s.pages_total)} · ${fmt.documents(s.documents)}`, ai ? [h('br'), ai] : null];
    action = h('a', { class: 'button primary wide', href: link }, t('batches.review'));
  } else if (s.status === 'importing') {
    const stuck = s.problems > 0 && s.imported + s.problems === s.documents;
    badge = stuck ? statusBadge('warn', t('batches.needs_decision'), 'attention') : statusBadge('running', t('batches.being_imported'), 'arrow');
    figures = [`${fmt.pages(s.pages_active)} · ${fmt.documents(s.documents)}`, h('br'), t('batches.imported_count', { imported: s.imported, total: s.documents })];
    action = h('a', { class: 'button wide', href: link }, t('batches.progress'));
  } else if (s.status === 'imported') {
    badge = statusBadge('good', t('batches.imported'), 'tick');
    figures = [`${fmt.pages(s.pages_active)} · ${fmt.documents(s.documents)}`, h('br'), t('batches.cleanup_on', { day: fmt.day(s.deletion_at) })];
    action = h('a', { class: 'button wide', href: link }, t('batches.details'));
  } else {
    badge = statusBadge('error', t('batches.error'), 'cross');
    figures = [fmt.pages(s.pages_total)];
    action = h('a', { class: 'button wide', href: '#/new' }, s.source === 'upload' ? t('batches.reupload') : t('batches.new_batch'));
  }

  return h('section', { class: `batchrow${s.status === 'failed' ? ' error' : ''}`, 'aria-label': s.name, 'data-batch': s.id },
    h('div', { class: 'name' },
      batchName(s, { level: 'h2', ...nameFieldFor(s) }),
      h('span', { class: 'muted small wrap' }, `${origin(s)} ${fmt.date(s.created)} · ${originExtra(s)}`),
      s.status === 'failed' ? h('span', { class: 'errortext small' }, s.error) : null),
    h('div', { class: 'figures' }, figures),
    h('div', { class: 'condition' }, badge),
    h('div', { class: 'actions' },
      action,
      h('button', { type: 'button', class: 'button icon', 'aria-label': t('batches.delete_name', { name: s.name }), title: t('batches.delete'), onclick: () => onDelete(s) }, icon('trash'))));
}

export async function showBatchList(container, context) {
  const listing = h('div', { class: 'stack-v' });
  const message = h('div', {});
  const inboxEl = h('div', { class: 'stack-v' });
  const footer = h('p', { class: 'muted tiny' }, t('batches.retention', { n: context.config.retention_days }));
  container.append(h('div', { class: 'page' },
    h('div', { class: 'titlerow' },
      h('div', { class: 'titleblock' },
        h('h1', {}, t('batches.title')),
        h('p', { class: 'muted', style: 'max-width: 640px' }, context.config.inbox
          ? t('batches.intro_inbox')
          : t('batches.intro'))),
      h('a', { class: 'button primary', href: '#/new' }, icon('plus'), t('batches.new_batch'))),
    message, inboxEl, listing, footer));

  inboxEl.hidden = true;
  let timer = null;
  // While a name field is open the list stands still: redrawing would take input and focus away
  let fieldOpen = false;
  let focusAfter = null; // batch whose pen gets the focus after the next draw
  const nameFieldFor = (s) => ({
    onOpen: () => { fieldOpen = true; },
    onClose: () => { fieldOpen = false; focusAfter = s.id; load(); },
  });

  function drawInbox(state) {
    const { arriving, rejected } = inboxHints(state);
    clear(inboxEl);
    inboxEl.hidden = !arriving && !rejected;
    if (arriving) inboxEl.append(hint('inbox', h('span', {}, arriving)));
    if (rejected) {
      inboxEl.append(hint('warn',
        h('strong', {}, rejected.title),
        h('span', {}, `${rejected.text} `, h('a', { href: '#/settings' }, t('batches.more_details')))));
    }
  }

  async function remove(s) {
    const question = s.status === 'imported' ? 'batches.delete_confirm' : 'batches.delete_confirm_open';
    if (!confirm(t(question, { name: s.name }))) return;
    try {
      await api.remove(s.id);
    } catch (error) {
      clear(message).append(hint('error', h('strong', {}, error.message)));
    }
    await load();
  }

  function draw(batch) {
    clear(listing);
    if (!batch.length) {
      listing.append(h('div', { class: 'card emptystate stack-v' },
        h('p', {}, t('batches.empty')),
        h('div', {}, h('a', { class: 'button primary', href: '#/new' }, icon('plus'), t('batches.create_first')))));
      return;
    }
    for (const s of batch) listing.append(row(s, remove, nameFieldFor, context.config));
    if (focusAfter) {
      // After renaming the focus stays with the batch (keyboard operation)
      const pen = listing.querySelector(`[data-batch="${focusAfter}"] .pen`);
      if (pen) pen.focus({ preventScroll: true });
      focusAfter = null;
    }
  }

  async function load() {
    clearTimeout(timer);
    try {
      const [batch, inbox] = await Promise.all([
        api.batchList(),
        // The hint about the inbox folder is an extra: if the query fails, the list stays anyway
        context.config.inbox ? api.inbox().catch(() => null) : null,
      ]);
      if (!context.current()) return;
      clear(message);
      drawInbox(inbox);
      if (!fieldOpen) draw(batch);
    } catch (error) {
      if (!context.current()) return;
      clear(message).append(hint('error', h('strong', {}, error instanceof ApiError ? error.message : t('batches.load_error'))));
    }
    timer = setTimeout(load, INTERVAL_MS);
  }

  await load();
  return () => clearTimeout(timer);
}
