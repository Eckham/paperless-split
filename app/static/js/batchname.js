// Batch name with a pen: a click opens the name field. Shared by the overview, the processing view and the review.

import { api } from './api.js';
import { h, icon } from './dom.js';
import { NAME_MAX, cleanName, renamable } from './inboxmodel.js';
import { t } from './i18n.js';

let counter = 0;

/**
 * Name of a batch as a heading (level 'h1' or 'h2') with a pen for renaming.
 * The name is kept up to date in `batch.name`. onOpen/onClose report whether the name field is open
 * (the overview does not redraw during that time); onName reports the saved name.
 */
export function batchName(batch, { level = 'h1', onOpen, onClose, onName } = {}) {
  const wrapper = h('div', { class: 'batchname' });

  function showName(focused = false) {
    const pen = renamable(batch.status)
      ? h('button', { type: 'button', class: 'pen', 'aria-label': t('name.rename_name', { name: batch.name }), title: t('name.rename'), onclick: openUp }, icon('pen', { size: level === 'h1' ? 18 : 16 }))
      : null;
    wrapper.replaceChildren(h('div', { class: 'namerow' }, h(level, {}, batch.name), pen));
    if (focused && pen) pen.focus();
  }

  function closeIt() {
    showName(true);
    if (onClose) onClose();
  }

  function openUp() {
    const id = `batchname-${++counter}`;
    const field = h('input', { id, class: 'input', type: 'text', value: batch.name, maxlength: NAME_MAX, autocomplete: 'off' });
    const message = h('span', { class: 'errortext small', role: 'alert' });
    const save = h('button', { type: 'submit', class: 'button primary' }, t('general.save'));

    async function send(e) {
      e.preventDefault();
      const name = cleanName(field.value);
      if (!name) { message.textContent = t('name.missing'); field.focus(); return; }
      if (name === batch.name) { closeIt(); return; }
      save.disabled = true;
      try {
        const reply = await api.rename(batch.id, name);
        batch.name = reply.name;
        if (onName) onName(batch.name);
        closeIt();
      } catch (error) {
        save.disabled = false;
        message.textContent = error.message;
      }
    }

    field.addEventListener('keydown', (e) => {
      if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); closeIt(); }
    });
    wrapper.replaceChildren(h('form', { class: `namefield${level === 'h1' ? ' card' : ''}`, onsubmit: send },
      h('label', { for: id }, t('name.label')),
      h('div', { class: 'line' }, field, save, h('button', { type: 'button', class: 'button', onclick: closeIt }, t('general.cancel'))),
      h('span', { class: 'muted small' }, t(level === 'h1' ? 'name.help_long' : 'name.help_short')),
      message));
    if (onOpen) onOpen();
    field.focus();
    field.select();
  }

  showName();
  return wrapper;
}
