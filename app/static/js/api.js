// Access to the REST API under /api. Writing calls carry the guard header the server requires.

import { language, t } from './i18n.js';

const GUARD_HEADER = { 'X-Requested-With': 'paperless-split' };

export class ApiError extends Error {
  constructor(message, status) {
    super(message);
    this.status = status;
  }
}

function messageFrom(data, status) {
  const detail = data && data.detail;
  if (typeof detail === 'string') return detail;
  if (Array.isArray(detail)) return detail.map((d) => d.msg || '').filter(Boolean).join(' ') || t('general.server_error', { status });
  return t('general.server_error', { status });
}

async function request(method, path, json) {
  // The language tells the server in which language to send messages (app/messages.py)
  const options = { method: method, headers: { ...GUARD_HEADER, 'X-Language': language() } };
  if (json !== undefined) {
    options.headers['Content-Type'] = 'application/json';
    options.body = JSON.stringify(json);
  }
  let reply;
  try {
    reply = await fetch(`/api${path}`, options);
  } catch {
    throw new ApiError(t('general.server_gone'), 0);
  }
  if (reply.status === 204) return null;
  let data = null;
  try {
    data = await reply.json();
  } catch {
    // e.g. an HTML error page of the proxy
  }
  if (!reply.ok) throw new ApiError(messageFrom(data, reply.status), reply.status);
  return data;
}

export const api = {
  config: () => request('GET', '/config'),
  batchList: () => request('GET', '/batches'),
  batch: (id) => request('GET', `/batches/${id}`),
  remove: (id) => request('DELETE', `/batches/${id}`),
  rename: (id, name) => request('PUT', `/batches/${id}/name`, { name }),
  saveReview: (id, pages) => request('PUT', `/batches/${id}/review`, { pages }),
  startAnalysis: (id) => request('POST', `/batches/${id}/analyze`),
  /** range: { from_page, to_page } (page numbers) sorts only the pages in between, without it the whole batch. */
  startSort: (id, page_range = null) => request('POST', `/batches/${id}/sort`, page_range || undefined),
  undoSort: (id) => request('POST', `/batches/${id}/sort/undo`),
  dividePreview: (id, before_page) => request('GET', `/batches/${id}/divide?before_page=${before_page}`),
  divideBatch: (id, before_page) => request('POST', `/batches/${id}/divide`, { before_page }),
  startImport: (id, tagMode) => request('POST', `/batches/${id}/import`, { tag_mode: tagMode }),
  retry: (id, no) => request('POST', `/batches/${id}/documents/${no}/retry`),
  status: (recheck = false) => request('GET', `/status${recheck ? '?recheck=true' : ''}`),
  cleanUp: () => request('POST', '/cleanup'),
  inbox: () => request('GET', '/inbox'),
  clearRejected: () => request('POST', '/inbox/cleanup'),
  imageUrl: (id, page, kind) => `/api/batches/${id}/pages/${page}/${kind}`,
  scanner: () => request('GET', '/scanner'),
  createScan: (details) => request('POST', '/scans', details),
  startScan: (id, side, source = 'feeder') => request('POST', `/batches/${id}/scan/start`, { side, source }),
  cancelScan: (id) => request('POST', `/batches/${id}/scan/cancel`),
  discardScan: (id, what) => request('POST', `/batches/${id}/scan/discard`, { what }),
  finishScan: (id) => request('POST', `/batches/${id}/scan/finish`),
  setScanCrop: (id, bundle, side, page, crop) => request('PUT', `/batches/${id}/scan/${bundle}/${side}/${page}/crop`, { crop }),
  scanContent: (id, bundle, side, page) => request('GET', `/batches/${id}/scan/${bundle}/${side}/${page}/content`),
  pageContent: (id, page, raw = false) => request('GET', `/batches/${id}/pages/${page}/content${raw ? '?raw=true' : ''}`),
  scanImageUrl: (id, bundle, side, page, full = false) => `/api/batches/${id}/scan/${bundle}/${side}/${page}${full ? '/full' : ''}`,

  /** Uploads a batch. XMLHttpRequest instead of fetch, because only it reports the progress of the upload. */
  uploadFiles(formEl, onProgress) {
    return new Promise((fulfilled, rejected) => {
      const xhr = new XMLHttpRequest();
      xhr.open('POST', '/api/batches');
      xhr.setRequestHeader('X-Requested-With', GUARD_HEADER['X-Requested-With']);
      xhr.setRequestHeader('X-Language', language());
      xhr.responseType = 'json';
      xhr.upload.onprogress = (e) => { if (e.lengthComputable && onProgress) onProgress(e.loaded / e.total); };
      xhr.onerror = () => rejected(new ApiError(t('general.server_gone'), 0));
      xhr.onload = () => {
        if (xhr.status >= 200 && xhr.status < 300) fulfilled(xhr.response);
        else if (xhr.status === 413) rejected(new ApiError(t('general.too_large'), 413));
        else rejected(new ApiError(messageFrom(xhr.response, xhr.status), xhr.status));
      };
      xhr.send(formEl);
    });
  },
};
