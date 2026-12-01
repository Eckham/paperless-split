// View 4: review. Set split points, rotate, delete and move pages, name documents; also have the AI sort
// a range or the whole batch, and divide the batch.
// The state lives here in the browser (list of pages, see reviewmodel.js) and is saved shortly after every
// change. Undo and redo work on earlier lists.

import { api } from '../api.js';
import * as rangemodel from '../rangemodel.js';
import * as widemodel from '../widemodel.js';
import { fmt, appendTo, h, hint, clear, statusBadge, icon, backLink } from '../dom.js';
import { buildLightbox } from '../lightbox.js';
import { buildFilter, filterValue } from '../contrastfilter.js';
import * as contrast from '../contrastmodel.js';
import * as model from '../reviewmodel.js';
import { clipShape } from '../cropmodel.js';
import * as sort from '../sortmodel.js';
import { t } from '../i18n.js';
import { batchName } from '../batchname.js';

const SAVE_DELAY_MS = 700;
const AI_BADGE = { high: 'good', medium: 'warn', low: 'error' };

// The last division, until the review of the divided batch has reported it once:
// { batchId, newId, title, text }. Survives reloading the view, not reloading the page.
let lastDivision = null;

function rotationClass(page) {
  return page.rotation ? `rotate-${page.rotation}` : '';
}

/** Thumbnail and preview show only the cutout of a cropped page, and faint pages with
 *  raised contrast (filters from contrastfilter.js). */
function imageStyle(page) {
  const path = clipShape(page.crop);
  const filter = filterValue(page);
  return [path ? `clip-path: ${path}` : '', filter ? `filter: ${filter}` : ''].filter(Boolean).join('; ') || null;
}

// Reasons for deletion as the server and reviewmodel.js store them → keys in the catalogue
const REMOVED_REASON = { blank: 'blank_page', separator: 'separator_sheet', manual: 'by_hand' };

function removedText(page) {
  if (!page.removed_reason) return t('review.being_deleted');
  const key = REMOVED_REASON[page.removed_reason];
  return t('review.being_deleted_reason', { reason: key ? t(`review.removed_reason.${key}`) : page.removed_reason });
}

/** "AI confidence: high" in the interface language (the server stores high, medium, low). */
function confidence(value) {
  return t('review.ai_confidence', { value: t(`review.confidence.${value}`) });
}

