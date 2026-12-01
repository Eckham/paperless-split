// Large view of a page as a dialog, with cropping. The scan view and the review use it and put their own buttons
// into the footer. The dialog lives outside the areas that are replaced when redrawing and is only updated.

import { h, icon } from './dom.js';
import { t } from './i18n.js';
import { START, clipShape, isWhole, local, frameStyle, drag, toSave } from './cropmodel.js';

const HANDLES = ['nw', 'n', 'ne', 'w', 'e', 'sw', 's', 'se'];

/**
 * shortcutsText: hint below the image.
 * cropping (optional): { save(crop | null), detect() → crop | null }, both may be asynchronous.
 * With cropping there is the button "Crop" (cropButton), which the view puts into its footer.
 */
export function buildLightbox(shortcutsText, cropping = null) {
  const title = h('strong', {});
  const image = h('img', { alt: '', draggable: 'false' });
  const frame = h('div', { class: 'cropframe', hidden: true, 'aria-label': t('lightbox.frame') },
    HANDLES.map((handle) => h('span', { class: `handle ${handle}`, 'data-handle': handle })));
  // Image and frame rotate together: that way the frame is in the right place on a rotated page too
  const holder = h('div', { class: 'holder' }, image, frame);
  const stage = h('div', { class: 'stage' }, holder);
  const footer = h('div', { class: 'footerrow' });
  const shortcuts = h('p', { class: 'muted tiny keyhint' }, shortcutsText);
  const cropMessage = h('span', { class: 'small', role: 'status' });
  const cropButton = h('button', { type: 'button', class: 'button', onclick: () => startCrop() }, icon('crop', { size: 18 }), h('span', {}, t('lightbox.crop')));
  const cropFooter = h('div', { class: 'footerrow', hidden: true },
    h('button', { type: 'button', class: 'button primary', style: 'padding: 0 14px', onclick: () => save(toSave(crop)) }, t('lightbox.apply')),
    h('button', { type: 'button', class: 'button', onclick: detect }, t('lightbox.detect')),
    h('button', { type: 'button', class: 'button', onclick: () => save(null) }, t('lightbox.remove_crop')),
    h('button', { type: 'button', class: 'button', onclick: () => endCrop() }, t('general.cancel')),
    cropMessage);
  const dialog = h('dialog', { class: 'lightbox', 'aria-label': t('lightbox.title') },
    h('div', { class: 'headerrow' }, title,
      h('button', { type: 'button', class: 'button icon', 'aria-label': t('general.close'), title: t('general.close_esc'), onclick: () => dialog.close() }, icon('cross'))),
    stage, footer, cropFooter, shortcuts);

  let turn = 0;
  let saved = null; // crop of the page shown
  let crop = null; // frame while cropping
  let dragState = null; // drag in progress: { handle, start, dot }

  const inCrop = () => !frame.hidden;

  // A page rotated sideways needs a lower stage: the rotation only changes the image, not the space it takes.
  // The height goes to CSS as a variable: in the wide view of the review the stage fills the dialog and
  // ignores it (app.css, body.wideview).
  function fit() {
    if (stage.classList.contains('landscape') && holder.offsetWidth) stage.style.setProperty('--landscape-height', `${holder.offsetWidth + 34}px`);
    else stage.style.removeProperty('--landscape-height');
  }

  function drawCrop() {
    // While cropping the whole page is visible, otherwise only the cutout
    image.style.clipPath = inCrop() ? '' : clipShape(saved);
    if (inCrop()) Object.assign(frame.style, frameStyle(crop));
    cropButton.lastChild.textContent = isWhole(saved) ? t('lightbox.crop') : t('lightbox.change_crop');
  }

  function startCrop() {
    crop = isWhole(saved) ? START : saved;
    frame.hidden = false;
    footer.hidden = true;
    cropFooter.hidden = false;
    cropMessage.textContent = '';
    shortcuts.textContent = t('lightbox.hint');
    drawCrop();
  }

  function endCrop() {
    dragState = null;
    frame.hidden = true;
    footer.hidden = false;
    cropFooter.hidden = true;
    shortcuts.textContent = shortcutsText;
    drawCrop();
  }

  async function save(value) {
    cropMessage.textContent = '';
    try {
      await cropping.save(value);
      saved = value;
      endCrop();
    } catch (error) {
      cropMessage.textContent = error.message || t('lightbox.save_error');
    }
  }

  async function detect() {
    cropMessage.textContent = t('lightbox.detecting');
    try {
      const suggestion = await cropping.detect();
      if (!inCrop()) return;
      if (suggestion) {
        crop = suggestion;
        cropMessage.textContent = '';
        drawCrop();
      } else {
        cropMessage.textContent = t('lightbox.no_margin');
      }
    } catch (error) {
      cropMessage.textContent = error.message || t('lightbox.detect_error');
    }
  }

  // --- Dragging the frame (mouse, finger, pen) ---
  const dot = (e) => local(e.clientX, e.clientY, holder.getBoundingClientRect(), turn);
  frame.addEventListener('pointerdown', (e) => {
    dragState = { handle: e.target.dataset.handle || 'middle', start: crop, dot: dot(e) };
    frame.setPointerCapture(e.pointerId);
    e.preventDefault();
  });
  frame.addEventListener('pointermove', (e) => {
    if (!dragState) return;
    const now = dot(e);
    crop = drag(dragState.start, dragState.handle, now[0] - dragState.dot[0], now[1] - dragState.dot[1]);
    drawCrop();
  });
  for (const end of ['pointerup', 'pointercancel']) frame.addEventListener(end, () => { dragState = null; });

  image.addEventListener('load', fit);
  dialog.addEventListener('click', (e) => { if (e.target === dialog && !inCrop()) dialog.close(); }); // click next to it
  // Esc first only leaves cropping
  dialog.addEventListener('cancel', (e) => { if (inCrop()) { e.preventDefault(); endCrop(); } });
  dialog.addEventListener('close', () => {
    if (inCrop()) endCrop();
    delete image.dataset.source;
    image.removeAttribute('src');
  });

  return {
    dialog,
    footer,
    cropButton,
    inCrop,
    endCrop: () => { if (inCrop()) endCrop(); },
    pending: () => dialog.open,
    closeIt: () => { if (dialog.open) dialog.close(); },
    /** Shows a page. The source only changes when it differs: otherwise the image would be reloaded on every
     *  redraw. turn in degrees clockwise, faint for pages marked for deletion, crop is the saved crop of the
     *  page, filter a CSS filter for the image (raised contrast). */
    show({ titleText, source, turn: degrees = 0, faint = false, crop: cropOfPage = null, filter = '' }) {
      title.textContent = titleText;
      image.alt = titleText;
      image.classList.toggle('removed', faint);
      image.style.filter = filter;
      turn = degrees;
      holder.className = `holder${degrees ? ` rotated-${degrees}` : ''}`;
      stage.classList.toggle('landscape', degrees === 90 || degrees === 270);
      if (image.dataset.source !== source) {
        // A different page: a crop that was started no longer belongs to it
        if (inCrop()) endCrop();
        image.dataset.source = source;
        image.src = source;
      }
      saved = cropOfPage;
      drawCrop();
      if (!dialog.open) dialog.showModal();
      fit();
    },
  };
}
