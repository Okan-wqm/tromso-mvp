// What the menu's search finds and in which order (frontend/menufind.ts). Test code only.
import { test } from 'node:test';
import assert from 'node:assert/strict';

import { plain, search, type Line } from './menufind.js';

const line = (label: string, words: string, place = 'Üretim › Operasyonlar'): Line => ({ label, url: `/${label}/`, place, words });
const LINES = [line('Üretim birimleri', 'ölü balık, ölüm, stok, tank'), line('Su kimyası', 'oksijen, ölçüm, pH'), line('Yemleme kayıtları', 'verilen yem', 'Üretim › Yemleme'),
  line('Yem planı', 'yem siparişi, biten yem'), line('Yemleme protokolleri', 'yem tablosu'), line('IJsselmeer', 'İzin')];
const names = (query: string): string[] => search(LINES, query).map(({ line: found }) => found.label);

test('letters are compared without their marks, in all three languages', () => {
  assert.equal(plain(' ÖLÜM  Kaydı '), 'olum kaydi');
  assert.equal(plain('Fôringsprotokoller Måltid Åpen Søk Være'), 'foringsprotokoller maltid apen sok vaere');
  assert.equal(plain('İZİN Ilık'), 'izin ilik');
});

test('a name that begins with it comes first, then the words people say', () => {
  assert.deepEqual(names('yem'), ['Yem planı', 'Yemleme kayıtları', 'Yemleme protokolleri']);
  assert.deepEqual(names('olu balik'), ['Üretim birimleri']);
  assert.equal(search(LINES, 'ölü')[0]?.word, 'ölü balık');                   // said why it is here
  assert.equal(search(LINES, 'birim')[0]?.word, '');
  assert.deepEqual(names('planı'), ['Yem planı']);
  assert.deepEqual(names('yemleme kay'), ['Yemleme kayıtları']);
  assert.deepEqual(names('oksijen ph'), ['Su kimyası']);
});

test('nothing asked and nothing found give nothing', () => {
  assert.deepEqual(names('   '), []);
  assert.deepEqual(names('zzz'), []);
});
