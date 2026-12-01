// View 6: settings and status. The values come from the service's environment and are only displayed.

import { api } from '../api.js';
import { fmt, appendTo, h, hint, clear, statusBadge } from '../dom.js';
import { feederText } from '../scanner.js';
import { t } from '../i18n.js';
import * as ai from '../aimodel.js';

const EFFORT = ['low', 'medium', 'high', 'xhigh', 'max'];

function values(...pairs) {
  return valueList('values', pairs);
}

function valueList(cssClass, pairs) {
  return h('dl', { class: cssClass }, pairs.filter(Boolean).map(([name, value]) => [h('dt', {}, name), h('dd', {}, value)]));
}

function connection(name, state, goodText, detail, problemText = t('settings.not_connected')) {
  return h('div', { class: 'connection' },
    h('div', { class: 'row' }, h('span', {}, name), state.ok ? statusBadge('good', goodText, 'tick') : statusBadge('error', problemText, 'cross')),
    h('span', { class: 'small', style: `color: var(${state.ok ? '--text-2' : '--error-text'})` }, state.ok ? detail : state.message));
}

function effortText(effort) {
  if (!effort) return t('ai.model_default');
  return EFFORT.includes(effort) ? t(`settings.effort.${effort}`) : effort;
}

/** Content of the card "AI costs". A model without a price shows what was analysed, and amounts only from before. */
function costs(s) {
  const m = s.costs_month;
  const counted = `${t('settings.analyses', { n: m.analyses })} · ${fmt.pages(m.pages)}`;
  if (s.ai_free) {
    return [
      values(
        [fmt.month(m.month), m.usd ? `${fmt.usd(m.usd)} · ${counted}` : counted],
        s.costs_total_usd ? [t('settings.total'), fmt.usd(s.costs_total_usd)] : null),
      h('p', { class: 'muted small' }, t('ai.costs_free'))];
  }
  const [input, output] = s.prices;
  return [
    values(
      [fmt.month(m.month), `${fmt.usd(m.usd)} · ${counted}`],
      [t('settings.average'), m.pages ? t('settings.per_100', { amount: fmt.usd((m.usd / m.pages) * 100) }) : t('settings.no_analysis')],
      [t('settings.total'), fmt.usd(s.costs_total_usd)]),
    h('p', { class: 'muted small' }, t('settings.costs_text')),
    ai.experimental(s) ? h('p', { class: 'muted small' },
      t('ai.costs_prices_before'), h('code', {}, '.env'), t('ai.costs_prices_after', { input: fmt.usd(input), output: fmt.usd(output) })) : null];
}

function scannerConnection(g) {
  if (!g.configured) {
    return h('div', { class: 'connection' },
      h('div', { class: 'row' }, h('span', {}, t('scanning.scanner')), statusBadge('quiet', t('settings.not_configured'))),
      h('span', { class: 'small muted' }, t('settings.without_scanner')));
  }
  const badge = !g.reachable ? statusBadge('error', t('scanner.not_reachable'), 'cross')
    : g.ready ? statusBadge('good', t('scanner.ready'), 'tick') : statusBadge('running', t('scanner.busy'), 'running');
  const detail = g.reachable ? t('settings.scanner_detail', { url: g.url, model: g.model || t('settings.device_unknown'), feeder: feederText(g.feeder) }) : `${g.url} · ${g.message}`;
  return h('div', { class: 'connection' },
    h('div', { class: 'row' }, h('span', {}, t('scanning.scanner')), badge),
    h('span', { class: 'small', style: `color: var(${g.reachable ? '--text-2' : '--error-text'})` }, detail));
}

