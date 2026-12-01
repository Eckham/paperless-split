// View 5: import into Paperless. Before the start the tag selection, afterwards the state per document.

import { api } from '../api.js';
import { fmt, appendTo, h, hint, clear, statusBadge, icon, backLink } from '../dom.js';
import { t } from '../i18n.js';

const INTERVAL_MS = 2500;
// State of a document → kind of badge; the text is in the catalogue (import.doc.<status>)
const DOC_BADGE = { imported: 'good', running: 'running', waiting: 'quiet', duplicate: 'warn', failed: 'error' };

function choice(name, value, title, text, chosen) {
  return h('label', { class: 'choice' },
    h('input', { type: 'radio', name, value: value, checked: chosen }),
    h('span', {}, h('strong', {}, title), h('span', { class: 'muted small' }, text)));
}

function beforeStart(container, context, batch) {
  const k = batch.metrics;
  const config = context.config;
  const message = h('div', {});
  const start = config.default_tag_mode;
  const formEl = h('form', { class: 'card stack-v', style: 'padding: 24px; gap: 20px', onsubmit: send },
    message,
    // The choice only exists if tags for a classifier (paperless-gpt) are configured
    config.tag_manual || config.tag_auto ? h('fieldset', { class: 'stack-v', style: 'gap: 10px' },
      h('legend', {}, t('import.question')),
      config.tag_manual ? choice('tag', 'manual', t('import.manual'), [t('import.sets_tag'), h('code', {}, config.tag_manual), t('import.manual_text')], start === 'manual') : null,
      config.tag_auto ? choice('tag', 'auto', t('import.auto'), [t('import.sets_tag'), h('code', {}, config.tag_auto), t('import.auto_text')], start === 'auto') : null,
      choice('tag', 'none', t('import.none'), t('import.none_text'), start === 'none' || !config[`tag_${start}`])) : null,
    h('ul', { class: 'dots' },
      config.note_enabled ? h('li', {}, t('import.note', { name: batch.name })) : null,
      h('li', {}, t('import.title_hint')),
      h('li', {}, t('import.ocr')),
      h('li', {}, t('import.duplicate')),
      h('li', {}, t('import.final_hint'))),
    h('div', { class: 'line' },
      h('button', { type: 'submit', class: 'button primary', disabled: k.documents === 0 }, t('import.do_import', { documents: fmt.documents(k.documents) })),
      h('a', { class: 'button', style: 'padding: 0 18px', href: `#/batches/${batch.id}` }, t('import.back_to_review'))));

  async function send(event) {
    event.preventDefault();
    const button = formEl.querySelector('button[type="submit"]');
    button.disabled = true;
    try {
      await api.startImport(batch.id, new FormData(formEl).get('tag') || 'none');
      context.reload();
    } catch (error) {
      clear(message).append(hint('error', h('strong', {}, error.message)));
      button.disabled = false;
    }
  }

  container.append(h('div', { class: 'page medium dense' },
    h('div', { class: 'titleblock' },
      backLink(`#/batches/${batch.id}`, t('import.back_to_review')),
      h('h1', {}, t('import.heading')),
      h('p', { class: 'muted' }, `${batch.name} · ${fmt.documents(k.documents)} · ${fmt.pages(k.pages_active)} · ${t('import.deleted', { pages: fmt.pages(k.deleted) })}`)),
    k.uncertain ? hint('warn', h('span', {}, t('import.uncertain', { n: k.uncertain }))) : null,
    formEl));
  return null;
}

