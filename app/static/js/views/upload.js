// View 2: create a new batch, from the scanner or from uploaded PDF files.

import { api } from '../api.js';
import { appendTo, h, hint, clear, icon, backLink } from '../dom.js';
import { feederText, deviceBadge } from '../scanner.js';
import { t } from '../i18n.js';
import { target } from '../aimodel.js';

const SCANNER_INTERVAL_MS = 5000;

function dropzone(title, help, name, several) {
  const chosen = h('span', { class: 'muted small' }, help);
  const field = h('input', {
    type: 'file', name, accept: 'application/pdf,.pdf', multiple: several,
    onchange: () => showSelection(),
  });
  const zone = h('label', { class: 'dropzone' }, icon('upload'), h('strong', {}, title), chosen, field);

  function showSelection() {
    const names = [...field.files].map((f) => f.name);
    chosen.textContent = names.length ? names.join(', ') : help;
  }
  // Files can also be dragged onto the area
  zone.addEventListener('dragover', (e) => { e.preventDefault(); zone.classList.add('droptarget'); });
  zone.addEventListener('dragleave', () => zone.classList.remove('droptarget'));
  zone.addEventListener('drop', (e) => {
    e.preventDefault();
    zone.classList.remove('droptarget');
    const pdfs = [...e.dataTransfer.files].filter((f) => f.name.toLowerCase().endsWith('.pdf'));
    if (!pdfs.length) return;
    const carry = new DataTransfer();
    for (const file of several ? pdfs : pdfs.slice(0, 1)) carry.items.add(file);
    field.files = carry.files;
    showSelection();
  });
  return { zone, field };
}

function choice(input, title, text) {
  return h('label', { class: 'choice' }, input, h('span', {}, h('strong', {}, title), h('span', { class: 'muted small' }, text)));
}

