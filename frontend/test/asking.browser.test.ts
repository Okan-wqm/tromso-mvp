// How a form asks, in a real browser (core/asking.py; RecordForm.tsx, ui/Field.tsx, pick.ts, code-box.ts, keys.ts): on a phone its
// buttons are in sight wherever the page stands and above the keyboard; what is wrong is counted over it and each leads to its
// box, out of a closed fold too; a long list is searched by typing and the select keeps the answer; a scanner's Enter in a code
// box goes to the next box and never saves; the button pressed is the one that says it saves. Test code only.
import { test } from 'node:test';
import assert from 'node:assert/strict';

import type { Page } from 'playwright-core';

import { BROWSERS, browser as launch, skipWithout } from './browsers.js';
import { axe, islandPage, serve, TEXTS, watchCsp } from './island-page.js';

const option = (value: string, label: string, selected = false) => ({ value, label, selected, attrs: {} });
const box = (name: string, label: string, extra: Record<string, unknown> = {}, attrs: Record<string, unknown> = {}) => ({
  name, label, help: null, required: false, disabled: false, fieldset: false, errors: [], initial: null, widget: { kind: 'text', name, value: '', attrs }, ...extra });
const UNITS = { kind: 'select', name: 'unit', value: [''], attrs: {}, groups: [
  { label: null, options: [option('', 'Select a unit', true)] },
  { label: 'With fish', options: Array.from({ length: 12 }, (_, i) => option(`f${i + 1}`, `N-${String(i + 1).padStart(2, '0')} · Hall N ${i + 1}`)) },
  { label: 'Empty', options: Array.from({ length: 12 }, (_, i) => option(`e${i + 1}`, `S-${String(i + 1).padStart(2, '0')} · Yttre kar`)) }] };
const PROPS = {
  form: { action: '/save', multipart: false, hidden: [], errors: [], tabs: [
    { key: 'general', label: 'General', help: null, hasErrors: true, fieldsets: [{ label: '', help: null, fields: [
      box('unit', 'Unit', { required: true, widget: UNITS }), box('lot', 'Lot number', {}, { 'data-uppercase': true }), box('amount', 'Amount (kg)', { words: 'Amount', unit: 'kg', errors: ['Enter a number.'] }, { inputmode: 'decimal' }),
      ...Array.from({ length: 12 }, (_, i) => box(`note${i}`, `Note ${i}`))] }] },
    { key: 'limits', label: 'Limits', help: null, hasErrors: true, fold: { label: 'Limits', holds: 'Most fish', open: false, valued: false, optional: true },
      fieldsets: [{ label: '', help: null, fields: [box('most', 'Most fish', { errors: ['Too many.'] })] }] }] },
  csrfToken: 'test-token', submit: 'Create tank', cancel: { href: '/tanks/', label: 'Cancel' }, optional: 'optional', about: 'More about this', tabsLabel: 'Tank form sections',
  hasErrors: '(has errors)', delete: null, history: null, flow: true, again: { name: '_again', value: '1', label: 'Create and add another' },
  wrong: { said: '2 things to put right:', boxes: [{ name: 'amount', label: 'Amount' }, { name: 'most', label: 'Most fish' }] },
};
const page = (theme: string, language: string) => islandPage('recordform', PROPS, theme, language, 'New tank')
  .replace('</body>', '<script type="module" src="/js/components.js"></script></body>');

