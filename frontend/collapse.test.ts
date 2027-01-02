// The parts of the menu that fold (frontend/collapse.ts): what the person opens or folds goes into the cookie the server draws the
// menu by (core/navigation.py folds_left).
import { test } from 'node:test';
import assert from 'node:assert/strict';

import { cookie, left } from './collapse.js';

test('each part is kept once, the last thing done to it', () => {
  assert.equal(left('', 'production-setup', true), 'production-setup:o');
  assert.equal(left('production-setup:o|company-hr:c', 'production-setup', false), 'company-hr:c|production-setup:c');
  assert.equal(left('production-setup:o', 'production-set', false), 'production-setup:o|production-set:c');
});

test('the cookie is found among the others, by its whole name', () => {
  assert.equal(cookie('submenu=a; menu=production-setup:o; theme=fjord', 'menu'), 'production-setup:o');
  assert.equal(cookie('theme=fjord', 'menu'), '');
});
