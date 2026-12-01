// Contrast of faint pages in the preview: one SVG filter per page and kind that stretches the colour values linearly.
// The server does the same calculation for the AI image and the PDF (numbers from contrastmodel.js). The preview
// images themselves stay as they came from the scanner: that way the selection switches without reloading.

import * as contrast from './contrastmodel.js';

const SVG_NS = 'http://www.w3.org/2000/svg';
const CHANNELS = ['feFuncR', 'feFuncG', 'feFuncB'];

function svg(tag, attrs = {}, ...children) {
  const el = document.createElementNS(SVG_NS, tag);
  for (const [name, value] of Object.entries(attrs)) el.setAttribute(name, value);
  el.append(...children);
  return el;
}

const filterId = (page, kind) => `contrast-${page.id}-${kind}`;

/**
 * Invisible SVG with the filters of all faint pages. The measurements never change: build once and attach to
 * the view, outside the areas that are redrawn.
 */
export function buildFilter(pages) {
  const filter = [];
  for (const page of pages) {
    for (const kind of ['white', 'paper']) {
      const values = contrast.filterValues({ ...page, contrast: kind });
      if (!values) continue;
      filter.push(svg('filter', { id: filterId(page, kind), x: '0', y: '0', width: '100%', height: '100%', 'color-interpolation-filters': 'sRGB' },
        svg('feComponentTransfer', {}, ...values.map((w, k) => svg(CHANNELS[k], { type: 'linear', slope: w.gradient.toFixed(4), intercept: w.offset.toFixed(4) })))));
    }
  }
  // Not display: none, otherwise the filters have no effect in some browsers
  return svg('svg', { class: 'contrastfilter', width: '0', height: '0', 'aria-hidden': 'true', focusable: 'false' }, ...filter);
}

/** CSS value for filter: reference to the filter of the page, or '' (not faint or switched off). */
export function filterValue(page) {
  return contrast.isEnhanced(page) ? `url(#${filterId(page, contrast.kind(page))})` : '';
}
