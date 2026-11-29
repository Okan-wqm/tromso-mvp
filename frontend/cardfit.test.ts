// The guard of a full-height card drawn at the size of its place (frontend/cardfit.ts): a card whose content runs past
// its box is tight, and only then (REVIEW-FINAL F4, F5). Test code only.
import { test } from 'node:test';
import assert from 'node:assert/strict';

import { tight } from './cardfit.js';

test('a card whose content runs past its box is tight', () => {
  assert.equal(tight({ scrollHeight: 901, clientHeight: 899 }), true);
});

test('a card that holds its content is not, a pixel of rounding aside', () => {
  assert.equal(tight({ scrollHeight: 900, clientHeight: 900 }), false);
  assert.equal(tight({ scrollHeight: 900.6, clientHeight: 900 }), false);
});
