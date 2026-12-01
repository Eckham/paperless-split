// Small DOM helpers. All texts go through text nodes, never through innerHTML: batch names and AI texts are
// foreign input and must not become HTML.

import { locale, t } from './i18n.js';

const SVG_NS = 'http://www.w3.org/2000/svg';

/** h('div', { class: 'x', onclick: fn }, 'Text', child) creates an element. null/false as a child is skipped. */
export function h(tag, attrs = {}, ...children) {
  const el = document.createElement(tag);
  for (const [name, value] of Object.entries(attrs || {})) {
    if (value === null || value === undefined || value === false) continue;
    if (name.startsWith('on') && typeof value === 'function') el.addEventListener(name.slice(2), value);
    else if (name === 'class') el.className = value;
    else if (name === 'value') el.value = value;
    else if (value === true) el.setAttribute(name, '');
    else el.setAttribute(name, String(value));
  }
  appendChildren(el, children);
  return el;
}

/** Appends children like h(): lists are flattened, null/false skipped (unlike Element.append). */
export function appendTo(el, ...children) {
  appendChildren(el, children);
  return el;
}

function appendChildren(el, children) {
  for (const child of children.flat(Infinity)) {
    if (child === null || child === undefined || child === false) continue;
    el.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
}

// Fixed paths from the design (line icons, no emojis)
const ICONS = {
  plus: ['M9 3v12M3 9h12', 18],
  prev: ['M10 3L5 8l5 5', 16],
  external: ['M6 3H3v10h10v-3M9 3h4v4M13 3L7 9', 16],
  tick: ['M3 8.5l3.2 3.2L13 4.5', 16],
  cross: ['M4 4l8 8M12 4l-8 8', 16],
  running: ['M8 2a6 6 0 1 0 6 6', 16],
  arrow: ['M2 8h10M9 4.5L12.5 8 9 11.5', 16],
  attention: ['M10 2.5a7.5 7.5 0 1 0 0 15 7.5 7.5 0 0 0 0-15zM10 6v5M10 14v.2', 20],
  info: ['M9 2a7 7 0 1 0 0 14A7 7 0 0 0 9 2zM9 8v4.5M9 5.5v.2', 18],
  undo: ['M5 3L2 6l3 3M2 6h7a4 4 0 0 1 0 8H6', 16],
  redo: ['M11 3l3 3-3 3M14 6H7a4 4 0 0 0 0 8h3', 16],
  scissors: ['M5 2.5a2.5 2.5 0 1 0 0 5 2.5 2.5 0 0 0 0-5zM5 12.5a2.5 2.5 0 1 0 0 5 2.5 2.5 0 0 0 0-5zM7 6.5L17 15M7 13.5L17 5', 20],
  upload: ['M14 19V6M9 11l5-5 5 5M5 22h18', 28],
  trash: ['M3 5h12M7 5V3h4v2M5 5l.7 10h6.6L13 5M7.5 8v4.5M10.5 8v4.5', 18],
  scanner: ['M1.5 7h11M3 4.5V2.5h8v2M3 9.5v2h8v-2', 14],
  flip: ['M4 8a6 6 0 0 1 11-2.5M16 12a6 6 0 0 1-11 2.5M15 2v3.5h-3.5M5 18v-3.5h3.5', 20],
  warning: ['M10 3l8 14H2L10 3zM10 8v4M10 14.5v.2', 20],
  complete: ['M4 10.5l4 4L16.5 6', 20],
  exclamation: ['M8 3.5v5.5M8 12v.3', 16],
  large: ['M3 7V3h4M15 7V3h-4M3 11v4h4M15 11v4h-4', 18],
  crop: ['M5 1.5V13h11.5M1.5 5H13v11.5', 18],
  flatbed: ['M2.5 7h15v9h-15zM5 7V4.5h10V7M5.5 11.5h9', 20],
  pen: ['M11 2.5l2.5 2.5L5.5 13H3v-2.5zM9.5 4l2.5 2.5', 16],
  inbox: ['M10 3v9M6.5 8.5L10 12l3.5-3.5M3.5 13v3.5h13V13', 20],
  sorting: ['M5 13V3M2.5 5.5L5 3l2.5 2.5M11 3v10M8.5 10.5L11 13l2.5-2.5', 16],
  range: ['M5 2.5H3.5v11H5M11 2.5h1.5v11H11M6.5 6h3M6.5 8h3M6.5 10h3', 16],
  wide: ['M2 8h12M5 5L2 8l3 3M11 5l3 3-3 3', 16],
  divide: ['M2.5 3h3a1 1 0 0 1 1 1v8a1 1 0 0 1-1 1h-3a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1zM10.5 3h3a1 1 0 0 1 1 1v8a1 1 0 0 1-1 1h-3a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1z', 16],
};

export function icon(name, { size, label, cssClass } = {}) {
  const [path, field] = ICONS[name];
  const svg = document.createElementNS(SVG_NS, 'svg');
  const px = size || field;
  const attrs = {
    width: px, height: px, viewBox: `0 0 ${field} ${field}`, fill: 'none', stroke: 'currentColor',
    'stroke-width': field >= 26 ? 2 : 1.8, 'stroke-linecap': 'round', 'stroke-linejoin': 'round',
  };
  for (const [k, v] of Object.entries(attrs)) svg.setAttribute(k, v);
  if (label) { svg.setAttribute('role', 'img'); svg.setAttribute('aria-label', label); } else svg.setAttribute('aria-hidden', 'true');
  if (cssClass) svg.setAttribute('class', cssClass);
  const p = document.createElementNS(SVG_NS, 'path');
  p.setAttribute('d', path);
  svg.append(p);
  return svg;
}

export function clear(el) {
  el.replaceChildren();
  return el;
}

// Formats follow the language of the interface (i18n.js); created once per locale
const DATE_FORMATS = {
  date: { day: '2-digit', month: '2-digit', year: 'numeric', hour: '2-digit', minute: '2-digit' },
  day: { day: '2-digit', month: '2-digit', year: 'numeric' },
  month: { month: 'long', year: 'numeric' },
};
const formats = new Map();

function dateFormat(kind) {
  const key = `${locale()}|${kind}`;
  if (!formats.has(key)) formats.set(key, new Intl.DateTimeFormat(locale(), DATE_FORMATS[kind]));
  return formats.get(key);
}

export const fmt = {
  date: (iso) => (iso ? dateFormat('date').format(new Date(iso)) : ''),
  day: (iso) => (iso ? dateFormat('day').format(new Date(iso)) : ''),
  month: (yyyymm) => dateFormat('month').format(new Date(`${yyyymm}-01T00:00:00`)),
  /** Number in the format of the language (thousands separator, decimal mark). */
  num: (value, options) => (value || 0).toLocaleString(locale(), options),
  usd: (value) => t('fmt.usd', { amount: fmt.num(value, { minimumFractionDigits: 2, maximumFractionDigits: 2 }) }),
  pages: (n) => t('quantity.pages', { n }),
  documents: (n) => t('quantity.documents', { n }),
  mb: (bytes) => `${fmt.num(Math.round((bytes || 0) / (1024 * 1024)))} MB`,
  degrees: (angle) => `${fmt.num(Math.abs(angle || 0), { minimumFractionDigits: 1, maximumFractionDigits: 1 })}°`,
  percent: (ratio) => t('fmt.percent', { value: fmt.num((ratio || 0) * 100, { maximumFractionDigits: 2 }) }),
};

export function statusBadge(kind, text, iconName) {
  return h('span', { class: `status-badge ${kind}` }, iconName ? icon(iconName, { size: 14, cssClass: iconName === 'running' ? 'spinning' : '' }) : null, text);
}

const HINT_ICON = { error: 'attention', pending: 'warning', good: 'complete', flip: 'flip', flatbed: 'flatbed', inbox: 'inbox', warn: 'attention', sorted: 'sorting', range: 'range', divided: 'divide' };
const HINT_ROLE = { error: 'alert', pending: 'alert', good: 'status', inbox: 'status', sorted: 'status', range: 'status', divided: 'status' };

/** Hint box. Kinds: quiet, warn, error, pending (a problem, work continues), good, flip and flatbed (a request),
 * inbox (a file from the document scanner is arriving), sorted (the AI sort has changed the batch),
 * range (a range is marked in the review), divided (the batch has just been divided). */
export function hint(kind, ...content) {
  return h('div', { class: `hint ${kind}`, role: HINT_ROLE[kind] || null }, icon(HINT_ICON[kind] || 'info'), h('div', { class: 'stack-v' }, content));
}

export function backLink(href, text) {
  return h('a', { class: 'prev', href }, icon('prev'), text);
}
