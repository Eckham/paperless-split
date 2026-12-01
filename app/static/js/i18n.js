// Language of the interface: selection, texts and formats. Usable without a DOM (node --test): without a browser
// the default language applies.
//
// Texts are in locales/<language>.js per language, grouped by view, and are fetched with t('batches.title').
// Placeholders are written {name}. An entry with { one, other } is a plural: values.n picks the form by the
// rules of the language (Intl.PluralRules). Messages of the server arrive translated already (header X-Language,
// see api.js and app/messages.py). Always add new texts to every catalogue (tests/js/i18n.test.mjs).

import de from './locales/de.js';
import en from './locales/en.js';

export const CATALOGS = { de, en };
export const LANGUAGES = Object.keys(CATALOGS);
export const DEFAULT = 'en';
// Name of every language in itself, for the switch
export const NAMES = { de: 'Deutsch', en: 'English' };
const LOCALE = { de: 'de-DE', en: 'en-GB' };
const STORAGE = 'paperlesssplit.language';

/** The language at start: the remembered one, else the first known one from the browser's list, else the default. */
export function detect(remembered, preferred = []) {
  if (LANGUAGES.includes(remembered)) return remembered;
  for (const entry of preferred || []) {
    const short = String(entry || '').slice(0, 2).toLowerCase();
    if (LANGUAGES.includes(short)) return short;
  }
  return DEFAULT;
}

function initialLanguage() {
  if (typeof window === 'undefined') return DEFAULT;
  let remembered = null;
  try {
    remembered = window.localStorage.getItem(STORAGE);
  } catch {
    // Storage blocked (private window): then follow the browser
  }
  const nav = window.navigator || {};
  return detect(remembered, nav.languages && nav.languages.length ? nav.languages : [nav.language]);
}

let active = initialLanguage();
let rules = new Intl.PluralRules(LOCALE[active]);

export function language() {
  return active;
}

/** Locale for Intl formats (date, numbers). */
export function locale() {
  return LOCALE[active];
}

/** Switches the language. remember: keep it in the browser for the next visit. */
export function setLanguage(code, { rememberChoice = true } = {}) {
  if (!LANGUAGES.includes(code)) return;
  active = code;
  rules = new Intl.PluralRules(LOCALE[active]);
  if (typeof document !== 'undefined') document.documentElement.lang = code;
  if (rememberChoice && typeof window !== 'undefined') {
    try {
      window.localStorage.setItem(STORAGE, code);
    } catch {
      // cannot be remembered: then it only applies until the page is reloaded
    }
  }
}

function search(catalog, key) {
  let value = catalog;
  for (const side of key.split('.')) {
    if (value === null || typeof value !== 'object' || !(side in value)) return undefined;
    value = value[side];
  }
  return value;
}

let globals = {};

/** Values every text may use without passing them, e.g. {note_label} from the settings of the server. */
export function setGlobals(values) {
  globals = { ...values };
}

/** Text for the key in the active language, placeholders replaced. Falls back to the default language, then the key. */
export function t(key, values = {}) {
  let entry = search(CATALOGS[active], key);
  if (entry === undefined) entry = search(CATALOGS[DEFAULT], key);
  if (entry === undefined) return key;
  if (typeof entry === 'object') entry = entry[rules.select(Number(values.n))] ?? entry.other;
  const all = { ...globals, ...values };
  return String(entry).replace(/\{(\w+)\}/g, (whole, name) => (name in all ? String(all[name]) : whole));
}
