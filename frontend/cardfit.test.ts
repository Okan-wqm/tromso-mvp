// The guard of a full-height card drawn at the size of its place (frontend/cardfit.ts): a card whose content runs past
// its box is tight, and only then (REVIEW-FINAL F4, F5). Test code only.
import { test } from 'node:test';
import assert from 'node:assert/strict';

import { said, spare, tight } from './cardfit.js';

test('a card whose content runs past its box is tight', () => {
  assert.equal(tight({ scrollHeight: 901, clientHeight: 899 }), true);
});

test('a card that holds its content is not, a pixel of rounding aside', () => {
  assert.equal(tight({ scrollHeight: 900, clientHeight: 900 }), false);
  assert.equal(tight({ scrollHeight: 900.6, clientHeight: 900 }), false);
});

test('the chart’s spare above its least height, in lines', () => {
  assert.equal(spare(140, 100, 20), 2);
  assert.equal(spare(100, 100, 20), 0);
  assert.equal(spare(100, 100, 0), 0);
});

test('the words of the folded alerts, one and many (REVIEW-FINAL-2 N3, N5: the page says them again)', () => {
  assert.equal(said(1, '{n} more alert', '{n} more alerts'), '1 more alert');
  assert.equal(said(3, '{n} more alert', '{n} more alerts'), '3 more alerts');
  assert.equal(said(2, '{n} alarm daha', '{n} alarm daha'), '2 alarm daha');
});