test('how a form asks, in a browser', { skip: skipWithout(BROWSERS) }, async (t) => {
  const posts: string[] = [];
  const server = await serve(page, posts);
  const address = server.address();
  const origin = `http://127.0.0.1:${typeof address === 'object' && address ? address.port : 0}`;
  const browser = await launch();
  const open = async (size: { width: number; height: number }, theme = 'industry'): Promise<{ tab: Page; violations: string[] }> => {
    const tab = await browser.newPage(size.width < 640 ? { viewport: size, hasTouch: true, isMobile: true } : { viewport: size });
    const violations = await watchCsp(tab);
    await tab.goto(`${origin}/page/${theme}/en`, { waitUntil: 'load' });         // the page's own scripts are there too
    await tab.waitForSelector('[data-island="recordform"][data-mounted] form');
    await tab.waitForFunction(() => document.activeElement?.getAttribute('name') === 'amount');       // the first that is wrong
    return { tab, violations };
  };
  const PHONE = { width: 390, height: 664 };
  const value = (tab: Page) => tab.evaluate(() => (document.querySelector('select[name="unit"]') as HTMLSelectElement).value);
  try {
    await t.test('on a phone the buttons are in sight at the top, in the middle and at the foot, and above the keyboard', async () => {
      const { tab, violations } = await open(PHONE);
      const bar = () => tab.evaluate(() => {
        const at = (document.querySelector('.ui-form-bar') as HTMLElement).getBoundingClientRect();
        const buttons = [...document.querySelectorAll<HTMLElement>('.ui-form-bar .ui-btn')].map((each) => each.getBoundingClientRect());
        return { bottom: Math.round(at.bottom), top: Math.round(at.top), least: Math.min(...buttons.map((each) => each.height)), wide: document.documentElement.scrollWidth };
      });
      for (const share of [0, 0.5, 1]) {
        await tab.evaluate((part) => window.scrollTo({ top: document.documentElement.scrollHeight * part, behavior: 'instant' }), share);
        const seen = await bar();
        assert.ok(seen.top > 0 && seen.bottom <= PHONE.height, `at ${share}: ${JSON.stringify(seen)}`);
        assert.ok(seen.least >= 48, `a button of ${seen.least} px`);
        assert.ok(seen.wide <= PHONE.width, 'no sideways scroll');
      }
      await tab.evaluate(() => { document.documentElement.style.setProperty('--keys-h', '300px'); document.documentElement.toggleAttribute('data-keys', true); window.scrollTo({ top: 0, behavior: 'instant' }); });
      assert.ok((await bar()).bottom <= PHONE.height - 300, 'above the keyboard');
      assert.deepEqual(violations, []);
      await tab.close();
    });

    await t.test('what is wrong leads to its box, out of a closed fold', async () => {
      const { tab } = await open(PHONE);
      await tab.click('.ui-wrong button:has-text("Most fish")');
      assert.deepEqual(await tab.evaluate(() => [document.activeElement?.getAttribute('name'), document.activeElement?.closest('details')?.open]), ['most', true]);
      const seen = await tab.evaluate(() => {
        const at = (document.activeElement as HTMLElement).getBoundingClientRect();
        return at.top > 0 && at.bottom < (document.querySelector('.ui-form-bar') as HTMLElement).getBoundingClientRect().top;
      });
      assert.ok(seen, 'the box is in sight, not under the buttons');
      await tab.close();
    });

    await t.test('a long list is searched by typing: the select keeps the answer and says it changed', async () => {
      const { tab, violations } = await open({ width: 1280, height: 900 });
      await tab.evaluate(() => { (window as unknown as { heard: number }).heard = 0; document.addEventListener('change', () => { (window as unknown as { heard: number }).heard += 1; }); });
      await tab.click('select[name="unit"]');
      assert.deepEqual(await tab.evaluate(() => [...document.querySelectorAll('.ui-pick-group')].map((each) => each.textContent)), ['With fish', 'Empty'], 'under the headings the server gave, those that fit first');
      await tab.keyboard.type('hall 7');
      assert.deepEqual(await tab.evaluate(() => [...document.querySelectorAll('.ui-pick [role="option"]')].map((each) => each.textContent)), ['N-07 · Hall N 7']);
      assert.deepEqual(await axe(tab, origin), []);
      await tab.keyboard.press('Enter');
      assert.equal(await value(tab), 'f7');
      assert.deepEqual(await tab.evaluate(() => [document.activeElement?.getAttribute('name'), (window as unknown as { heard: number }).heard, document.querySelector('.ui-pick')]), ['unit', 1, null]);
      // the keyboard alone: a letter opens it and is searched for; Esc leaves what was chosen
      await tab.keyboard.press('s');
      await tab.waitForSelector('dialog.ui-pick[open]');
      assert.equal(await tab.inputValue('.ui-pick input'), 's');
      await tab.keyboard.press('Escape');
      assert.equal(await value(tab), 'f7');
      await tab.keyboard.press('Enter');
      await tab.keyboard.type('nothing like it');
      assert.equal(await tab.textContent('.ui-pick [role="status"]'), TEXTS.nothing);
      await tab.keyboard.press('Enter');
      assert.equal(await value(tab), 'f7', 'nothing to take');
      await tab.click('.ui-pick button');
      assert.deepEqual(posts, [], 'no key of it saved the form');
      assert.deepEqual(violations, []);
      await tab.close();
    });

    await t.test('a scanner\'s Enter in a code box goes to the next box; the form is not saved', async () => {
      const { tab } = await open(PHONE);
      await tab.fill('input[name="lot"]', 'l-204');
      await tab.press('input[name="lot"]', 'Enter');
      assert.equal(await tab.evaluate(() => document.activeElement?.getAttribute('name')), 'amount');
      assert.deepEqual(posts, []);
      // in a box that is no code Enter saves, with the form's own button, never the one that goes on to the next
      await tab.press('input[name="amount"]', 'Enter');
      await tab.waitForSelector('#posted');
      assert.equal(new URLSearchParams(posts.pop()).has('_again'), false);
      await tab.close();
    });

    await t.test('the button pressed says it saves, every button waits, and the answer knows which it was', async () => {
      const { tab } = await open(PHONE);
      let answer: () => void = () => undefined;
      await tab.route('**/save', (route) => new Promise<void>((done) => { answer = () => { void route.continue().then(done); }; }));
      await tab.click('.ui-form-bar button[name="_again"]');
      await tab.waitForSelector('.ui-form-bar button[data-saving]');
      assert.deepEqual(await tab.evaluate(() => [...document.querySelectorAll<HTMLButtonElement>('.ui-form-bar button')].map((each) => [each.name, each.hasAttribute('data-saving'), each.disabled])),
        [['_again', true, true], ['', false, true]]);
      answer();
      await tab.waitForSelector('#posted');
      assert.equal(new URLSearchParams(posts.at(-1)).get('_again'), '1');
      await tab.close();
    });
  } finally {
    await browser.close();
    server.close();
  }
});
