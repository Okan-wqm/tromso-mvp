// What the phone's keyboard takes of the window, and how far a box under it has to go (frontend/keys.ts).
import { test } from 'node:test';
import assert from 'node:assert/strict';

import { covered, hidden } from './keys.js';

test('the keyboard is what the window lost at its foot; a browser\'s bar or a page zoomed by hand is none', () => {
  assert.equal(covered({ height: 364, offsetTop: 0, scale: 1 }, 664), 300);
  assert.equal(covered({ height: 364, offsetTop: 40, scale: 1 }, 664), 260, 'Safari moves the window over the page');
  assert.equal(covered({ height: 608, offsetTop: 0, scale: 1 }, 664), 0, 'the address bar');
  assert.equal(covered({ height: 332, offsetTop: 0, scale: 2 }, 664), 0, 'zoomed');
});

test('a box under the buttons comes above them, one under the top bar below it, one in sight stays', () => {
  assert.equal(hidden({ top: 300, bottom: 348 }, 64, 280), 68);
  assert.equal(hidden({ top: 20, bottom: 68 }, 64, 280), -44);
  assert.equal(hidden({ top: 100, bottom: 148 }, 64, 280), 0);
  assert.equal(hidden({ top: 200, bottom: 600 }, 64, 280), 136, 'one taller than the window: its first line');
});
