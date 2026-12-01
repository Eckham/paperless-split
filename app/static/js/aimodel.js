// Texts about the AI provider, without DOM. `c` is what the server says about it in /api/config and /api/status:
// ai_provider (anthropic | openai | ollama), ai_host (where the page images go; empty for Anthropic), ai_free
// (the model has no price), model.

import { t } from './i18n.js';

const OPENAI_HOST = 'api.openai.com';
// What a failed connection check is about (connections.ai.kind), as the badge names it
const PROBLEM = { key: 'ai.key_invalid', model: 'ai.model_unsuitable' };

/** The provider as the texts tell it apart: the OpenAI API itself or another server that speaks its dialect. */
export function kind(c) {
  if (c.ai_provider === 'openai') return c.ai_host === OPENAI_HOST ? 'openai' : 'compatible';
  return c.ai_provider === 'ollama' ? 'ollama' : 'anthropic';
}

/** Where the page images go, as the end of a sentence: "to the Anthropic API". */
export const target = (c) => t(`ai.target.${kind(c)}`, { host: c.ai_host });

/** Name of the connection in the settings. */
export const connectionName = (c) => t(`ai.connection.${kind(c)}`);

/** Name of the provider as a value ("Provider: Ollama"). */
export const providerName = (c) => t(`ai.provider.${kind(c) === 'compatible' ? 'openai' : kind(c)}`);

/** Badge of a working connection: only the providers with an account check a key. */
export const goodText = (c) => (['anthropic', 'openai'].includes(kind(c)) ? t('settings.key_valid') : t('ai.reachable'));

/** Badge of a failed connection check. */
export const problemText = (state) => t(PROBLEM[state.kind] || 'settings.not_connected');

/** Line below a working connection. */
export function connectionDetail(c) {
  if (kind(c) === 'anthropic') return t('settings.model_reachable', { model: c.model });
  return t(kind(c) === 'ollama' ? 'ai.detail_ollama' : 'ai.detail_host', { host: c.ai_host, model: c.model });
}

/** Prompts and window sizes are tuned for Claude; the other providers are not measured on real batches. */
export const experimental = (c) => kind(c) !== 'anthropic';

/** A cost is shown unless the model is free and nothing was spent (an older batch may still carry a cost). */
export const showsCost = (c, usd) => !(c.ai_free && !usd);
