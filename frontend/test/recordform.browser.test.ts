// The record form island in a real browser (Playwright; skipped where there is no Chrome or Edge, never under CI=1), with a
// two-tab form whose second tab came back from the server with an error. It holds: the tab with the error is open and the
// first invalid field has the focus; the other tab's panel is in the page but hidden and out of the focus order; the
// fields of every tab are posted; a submit is busy (its button off and aria-busy) until the browser comes back to the
// page from its history (pageshow); no CSP violation and no serious axe finding in any theme. Test code only.
import { test, type TestContext } from 'node:test';
import assert from 'node:assert/strict';

import type { Browser, Page } from 'playwright-core';

import { BROWSERS, FIREFOXES, browser as launch, firefoxBrowser, skipWithout } from './browsers.js';
import { axe, islandPage, serve, watchCsp } from './island-page.js';

const skipWithoutFirefox = () => (skipWithout(FIREFOXES) === false ? false : 'no Firefox on this machine');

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

// A weighing's form: every number is a refresh field (WeighingForm.refresh_on); a change posts a draft.
const weighing = (extra: Record<string, unknown> = {}) => ({
  ...PROPS, updating: 'Updating…', ...extra,
  form: { ...PROPS.form, tabs: [{ key: 'weighing', label: 'Weighing', help: null, hasErrors: false, fieldsets: [{ label: '', help: null, fields: [
    { ...field('sample_count', 'Fish weighed', 'number'), widget: { kind: 'number', name: 'sample_count', value: '', attrs: { 'data-refresh': '_draft' } } },
    { ...field('avg_weight_g', 'Average weight (g)', 'text'), widget: { kind: 'text', name: 'avg_weight_g', value: '60', attrs: { 'data-refresh': '_draft' } } },
  ] }] }] },
});
// A form of its own beside it (an experiment's design): a factor's name is a refresh field, Add factor a button of its body.
const design = () => ({
  ...weighing(),
  panels: [{ key: 'design', label: null, tab: 'weighing', hasErrors: false, blocks: [{
    kind: 'form', action: '/design', label: 'Design', hidden: [], errors: [], actions: [], parts: [
      { kind: 'fields', fields: [{ ...field('factors-0-name', 'Factor', 'text'), widget: { kind: 'text', name: 'factors-0-name', value: '', attrs: { 'data-refresh': '_draft' } } }] },
      { kind: 'button', label: 'Add factor', name: 'add', value: 'factor', primary: false, disabled: false },
    ] }] }],
});

/** The page of `props` in `engine` (`touch`: a phone's screen, taps), every POST the server got kept (`posted`), and every
 * submit the page fired logged in it (`submits`: a draft's, with its marker, or a press's, with its submitter): what the
 * gate decided, seen before the browser and the server decide anything (review D4-2). */
async function opened(engine: Browser, props: unknown, touch = false) {
  const posted: string[] = [];
  const server = await serve((theme, language) => islandPage('recordform', props, theme, language, 'Sampling weigh-in'), posted);
  const where = server.address();
  const context = await engine.newContext({ viewport: touch ? { width: 390, height: 844 } : { width: 1440, height: 900 }, hasTouch: touch });
  const tab = await context.newPage();
  await tab.addInitScript(() => {
    const log: { draft: boolean; submitter: string | null }[] = [];
    (window as unknown as { __submits: typeof log }).__submits = log;
    document.addEventListener('submit', (event) => {
      const form = event.target as HTMLFormElement;
      log.push({ draft: Boolean(form.querySelector('input[data-draft]')), submitter: (event as SubmitEvent).submitter?.textContent ?? null });
    }, true);
  });
  await tab.goto(`http://127.0.0.1:${typeof where === 'object' && where ? where.port : 0}/page/industry/en`);
  await tab.waitForSelector('[data-island="recordform"][data-mounted] form');
  const submits = () => tab.evaluate(() => (window as unknown as { __submits: { draft: boolean; submitter: string | null }[] }).__submits);
  return { tab, posted, submits, close: async () => { await context.close(); server.close(); } };
}
const pause = (ms: number) => new Promise((done) => setTimeout(done, ms));
/** Until the server has a draft's body (five seconds at most). */
async function drafted(posted: string[]) {
  const deadline = Date.now() + 5000;
  while (!posted.some((body) => body.includes('_draft=')) && Date.now() < deadline) await pause(50);
  assert.ok(posted.some((body) => body.includes('_draft=')), 'the draft reached the server');
}
/** A press as a person makes it: the button held down 150 ms (Playwright's click holds it for none). */
async function humanPress(tab: Page, selector: string) {
  const box = await tab.locator(selector).boundingBox();
  if (!box) throw new Error(`${selector} is not drawn`);
  await tab.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
  await tab.mouse.down();
  await pause(150);
  await tab.mouse.up();
}
const inert = (tab: Page, selector: string) => tab.evaluate((each) => Boolean(document.querySelector(each)?.closest('[inert]')), selector);

