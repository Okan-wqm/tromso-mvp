// What a line never breaks in (whole.ts): the odd pieces of a text stand whole, and the pieces together are the text itself.
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { isLong, pieces } from './whole.js';

const whole = (text: string): string[] => {
  const parts = pieces(text);
  assert.equal(parts.join(''), text, 'letter for letter');
  return parts.filter((_part, at) => at % 2);
};

test('a code and a figure with its unit are whole, in every language', () => {
  assert.deepEqual(whole('B-2026-001: kan høstes fra 12.02.2027'), ['B-2026-001']);
  assert.deepEqual(whole('B-2026-001 + TT-01'), ['B-2026-001', 'TT-01']);
  assert.deepEqual(whole('4 × 0,124 kg · SFR 1,27 % · 8,0 °C'), ['0,124 kg', '1,27 %', '8,0 °C']);
  assert.deepEqual(whole('5.9 kg/m³, 107 % · 1\u00a0234 kg'), ['5.9 kg/m³', '107 %', '1\u00a0234 kg']);
});

test('words are no code and no unit', () => {
  assert.deepEqual(whole('Ice-slurry, non-return'), []);
  assert.deepEqual(whole('49 dager gammelt, 7 days, 3 tanks'), []);
  assert.deepEqual(whole(''), []);
  // longer than any code of a unit or a batch: it may break, so a phone's card is never pushed wide
  assert.deepEqual(whole('SUPPLIERARTICLENUMBER-20260000001-A'), []);
});

test('a chip that says a sentence is long, a status is not', () => {
  assert.equal(isLong('Vei nå: estimatet er 49 dager gammelt'), true);
  assert.equal(isLong('Kritisk, ingen nye data'), false);
});
