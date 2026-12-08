// Texts about the AI provider: where the images go, how the connection is named, when a cost is shown.

import assert from 'node:assert/strict';
import { test } from 'node:test';

import './locales.mjs';
import * as ai from '../../app/static/js/aimodel.js';
import { setLanguage } from '../../app/static/js/i18n.js';

const anthropic = { ai_provider: 'anthropic', ai_host: '', ai_free: false, model: 'claude-haiku-5-5' };
const openai = { ai_provider: 'openai', ai_host: 'api.openai.com', ai_free: false, model: 'gpt-test' };
const compatible = { ai_provider: 'openai', ai_host: 'llm.example.org:1234', ai_free: true, model: 'lokal' };
const ollama = { ai_provider: 'ollama', ai_host: 'ollama:11434', ai_free: true, model: 'bild:7b' };

test('the OpenAI API and a compatible server are told apart by the host', () => {
  assert.deepEqual([anthropic, openai, compatible, ollama].map(ai.kind), ['anthropic', 'openai', 'compatible', 'ollama']);
  assert.equal(ai.kind({}), 'anthropic'); // a server from before there was a choice
});

test('where the page images go, in both languages', () => {
  setLanguage('de', { rememberChoice: false });
  assert.equal(ai.target(anthropic), 'an die Anthropic-API');
  assert.equal(ai.target(openai), 'an die OpenAI-API (api.openai.com)');
  assert.equal(ai.target(compatible), 'an den KI-Dienst unter llm.example.org:1234');
  assert.equal(ai.target(ollama), 'an den Ollama-Server (ollama:11434)');
  setLanguage('en', { rememberChoice: false });
  assert.equal(ai.target(anthropic), 'to the Anthropic API');
  assert.equal(ai.target(ollama), 'to the Ollama server (ollama:11434)');
});

test('connection in the settings', () => {
  setLanguage('de', { rememberChoice: false });
  try {
    assert.deepEqual([anthropic, openai, compatible, ollama].map(ai.connectionName),
      ['Anthropic-API', 'OpenAI-API', 'OpenAI-kompatibel', 'Ollama']);
    assert.deepEqual([anthropic, openai, compatible, ollama].map(ai.providerName),
      ['Anthropic', 'OpenAI-kompatibel', 'OpenAI-kompatibel', 'Ollama']);
    // Only a provider with an account checks a key
    assert.deepEqual([anthropic, openai, compatible, ollama].map(ai.goodText),
      ['Schlüssel gültig', 'Schlüssel gültig', 'Erreichbar', 'Erreichbar']);
    assert.equal(ai.connectionDetail(anthropic), 'Modell claude-haiku-5-5 erreichbar');
    assert.equal(ai.connectionDetail(openai), 'api.openai.com · Modell gpt-test erreichbar');
    assert.equal(ai.connectionDetail(ollama), 'ollama:11434 · Modell bild:7b vorhanden');
    assert.equal(ai.problemText({ kind: 'key' }), 'Schlüssel ungültig');
    assert.equal(ai.problemText({ kind: 'model' }), 'Modell ungeeignet');
    assert.equal(ai.problemText({ kind: '' }), 'Nicht verbunden');
    assert.equal(ai.problemText({}), 'Nicht verbunden');
  } finally {
    setLanguage('en', { rememberChoice: false });
  }
});

test('only Anthropic is measured', () => {
  assert.deepEqual([anthropic, openai, compatible, ollama].map(ai.experimental), [false, true, true, true]);
});

test('a free model shows no cost, except what an older batch already carries', () => {
  assert.equal(ai.showsCost(ollama, 0), false);
  assert.equal(ai.showsCost(ollama, 0.12), true);
  assert.equal(ai.showsCost(anthropic, 0), true);
  assert.equal(ai.showsCost(openai, 0.03), true);
});
