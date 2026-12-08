// Language of the interface: selection, texts and formats. Usable without a DOM (node --test): without a browser
// the default language applies.
//
// Every language is a folder locales/<code>/ on the server; this module knows none of them by name. The server
// lists them in /api/config (setLanguages) and delivers the texts of one from /api/locales/<code> (loadLanguage).
// Texts are grouped by view and fetched with t('batches.title'). Placeholders are written {name}. An entry with
// { one, other, … } is a plural: values.n picks the form by the rules of the language (Intl.PluralRules).
// Messages of the server arrive translated already (header X-Language, see api.js and app/messages.py). English
// is the reference: a key missing in a language shows the English text (tests/js/i18n.test.mjs).

export const DEFAULT = 'en';
const STORAGE = 'paperlesssplit.language';

// Known languages: [{ code, name, locale }]; until the server has answered only the reference language
let known = [{ code: DEFAULT, name: 'English', locale: 'en-GB' }];
const catalogs = {};

/** Codes of the known languages. */
export function languages() {
  return known.map((l) => l.code);
}

/** The known languages with name (in itself, for the switch) and locale. */
export function languageList() {
  return known.slice();
}

/** The language at start: the remembered one, else the first known one from the browser's list, else the default. */
export function detect(remembered, preferred = [], codes = languages()) {
  if (codes.includes(remembered)) return remembered;
  for (const entry of preferred || []) {
    const short = String(entry || '').slice(0, 2).toLowerCase();
    if (codes.includes(short)) return short;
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

let active = DEFAULT;
let rules = new Intl.PluralRules('en-GB');

function activate(code) {
  active = code;
  rules = new Intl.PluralRules(locale());
  if (typeof document !== 'undefined') document.documentElement.lang = code;
}

/** Takes the list of languages from the server and picks the language at start among them. */
export function setLanguages(list) {
  if (Array.isArray(list) && list.some((l) => l && l.code === DEFAULT)) known = list.slice();
  activate(initialLanguage());
}

/** Registers the texts of a language (loadLanguage does it after fetching; the tests directly). */
export function addCatalog(code, catalog) {
  catalogs[code] = catalog;
}

/**
 * Fetches the texts of the language and of the reference language, if not there yet. A failed fetch leaves the
 * language without texts: t() then falls back to English, then to the key.
 */
export async function loadLanguage(code, fetchCatalog = defaultFetch) {
  for (const c of new Set([DEFAULT, code])) {
    if (catalogs[c]) continue;
    try {
      catalogs[c] = await fetchCatalog(c);
    } catch (error) {
      console.error(`texts for ${c} not loaded`, error);
    }
  }
}

async function defaultFetch(code) {
  const reply = await fetch(`/api/locales/${encodeURIComponent(code)}`);
  if (!reply.ok) throw new Error(`HTTP ${reply.status}`);
  return reply.json();
}

export function language() {
  return active;
}

/** Locale for Intl formats (date, numbers). */
export function locale() {
  const entry = known.find((l) => l.code === active);
  return (entry && entry.locale) || 'en-GB';
}

/**
 * Switches the language; its texts must be loaded (loadLanguage). remember: keep it in the browser for the next
 * visit.
 */
export function setLanguage(code, { rememberChoice = true } = {}) {
  if (!languages().includes(code)) return;
  activate(code);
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

/** Text for the key in the active language, placeholders replaced. Falls back to English, then the key. */
export function t(key, values = {}) {
  let entry = search(catalogs[active], key);
  if (entry === undefined) entry = search(catalogs[DEFAULT], key);
  if (entry === undefined) return key;
  if (typeof entry === 'object') entry = entry[rules.select(Number(values.n))] ?? entry.other;
  const all = { ...globals, ...values };
  return String(entry).replace(/\{(\w+)\}/g, (whole, name) => (name in all ? String(all[name]) : whole));
}
