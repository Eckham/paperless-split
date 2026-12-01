// Range and division in the review: pure functions and texts, no DOM, so that they can be tested.
//
// A range is two pages { from_page, to_page } (page numbers, Page.id) and everything in between in the current
// order. It only lives in the browser until "Sort range (AI)" sends it to the server. Which of the two pages comes
// first does not matter: if pages are moved, the range moves along with its two ends.

import { t } from './i18n.js';

function slot(pages, id) {
  return pages.findIndex((s) => s.id === id);
}

/** First and last index of the range in the page list: { from_page, to_page }, or null without a (valid) range. */
export function bounds(pages, page_range) {
  if (!page_range) return null;
  const a = slot(pages, page_range.from_page);
  const b = slot(pages, page_range.to_page);
  if (a < 0 || b < 0) return null;
  return { from_page: Math.min(a, b), to_page: Math.max(a, b) };
}

export function holds(pages, page_range, id) {
  const g = bounds(pages, page_range);
  const i = slot(pages, id);
  return !!g && i >= g.from_page && i <= g.to_page;
}

/** "From this page": the range starts here. Without an end behind it, it reaches to the last page of the batch. */
export function fromPage(pages, page_range, id) {
  const g = bounds(pages, page_range);
  const i = slot(pages, id);
  if (i < 0) return page_range;
  return { from_page: id, to_page: pages[g && g.to_page >= i ? g.to_page : pages.length - 1].id };
}

/** "Up to this page": the range ends here. Without a start before it, it begins at the first page of the batch. */
export function toPage(pages, page_range, id) {
  const g = bounds(pages, page_range);
  const i = slot(pages, id);
  if (i < 0) return page_range;
  return { from_page: pages[g && g.from_page <= i ? g.from_page : 0].id, to_page: id };
}

/** Shift+click: the range between the selected page and the clicked one. */
export function between(pages, chosen, clicked) {
  if (slot(pages, chosen) < 0 || slot(pages, clicked) < 0) return null;
  return { from_page: chosen, to_page: clicked };
}

/** The range covers all pages: then the AI sorts the whole batch as without a mark. */
export function isWholeBatch(pages, page_range) {
  const g = bounds(pages, page_range);
  return !!g && g.from_page === 0 && g.to_page === pages.length - 1;
}

/** There is only something to sort from two pages on that are not deleted. */
export function sortable(pages, page_range) {
  const g = bounds(pages, page_range);
  return !!g && pages.slice(g.from_page, g.to_page + 1).filter((s) => !s.removed).length >= 2;
}

/** What the server gets for "Sort range": { from_page, to_page }, or null for the whole batch. */
export function job(pages, page_range) {
  const g = bounds(pages, page_range);
  if (!g || isWholeBatch(pages, page_range)) return null;
  return { from_page: pages[g.from_page].id, to_page: pages[g.to_page].id };
}

/** Message above the page list while a range is marked, or null. */
export function hint(pages, page_range) {
  const g = bounds(pages, page_range);
  if (!g) return null;
  const count = g.to_page - g.from_page + 1;
  const title = t('range.marked', { from_page: pages[g.from_page].id, to_page: pages[g.to_page].id, n: count });
  if (isWholeBatch(pages, page_range)) {
    return { title, text: t('range.whole_batch') };
  }
  if (!sortable(pages, page_range)) {
    return { title, text: t('range.too_small') };
  }
  return {
    title,
    text: t('range.explanation'),
  };
}

/** Confirmation before "Sort range (AI)". */
export function confirmation(pages, page_range) {
  const g = bounds(pages, page_range);
  const count = g.to_page - g.from_page + 1;
  return t('range.confirmation', { n: count, from_page: pages[g.from_page].id, to_page: pages[g.to_page].id });
}

// --- Dividing a batch ---

/**
 * Texts of the confirmation before dividing. The preview comes from the server (name of the new batch, pages
 * before, pages from the selected one on). withSort: there is an AI sort that can still be undone.
 */
export function divideQuestion(pageId, preview, withSort) {
  return {
    title: t('range.divide_title', { page: pageId }),
    text: [
      t('range.divide_before', { n: preview.staying }),
      t('range.divide_from', { n: preview.moving, page: pageId, name: preview.name }),
      t('range.divide_after'),
    ].join(' '),
    kept: t('range.divide_keeps'),
    warning: t('range.divide_warning'),
    warningExtra: withSort ? t('range.divide_warning_sort') : '',
  };
}

/** Message in the review right after dividing. */
export function divideHint(pageId, preview) {
  return {
    title: t('range.divided'),
    text: t('range.divided_text', { n: preview.moving, page: pageId, name: preview.name }),
  };
}