function afterStart(container, context, batch) {
  const config = context.config;
  const message = h('div', {});
  const headerText = h('strong', { style: 'font-size: 17px' });
  const headerHint = h('span', { class: 'small', style: 'color: var(--text-2)' });
  const barInner = h('div', {});
  const bar = h('div', { class: 'bar', role: 'progressbar', 'aria-label': t('import.label'), 'aria-valuemin': 0 }, barInner);
  const listing = h('ol', { class: 'doclist' });
  const subtitle = h('p', { class: 'muted' });
  let timer = null;

  async function again(no) {
    try {
      await api.retry(batch.id, no);
      clear(message);
    } catch (error) {
      clear(message).append(hint('error', h('strong', {}, error.message)));
    }
    load();
  }

  function row(s, doc) {
    const kind = DOC_BADGE[doc.status];
    const text = t(`import.doc.${doc.status}`);
    const link = doc.paperless_id ? `${config.paperless_public_url}/documents/${doc.paperless_id}/details` : null;
    let action = null;
    if (doc.status === 'imported' && link) action = h('a', { class: 'external', style: 'font-weight: 600', href: link, target: '_blank', rel: 'noopener' }, t('import.open'), icon('external'));
    else if (doc.status === 'duplicate' && link) action = h('a', { class: 'external', style: 'font-weight: 600', href: link, target: '_blank', rel: 'noopener' }, t('import.existing_doc'), icon('external'));
    else if (doc.status === 'failed') action = h('button', { type: 'button', class: 'button', onclick: () => again(doc.no) }, t('import.retry'));
    return h('li', {},
      h('div', { class: 'name' },
        // Without a title the same title as in Paperless (app/jobs.py, in the language of the instance)
        h('strong', {}, `${doc.no}. ${doc.title || context.config.default_title.replace('{name}', s.name).replace('{no}', doc.no)}`),
        h('span', { class: 'small', style: 'color: var(--text-2)' }, doc.message || fmt.pages(doc.pages.length))),
      h('div', { class: 'condition' }, statusBadge(kind, text, doc.status === 'running' ? 'running' : null)),
      h('div', { class: 'action' }, action));
  }

  function draw(s) {
    const total = s.documents.length;
    const complete = s.documents.filter((d) => d.status === 'imported').length;
    const pending = s.documents.filter((d) => d.status === 'waiting' || d.status === 'running').length;
    const error = s.documents.filter((d) => d.status === 'failed').length;
    const duplicates = s.documents.filter((d) => d.status === 'duplicate').length;
    const k = s.metrics;
    subtitle.textContent = `${s.name} · ${fmt.documents(total)} · ${fmt.pages(k.pages_active)}`;
    headerText.textContent = t('import.count_header', { complete, n: total });
    if (pending) headerHint.textContent = t('import.one_by_one');
    else if (error) headerHint.textContent = t('import.decision', { n: error });
    else if (duplicates) headerHint.textContent = t('import.duplicates', { n: duplicates });
    else headerHint.textContent = t('import.all_done');
    bar.className = `bar${pending ? '' : error || duplicates ? ' warn' : ' good'}`;
    bar.setAttribute('aria-valuemax', total);
    bar.setAttribute('aria-valuenow', complete);
    barInner.style.width = `${total ? Math.round((complete / total) * 100) : 0}%`;
    appendTo(clear(listing), s.documents.map((d) => row(s, d)));
    return pending > 0;
  }

  async function load() {
    clearTimeout(timer);
    try {
      const s = await api.batch(batch.id);
      if (!context.current()) return;
      if (draw(s)) timer = setTimeout(load, INTERVAL_MS);
    } catch (error) {
      if (!context.current()) return;
      clear(message).append(hint('error', h('strong', {}, error.message)));
      if (error.status !== 404) timer = setTimeout(load, INTERVAL_MS * 2);
    }
  }

  container.append(h('div', { class: 'page medium dense' },
    h('div', { class: 'titleblock' }, backLink('#/', t('general.to_overview')), h('h1', {}, t('import.heading')), subtitle),
    message,
    h('section', { class: 'card stack-v', 'aria-label': t('import.progress'), style: 'gap: 10px' },
      h('div', { class: 'line', style: 'justify-content: space-between; align-items: baseline; gap: 8px' }, headerText, headerHint),
      bar),
    h('section', { class: 'card', 'aria-label': t('import.documents'), style: 'padding: 4px 24px' }, listing),
    h('div', { class: 'line' },
      h('a', { class: 'button', style: 'padding: 0 18px', href: '#/' }, t('general.to_overview')),
      batch.tag_mode === 'manual' && config.paperless_gpt_url
        ? h('a', { class: 'button', style: 'padding: 0 18px', href: config.paperless_gpt_url, target: '_blank', rel: 'noopener' }, t('import.gpt'), icon('external'))
        : null)));

  if (draw(batch)) timer = setTimeout(load, INTERVAL_MS);
  return () => clearTimeout(timer);
}

export async function showImport(container, context, batch) {
  return batch.status === 'review' ? beforeStart(container, context, batch) : afterStart(container, context, batch);
}
