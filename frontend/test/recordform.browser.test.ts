// The record form island in a real browser (Playwright; skipped where there is no Chrome or Edge, never under CI=1), with a
// two-tab form whose second tab came back from the server with an error. It holds: the tab with the error is open and the
// first invalid field has the focus; the other tab's panel is in the page but hidden and out of the focus order; the
// fields of every tab are posted; a submit is busy (its button off and aria-busy) until the browser comes back to the
// page from its history (pageshow); no CSP violation and no serious axe finding in any theme. Test code only.
import { test } from 'node:test';
import assert from 'node:assert/strict';

import { BROWSERS, browser as launch, skipWithout } from './browsers.js';
import { axe, islandPage, serve, watchCsp } from './island-page.js';

const THEMES = ['industry', 'fjord', 'polarnatt', 'nordlys', 'tang', 'laks'];
const field = (name: string, label: string, kind: string, extra: Record<string, unknown> = {}) => ({
  name, label, help: null, required: true, disabled: false, fieldset: false, errors: [], initial: null,
  widget: { kind, name, value: '', attrs: { required: true }, ...extra }, ...('errors' in extra ? { errors: extra.errors } : {}),
});
const PROPS = {
  form: {
    action: '/save', multipart: false, errors: [], hidden: [{ name: 'version', value: 3, kind: 'hidden' }],
    tabs: [
      { key: 'general', label: 'General', help: null, hasErrors: false, fieldsets: [{ label: '', help: null, fields: [
        { ...field('title', 'Title', 'text'), widget: { kind: 'text', name: 'title', value: 'Clean the pond', attrs: { required: true, maxlength: 200 } } },
      ] }] },
      { key: 'where', label: 'Where', help: null, hasErrors: true, fieldsets: [{ label: '', help: null, fields: [
        { ...field('site', 'Site', 'select'), errors: ['Choose a site.'], widget: { kind: 'select', name: 'site', value: [''], attrs: { required: true },
          groups: [{ label: null, options: [{ value: '', label: '---------', selected: true, attrs: {} }, { value: '1', label: 'Test Site North', selected: false, attrs: {} }] }] } },
      ] }] },
    ],
  },
  csrfToken: 'test-token', submit: 'Create task', cancel: { href: '/tasks/', label: 'Cancel' }, optional: 'optional',
  tabsLabel: 'Task form sections', hasErrors: '(has errors)', delete: null, history: null,
};