export async function showReview(container, context, batch) {
  const id = batch.id;
  const suggestion = batch.suggestion && batch.suggestion.length ? model.normalize(batch.suggestion) : null;
  let pages = model.normalize(batch.pages);
  let past = [];
  let future = [];
  let choice = pages.length ? pages[0].id : null;
  let onlyUncertain = false;
  let dragged = null;
  let page_range = null; // marked range { from_page, to_page } (page numbers) for "Sort range (AI)", see rangemodel.js
  let titleOpen = false; // a title is being typed: only one undo step per field
  const storage = () => window.localStorage;
  let wide = widemodel.read(storage); // wide view: applies to all batches, the browser remembers it

  // --- Saving ---
  let saveTimer = null;
  let unsaved = false;
  let saveChain = Promise.resolve();
  let saveError = '';
  const savestate = h('span', { class: 'savestate', 'aria-live': 'polite' }, t('review.saved'));

  function showSaveState(text, error = false) {
    savestate.textContent = text;
    savestate.classList.toggle('error', error);
  }

  function save() {
    clearTimeout(saveTimer);
    if (!unsaved) return saveChain;
    unsaved = false;
    const data = model.toInput(pages);
    showSaveState(t('review.saving'));
    saveChain = saveChain.then(() => api.saveReview(id, data)).then(
      () => { saveError = ''; if (!unsaved) showSaveState(t('review.saved')); },
      (error) => { saveError = error.message; unsaved = true; showSaveState(t('review.not_saved', { error: error.message }), true); },
    );
    return saveChain;
  }

  function scheduleSave() {
    unsaved = true;
    showSaveState(t('review.unsaved'));
    clearTimeout(saveTimer);
    saveTimer = setTimeout(save, SAVE_DELAY_MS);
  }

  // --- Changing state ---
  function setValue(fresh) {
    if (fresh === pages) return;
    past.push(pages);
    future = [];
    pages = fresh;
    titleOpen = false;
    scheduleSave();
    draw();
  }

  function undo() {
    if (!past.length) return;
    future.unshift(pages);
    pages = past.pop();
    titleOpen = false;
    scheduleSave();
    draw();
  }

  function redo() {
    if (!future.length) return;
    past.push(pages);
    pages = future.shift();
    titleOpen = false;
    scheduleSave();
    draw();
  }

  function choose(pageId, { showLabel = false } = {}) {
    choice = pageId;
    draw();
    if (showLabel) {
      const button = documentsEl.querySelector(`[data-focus="sheet-${pageId}"]`);
      if (button) button.scrollIntoView({ block: 'nearest' });
    }
  }

  function setRange(fresh) {
    page_range = fresh;
    draw();
  }

  function chooseNeighbor(direction) {
    const i = pages.findIndex((s) => s.id === choice);
    const j = i + direction;
    if (j >= 0 && j < pages.length) choose(pages[j].id, { showLabel: true });
  }

  // --- Skeleton ---
  const summary = h('strong', {});
  const uncertainBadge = h('span', {});
  const buttonBack = h('button', { type: 'button', class: 'button', onclick: undo }, icon('undo'), t('review.undo'));
  const buttonBefore = h('button', { type: 'button', class: 'button', onclick: redo }, icon('redo'), t('review.redo'));
  const buttonFilter = h('button', { type: 'button', class: 'button', onclick: () => { onlyUncertain = !onlyUncertain; draw(); } }, t('review.only_uncertain'));
  // Only visible in wide windows (class wide-only, see app.css)
  const buttonWide = h('button', { type: 'button', class: 'button wide-only', title: t('review.toggle_wide'), onclick: () => setWide(!wide) },
    icon('wide'), t('review.wide'));
  const sortText = h('span', {}, t('sort.step.pages_running'));
  const buttonSort = h('button', { type: 'button', class: 'button', onclick: () => sort_pages() }, icon('sorting'), sortText);
  const rangeEl = h('div', { hidden: true });
  const buttonSuggestion = h('button', {
    type: 'button', class: 'button', disabled: !suggestion,
    title: suggestion ? null : t('review.no_suggestion'),
    onclick: () => { if (suggestion) setValue(suggestion); },
  }, t('review.reset_suggestion'));
  const message = h('div', {});
  const documentsEl = h('div', { class: 'documents' });
  const previewEl = h('aside', { class: 'preview', 'aria-label': t('review.preview') });

  // --- Large view: shows the selected page and follows the selection. Keys and buttons work as usual. ---
  const lightbox = buildLightbox(t('review.lightbox_keys'), {
    // The crop is part of the review state of the page: it is saved along with it and can be undone
    save: async (crop) => setValue(model.setCrop(pages, choice, crop)),
    detect: async () => {
      const page = pages.find((s) => s.id === choice);
      return (await api.pageContent(id, choice, model.imageKind(page, 'large') !== 'large')).crop;
    },
  });
  const lightboxButton = (text, action, cssClass = '') => h('button', { type: 'button', class: `button ${cssClass}`.trim(), onclick: action }, text);
  const lightboxPrev = lightboxButton(t('scanning.previous'), () => chooseNeighbor(-1));
  const lightboxNext = lightboxButton(t('scanning.next'), () => chooseNeighbor(1));
  const lightboxDelete = lightboxButton(t('review.page_delete'), () => setValue(model.toggleRemoved(pages, choice)));
  const lightboxSplit = lightboxButton(t('review.split_before_this'), () => setValue(model.cut(pages, choice)), 'dark');
  const lightboxDeskew = lightboxButton(t('review.deskew_off'), () => setValue(model.toggleDeskew(pages, choice)));
  const lightboxContrast = lightboxButton(t('review.contrast_name', { name: contrast.name('white') }), () => setValue(model.toggleContrast(pages, choice)));
  lightboxContrast.title = t('review.toggle_contrast');
  appendTo(lightbox.footer, lightboxPrev, lightboxNext,
    lightboxButton(t('review.rotate'), () => setValue(model.rotate(pages, choice))), lightboxDeskew, lightboxContrast, lightboxDelete, lightbox.cropButton, lightboxSplit);
  let lightboxOpen = false;
  lightbox.dialog.addEventListener('close', () => { lightboxOpen = false; });
  // The filters for faint pages sit next to the dialog: both survive redrawing
  container.append(lightbox.dialog, buildFilter(pages));

  function openLightbox() {
    if (choice === null) return;
    lightboxOpen = true;
    drawLightbox();
  }

  function drawLightbox() {
    if (!lightboxOpen) return;
    const i = pages.findIndex((s) => s.id === choice);
    if (i < 0) { lightbox.closeIt(); return; }
    const s = pages[i];
    lightboxPrev.disabled = i === 0;
    lightboxNext.disabled = i === pages.length - 1;
    lightboxDelete.textContent = s.removed ? t('review.restore') : t('review.page_delete');
    lightboxSplit.hidden = i === 0;
    lightboxSplit.textContent = s.doc_start ? t('review.split_removed') : t('review.split_before_this');
    lightboxDeskew.hidden = !s.skew;
    lightboxDeskew.textContent = model.isDeskewed(s) ? t('review.deskew_off') : t('review.deskew_degrees', { degrees: fmt.degrees(s.skew) });
    lightboxContrast.hidden = !s.faint;
    lightboxContrast.textContent = t('review.contrast_name', { name: contrast.name(contrast.kind(s)) });
    lightbox.show({
      titleText: `${t('review.lightbox_title', { page: s.id, position: i + 1, total: pages.length })}${s.removed ? ` · ${removedText(s)}` : ''}`,
      source: api.imageUrl(id, s.id, model.imageKind(s, 'large')),
      turn: s.rotation,
      faint: s.removed,
      crop: s.crop || null,
      filter: filterValue(s),
    });
  }

  async function reanalyze() {
    if (!confirm(t('review.restart_confirm'))) return;
    await save();
    if (saveError) return;
    try {
      await api.startAnalysis(id);
      context.reload();
    } catch (error) {
      clear(message).append(hint('error', h('strong', {}, error.message)));
    }
  }

  // --- AI sort: only at the push of a button. The batch goes into processing for it and comes back sorted. ---
  // If a range is marked, the AI sorts only its pages; everything else in the batch stays as it is.
  async function sort_pages() {
    const job = rangemodel.job(pages, page_range);
    if (job && !rangemodel.sortable(pages, page_range)) return;
    if (!confirm(job ? rangemodel.confirmation(pages, page_range) : sort.confirmation())) return;
    await save();
    if (saveError) return;
    try {
      await api.startSort(id, job);
      context.reload();
    } catch (error) {
      clear(message).append(hint('error', h('strong', {}, error.message)));
    }
  }

  async function undoSort() {
    if (!confirm(sort.confirmationUndo())) return;
    // Save what is still pending first: otherwise the late save would overwrite the restored state
    await save();
    if (saveError) return;
    try {
      await api.undoSort(id);
      context.reload();
    } catch (error) {
      clear(message).append(hint('error', h('strong', {}, error.message)));
    }
  }

  function sortHint() {
    const state = sort.hint(batch.sort);
    if (!state) return null;
    const box = hint(state.kind, h('strong', {}, state.title), h('span', {}, state.text));
    if (state.kind === 'sorted') {
      box.append(h('button', { type: 'button', class: 'button', onclick: undoSort }, t('review.sort_undo')));
    }
    return box;
  }

  // --- Dividing a batch: first the confirmation, then the server divides. This cannot be undone. ---
  const divideTitle = h('h2', {});
  const divideText = h('p', {});
  const divideKeeps = h('p', {});
  const divideWarning = h('p', { class: 'box warn' });
  const divideButton = h('button', { type: 'button', class: 'button dark' }, t('review.divide'));
  const divideCancel = h('button', { type: 'button', class: 'button', autofocus: true, onclick: () => divideDialog.close() }, t('general.cancel'));
  const divideDialog = h('dialog', { class: 'confirmation', 'aria-labelledby': 'teil-titel' },
    divideTitle, divideText, divideKeeps, divideWarning, h('div', { class: 'buttons' }, divideCancel, divideButton));
  divideTitle.id = 'teil-titel';
  container.append(divideDialog);

  async function askDivide(pageId) {
    if (divideDialog.open) return;
    await save();
    if (saveError) return;
    let preview;
    try {
      preview = await api.dividePreview(id, pageId);
    } catch (error) {
      clear(message).append(hint('error', h('strong', {}, error.message)));
      return;
    }
    if (!context.current()) return;
    const question = rangemodel.divideQuestion(pageId, preview, sort.isApplied(batch.sort));
    divideTitle.textContent = question.title;
    divideText.textContent = question.text;
    divideKeeps.textContent = question.kept;
    appendTo(clear(divideWarning), h('strong', {}, question.warning), question.warningExtra ? ` ${question.warningExtra}` : null);
    divideButton.onclick = () => parts(pageId, preview);
    divideDialog.showModal();
    divideCancel.focus(); // the Enter key cancels, dividing only happens with the button
  }

  async function parts(pageId, preview) {
    divideDialog.close();
    // What has been changed since the confirmation opened belongs in both batches
    await save();
    if (saveError) return;
    try {
      const reply = await api.divideBatch(id, pageId);
      lastDivision = { batchId: id, newId: reply.doc_start.id, ...rangemodel.divideHint(pageId, { ...preview, name: reply.doc_start.name }) };
      context.reload();
    } catch (error) {
      clear(message).append(hint('error', h('strong', {}, error.message)));
    }
  }

  function divideHint() {
    if (!lastDivision || lastDivision.batchId !== id) return null;
    const division = lastDivision;
    lastDivision = null; // report once: after that the new batch is in the overview
    const box = hint('divided', h('strong', {}, division.title), h('span', {}, division.text));
    box.append(h('a', { class: 'button', href: `#/batches/${division.newId}` }, t('review.to_new')));
    return box;
  }

  async function toImport() {
    await save();
    if (saveError) return;
    location.hash = `#/batches/${id}/import`;
  }

  if (batch.ai.error) {
    message.append(hint('warn',
      h('strong', {}, t('review.ai_error')),
      h('span', {}, t('review.ai_error_text', { error: batch.ai.error }))));
  }

  const toolsEl = h('div', { class: 'tool' },
    h('div', { class: 'state' }, summary, uncertainBadge, savestate),
    h('div', { class: 'buttons' },
      buttonBack, buttonBefore, buttonFilter, buttonWide, buttonSuggestion,
      buttonSort,
      h('button', { type: 'button', class: 'button', onclick: reanalyze }, t('review.ai_restart')),
      h('button', { type: 'button', class: 'button primary', onclick: toImport }, t('review.to_import'))));

  // --- Wide view: the class sits on body because the page header becomes wide too; CSS does the layout ---
  function setWide(enabled) {
    wide = enabled;
    widemodel.remember(storage, enabled);
    document.body.classList.toggle('wideview', wide);
    drawTools();
    // The page should be fully visible right away: scroll until the toolbar touches the top
    const top = toolsEl.getBoundingClientRect().top;
    if (enabled && top > 0) window.scrollBy({ top: top });
  }
  document.body.classList.toggle('wideview', wide);

  const pageEl = h('div', { class: 'page dense' },
    h('div', { class: 'titleblock' },
      backLink('#/', t('general.to_overview')),
      batchName(batch, { onName: (name) => { document.title = `${name} – PaperlessSplit`; } }),
      h('p', { class: 'muted wide-limited' }, t('review.intro'))),
    message,
    toolsEl,
    divideHint(),
    sortHint(),
    rangeEl,
    h('div', { class: 'two-columns' }, documentsEl, previewEl),
    h('p', { class: 'shortcuts' },
      t('review.shortcuts.title'), h('kbd', {}, '←'), ' ', h('kbd', {}, '→'), t('review.shortcuts.change_page'), h('kbd', {}, 'T'), t('review.shortcuts.split'), h('kbd', {}, 'R'), t('review.shortcuts.rotate'),
      h('kbd', {}, 'G'), t('review.shortcuts.deskew'), h('kbd', {}, 'K'), t('review.shortcuts.contrast'), h('kbd', {}, t('review.shortcuts.del')), t('review.shortcuts.delete'), h('kbd', {}, 'V'), t('review.shortcuts.enlarge'),
      h('kbd', {}, t('review.shortcuts.ctrl')), '+', h('kbd', {}, 'Z'), t('review.shortcuts.undo'), h('kbd', {}, t('review.shortcuts.ctrl')), '+', h('kbd', {}, 'Y'), t('review.shortcuts.redo'),
      h('kbd', {}, t('review.shortcuts.shift_key')), t('review.shortcuts.mark_range'),
      h('span', { class: 'wide-only' }, ' · ', h('kbd', {}, 'B'), t('review.shortcuts.wide'))));
  container.append(pageEl);

  // The toolbar wraps in narrower windows and becomes taller. Preview and page height follow its real
  // height (--toolbar-height in app.css), otherwise the preview would lie underneath the bar.
  const toolbarObserver = new ResizeObserver(() => pageEl.style.setProperty('--toolbar-height', `${toolsEl.offsetHeight}px`));
  toolbarObserver.observe(toolsEl);

  // --- Drawing ---
  function drawTools() {
    const k = model.metrics(pages);
    summary.textContent = `${fmt.documents(k.documents)} · ${fmt.pages(k.pages)} · ${t('review.deleted', { n: k.deleted })}`;
    uncertainBadge.className = `status-badge ${k.uncertain ? 'warn' : 'good'}`;
    uncertainBadge.textContent = k.uncertain ? t('review.uncertain_count', { n: k.uncertain }) : t('review.no_uncertain');
    buttonBack.disabled = !past.length;
    buttonBefore.disabled = !future.length;
    buttonFilter.classList.toggle('pressed', onlyUncertain);
    buttonFilter.setAttribute('aria-pressed', String(onlyUncertain));
    buttonWide.classList.toggle('pressed', wide);
    buttonWide.setAttribute('aria-pressed', String(wide));
    // One sort button: with a marked range it applies to the range, otherwise to the whole batch
    const onlyRange = !!rangemodel.job(pages, page_range);
    sortText.textContent = onlyRange ? t('sort.step.range_running') : t('sort.step.pages_running');
    buttonSort.classList.toggle('accent', onlyRange);
    buttonSort.disabled = onlyRange && !rangemodel.sortable(pages, page_range);
    buttonSort.title = onlyRange
      ? t('review.sort_range_title')
      : t('review.sort_title');
  }

  function drawRange() {
    const state = rangemodel.hint(pages, page_range);
    clear(rangeEl);
    rangeEl.hidden = !state;
    if (!state) return;
    const box = hint('range', h('strong', {}, state.title), h('span', {}, state.text));
    box.append(h('button', { type: 'button', class: 'button', 'data-focus': 'range-off', onclick: () => setRange(null) }, t('review.clear_mark')));
    rangeEl.append(box);
  }

  function sheet(page, showDivider) {
    const uncertain = !page.removed && model.isUncertain(page);
    const remark = sort.pageRemark(batch.sort, page.id);
    const button = h('button', {
      type: 'button', class: `sheet${page.removed ? ' removed' : ''}${rangemodel.holds(pages, page_range, page.id) ? ' in-range' : ''}`,
      draggable: 'true', 'data-focus': `sheet-${page.id}`,
      'aria-pressed': String(page.id === choice), 'aria-label': t('review.in_preview', { page: page.id }),
      // Shift+click marks the range from the selected page to this one; the selection stays
      onclick: (e) => { if (e.shiftKey && choice !== null) setRange(rangemodel.between(pages, choice, page.id)); else choose(page.id); },
      ondragstart: (e) => {
        dragged = page.id;
        e.dataTransfer.effectAllowed = 'move';
        e.dataTransfer.setData('text/plain', String(page.id));
        button.classList.add('dragged');
        documentsEl.classList.add('dragging');
      },
      ondragend: () => { dragged = null; button.classList.remove('dragged'); documentsEl.classList.remove('dragging'); },
      ondragover: (e) => { if (dragged !== null && dragged !== page.id) { e.preventDefault(); button.classList.add('droptarget'); } },
      ondragleave: () => button.classList.remove('droptarget'),
      ondrop: (e) => {
        e.preventDefault();
        if (dragged === null || dragged === page.id) return;
        const source = dragged;
        dragged = null;
        documentsEl.classList.remove('dragging');
        choice = source;
        setValue(model.moveBefore(pages, source, page.id));
      },
    },
      h('span', { class: 'image' }, h('img', { src: api.imageUrl(id, page.id, model.imageKind(page, 'thumb')), alt: '', loading: 'lazy', draggable: 'false', class: rotationClass(page), style: imageStyle(page) })),
      h('span', { class: 'no' }, t('review.page', { page: page.id })),
      remark ? h('span', { class: 'sortbadge' }, remark.badge) : null,
      h('span', { class: 'below' }, page.removed ? removedText(page) : (page.crop ? t('review.cropped') : '')));

    const divider = showDivider ? h('button', {
      type: 'button', class: `divider${uncertain ? ' uncertain' : ''}`, 'data-focus': `divider-${page.id}`,
      'aria-label': t(uncertain ? 'review.split_before_page_uncertain' : 'review.split_before_page', { page: page.id }), title: t('review.split_before_page', { page: page.id }),
      onclick: () => setValue(model.cut(pages, page.id)),
    }, icon('scissors'), uncertain ? h('span', {}, t('review.uncertain')) : null) : null;
    return h('div', { class: 'sheet-slot' }, divider, button);
  }

  function docCard(group, n) {
    const first = group[0];
    const active = group.filter((s) => !s.removed).length;
    const empty = active === 0;
    const inside = group.slice(1).filter((s) => !s.removed && model.isUncertain(s));
    const hasAi = n > 0 && !!first.ai;
    const startUncertain = n > 0 && model.isUncertain(first);
    if (onlyUncertain && !startUncertain && !inside.length) return null;

    const deleted = group.length - active;
    const meta = empty ? t('review.none_left') : `${fmt.pages(active)}${deleted ? ` · ${t('review.deleted', { n: deleted })}` : ''}`;
    const fieldId = `bez-${first.id}`;
    const titleField = h('input', {
      id: fieldId, class: 'input', type: 'text', maxlength: 200, value: first.title || '', placeholder: t('review.title_placeholder'),
      'data-focus': `title-${first.id}`, autocomplete: 'off',
      oninput: () => {
        // Without redrawing, so that the field keeps the focus
        if (!titleOpen) { past.push(pages); future = []; titleOpen = true; }
        pages = model.setTitle(pages, first.id, titleField.value);
        scheduleSave();
        drawTools();
      },
      onblur: () => { titleOpen = false; },
    });
    const endZone = h('div', {
      class: 'end-zone',
      ondragover: (e) => { if (dragged !== null) { e.preventDefault(); endZone.classList.add('droptarget'); } },
      ondragleave: () => endZone.classList.remove('droptarget'),
      ondrop: (e) => {
        e.preventDefault();
        if (dragged === null) return;
        const source = dragged;
        dragged = null;
        documentsEl.classList.remove('dragging');
        choice = source;
        setValue(model.moveToEnd(pages, source, first.id));
      },
    }, t('review.to_end'));

    return h('section', { class: `doc${startUncertain || inside.length ? ' uncertain' : ''}${first.excluded || empty ? ' resting' : ''}`, 'aria-label': t('review.document', { n: n + 1 }) },
      h('div', { class: 'doc-head' },
        h('span', { class: 'label' }, t('review.document', { n: n + 1 })),
        h('label', { for: fieldId }, t('review.title')),
        titleField,
        h('span', { class: 'meta' }, meta),
        first.excluded ? statusBadge('quiet-strong', t('review.not_imported')) : null),
      hasAi ? h('div', { class: 'ai-row' },
        statusBadge(AI_BADGE[first.ai.confidence], confidence(first.ai.confidence)),
        h('span', { class: 'reason' }, t('review.split_before', { reason: first.ai.reason })),
        startUncertain ? h('button', { type: 'button', class: 'button', 'data-focus': `ok-${first.id}`, onclick: () => setValue(model.confirmHint(pages, first.id)) }, t('review.split_ok')) : null) : null,
      inside.map((s) => h('div', { class: 'ai-row inside' },
        h('span', { class: 'reason' }, t('review.ai_uncertain_before', { page: s.id, reason: s.ai.reason })),
        h('button', { type: 'button', class: 'button', 'data-focus': `ok-${s.id}`, onclick: () => setValue(model.confirmHint(pages, s.id)) }, t('review.belongs_together')),
        h('button', { type: 'button', class: 'button', 'data-focus': `here-${s.id}`, onclick: () => setValue(model.cut(pages, s.id)) }, t('review.split_here')))),
      h('div', { class: 'sheets' }, group.map((s, k) => sheet(s, k > 0)), endZone),
      h('div', { class: 'line', style: 'gap: 8px' },
        n > 0 ? h('button', { type: 'button', class: 'button', 'data-focus': `join-${first.id}`, onclick: () => setValue(model.cut(pages, first.id)) }, t('review.merge_previous')) : null,
        h('button', { type: 'button', class: 'button', 'data-focus': `exclude-${first.id}`, onclick: () => setValue(model.switchOff(pages, first.id)) }, first.excluded ? t('review.import_anyway') : t('review.do_not_import'))));
  }

  function drawDocuments() {
    const cards = model.groupPages(pages).map(docCard).filter(Boolean);
    clear(documentsEl);
    if (!cards.length) {
      documentsEl.append(h('p', { class: 'card' }, onlyUncertain
        ? t('review.no_more')
        : t('review.empty')));
    } else appendTo(documentsEl, cards);
  }

  function drawPreview() {
    clear(previewEl);
    const i = pages.findIndex((s) => s.id === choice);
    if (i < 0) return;
    const s = pages[i];
    const starts = i === 0 || s.doc_start;
    const remark = sort.pageRemark(batch.sort, s.id);
    const plainButton = (text, name, action) => h('button', { type: 'button', class: 'button', 'data-focus': `v-${name}`, onclick: action }, text);
    // Header row and stage stand on their own, everything else in one group: in the wide view it is the
    // column to the right of the page, otherwise CSS dissolves it (display: contents)
    appendTo(previewEl,
      h('div', { class: 'headerrow' }, h('h2', {}, t('review.page', { page: s.id })), h('span', { class: 'small', style: 'color: var(--text-2)' }, t('review.position', { position: i + 1, total: pages.length }))),
      h('button', { type: 'button', class: 'stage', 'aria-label': t('scanning.enlarge_page', { page: s.id }), title: t('review.enlarge_v'), onclick: openLightbox },
        h('img', { src: api.imageUrl(id, s.id, model.imageKind(s, 'large')), alt: '', class: `${rotationClass(s)}${s.removed ? ' removed' : ''}`, style: imageStyle(s) })));
    previewEl.append(h('div', { class: 'tools' },
      h('button', { type: 'button', class: 'button', 'data-focus': 'v-enlarge', onclick: openLightbox }, icon('large', { size: 18 }), t('scanning.enlarge')),
      s.removed ? h('p', { class: 'box quiet' }, removedText(s)) : null,
      i > 0 && s.ai ? h('p', { class: `box status-badge ${AI_BADGE[s.ai.confidence]}`, style: 'border-radius: 8px; white-space: normal; display: block; font-weight: 400' },
        h('strong', {}, confidence(s.ai.confidence)), h('br'), s.ai.reason) : null,
      remark ? h('p', { class: 'box sorted' }, h('strong', {}, remark.title), h('br'), remark.text) : null,
      h('div', { class: 'grid' },
        plainButton(t('review.previous_page'), 'prev', () => chooseNeighbor(-1)),
        plainButton(t('review.next_page'), 'next', () => chooseNeighbor(1)),
        plainButton(t('review.rotate'), 'rotate', () => setValue(model.rotate(pages, s.id))),
        plainButton(s.removed ? t('review.restore') : t('review.page_delete'), 'delete', () => setValue(model.toggleRemoved(pages, s.id))),
        plainButton(t('review.move_forward'), 'forward', () => setValue(model.movePage(pages, s.id, -1))),
        plainButton(t('review.move_back'), 'back', () => setValue(model.movePage(pages, s.id, 1)))),
      s.skew ? h('div', { class: 'deskew-row' },
        h('span', {}, model.isDeskewed(s) ? t('review.deskewed_by', { degrees: fmt.degrees(s.skew) }) : t('review.skew_detected', { degrees: fmt.degrees(s.skew) })),
        h('button', { type: 'button', class: 'button', 'data-focus': 'v-deskew', title: t('review.toggle_deskew'), onclick: () => setValue(model.toggleDeskew(pages, s.id)) },
          model.isDeskewed(s) ? t('review.deskew_off') : t('review.deskew'))) : null,
      s.faint ? h('div', { class: 'contrast-row' },
        h('span', {}, contrast.description(s)),
        h('div', { class: 'kinds', role: 'group', 'aria-label': t('review.contrast_page') },
          contrast.KINDS.map((kind) => h('button', {
            type: 'button', class: `button${contrast.kind(s) === kind ? ' pressed' : ''}`, 'aria-pressed': String(contrast.kind(s) === kind),
            'data-focus': `v-contrast-${kind}`, title: t('review.toggle_contrast'), onclick: () => setValue(model.setContrast(pages, s.id, kind)),
          }, contrast.name(kind))))) : null,
      i > 0 ? h('button', { type: 'button', class: 'button dark', 'data-focus': 'v-split', onclick: () => setValue(model.cut(pages, s.id)) },
        icon('scissors', { size: 18 }), starts ? t('review.split_removed') : t('review.split_before_this')) : null,
      h('div', { class: 'range-row' },
        h('span', {}, t('review.mark_range')),
        h('div', { class: 'grid' },
          plainButton(t('review.range_from'), 'range-from', () => setRange(rangemodel.fromPage(pages, page_range, s.id))),
          plainButton(t('review.range_to'), 'range-to', () => setRange(rangemodel.toPage(pages, page_range, s.id)))),
        i > 0 ? h('button', {
          type: 'button', class: 'button', 'data-focus': 'v-divide', title: t('review.divide_dialog_title'),
          onclick: () => askDivide(s.id),
        }, icon('divide', { size: 18 }), t('review.divide_here')) : null),
      s.dark_ratio !== null && s.dark_ratio !== undefined ? h('p', { class: 'muted tiny' }, t('review.dark_ratio', { value: fmt.percent(s.dark_ratio), threshold: fmt.percent(context.config.blank_threshold) })) : null));
  }

  function draw() {
    // The focus should survive redrawing (keyboard operation)
    const active = document.activeElement;
    const focused = active && container.contains(active) ? active.dataset.focus : null;
    drawTools();
    drawRange();
    drawDocuments();
    drawPreview();
    drawLightbox();
    if (focused) {
      const target = container.querySelector(`[data-focus="${focused}"]`);
      if (target) target.focus({ preventScroll: true });
    }
  }

  // --- Keyboard ---
  function keyName(e) {
    if (lightbox.inCrop()) return; // while cropping, page and selection stay as they are
    if (divideDialog.open) return; // the confirmation before dividing: keys change nothing about the pages behind it
    const target = e.target;
    const inField = target instanceof HTMLElement && (target.tagName === 'INPUT' || target.tagName === 'TEXTAREA' || target.isContentEditable);
    const ctrl = e.ctrlKey || e.metaKey;
    if (ctrl && !e.altKey && e.key.toLowerCase() === 'z' && !inField) { e.preventDefault(); if (e.shiftKey) redo(); else undo(); return; }
    if (ctrl && !e.altKey && e.key.toLowerCase() === 'y' && !inField) { e.preventDefault(); redo(); return; }
    if (inField || ctrl || e.altKey || choice === null) return;
    if (e.key === 'ArrowLeft') { e.preventDefault(); chooseNeighbor(-1); }
    else if (e.key === 'ArrowRight') { e.preventDefault(); chooseNeighbor(1); }
    else if (e.key === 't' || e.key === 'T') { e.preventDefault(); setValue(model.cut(pages, choice)); }
    else if (e.key === 'r' || e.key === 'R') { e.preventDefault(); setValue(model.rotate(pages, choice)); }
    else if (e.key === 'Delete') { e.preventDefault(); setValue(model.toggleRemoved(pages, choice)); }
    else if (e.key === 'g' || e.key === 'G') { e.preventDefault(); setValue(model.toggleDeskew(pages, choice)); }
    else if (e.key === 'k' || e.key === 'K') { e.preventDefault(); setValue(model.toggleContrast(pages, choice)); }
    else if (e.key === 'v' || e.key === 'V') { e.preventDefault(); openLightbox(); }
    else if ((e.key === 'b' || e.key === 'B') && widemodel.possible(window.innerWidth)) { e.preventDefault(); setWide(!wide); }
  }

  function beforeLeave(e) {
    if (unsaved) { save(); e.preventDefault(); }
  }

  document.addEventListener('keydown', keyName);
  window.addEventListener('beforeunload', beforeLeave);
  draw();

  return () => {
    lightbox.closeIt();
    if (divideDialog.open) divideDialog.close();
    toolbarObserver.disconnect();
    document.body.classList.remove('wideview'); // the other views stay narrow
    document.removeEventListener('keydown', keyName);
    window.removeEventListener('beforeunload', beforeLeave);
    // The next view (or the same one after a language switch) only loads the batch once this is saved
    return save();
  };
}