export async function showUpload(container, context) {
  const config = context.config;
  const withScanner = config.scanner;
  const message = h('div', {});
  const name = h('input', { id: 'batchname', class: 'input limited', type: 'text', maxlength: 120, placeholder: t('upload.name_example'), autocomplete: 'off' });
  const sourceScanner = h('input', { type: 'radio', name: 'source', value: 'scanner', checked: withScanner });
  const sourceUpload = h('input', { type: 'radio', name: 'source', value: 'upload', checked: !withScanner });
  const modeTwoPass = h('input', { type: 'radio', name: 'mode', value: 'two_pass', checked: true });
  const modeSingle = h('input', { type: 'radio', name: 'mode', value: 'single' });
  const back_reversed = h('input', { type: 'checkbox', checked: true });
  const front = dropzone(t('upload.front'), t('upload.no_file'), 'front', false);
  const back = dropzone(t('upload.back'), t('upload.no_file'), 'back', false);
  const several = dropzone(t('upload.files'), t('upload.files_help'), 'files', true);

  // --- Scanner: settings and state of the device ---
  const color = h('select', { id: 'color', class: 'input' },
    h('option', { value: 'color', selected: config.scan_color }, t('upload.color')),
    h('option', { value: 'gray', selected: !config.scan_color }, t('upload.gray')));
  const resolution = h('select', { id: 'resolution', class: 'input' },
    h('option', { value: '300', selected: config.scan_dpi === 300 }, t('upload.dpi_300')),
    h('option', { value: '200', selected: config.scan_dpi === 200 }, t('upload.dpi_200')));
  const deviceBox = h('div', {});
  const areaScanner = h('div', { class: 'stack-v', style: 'gap: 16px' },
    h('div', { class: 'fieldgrid' },
      h('div', { class: 'field' }, h('label', { for: 'color' }, t('upload.color')), color),
      h('div', { class: 'field' }, h('label', { for: 'resolution' }, t('upload.resolution')), resolution)),
    deviceBox);

  const areaTwoFiles = h('div', { class: 'choice-grid' }, front.zone, back.zone);
  const areaOneFile = h('div', {}, several.zone);
  const areaReversed = h('label', { class: 'tick' }, back_reversed, h('span', {},
    h('strong', { style: 'font-weight: 500' }, t('upload.back_reversed')),
    h('span', { class: 'muted small' }, t('upload.reversed_help'))));

  const bar = h('div', {});
  const progress = h('div', { class: 'stack-v', hidden: true, style: 'gap: 6px' },
    h('div', { class: 'bar', role: 'progressbar', 'aria-label': t('upload.upload'), 'aria-valuemin': 0, 'aria-valuemax': 100 }, bar),
    h('span', { class: 'muted small' }, t('upload.uploading')));
  const submit = h('button', { type: 'submit', class: 'button primary' });
  const guide = h('ol', { class: 'stack-v', style: 'padding-left: 22px; gap: 10px; color: var(--text-2)' });
  const limits = h('p', { class: 'muted small' });

  const fromScanner = () => sourceScanner.checked;
  let device = null;
  let timer = null;

  function showDevice() {
    clear(deviceBox);
    if (device && !device.reachable) {
      deviceBox.append(hint('error',
        h('strong', {}, t('upload.scanner_gone')),
        h('span', {}, t('upload.scanner_gone_text', { url: device.url }))));
      return;
    }
    const text = device ? t('upload.device', { model: device.model || t('upload.scanner'), feeder: feederText(device.feeder) }) : t('upload.being_checked');
    deviceBox.append(h('div', { class: 'framebox' }, deviceBadge(device), h('span', { class: 'small', style: 'color: var(--text-2)' }, text)));
  }

  async function checkDevice() {
    clearTimeout(timer);
    if (!withScanner || !context.current()) return;
    if (fromScanner()) {
      try {
        device = await api.scanner();
      } catch {
        device = null;
      }
      if (!context.current()) return;
      showDevice();
    }
    timer = setTimeout(checkDevice, SCANNER_INTERVAL_MS);
  }

  function showSelection() {
    const two_pass = modeTwoPass.checked;
    areaScanner.hidden = !fromScanner();
    areaTwoFiles.hidden = fromScanner() || !two_pass;
    areaOneFile.hidden = fromScanner() || two_pass;
    areaReversed.hidden = !two_pass;
    submit.textContent = fromScanner() ? t('upload.submit_scan') : t('upload.submit_upload');
    const sheet = (device && device.capacity) || 50;
    appendTo(clear(guide), fromScanner() ? [
      h('li', {}, t('upload.scan_step1', { n: sheet })),
      h('li', {}, t('upload.scan_step2')),
      two_pass ? h('li', {}, t('upload.scan_step3')) : null,
      h('li', {}, two_pass ? t('upload.scan_step4_two_pass') : t('upload.scan_step4_single')),
    ] : [
      h('li', {}, t('upload.pdf_step1')),
      h('li', {}, t('upload.pdf_step2')),
      h('li', {}, t('upload.pdf_step3')),
      h('li', {}, t('upload.pdf_step4')),
    ]);
    limits.textContent = fromScanner()
      ? t('upload.limits_scan', { pages: config.max_pages })
      : t('upload.limits_upload', { pages: config.max_pages, mb: config.max_upload_mb });
    if (fromScanner()) showDevice();
  }
  for (const input of [sourceScanner, sourceUpload, modeTwoPass, modeSingle]) input.addEventListener('change', showSelection);
  sourceScanner.addEventListener('change', checkDevice);

  function showError(title, text) {
    clear(message).append(hint('error', h('strong', {}, title), text ? h('span', {}, text) : null));
    message.scrollIntoView({ block: 'nearest' });
  }

  async function createScan(batchName) {
    submit.disabled = true;
    try {
      const batch = await api.createScan({
        name: batchName,
        mode: modeTwoPass.checked ? 'two_pass' : 'single',
        back_reversed: back_reversed.checked,
        color: color.value === 'color',
        dpi: Number(resolution.value),
      });
      location.hash = `#/batches/${batch.id}`;
    } catch (error) {
      showError(t('upload.create_error'), error.message);
      submit.disabled = false;
    }
  }

  async function uploadFiles(batchName) {
    const formEl = new FormData();
    formEl.append('name', batchName);
    if (modeTwoPass.checked) {
      if (!front.field.files.length || !back.field.files.length) { showError(t('upload.two_files')); return; }
      formEl.append('mode', 'two_pass');
      formEl.append('back_reversed', back_reversed.checked ? 'true' : 'false');
      formEl.append('front', front.field.files[0]);
      formEl.append('back', back.field.files[0]);
    } else {
      if (!several.field.files.length) { showError(t('upload.one_file')); return; }
      formEl.append('mode', 'single');
      for (const file of several.field.files) formEl.append('files', file);
    }
    submit.disabled = true;
    progress.hidden = false;
    try {
      const batch = await api.uploadFiles(formEl, (ratio) => { bar.style.width = `${Math.round(ratio * 100)}%`; });
      location.hash = `#/batches/${batch.id}`;
    } catch (error) {
      // The server's message comes in the interface language; it starts with the page count of the front sides
      const mismatch = error.message.startsWith(t('upload.mismatch_start'));
      showError(mismatch ? t('upload.mismatch') : t('upload.upload_failed'), error.message);
      submit.disabled = false;
      progress.hidden = true;
      bar.style.width = '0';
    }
  }

  function send(event) {
    event.preventDefault();
    clear(message);
    const batchName = name.value.trim();
    if (!batchName) { showError(t('name.missing')); name.focus(); return; }
    if (fromScanner()) createScan(batchName);
    else uploadFiles(batchName);
  }

  container.append(h('div', { class: 'page' },
    h('div', { class: 'titleblock' },
      backLink('#/', t('general.to_overview')),
      h('h1', {}, t('batches.new_batch')),
      context.config.inbox
        ? h('p', { class: 'muted wide-limited' }, t('upload.inbox_hint'))
        : null),
    h('div', { class: 'two-columns' },
      h('form', { class: 'card primary stack-v', style: 'gap: 24px; padding: 24px', onsubmit: send, novalidate: true },
        message,
        h('div', { class: 'field' },
          h('label', { for: 'batchname' }, t('name.label')),
          name,
          h('span', { class: 'muted small' }, config.note_enabled
            ? t('upload.name_note')
            : t('upload.name_without_note'))),
        withScanner ? h('fieldset', {},
          h('legend', {}, t('upload.source')),
          h('div', { class: 'choice-grid' },
            choice(sourceScanner, t('upload.from_scanner'), t('upload.from_scanner_text')),
            choice(sourceUpload, t('upload.pdf_upload'), t('upload.pdf_upload_text')))) : null,
        h('fieldset', {},
          h('legend', {}, t('upload.mode')),
          h('div', { class: 'choice-grid' },
            choice(modeTwoPass, t('upload.two_pass'), t('upload.two_pass_text')),
            choice(modeSingle, t('upload.single'), t('upload.single_text')))),
        areaScanner, areaTwoFiles, areaOneFile, areaReversed,
        hint('quiet', h('span', {}, t('upload.privacy', { target: target(config) }))),
        progress,
        h('div', { class: 'line' }, submit, h('a', { class: 'button', href: '#/', style: 'padding: 0 18px' }, t('general.cancel')))),
      h('aside', { class: 'card beside stack-v', style: 'padding: 24px' },
        h('h2', { style: 'font-size: 17px' }, t('upload.guide')),
        guide,
        limits))));
  showSelection();
  name.focus();
  checkDevice();
  return () => clearTimeout(timer);
}