test('the record form in a browser', { skip: skipWithout(BROWSERS) }, async (t) => {
  const server = await serve((theme, language) => islandPage('recordform', PROPS, theme, language, 'New task'));

  const address = server.address();
  const origin = `http://127.0.0.1:${typeof address === 'object' && address ? address.port : 0}`;
  const browser = await launch();
  try {
    await t.test('the tab with the error is open, the invalid field has the focus, the other tab is hidden and inert', async () => {
      const tab = await browser.newPage({ viewport: { width: 1440, height: 900 } });
      await tab.goto(`${origin}/page/industry/en`);
      await tab.waitForSelector('[data-island="recordform"][data-mounted] form');
      assert.equal(await tab.getAttribute('[role="tab"][data-key="where"], [role="tab"]:nth-child(2)', 'aria-selected'), 'true');
      assert.equal(await tab.evaluate(() => document.activeElement?.getAttribute('name')), 'site');
      const hidden = await tab.evaluate(() => [...document.querySelectorAll('.ui-tab-panel')].map((panel) => [
        panel.hasAttribute('inert'), getComputedStyle(panel).display === 'none', Boolean(panel.querySelector('[name="title"]'))]));
      assert.deepEqual(hidden.find((each) => each[2]), [true, true, true], 'the General panel is in the page, inert and hidden');
      for (let press = 0; press < 12; press += 1) {
        await tab.keyboard.press('Tab');
        assert.notEqual(await tab.evaluate(() => document.activeElement?.getAttribute('name')), 'title', 'Tab never reaches a hidden tab');
      }
      const data = await tab.evaluate(() => [...new FormData(document.querySelector('form') as HTMLFormElement).keys()].sort());
      assert.deepEqual(data, ['csrfmiddlewaretoken', 'site', 'title', 'version'], 'every tab\'s fields are posted');
      await tab.close();
    });

    await t.test('a submit is busy until the page comes back from history', async () => {
      const tab = await browser.newPage();
      await tab.goto(`${origin}/page/industry/en`);
      await tab.waitForSelector('[data-mounted] form');
      await tab.selectOption('select[name="site"]', '1');
      // the browser's own sending is held (a listener on the form runs before React's at the root, which still sees the
      // submit), so the page stays to be looked at; what is sent is the first test's FormData
      await tab.evaluate(() => { document.querySelector('form')?.addEventListener('submit', (event) => event.preventDefault()); });
      await tab.click('button[type="submit"]');
      const state = () => tab.evaluate(() => {
        const button = document.querySelector('button[type="submit"]') as HTMLButtonElement;
        return [button.disabled, button.getAttribute('aria-busy')];
      });
      await tab.waitForFunction(() => (document.querySelector('button[type="submit"]') as HTMLButtonElement).disabled, undefined, { polling: 50 });
      assert.deepEqual(await state(), [true, 'true']);
      await tab.evaluate(() => window.dispatchEvent(new PageTransitionEvent('pageshow', { persisted: true })));
      await tab.waitForFunction(() => !(document.querySelector('button[type="submit"]') as HTMLButtonElement).disabled, undefined, { polling: 50 });
      assert.deepEqual(await state(), [false, null]);
      await tab.close();
    });

    await t.test('an error on a group of boxes (a fieldset) puts the focus on its first box (review F10)', async () => {
      const grouped = {
        ...PROPS,
        form: { ...PROPS.form, tabs: [{ key: 'general', label: 'General', help: null, hasErrors: true, fieldsets: [{ label: '', help: null, fields: [
          { ...field('supplies', 'Supplies', 'checks'), errors: ['Choose at least one.'], fieldset: true, widget: { kind: 'checks', name: 'supplies', value: [],
            attrs: {}, groups: [{ label: null, options: [{ value: 'a', label: 'Test feed', selected: false, attrs: {} },
              { value: 'b', label: 'Test oxygen', selected: false, attrs: {} }] }] } },
        ] }] }] },
      };
      const other = await serve((theme, language) => islandPage('recordform', grouped, theme, language, 'New supplier'));
      const where = other.address();
      const tab = await browser.newPage({ viewport: { width: 1440, height: 900 } });
      try {
        await tab.goto(`http://127.0.0.1:${typeof where === 'object' && where ? where.port : 0}/page/industry/en`);
        await tab.waitForSelector('[data-island="recordform"][data-mounted] form');
        await tab.waitForFunction(() => document.activeElement?.getAttribute('name') === 'supplies', undefined, { timeout: 5000 });
        assert.equal(await tab.evaluate(() => (document.activeElement as HTMLInputElement).value), 'a');
      } finally {
        await tab.close();
        other.close();
      }
    });

    // A weighing's form: every number is a refresh field (WeighingForm.refresh_on); a change posts a draft.
    const weighing = (extra: Record<string, unknown> = {}) => ({
      ...PROPS, ...extra,
      form: { ...PROPS.form, tabs: [{ key: 'weighing', label: 'Weighing', help: null, hasErrors: false, fieldsets: [{ label: '', help: null, fields: [
        { ...field('sample_count', 'Fish weighed', 'number'), widget: { kind: 'number', name: 'sample_count', value: '', attrs: { 'data-refresh': '_draft' } } },
        { ...field('avg_weight_g', 'Average weight (g)', 'text'), widget: { kind: 'text', name: 'avg_weight_g', value: '60', attrs: { 'data-refresh': '_draft' } } },
      ] }] }] },
    });
    const opened = async (props: unknown) => {
      const other = await serve((theme, language) => islandPage('recordform', props, theme, language, 'Sampling weigh-in'));
      const where = other.address();
      const tab = await browser.newPage({ viewport: { width: 1440, height: 900 } });
      const posted: string[] = [];
      tab.on('request', (request) => { if (request.method() === 'POST') posted.push(request.postData() ?? ''); });
      await tab.goto(`http://127.0.0.1:${typeof where === 'object' && where ? where.port : 0}/page/industry/en`);
      await tab.waitForSelector('[data-island="recordform"][data-mounted] form');
      return { tab, posted, close: async () => { await tab.close(); other.close(); } };
    };
    const inert = (tab: import('playwright-core').Page, selector: string) => tab.evaluate((each) => Boolean(document.querySelector(each)?.closest('[inert]')), selector);

    await t.test('back from a draft refresh the field that changed has the focus; a switched-off submit cannot be pressed', async () => {
      const page = await opened(weighing({ focus: 'avg_weight_g', submitDisabled: true }));
      try {
        await page.tab.waitForFunction(() => document.activeElement?.getAttribute('name') === 'avg_weight_g', undefined, { timeout: 5000 });
        assert.equal(await page.tab.evaluate(() => (document.querySelector('button[type="submit"]') as HTMLButtonElement).disabled), true);
      } finally {
        await page.close();
      }
    });

    await t.test('a draft closes the fields to typing, never the buttons or the way back; history or Esc opens them again', async () => {
      const page = await opened(weighing());
      try {
        await page.tab.evaluate(() => { document.querySelector('form')?.addEventListener('submit', (event) => event.preventDefault()); });
        await page.tab.fill('input[name="sample_count"]', '20');
        await page.tab.press('input[name="sample_count"]', 'Tab');
        await page.tab.waitForFunction(() => Boolean(document.querySelector('input[name="sample_count"]')?.closest('[inert]')), undefined, { timeout: 5000 });
        assert.equal(await inert(page.tab, 'button[type="submit"]'), false, 'the submit stays pressable');
        assert.equal(await inert(page.tab, 'a[href="/tasks/"]'), false, 'Cancel stays a way back');
        assert.equal(await page.tab.evaluate(() => (document.querySelector('button[type="submit"]') as HTMLButtonElement).disabled), false,
          'a draft does not switch the submit off');
        await page.tab.evaluate(() => window.dispatchEvent(new PageTransitionEvent('pageshow', { persisted: true })));
        assert.equal(await inert(page.tab, 'input[name="sample_count"]'), false, 'back from history: open');
        assert.equal(await page.tab.locator('input[name="_draft"]').count(), 0);
        // a draft the person stops (Esc: the browser drops the navigation, no page comes) opens the fields again
        await page.tab.fill('input[name="sample_count"]', '21');
        await page.tab.press('input[name="sample_count"]', 'Tab');
        await page.tab.waitForFunction(() => Boolean(document.querySelector('input[name="sample_count"]')?.closest('[inert]')), undefined, { timeout: 5000 });
        await page.tab.keyboard.press('Escape');
        await page.tab.waitForFunction(() => !document.querySelector('input[name="sample_count"]')?.closest('[inert]'), undefined, { timeout: 5000 });
        assert.equal(await page.tab.locator('input[name="_draft"]').count(), 0);
      } finally {
        await page.close();
      }
    });

    await t.test('a draft is sent once however often its field says it changed', async () => {
      const page = await opened(weighing());
      try {
        await page.tab.evaluate(() => { document.querySelector('form')?.addEventListener('submit', (event) => event.preventDefault()); });
        await page.tab.evaluate(() => {
          const input = document.querySelector('input[name="sample_count"]') as HTMLInputElement;
          input.value = '5';
          input.dispatchEvent(new Event('change', { bubbles: true }));
          input.dispatchEvent(new Event('change', { bubbles: true }));
        });
        assert.equal(await page.tab.locator('input[name="_draft"]').count(), 1);
      } finally {
        await page.close();
      }
    });

    for (const [how, press] of [['clicked', 'click'], ['Enter in the field', 'enter']] as const) {
      await t.test(`Save ${how} right after typing a refresh field saves what was typed, the draft gives way (review D2-1)`, async () => {
        const page = await opened(weighing());
        try {
          await page.tab.fill('input[name="avg_weight_g"]', '61');
          if (press === 'click') await page.tab.click('button[type="submit"]');
          else await page.tab.press('input[name="avg_weight_g"]', 'Enter');
          await page.tab.waitForFunction(() => document.readyState === 'complete');
          const deadline = Date.now() + 5000;
          while (!page.posted.some((body) => !body.includes('_draft=')) && Date.now() < deadline) await new Promise((done) => setTimeout(done, 100));
          const last = page.posted.at(-1) ?? '';
          assert.ok(page.posted.length, 'a POST was sent');
          assert.doesNotMatch(last, /_draft=/, `the save is no draft: ${page.posted.join(' | ')}`);
          assert.match(last, /avg_weight_g=61/);
        } finally {
          await page.close();
        }
      });
    }

    for (const theme of THEMES) {
      await t.test(`${theme}: no CSP violation, no serious axe finding`, async () => {
        const tab = await browser.newPage({ viewport: { width: 1440, height: 900 } });
        const violations = await watchCsp(tab);
        await tab.goto(`${origin}/page/${theme}/en`);
        await tab.waitForSelector('[data-mounted] form');
        await tab.click('[role="tab"] >> nth=0');
        assert.deepEqual(violations, [], 'CSP violations');
        assert.deepEqual(await axe(tab, origin), [], 'axe');
        assert.deepEqual(violations, [], 'CSP violations after axe');
        await tab.close();
      });
    }
  } finally {
    await browser.close();
    server.close();
  }
});