function inboxCard(e, onClear) {
  const rejected = e.rejected || [];
  return h('section', { class: 'card', 'aria-label': t('settings.inbox') },
    h('div', { class: 'headerrow' }, h('h2', {}, t('settings.inbox')), statusBadge('good', t('settings.active'), 'tick')),
    h('p', { class: 'muted small' }, t('settings.inbox_text')),
    // Paths are long: label and value below each other instead of in two narrow columns
    valueList('values stacked', [
      e.share ? [t('settings.share'), e.share] : null,
      [t('settings.folder'), e.folder],
      [t('settings.file_complete'), t('settings.done_value', { s: fmt.num(e.settle_s) })],
      [t('settings.in_folder'), e.waiting ? t('settings.arriving', { n: e.waiting }) : t('settings.no_file')]]),
    rejected.length ? [
      h('div', { class: 'rejected' },
        h('strong', {}, t('settings.not_accepted', { n: rejected.length })),
        h('ul', {}, rejected.map((a) => h('li', {}, `${a.name} · ${fmt.date(a.when)}`, h('br'), a.reason))),
        h('span', {}, t('settings.rejected_folder'))),
      h('button', { type: 'button', class: 'button', style: 'align-self: flex-start', onclick: onClear }, t('settings.rejected_delete')),
    ] : null);
}

