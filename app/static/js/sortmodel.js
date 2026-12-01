// Rules and texts of the AI sort for the review, the processing view and the batch overview. No DOM, so that they
// can be tested.
//
// sort is batch.sort from the server (or null if the batch has never been sorted):
// { running, page_range: [page numbers], analysis_pending, before: [pages], moved: [{ id, reason }],
//   rotated: [{ id, degrees }], unchanged, cost_usd, error, split_error }
// before is the state before the sort. If the list is empty, there is nothing to undo: the sort failed,
// changed nothing or has already been undone.
// page_range names the pages if only a range was sorted (empty = the whole batch). In that case the AI has also
// suggested the split points again only there; if that failed, the reason is in split_error.

import { t } from './i18n.js';

export const STEP = 'sorting'; // progress.step while the sort is running

/** Confirmation before "Sort pages (AI)" for the whole batch. */
export function confirmation() {
  return t('sort.confirmation');
}

/** Confirmation before "Undo sorting". */
export function confirmationUndo() {
  return t('sort.confirmation_undo');
}

/** Did the sort only apply to a marked range? */
export function isRange(sort) {
  return !!(sort && sort.page_range && sort.page_range.length);
}

/** Has the sort changed the batch, and can that be undone? */
export function isApplied(sort) {
  return !!(sort && sort.before && sort.before.length);
}

/** "2 pages moved, 1 page rotated"; names only what occurred. */
export function tally(sort) {
  const resorted = (sort.moved || []).length;
  const rotated = (sort.rotated || []).length;
  return [
    resorted ? t('sort.moved_count', { n: resorted }) : '',
    rotated ? t('sort.rotated_count', { n: rotated }) : '',
  ].filter(Boolean).join(', ');
}

/**
 * Message above the page list of the review, or null. kind: 'sorted' (with "Undo sorting"),
 * 'good' (already in reading order) or 'error'. In the last two cases the batch is unchanged.
 */
export function hint(sort) {
  if (!sort || sort.running) return null;
  const onlyRange = isRange(sort);
  if (isApplied(sort)) {
    const badges = t('sort.badges');
    if (!onlyRange) {
      return {
        kind: 'sorted',
        title: t('sort.batch_sorted', { tally: tally(sort) }),
        text: `${t('sort.resuggested')} ${badges}`,
      };
    }
    const splitNote = sort.split_error
      ? t('sort.range_split_error', { error: sort.split_error })
      : t('sort.range_resuggested');
    return {
      kind: 'sorted',
      title: t('sort.range_sorted', { n: sort.page_range.length, tally: tally(sort) }),
      text: `${splitNote} ${badges}`,
    };
  }
  if (sort.error) {
    return {
      kind: 'error',
      title: t('sort.failed'),
      text: t('sort.failed_text', { error: sort.error }),
    };
  }
  if (sort.unchanged) {
    return {
      kind: 'good',
      title: onlyRange ? t('sort.range_in_order') : t('sort.in_order'),
      text: t('sort.in_order_text'),
    };
  }
  return null;
}

function rotation(degrees) {
  return degrees === 180 ? t('sort.rotate_180') : t('sort.rotate_90');
}

/**
 * What the sort did to a page, or null: { badge, title, text }. badge appears below the
 * thumbnail, title and text in the preview.
 */
export function pageRemark(sort, pageId) {
  if (!isApplied(sort)) return null;
  const resorted = (sort.moved || []).find((v) => v.id === pageId);
  const rotated = (sort.rotated || []).find((g) => g.id === pageId);
  if (!resorted && !rotated) return null;
  const reason = resorted ? (resorted.reason || t('sort.no_reason')) : '';
  if (resorted && rotated) {
    return { badge: t('sort.badge_both'), title: t('sort.title_both'), text: `${reason}. ${rotation(rotated.degrees)}` };
  }
  if (resorted) return { badge: t('sort.badge_moved'), title: t('sort.title_moved'), text: reason };
  return { badge: t('sort.badge_rotated'), title: t('sort.title_rotated'), text: rotation(rotated.degrees) };
}

/** Is the sort currently running for the batch (and not the AI analysis of the split points)? */
export function sortingNow(batch) {
  return batch.status === 'analyzing' && (batch.progress || {}).step === STEP;
}

/** Name of the step in the processing view: running "Sort … (AI)", done "… sorted (AI)". */
export function stepTitle(sort, done = false) {
  return t(`sort.step.${isRange(sort) ? 'range' : 'pages'}_${done ? 'done' : 'running'}`);
}

/** Line below the step "Sort pages (AI)" while it runs. onlyRange: only a range is being read. */
export function progressText(progress, model, onlyRange = false) {
  const p = progress || {};
  if (!p.total) return t('sort.starting', { model });
  if (p.done < p.total) {
    return t(onlyRange ? 'sort.read_range' : 'sort.read_progress', { done: p.done, total: p.total, model });
  }
  return t('sort.all_read', { n: p.total });
}

/** Second line in the batch overview while the sort is running. */
export function overviewText(progress) {
  const p = progress || {};
  if (!p.total) return t('sort.overview_starting');
  return p.done < p.total ? t('sort.overview_page', { done: p.done, total: p.total }) : t('sort.overview_order');
}
