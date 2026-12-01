// Wide view of the review as pure functions (no DOM), testable with node --test.
//
// The choice belongs to the browser, not to the batch: it is kept in localStorage and applies to all batches. The
// storage comes in through a function, because even accessing window.localStorage can fail (private window,
// blocked site data). Then "off" applies, and the choice only lasts until the view is left.

export const STORAGE_KEY = 'paperlesssplit.wide';

/** From this window width on the button and the layout exist. The same number is in app.css (both @media rules). */
export const MIN_WIDTH_PX = 1700;

/** Is the window wide enough for the wide view? */
export function possible(windowWidth) {
  return windowWidth >= MIN_WIDTH_PX;
}

/** The remembered choice. getStorage returns the storage (or throws). */
export function read(getStorage) {
  try {
    return getStorage().getItem(STORAGE_KEY) === '1';
  } catch {
    return false;
  }
}

/** Remembers the choice. Returns whether that worked. */
export function remember(getStorage, enabled) {
  try {
    const storage = getStorage();
    if (enabled) storage.setItem(STORAGE_KEY, '1');
    else storage.removeItem(STORAGE_KEY);
    return true;
  } catch {
    return false;
  }
}
