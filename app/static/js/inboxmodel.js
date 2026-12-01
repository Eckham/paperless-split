// Rules and texts around the inbox folder and renaming batches. No DOM, so that they can be tested.

import { t } from './i18n.js';

export const NAME_MAX = 120;

/** Renaming works until the import starts: after that the name is already in Paperless (source note). */
export function renamable(status) {
  return !['importing', 'imported', 'failed'].includes(status);
}

/** Batch name as the server stores it: whitespace trimmed outside, collapsed inside. */
export function cleanName(text) {
  return String(text ?? '').split(/\s+/).filter(Boolean).join(' ');
}

/** Where a batch comes from, for the line below the name. */
export function origin(s) {
  if (s.source === 'inbox') return t('origin.inbox');
  if (s.source === 'scanner') return s.status === 'scan' ? t('origin.scan_started') : t('origin.scanned');
  return t('origin.uploaded');
}

/** Second part of the line below the name: the file for batches from the inbox folder, otherwise the scan mode. */
export function originExtra(s) {
  if (s.source === 'inbox') return s.source_file || t('origin.file_scanner');
  return s.mode === 'two_pass' ? t('origin.duplex') : t('origin.simplex');
}

/** Hints of the batch overview from the state of the inbox folder. null means: nothing to show. */
export function inboxHints(state) {
  if (!state || !state.active) return { arriving: null, rejected: null };
  const n = state.waiting || 0;
  const arriving = n > 0 ? t('origin.arriving', { n }) : null;
  const listing = state.rejected || [];
  const rejected = listing.length ? {
    title: t('origin.rejected', { n: listing.length }),
    // The newest comes first
    text: `${listing[0].name}: ${listing[0].reason}`,
  } : null;
  return { arriving, rejected };
}
