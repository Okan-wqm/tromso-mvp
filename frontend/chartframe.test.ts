// The chart's frame on a phone (frontend/chartframe.ts): the water's mark in the middle of the frame, never a scroll
// before the picture's start or past its end. Test code only.
import { test } from 'node:test';
import assert from 'node:assert/strict';

import { aim, centred } from './chartframe.js';

test('the mark stands in the middle of the frame', () => {
  assert.equal(centred(300, 800, 400), 250);
  assert.equal(centred(300, 544, 272), 122);
});

test('never before the start nor past the end', () => {
  assert.equal(centred(300, 544, 40), 0);              // a mark near the left edge: no scroll
  assert.equal(centred(300, 544, 540), 244);           // near the right edge: the end of the picture, no further
  assert.equal(centred(600, 544, 300), 0);             // a frame as wide as the picture: nothing to scroll
});

test('an old mark stands in the middle with its words beside it, where the two fit the frame', () => {
  assert.equal(aim(300, [300, 310], [318, 450]), 375);   // the mark and "last known position" together
  assert.equal(aim(300, [300, 310], [180, 292]), 245);   // its words on its left
  assert.equal(aim(100, [300, 310], [318, 450]), 305);   // the two wider than the frame: the mark itself
  assert.equal(aim(300, [300, 310]), 305);               // a fresh mark: no words beside it
});