/** Until the server has a POST that is no draft (or five seconds): the bodies it got. */
async function saved(posted: string[]): Promise<string[]> {
  const deadline = Date.now() + 5000;
  while (!posted.some((body) => !body.includes('_draft=')) && Date.now() < deadline) await new Promise((done) => setTimeout(done, 100));
  await new Promise((done) => setTimeout(done, 300));        // a draft sent after it would come now
  return posted;
}

/** A press right after a refresh field is the press, in every engine (reviews D2-1, D3-1, D3-3): Save clicked, Enter in the
 * field, a button of a form of its own (Add factor). What the server got last is that press, never a draft. */
async function savesWin(t: TestContext, engine: Browser, name: string) {
  for (const [how, press] of [['clicked', 'click'], ['Enter in the field', 'enter']] as const) {
    await t.test(`${name}: Save ${how} right after typing a refresh field saves what was typed, no draft`, async () => {
      const page = await opened(engine, weighing());
      try {
        await page.tab.fill('input[name="avg_weight_g"]', '61');
        if (press === 'click') await page.tab.click('button[type="submit"]');
        else await page.tab.press('input[name="avg_weight_g"]', 'Enter');
        const bodies = await saved(page.posted);
        assert.ok(bodies.length, 'a POST reached the server');
        assert.doesNotMatch(bodies.at(-1) ?? '', /_draft=/, `the save is no draft: ${bodies.join(' | ')}`);
        assert.deepEqual(bodies.filter((body) => body.includes('_draft=')), [], 'no draft started under the press');
        assert.match(bodies.at(-1) ?? '', /avg_weight_g=61/);
      } finally {
        await page.close();
      }
    });
  }
  await t.test(`${name}: Save held down 150 ms right after typing a refresh field: no draft submit fires under it (D4-2)`, async () => {
    const page = await opened(engine, weighing());
    try {
      await page.tab.fill('input[name="avg_weight_g"]', '62');
      await humanPress(page.tab, 'button[type="submit"]');
      const bodies = await saved(page.posted);
      assert.deepEqual(bodies.filter((body) => body.includes('_draft=')), [], 'no draft reached the server');
      assert.match(bodies.at(-1) ?? '', /avg_weight_g=62/);
    } finally {
      await page.close();
    }
  });
  await t.test(`${name}: a tap ordered as a phone orders it (the focus moves and the click comes after the touch ends) saves, no draft (D4-1)`, async () => {
    const page = await opened(engine, weighing());
    try {
      await page.tab.fill('input[name="avg_weight_g"]', '66');
      // Chrome Android and iOS Safari: pointerdown and pointerup with the touch, then, in a later task, the focus change
      // (the field's change) and the click (headless taps run them all in one task, so they cannot show it)
      const drafting = await page.tab.evaluate(() => new Promise<boolean>((done) => {
        const button = document.querySelector('button[type="submit"]') as HTMLButtonElement;
        const field = document.querySelector('input[name="avg_weight_g"]') as HTMLInputElement;
        const touch = { bubbles: true, composed: true, isPrimary: true, button: 0, pointerType: 'touch' };
        button.dispatchEvent(new PointerEvent('pointerdown', touch));
        button.dispatchEvent(new PointerEvent('pointerup', { ...touch, button: 0 }));
        setTimeout(() => {
          field.blur();                     // the focus leaves the field: its change
          // what the page sent at that moment: a draft submit here is the race (it may lose or win against the click)
          const raced = (window as unknown as { __submits: { draft: boolean }[] }).__submits.some((each) => each.draft);
          button.click();                   // the tap's click
          done(raced);
        }, 30);
      }));
      assert.equal(drafting, false, 'no draft submit fired between the touch and its click');
      const bodies = await saved(page.posted);
      assert.deepEqual(bodies.filter((body) => body.includes('_draft=')), [], `no draft: ${bodies.join(' | ')}`);
      assert.match(bodies.at(-1) ?? '', /avg_weight_g=66/);
    } finally {
      await page.close();
    }
  });
  await t.test(`${name}: a press dragged off Save sends nothing but the draft it held, once (D4-2)`, async () => {
    const page = await opened(engine, weighing());
    try {
      await page.tab.fill('input[name="avg_weight_g"]', '63');
      const box = await page.tab.locator('button[type="submit"]').boundingBox();
      if (!box) throw new Error('no submit');
      await page.tab.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
      await page.tab.mouse.down();
      await pause(150);
      await page.tab.mouse.move(20, 20, { steps: 5 });              // off the button, inside the page
      await page.tab.mouse.up();
      const deadline = Date.now() + 5000;
      while (!page.posted.length && Date.now() < deadline) await pause(100);
      await pause(500);
      // nothing is saved, and the draft the press held is sent once. Gecko does not move the focus to a pressed button, so
      // there the field keeps it, says no change and nothing is held: no draft at all is right too
      assert.ok(page.posted.every((body) => body.includes('_draft=avg_weight_g')), `no save: ${page.posted.join(' | ')}`);
      assert.ok(name === 'Firefox' ? page.posted.length <= 1 : page.posted.length === 1, `one draft: ${page.posted.join(' | ')}`);
    } finally {
      await page.close();
    }
  });
  await t.test(`${name}: Save pressed while a draft loads (the draft started before, by Tab) saves; the draft gives way (D4-3)`, async () => {
    const page = await opened(engine, weighing());
    try {
      const box = await page.tab.locator('button[type="submit"]').boundingBox();
      if (!box) throw new Error('no submit');
      await page.tab.fill('input[name="avg_weight_g"]', '64');
      // the field says it changed (as leaving it does): the draft starts; not awaited, the page navigates
      void page.tab.evaluate(() => {
        document.querySelector('input[name="avg_weight_g"]')?.dispatchEvent(new Event('change', { bubbles: true }));
      }).catch(() => undefined);
      await drafted(page.posted);                       // at the server, answered two seconds late: still loading
      // a click by raw input: the page cannot be read while its draft navigates
      await page.tab.mouse.click(box.x + box.width / 2, box.y + box.height / 2);
      const bodies = await saved(page.posted);
      assert.doesNotMatch(bodies.at(-1) ?? '', /_draft=/, `the last body is the save: ${bodies.join(' | ')}`);
      assert.match(bodies.at(-1) ?? '', /avg_weight_g=64/);
      await page.tab.waitForSelector('#posted', { timeout: 5000 });
    } finally {
      await page.close();
    }
  });
  await t.test(`${name}: Add factor pressed right after typing a factor's name adds it, no draft`, async () => {
    const page = await opened(engine, design());
    try {
      await page.tab.fill('input[name="factors-0-name"]', 'Diet');
      await page.tab.click('button[name="add"]');
      const bodies = await saved(page.posted);
      assert.ok(bodies.length, 'a POST reached the server');
      assert.doesNotMatch(bodies.at(-1) ?? '', /_draft=/, `the press is no draft: ${bodies.join(' | ')}`);
      assert.deepEqual(bodies.filter((body) => body.includes('_draft=')), [], 'no draft started under the press');
      assert.match(bodies.at(-1) ?? '', /add=factor/);
      assert.match(bodies.at(-1) ?? '', /factors-0-name=Diet/);
    } finally {
      await page.close();
    }
  });
}

