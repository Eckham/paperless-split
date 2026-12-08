// Entry point: routes via the hash (#/, #/new, #/batches/<id>, #/batches/<id>/import, #/settings).
// Every view is a function (container, context, …) and optionally returns a cleanup function (timers, keys).
// If the cleanup function returns a promise (review: pending save), the switch waits for it.

import { ApiError, api } from './api.js';
import { showSettings } from './views/settings.js';
import { showUpload } from './views/upload.js';
import { showReview } from './views/review.js';
import { showScan } from './views/scan.js';
import { showBatchList } from './views/batches.js';
import { showImport } from './views/import.js';
import { showProcessing } from './views/processing.js';
import { h, hint, clear, backLink } from './dom.js';
import { languageList, loadLanguage, setGlobals, setLanguage, setLanguages, language, t } from './i18n.js';

const content = document.getElementById('content');
let run = 0;
let cleanup = null;
let config = null;

async function loadConfig() {
  if (!config) {
    config = await api.config();
    document.getElementById('paperless-link').href = config.paperless_public_url;
    setGlobals({ note_label: config.note_label });
  }
  return config;
}

function markNavigation(area) {
  for (const link of document.querySelectorAll('.mainnav a')) {
    if (link.dataset.nav === area) link.setAttribute('aria-current', 'page');
    else link.removeAttribute('aria-current');
  }
}

function showError(error) {
  const text = error instanceof ApiError ? error.message : t('general.view_error');
  if (!(error instanceof ApiError)) console.error(error);
  clear(content).append(
    h('div', { class: 'page narrow' }, backLink('#/', t('general.to_overview')), hint('error', h('strong', {}, text))),
  );
}

async function showOneBatch(context, id, subpage) {
  const batch = await api.batch(id);
  if (!context.current()) return null;
  document.title = `${batch.name} – PaperlessSplit`;
  if (batch.status === 'scan') return showScan(content, context, batch);
  if (batch.status === 'review') {
    return subpage === 'import' ? showImport(content, context, batch) : showReview(content, context, batch);
  }
  if (batch.status === 'importing' || batch.status === 'imported') return showImport(content, context, batch);
  return showProcessing(content, context, batch);
}

async function route() {
  const myRun = ++run;
  if (cleanup) {
    const old = cleanup;
    cleanup = null;
    try { await old(); } catch (error) { console.error(error); }
    if (myRun !== run) return; // already the next view by now
  }
  const parts = location.hash.replace(/^#\/?/, '').split('/').filter(Boolean);
  markNavigation(parts[0] === 'settings' ? 'settings' : 'batches');
  document.title = 'PaperlessSplit';
  clear(content);
  const context = { current: () => myRun === run, reload: route, config: null };
  try {
    context.config = await loadConfig();
    let complete = null;
    if (!parts.length) complete = await showBatchList(content, context);
    else if (parts[0] === 'new') complete = await showUpload(content, context);
    else if (parts[0] === 'settings') complete = await showSettings(content, context);
    else if (parts[0] === 'batches' && parts[1]) complete = await showOneBatch(context, parts[1], parts[2]);
    else throw new ApiError(t('general.page_missing'), 404);
    if (myRun === run) cleanup = complete;
    else if (complete) complete();
  } catch (error) {
    if (myRun === run) showError(error);
  }
}

/** Fixed texts of the page (index.html, data-t) and the switch in the header in the active language. */
function showLanguage() {
  document.documentElement.lang = language();
  for (const el of document.querySelectorAll('[data-t]')) el.textContent = t(el.dataset.t);
  for (const el of document.querySelectorAll('[data-t-aria-label]')) el.setAttribute('aria-label', t(el.dataset.tAriaLabel));
  for (const button of document.querySelectorAll('.langswitch button')) {
    button.setAttribute('aria-pressed', String(button.dataset.lang === language()));
  }
}

// A switch redraws the current view. What was not saved there yet is kept, because every change is with
// the server immediately; open inputs (name field, file selection) are lost.
async function switchLanguage(code) {
  if (code === language()) return;
  await loadLanguage(code);
  setLanguage(code);
  showLanguage();
  route();
}

/** The switch in the header: one button per language the server knows (locales/), none if there is only one. */
function buildSwitch() {
  const group = document.querySelector('.langswitch');
  const list = languageList();
  group.hidden = list.length < 2;
  clear(group).append(
    ...list.map((l) => h('button', {
      type: 'button', lang: l.code, title: l.name, 'aria-pressed': 'false', 'data-lang': l.code,
      onclick: () => switchLanguage(l.code),
    }, l.code.toUpperCase())),
  );
}

// Start: the languages come with the settings; without the server the interface stays English
async function start() {
  try {
    setLanguages((await loadConfig()).languages);
  } catch {
    setLanguages(null);
  }
  await loadLanguage(language());
  buildSwitch();
  showLanguage();
  window.addEventListener('hashchange', route);
  route();
}

start();