export async function showSettings(container, context) {
  const message = h('div', {});
  const tiles = h('div', { class: 'tiles' }, h('p', { class: 'muted' }, t('settings.checking_connections')));
  container.append(h('div', { class: 'page' },
    h('div', { class: 'titleblock' },
      h('h1', {}, t('settings.title')),
      h('p', { class: 'muted wide-limited' }, t('settings.env_before'), h('code', {}, '.env'), t('settings.env_after'))),
    message, tiles));

  async function load(recheck) {
    try {
      const s = await api.status(recheck);
      if (context.current()) draw(s);
    } catch (error) {
      if (context.current()) clear(message).append(hint('error', h('strong', {}, error.message)));
    }
  }

  async function cleanUp() {
    if (!confirm(t('settings.cleanup_confirm'))) return;
    try {
      const result = await api.cleanUp();
      clear(message).append(hint('quiet', h('span', {}, t('settings.batch_deleted', { n: result.deleted }))));
      load(false);
    } catch (error) {
      clear(message).append(hint('error', h('strong', {}, error.message)));
    }
  }

  async function clearRejected() {
    if (!confirm(t('settings.rejected_confirm'))) return;
    try {
      const result = await api.clearRejected();
      clear(message).append(hint('quiet', h('span', {}, t('settings.files_deleted', { n: result.deleted }))));
      load(false);
    } catch (error) {
      clear(message).append(hint('error', h('strong', {}, error.message)));
    }
  }

  function draw(s) {
    const v = s.connections;
    const reviewButton = h('button', {
      type: 'button', class: 'button', style: 'align-self: flex-start',
      onclick: async () => { reviewButton.disabled = true; reviewButton.textContent = t('settings.checking'); await load(true); },
    }, t('settings.check_connections'));
    appendTo(clear(tiles),
      h('section', { class: 'card', 'aria-label': t('settings.connections'), style: 'gap: 16px' },
        h('h2', {}, t('settings.connections')),
        connection('Paperless', v.paperless, t('settings.connected'), t('settings.paperless_detail', { url: s.paperless_base_url, version: v.paperless.version || t('scanner.feeder.unknown') })),
        connection(ai.connectionName(s), v.ai, ai.goodText(s), ai.connectionDetail(s), ai.problemText(v.ai)),
        scannerConnection(s.scanner),
        h('span', { class: 'muted tiny' }, t('settings.last_checked', { date: fmt.date(v.checked_at) })),
        reviewButton),
      s.scanner.configured ? h('section', { class: 'card', 'aria-label': t('settings.scanning') },
        h('h2', {}, t('settings.scanning')),
        values(
          [t('settings.preset'), `${s.scan_color ? t('upload.color') : t('upload.gray')}, ${s.scan_dpi} dpi`],
          [t('settings.format'), t('settings.format_value')],
          [t('settings.bundle_size'), t('settings.at_most_sheets', { n: s.scanner.capacity || 50 })],
          [t('settings.protocol'), t('settings.protocol_value')]),
        h('p', { class: 'muted small' }, t('settings.scan_text'))) : null,
      s.inbox && s.inbox.active ? inboxCard(s.inbox, clearRejected) : null,
      h('section', { class: 'card', 'aria-label': t('settings.deskew') },
        h('div', { class: 'headerrow' }, h('h2', {}, t('settings.deskew')), s.deskew ? statusBadge('good', t('settings.automatic'), 'tick') : statusBadge('quiet', t('settings.off'))),
        h('p', { class: 'muted small' }, t('settings.deskew_text')),
        s.deskew ? values(
          [t('settings.corrected'), t('settings.skew_angle', { min: fmt.degrees(s.deskew_min), max: fmt.degrees(s.deskew_max).replace(/[.,]0°$/, '°') })],
          [t('settings.can_disable'), t('settings.in_review_view')]) : null),
      h('section', { class: 'card', 'aria-label': t('settings.contrast') },
        h('div', { class: 'headerrow' }, h('h2', {}, t('settings.contrast')), s.contrast ? statusBadge('good', t('settings.automatic'), 'tick') : statusBadge('quiet', t('settings.off'))),
        h('p', { class: 'muted small' }, t('settings.contrast_text')),
        s.contrast ? values(
          [t('settings.enhanced'), t('settings.only_faint')],
          [t('settings.selectable'), t('settings.selectable_value')],
          [t('settings.blank_pages'), t('settings.blank_pages_value')]) : null),
      h('section', { class: 'card', 'aria-label': t('processing.ai_analysis') },
        h('h2', {}, t('processing.ai_analysis')),
        values(
          [t('settings.provider'), ai.providerName(s)],
          [t('settings.model'), s.model],
          [t('settings.effort_label'), effortText(s.effort)],
          [t('settings.per_request'), t('settings.window', { n: s.window, pages: fmt.pages(s.overlap) })],
          [t('settings.image_size'), t('settings.edge', { px: s.image_px })],
          [t('settings.cost_limit'), s.ai_free ? t('ai.no_limit') : fmt.usd(s.cost_limit_usd)],
          [t('settings.threshold'), t('settings.dark_ratio', { percent: fmt.percent(s.blank_threshold) })],
          s.ollama_num_ctx ? [t('ai.context'), t('ai.tokens', { n: fmt.num(s.ollama_num_ctx) })] : null),
        h('p', { class: 'muted small' }, t('settings.ai_text', { target: ai.target(s) })),
        ai.experimental(s) ? h('div', { class: 'rejected' }, h('span', {}, h('strong', {}, t('ai.experimental_title')), ' ', t('ai.experimental'))) : null),
      h('section', { class: 'card', 'aria-label': t('import.heading') },
        h('h2', {}, t('import.heading')),
        values(
          [t('settings.preselection'), t(`import.${s.default_tag_mode}`)],
          [t('settings.tags'), `${s.tag_manual} / ${s.tag_auto}`],
          [t('settings.note'), s.note_enabled ? t('settings.note_enabled') : t('settings.note_off')],
          [t('settings.address'), s.paperless_public_url])),
      h('section', { class: 'card', 'aria-label': t('settings.retention') },
        h('h2', {}, t('settings.retention')),
        values(
          [t('settings.imported_batches'), t('settings.days', { n: s.retention_days })],
          [t('settings.open_batches'), t('settings.open_batches_value')],
          [t('settings.storage'), t('settings.storage_value', { mb: fmt.mb(s.used_bytes), n: s.batch_count })],
          [t('settings.limits'), t('settings.limits_value', { pages: s.max_pages, mb: s.max_upload_mb })]),
        h('button', { type: 'button', class: 'button', style: 'align-self: flex-start', onclick: cleanUp }, t('settings.cleanup'))),
      h('section', { class: 'card', 'aria-label': t('settings.costs') },
        h('h2', {}, t('settings.costs')),
        costs(s)));
  }

  load(false);
  return null;
}
