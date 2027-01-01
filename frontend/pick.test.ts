// What a long list is searched by (frontend/pick.ts); the panel itself is pressed in frontend/test/asking.browser.test.ts.
import { test } from 'node:test';
import assert from 'node:assert/strict';

import { fits, plain } from './pick.js';

test('a choice is found by what is typed: any word of it, without capitals or accents, its heading too', () => {
  assert.equal(plain('Ağırlık Ølkar Ærlig Çınar'), 'agirlik olkar aerlig cinar');
  assert.ok(fits('n-05', 'N-05 › Orta'));
  assert.ok(fits('orta 05', 'N-05 › Orta Birimler'), 'the words in any order');
  assert.ok(fits('AGIRLIK', 'Ağırlık'));
  assert.ok(fits('okul', 'OKUL') && fits('ILIK', 'ılık') && fits('istasyon', 'İstasyon'), 'the Turkish i, dotted or not');
  assert.ok(fits('', 'anything'));
  assert.ok(!fits('n-05 inlet', 'N-05 › Orta'));
});