test('a press after a refresh field wins in Firefox too (Gecko refuses a second submit while the first loads)', { skip: skipWithoutFirefox() }, async (t) => {
  const engine = await firefoxBrowser();
  try {
    await savesWin(t, engine, 'Firefox');
  } finally {
    await engine.close();
  }
});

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

    await t.test('back from a draft refresh the field that changed has the focus; a switched-off submit cannot be pressed', async () => {
      const page = await opened(browser, weighing({ focus: 'avg_weight_g', submitDisabled: true }));
      try {
        await page.tab.waitForFunction(() => document.activeElement?.getAttribute('name') === 'avg_weight_g', undefined, { timeout: 5000 });
        assert.equal(await page.tab.evaluate(() => (document.querySelector('button[type="submit"]') as HTMLButtonElement).disabled), true);
      } finally {
        await page.close();
      }
    });

    await t.test('a draft closes the fields, says it is updating, never closes a button or the way back; Esc or history opens them', async () => {
      const page = await opened(browser, weighing());
      try {
        await page.tab.evaluate(() => { document.querySelector('form')?.addEventListener('submit', (event) => event.preventDefault()); });
        await page.tab.fill('input[name="sample_count"]', '20');
        await page.tab.press('input[name="sample_count"]', 'Tab');
        await page.tab.waitForFunction(() => Boolean(document.querySelector('input[name="sample_count"]')?.closest('[inert]')), undefined, { timeout: 5000 });
        assert.equal(await inert(page.tab, 'button[type="submit"]'), false, 'the submit stays pressable');
        assert.equal(await inert(page.tab, 'a[href="/tasks/"]'), false, 'Cancel stays a way back');
        assert.equal(await page.tab.evaluate(() => (document.querySelector('button[type="submit"]') as HTMLButtonElement).disabled), false,
          'a draft does not switch the submit off');
        assert.equal(await page.tab.locator('[role="status"]:has-text("Updating…")').count(), 1, 'said, politely, while it loads');
        await page.tab.evaluate(() => window.dispatchEvent(new PageTransitionEvent('pageshow', { persisted: true })));
        assert.equal(await inert(page.tab, 'input[name="sample_count"]'), false, 'back from history: open');
        assert.equal(await page.tab.locator('input[name="_draft"]').count(), 0);
        assert.equal(await page.tab.locator('[role="status"]:has-text("Updating…")').count(), 0);
        // a draft the person stops (Esc: the load is stopped, no page comes) opens the fields again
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
      const page = await opened(browser, weighing());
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

    await t.test('a save the person stops (Esc) is not busy for good, and says it may already be recorded (D3-4, D4-4)', async () => {
      const stopped = 'The save was stopped; it may already be recorded: check the list before saving again.';
      const page = await opened(browser, weighing({ stopped }));
      try {
        await page.tab.evaluate(() => { document.querySelector('form')?.addEventListener('submit', (event) => event.preventDefault()); });
        await page.tab.click('button[type="submit"]');
        await page.tab.waitForFunction(() => (document.querySelector('button[type="submit"]') as HTMLButtonElement).disabled, undefined, { polling: 50 });
        assert.equal(await page.tab.locator('[role="alert"]', { hasText: stopped }).count(), 0, 'not before Esc');
        await page.tab.keyboard.press('Escape');
        await page.tab.waitForFunction(() => !(document.querySelector('button[type="submit"]') as HTMLButtonElement).disabled, undefined, { timeout: 5000 });
        assert.equal(await page.tab.locator('[role="alert"]', { hasText: stopped }).count(), 1, 'said as an alert');
      } finally {
        await page.close();
      }
    });

    await t.test('Esc stops a draft that is really loading: the page stays the form, its fields open again (D4-2)', async () => {
      const page = await opened(browser, weighing());
      try {
        await page.tab.fill('input[name="sample_count"]', '20');
        // not awaited: Playwright would wait for the navigation the Tab starts, until the draft's page came
        void page.tab.press('input[name="sample_count"]', 'Tab').catch(() => undefined);
        // the draft is at the server, which answers it two seconds late (the page cannot be read while it navigates)
        await drafted(page.posted);
        await page.tab.keyboard.press('Escape');
        await pause(3000);
        assert.equal(await page.tab.locator('#posted').count(), 0, 'the draft\'s page never came: the load was stopped');
        assert.equal(await inert(page.tab, 'input[name="sample_count"]'), false, 'the fields are open');
      } finally {
        await page.close();
      }
    });

    await t.test('a tap on Save right after typing a refresh field (a phone, a tablet): no draft submit fires (D4-1)', async () => {
      const page = await opened(browser, weighing(), true);
      try {
        await page.tab.fill('input[name="avg_weight_g"]', '65');
        await page.tab.tap('button[type="submit"]');
        const bodies = await saved(page.posted);
        assert.deepEqual((await page.submits().catch(() => [])).filter((each) => each.draft), [], 'no draft submit in the page');
        assert.deepEqual(bodies.filter((body) => body.includes('_draft=')), [], `no draft reached the server: ${bodies.join(' | ')}`);
        assert.match(bodies.at(-1) ?? '', /avg_weight_g=65/);
      } finally {
        await page.close();
      }
    });

    await savesWin(t, browser, 'Chrome');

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
