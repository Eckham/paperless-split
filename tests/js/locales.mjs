// Loads every language folder (locales/<code>/) into i18n.js, as the browser does from /api/config and
// /api/locales. Imported first by every test that draws texts.

import { readFileSync, readdirSync, existsSync } from 'node:fs';
import { join } from 'node:path';

import { addCatalog, setLanguages } from '../../app/static/js/i18n.js';

export const ROOT = new URL('../../locales/', import.meta.url).pathname;

const read = (code, file) => JSON.parse(readFileSync(join(ROOT, code, file), 'utf-8'));

/** All language folders: { code: { meta, ui } }. */
export const FOLDERS = Object.fromEntries(
  readdirSync(ROOT)
    .filter((code) => /^[a-z]{2}$/.test(code) && existsSync(join(ROOT, code, 'language.json')))
    .sort()
    .map((code) => [code, { meta: read(code, 'language.json'), ui: read(code, 'ui.json') }]),
);

setLanguages(Object.entries(FOLDERS).map(([code, f]) => ({ code, name: f.meta.name, locale: f.meta.locale })));
for (const [code, f] of Object.entries(FOLDERS)) addCatalog(code, f.ui);
