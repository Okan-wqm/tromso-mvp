// The record form island in a real browser (Playwright; skipped where there is no Chrome or Edge, never under CI=1), with a
// two-tab form whose second tab came back from the server with an error. It holds: the tab with the error is open and the
// first invalid field has the focus; the other tab's panel is in the page but hidden and out of the focus order; the
// fields of every tab are posted; a submit is busy (its button off and aria-busy) until the browser comes back to the
// page from its history (pageshow); no CSP violation and no serious axe finding in any theme. Test code only.
import { test, type TestContext } from 'node:test';
import assert from 'node:assert/strict';

import type { Browser, Page, Route } from 'playwright-core';

import { BROWSERS, FIREFOXES, browser as launch, firefoxBrowser, skipWithout } from './browsers.js';
import { axe, fieldsOf, islandPage, serve, TEXTS, watchCsp } from './island-page.js';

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

// A weighing's form: every number is a refresh field (WeighingForm.refresh_on); a change posts a draft. Its one-time token
// travels hidden, as a create dialog's does.
const TOKEN = '6f1c2e0a-3b4d-4e5f-8a9b-0c1d2e3f4a5b';
const weighing = (extra: Record<string, unknown> = {}) => ({
  ...PROPS, ...extra,
  form: { ...PROPS.form, hidden: [...PROPS.form.hidden, { name: 'token', value: TOKEN, kind: 'hidden' }],
    tabs: [{ key: 'weighing', label: 'Weighing', help: null, hasErrors: false, fieldsets: [{ label: '', help: null, fields: [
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

/** The page the server answers a draft with: the same form, every field holding what was sent. */
function echo(props: unknown, body: URLSearchParams): string {
  const walk = (at: unknown): unknown => {
    if (Array.isArray(at)) return at.map(walk);
    if (!at || typeof at !== 'object') return at;
    const copy = Object.fromEntries(Object.entries(at).map(([key, value]) => [key, walk(value)]));
    if (typeof copy['name'] === 'string' && 'value' in copy && 'kind' in copy && body.has(copy['name'])) copy['value'] = body.get(copy['name']);
    return copy;
  };
  return islandPage('recordform', walk(props), 'industry', 'en', 'Sampling weigh-in');
}

interface Submitted { draft: boolean; submitter: string | null }

/** The page of `props` in `engine` (`touch`: a phone's screen, taps), every POST the server got kept (`posted`), and every
 * sending the page started logged (`submits`: a draft's, a request of the page with its marker, or a press's, a submit with
 * its submitter): what the gate decided, seen before the browser and the server decide anything (review D4-2). The log is kept here, in the test, as
 * each submit fires (a binding the page calls), so a page that navigated away has not taken it along (review D5-3); the
 * page keeps its own copy too (`__submits`), for a test that must read it in the middle of a task. */
async function opened(engine: Browser, props: unknown, touch = false, drawn = (html: string) => html) {
  const posted: string[] = [];
  const logged: Submitted[] = [];
  const server = await serve((theme, language) => islandPage('recordform', props, theme, language, 'Sampling weigh-in'), posted, (body) => drawn(echo(props, body)));
  const where = server.address();
  const context = await engine.newContext({ viewport: touch ? { width: 390, height: 844 } : { width: 1440, height: 900 }, hasTouch: touch });
  await context.exposeBinding('__submitted', (_source, entry: Submitted) => { logged.push(entry); });
  const tab = await context.newPage();
  await tab.addInitScript(() => {
    const log: Submitted[] = [];
    (window as unknown as { __submits: typeof log }).__submits = log;
    const keep = (entry: Submitted) => {
      log.push(entry);
      void (window as unknown as { __submitted: (each: Submitted) => Promise<void> }).__submitted(entry);
    };
    document.addEventListener('submit', (event) => { keep({ draft: false, submitter: (event as SubmitEvent).submitter?.textContent ?? null }); }, true);
    const { fetch } = window;
    window.fetch = (...request) => {
      const body = request[1]?.body;
      if (body instanceof FormData && body.has('_draft')) keep({ draft: true, submitter: null });
      return fetch(...request);
    };
  });
  await tab.goto(`http://127.0.0.1:${typeof where === 'object' && where ? where.port : 0}/page/industry/en`);
  await tab.waitForSelector('[data-island="recordform"][data-mounted] form');
  return { tab, posted, submits: () => [...logged], close: async () => { await context.close(); server.close(); } };
}
/** `text` typed into the field as a person types it (its old value selected and typed over). Playwright's fill sets the
 * value by script in Firefox, which Gecko never counts as the person's change: no change event when the field is left,
 * so no draft (review D5-2, found with ci/newlook-dialogs3-ffprobe: `document.hasFocus()` is true there, and typing drafts). */
async function typed(tab: Page, selector: string, text: string) {
  await tab.click(selector);
  await tab.locator(selector).selectText();
  await tab.keyboard.type(text);
}
/** No answer to a form comes any more: it stays on its way. */
const hang = (tab: Page) => tab.route('**/*', (route) => (route.request().method() === 'POST' ? undefined : route.continue()));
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
 * field, a button of a form of its own (Add factor). What the server got last is that press, never a draft. First the
 * harness proves it can draft at all in the engine (typing, then Tab): without that, a "no draft" below proves nothing
 * (review D5-2). */
async function savesWin(t: TestContext, engine: Browser, name: string) {
  await t.test(`${name}: the harness drafts: typing in a refresh field, then Tab, sends a draft (else nothing below bites)`, async () => {
    const page = await opened(engine, weighing());
    try {
      await typed(page.tab, 'input[name="avg_weight_g"]', '60.5');
      await page.tab.keyboard.press('Tab');
      await drafted(page.posted);
      assert.ok(page.submits().some((each) => each.draft), 'the page fired the draft');
    } finally {
      await page.close();
    }
  });
  for (const [how, press] of [['clicked', 'click'], ['Enter in the field', 'enter']] as const) {
    await t.test(`${name}: Save ${how} right after typing a refresh field saves what was typed, no draft`, async () => {
      const page = await opened(engine, weighing());
      try {
        await typed(page.tab, 'input[name="avg_weight_g"]', '61');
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
  await t.test(`${name}: Save held down 150 ms right after typing a refresh field: no draft starts under it (D4-2)`, async () => {
    const page = await opened(engine, weighing());
    try {
      await typed(page.tab, 'input[name="avg_weight_g"]', '62');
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
      await typed(page.tab, 'input[name="avg_weight_g"]', '66');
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
          button.click();                   // the tap's click
          // what the page sent at that moment: a draft here is the race (it may lose or win against the click)
          done((window as unknown as { __submits: { draft: boolean }[] }).__submits.some((each) => each.draft));
        }, 30);
      }));
      assert.equal(drafting, false, 'no draft started between the touch and its click');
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
      await typed(page.tab, 'input[name="avg_weight_g"]', '63');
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
      // nothing is saved, and the draft the press held is sent once
      assert.ok(page.posted.every((body) => body.includes('_draft=avg_weight_g')), `no save: ${page.posted.join(' | ')}`);
      assert.equal(page.posted.length, 1, `one draft: ${page.posted.join(' | ')}`);
    } finally {
      await page.close();
    }
  });
  await t.test(`${name}: Save pressed while a draft loads (the draft started before, by Tab) waits for it and saves once (D4-3)`, async () => {
    const page = await opened(engine, weighing());
    try {
      await typed(page.tab, 'input[name="avg_weight_g"]', '64');
      await page.tab.keyboard.press('Tab');
      await drafted(page.posted);                       // at the server, answered two seconds late
      await humanPress(page.tab, 'button[type="submit"]');
      await humanPress(page.tab, 'button[type="submit"]');
      const bodies = await saved(page.posted);
      assert.equal(bodies.length, 2, `the draft, then one save: ${bodies.join(' | ')}`);
      assert.doesNotMatch(bodies[1] ?? '', /_draft=/);
      assert.match(bodies[1] ?? '', /avg_weight_g=64/);
      await page.tab.waitForSelector('#posted', { timeout: 5000 });
    } finally {
      await page.close();
    }
  });
  await t.test(`${name}: Add factor pressed right after typing a factor's name adds it, no draft`, async () => {
    const page = await opened(engine, design());
    try {
      await typed(page.tab, 'input[name="factors-0-name"]', 'Diet');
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
  await gateParts(t, engine, name);
}

/** What the gate decides at each of its edges, in the page (a press's events dispatched in the order the edge needs, the
 * form's sending held so the page stays): a draft held while a press lasts (`held`), a draft on its way (`sent`). Each
 * edge is pinned by a mutation that turns its subtest red (review D5-4): a pointer cancelled ends the press at once, Enter's
 * keyup ends it, a lost keyup ends it after a second, an Enter that composes (an IME) and a press of another button or
 * pointer are no press, and a new press is not ended by the fallback of the one before (D5-6). */
async function gateParts(t: TestContext, engine: Browser, name: string) {
  type Step = 'down' | 'secondary down' | 'right down' | 'up' | 'cancel' | 'change' | 'enter down' | 'composing enter down' | 'enter up'
    | `wait ${number}` | 'look';
  const run = async (steps: Step[]) => {
    const page = await opened(engine, weighing());
    try {
      return await page.tab.evaluate(async (all) => {
        const form = document.querySelector('[data-island="recordform"] form') as HTMLFormElement;
        form.addEventListener('submit', (event) => event.preventDefault());
        const button = form.querySelector('button[type="submit"]') as HTMLButtonElement;
        const field = form.querySelector('input[name="avg_weight_g"]') as HTMLInputElement;
        const seen: { held: boolean; sent: boolean }[] = [];
        const pointer = (type: string, extra: PointerEventInit = {}) => new PointerEvent(type, {
          bubbles: true, composed: true, isPrimary: true, button: 0, pointerType: 'mouse', ...extra });
        for (const step of all) {
          if (step === 'down') button.dispatchEvent(pointer('pointerdown'));
          else if (step === 'secondary down') button.dispatchEvent(pointer('pointerdown', { isPrimary: false, pointerType: 'touch' }));
          else if (step === 'right down') button.dispatchEvent(pointer('pointerdown', { button: 2 }));
          else if (step === 'up') document.body.dispatchEvent(pointer('pointerup'));     // released off the button
          else if (step === 'cancel') button.dispatchEvent(pointer('pointercancel'));
          else if (step === 'change') {
            field.value = String(Number(field.value || 0) + 1);
            field.dispatchEvent(new Event('change', { bubbles: true }));
          } else if (step === 'enter down') field.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }));
          else if (step === 'composing enter down') {
            field.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true, isComposing: true }));
          } else if (step === 'enter up') field.dispatchEvent(new KeyboardEvent('keyup', { key: 'Enter', bubbles: true }));
          else if (step.startsWith('wait ')) await new Promise((done) => setTimeout(done, Number(step.slice(5))));
          else {
            await new Promise((done) => setTimeout(done, 20));      // a change settles first (redraw.ts)
            seen.push({ held: form.dataset.held !== undefined, sent: form.dataset.drafting !== undefined });
          }
        }
        return seen;
      }, steps);
    } finally {
      await page.close();
    }
  };
  const HELD = { held: true, sent: false };
  const SENT = { held: false, sent: true };
  await t.test(`${name}: gate: a pointer cancelled ends the press at once, and the draft it held is sent`, async () => {
    assert.deepEqual(await run(['down', 'change', 'look', 'cancel', 'look']), [HELD, SENT]);
  });
  await t.test(`${name}: gate: Enter's keyup ends its press, and the draft it held is sent`, async () => {
    assert.deepEqual(await run(['enter down', 'change', 'look', 'enter up', 'wait 50', 'look']), [HELD, SENT]);
  });
  await t.test(`${name}: gate: an Enter whose keyup never comes ends its press after a second`, async () => {
    assert.deepEqual(await run(['enter down', 'change', 'wait 600', 'look', 'wait 700', 'look']), [HELD, SENT]);
  });
  await t.test(`${name}: gate: an Enter that composes (an IME's) is no press: the draft goes at once`, async () => {
    assert.deepEqual(await run(['composing enter down', 'change', 'look']), [SENT]);
  });
  await t.test(`${name}: gate: a press of another button or of a second pointer is no press: the draft goes at once`, async () => {
    assert.deepEqual(await run(['right down', 'change', 'look']), [SENT]);
    assert.deepEqual(await run(['secondary down', 'change', 'look']), [SENT]);
  });
  await t.test(`${name}: gate: a new press is not ended by the fallback still pending from the one before (D5-6)`, async () => {
    // a press released off the button (no click: its 300 ms fallback runs), then a new one 100 ms later, held past it
    assert.deepEqual(await run(['down', 'up', 'wait 100', 'down', 'change', 'wait 400', 'look', 'cancel', 'look']), [HELD, SENT]);
  });
}

test('the gate in Firefox: a press after a refresh field wins, and the harness proves first that it drafts', { skip: skipWithoutFirefox() }, async (t) => {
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
      await hang(tab);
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

    await t.test('a whole page that answers a draft gives the field that changed the focus; a switched-off submit cannot be pressed', async () => {
      const page = await opened(browser, weighing({ focus: 'avg_weight_g', submitDisabled: true }));
      try {
        await page.tab.waitForFunction(() => document.activeElement?.getAttribute('name') === 'avg_weight_g', undefined, { timeout: 5000 })
          .catch(() => assert.fail('the field that asked for the draft does not have the focus'));
        assert.equal(await page.tab.evaluate(() => (document.querySelector('button[type="submit"]') as HTMLButtonElement).disabled), true);
      } finally {
        await page.close();
      }
    });

    await t.test('while a draft is out the fields stay open, it is said, and what is typed stays in its box with the focus and the caret (UI-2)', async () => {
      const page = await opened(browser, weighing());
      let answer = () => {};                          // the draft is out until the test lets the server answer it, however slow or fast the machine
      const held = new Promise<void>((done) => { answer = done; });
      try {
        await page.tab.route('**/*', async (route) => { if (route.request().method() === 'POST') await held; await route.continue(); });
        await typed(page.tab, 'input[name="sample_count"]', '20');
        await page.tab.keyboard.press('Tab');
        await page.tab.waitForSelector('[role="status"]:has-text("Updating…")', { timeout: 5000 });     // said, politely, while it loads
        assert.equal(await inert(page.tab, 'input[name="avg_weight_g"]'), false, 'the next box is open');
        await page.tab.locator('input[name="avg_weight_g"]').selectText();
        await page.tab.keyboard.type('195');
        await page.tab.keyboard.press('ArrowLeft');
        assert.equal(await page.tab.locator('form[data-drafting]').count(), 1, 'the draft was out all the while');
        answer();
        await page.tab.waitForSelector('form:not([data-drafting])', { timeout: 5000 });
        await page.tab.keyboard.type('.');
        assert.deepEqual([await page.tab.inputValue('[name="sample_count"]'), await page.tab.inputValue('[name="avg_weight_g"]')], ['20', '19.5']);
        assert.equal(await page.tab.evaluate(() => document.activeElement?.getAttribute('name')), 'avg_weight_g');
        assert.equal(await page.tab.locator('[role="status"]:has-text("Updating…")').count(), 0);
        assert.equal(await page.tab.locator('[role="alert"]').count(), 0);
        assert.equal(page.posted.length, 1, page.posted.join(' | '));
        await page.tab.keyboard.press('Tab');       // left now: the box that draws the form asks for it with what was typed
        const deadline = Date.now() + 5000;
        while (page.posted.length < 2 && Date.now() < deadline) await pause(50);
        assert.match(page.posted[1] ?? '', /avg_weight_g=19\.5.*_draft=avg_weight_g/);
      } finally {
        await page.close();
      }
    });

    await t.test('a site changed empties the place and the batch that follows it; a choice that still fits is kept (UI-15)', async () => {
      const select = (name: string, follows: string, choices: [string, string][]) => ({ ...field(name, name, 'select'),
        widget: { kind: 'select', name, value: [''], attrs: follows ? { 'data-depends-on': follows } : {}, groups: [{ label: null, options: [
          { value: '', label: '---------', selected: true, attrs: {} },
          ...choices.map(([value, group]) => ({ value, label: value, selected: false, attrs: group ? { 'data-group': group } : {} }))] }] } });
      const page = await opened(browser, { ...PROPS, form: { ...PROPS.form, tabs: [{ key: 'general', label: 'General', help: null, hasErrors: false,
        fieldsets: [{ label: '', help: null, fields: [select('site', '', [['north', ''], ['south', ''], ['west', '']]),
          select('place', 'site', [['T-01', 'north'], ['T-02', 'south'], ['store', 'north west']]),
          select('batch', 'place', [['B-1', 'T-01 store'], ['B-2', 'T-02']])] }] }] } });
      const { tab } = page;
      const now = async () => [await tab.inputValue('[name="place"]'), await tab.inputValue('[name="batch"]'),
        await tab.locator('[name="batch"] option').allTextContents()];
      try {
        await tab.selectOption('[name="site"]', 'north');
        await tab.selectOption('[name="place"]', 'store');
        await tab.selectOption('[name="batch"]', 'B-1');
        await tab.selectOption('[name="site"]', 'west');
        assert.deepEqual(await now(), ['store', 'B-1', ['---------', 'B-1']], 'the place is of both sites');
        await tab.selectOption('[name="site"]', 'south');
        assert.deepEqual(await now(), ['', '', ['---------']]);
        await tab.selectOption('[name="place"]', 'T-02');
        assert.deepEqual(await now(), ['T-02', '', ['---------', 'B-2']]);
      } finally {
        await page.close();
      }
    });

    await t.test('a box the draft makes required keeps what is typed: the mark after its label is not what it is', async () => {
      const optional: unknown = JSON.parse(JSON.stringify(weighing()).replaceAll('"required":true', '"required":false,"optional":true'));
      const page = await opened(browser, optional, false, (html) => html.replaceAll('"required":false,"optional":true', '"required":true'));
      try {
        assert.equal(await page.tab.locator('label:has-text("Average weight") .ui-field-mark').count(), 1, 'optional at first');
        await typed(page.tab, 'input[name="sample_count"]', '20');
        await page.tab.keyboard.press('Tab');
        await page.tab.locator('input[name="avg_weight_g"]').selectText();
        await page.tab.keyboard.type('195');
        await drafted(page.posted);        // begun first: before it starts no draft is running either
        await page.tab.waitForSelector('form[data-drafting]', { state: 'detached' });
        assert.equal(await page.tab.locator('label:has-text("Average weight") .ui-field-mark').count(), 0, 'drawn as required');
        assert.equal(await page.tab.inputValue('[name="avg_weight_g"]'), '195');
      } finally {
        await page.close();
      }
    });

    await t.test('back from history nothing waits for a draft any more', async () => {
      const page = await opened(browser, weighing());
      try {
        await typed(page.tab, 'input[name="sample_count"]', '20');
        await page.tab.keyboard.press('Tab');
        await drafted(page.posted);
        await page.tab.evaluate(() => window.dispatchEvent(new PageTransitionEvent('pageshow', { persisted: true })));
        await page.tab.waitForSelector('form:not([data-drafting])', { timeout: 1000 });
        assert.equal(await page.tab.inputValue('[name="sample_count"]'), '20');
      } finally {
        await page.close();
      }
    });

    await t.test('a draft without an answer keeps the form, says so, and Save asks for it first', async () => {
      const page = await opened(browser, weighing());
      try {
        await page.tab.route('**/*', (route) => route.request().method() === 'POST' ? route.abort() : route.continue());
        await typed(page.tab, 'input[name="sample_count"]', '20');
        await page.tab.keyboard.press('Tab');
        await page.tab.waitForSelector(`[role="alert"]:has-text("${TEXTS.undrawn}")`, { timeout: 5000 });
        assert.equal(await page.tab.inputValue('[name="sample_count"]'), '20');
        await page.tab.unroute('**/*');
        await humanPress(page.tab, 'button[type="submit"]');
        const bodies = await saved(page.posted);
        assert.deepEqual(bodies.map((body) => body.includes('_draft=')), [true, false], bodies.join(' | '));
        assert.match(bodies[1] ?? '', /sample_count=20/);
      } finally {
        await page.close();
      }
    });

    await t.test('a draft is sent once however often its field says it changed', async () => {
      const page = await opened(browser, weighing());
      try {
        await page.tab.evaluate(() => {
          const input = document.querySelector('input[name="sample_count"]') as HTMLInputElement;
          input.value = '5';
          input.dispatchEvent(new Event('change', { bubbles: true }));
          input.dispatchEvent(new Event('change', { bubbles: true }));
        });
        await page.tab.waitForSelector('form:not([data-drafting])', { timeout: 5000 });
        await pause(300);
        assert.equal(page.posted.length, 1, page.posted.join(' | '));
      } finally {
        await page.close();
      }
    });

    await t.test('a form of its own drawn again leaves the page\'s other form as it was typed', async () => {
      const page = await opened(browser, design());
      try {
        await page.tab.locator('input[name="avg_weight_g"]').selectText();
        await page.tab.keyboard.type('71');
        await typed(page.tab, 'input[name="factors-0-name"]', 'Diet');
        await page.tab.keyboard.press('Tab');
        await page.tab.waitForSelector('form[action="/design"][data-drafting]', { timeout: 5000 });
        await page.tab.waitForSelector('form[action="/design"]:not([data-drafting])', { timeout: 5000 });
        assert.deepEqual([await page.tab.inputValue('[name="avg_weight_g"]'), await page.tab.inputValue('[name="factors-0-name"]')], ['71', 'Diet']);
      } finally {
        await page.close();
      }
    });

    await t.test('a save the person stops (Esc) is not busy for good, and says it may already be recorded (D3-4, D4-4)', async () => {
      const stopped = 'The save was stopped; it may already be recorded: check the list before saving again.';
      const page = await opened(browser, weighing({ stopped }));
      try {
        await hang(page.tab);
        await page.tab.click('button[type="submit"]');
        await page.tab.waitForFunction(() => (document.querySelector('button[type="submit"]') as HTMLButtonElement).disabled, undefined, { polling: 50 });
        assert.equal(await page.tab.locator('[role="alert"]', { hasText: stopped }).count(), 0, 'not before Esc');
        await page.tab.keyboard.press('Escape');
        await page.tab.waitForFunction(() => !(document.querySelector('button[type="submit"]') as HTMLButtonElement).disabled, undefined, { timeout: 5000 });
        assert.equal(await page.tab.locator('[role="alert"]', { hasText: stopped }).count(), 1, 'said as an alert');
        // the next press is the same sending: its one-time token is still in the form (review D5-4)
        assert.equal(await page.tab.evaluate(() => new FormData(document.querySelector('form') as HTMLFormElement).get('token')), TOKEN);
      } finally {
        await page.close();
      }
    });

    await t.test('a save of a form of the page\'s panels the person stops says so too, in its own form (D5-5)', async () => {
      const stopped = 'The save was stopped; it may already be recorded: check the list before saving again.';
      const page = await opened(browser, { ...design(), stopped });       // the page's word only: the panel has none of its own
      try {
        await hang(page.tab);
        await page.tab.click('button[name="add"]');
        await page.tab.waitForFunction(() => (document.querySelector('button[name="add"]') as HTMLButtonElement).disabled, undefined, { polling: 50 });
        await page.tab.keyboard.press('Escape');
        await page.tab.waitForFunction(() => !(document.querySelector('button[name="add"]') as HTMLButtonElement).disabled, undefined, { timeout: 5000 });
        assert.equal(await page.tab.locator('form[action="/design"] [role="alert"]', { hasText: stopped }).count(), 1, 'said in the panel\'s form');
        assert.equal(await page.tab.locator('[role="alert"]', { hasText: stopped }).count(), 1, 'and only there');
      } finally {
        await page.close();
      }
    });

    // FIELD, point 1: the network is cut before, during or after Save.
    const answer = (tab: Page, how: (route: Route) => unknown) =>
      tab.route('**/*', (route) => (route.request().method() === 'POST' ? how(route) : route.continue()));
    const alert = (tab: Page, text: string) => tab.waitForSelector(`[data-form-notes] [role="alert"]:has-text("${text}")`, { timeout: 5000 });
    const savable = (tab: Page) => tab.waitForSelector('button[type="submit"]:enabled:not([aria-busy])', { timeout: 5000 });
    const weight = 'input[name="avg_weight_g"]';

    await t.test('a save without an answer keeps the form as typed and says so; pressed again it is the same sending', async () => {
      const page = await opened(browser, weighing());
      try {
        await answer(page.tab, (route) => route.abort());
        await typed(page.tab, weight, '61');
        await humanPress(page.tab, 'button[type="submit"]');
        await alert(page.tab, TEXTS.resend);
        await savable(page.tab);
        assert.equal(await page.tab.inputValue(weight), '61');
        assert.equal(await inert(page.tab, weight), false, 'open to go on');
        await page.tab.unroute('**/*');
        await humanPress(page.tab, 'button[type="submit"]');
        await page.tab.waitForSelector('#posted', { timeout: 5000 });
        // the draft the press had held back, then the save, once
        assert.deepEqual(page.posted.map((body) => body.includes('_draft=')), [true, false], page.posted.join(' | '));
        assert.match(page.posted[1] ?? '', new RegExp(`token=${TOKEN}.*avg_weight_g=61`));
      } finally {
        await page.close();
      }
    });

    await t.test('with no network at all it says that nothing is saved', async () => {
      const page = await opened(browser, weighing());
      try {
        await typed(page.tab, weight, '61');
        await page.tab.context().setOffline(true);
        await humanPress(page.tab, 'button[type="submit"]');
        await alert(page.tab, TEXTS.offline);
        assert.equal(await page.tab.inputValue(weight), '61');
      } finally {
        await page.close();
      }
    });

    await t.test('signed out meanwhile: the form stays, and the sign-in opens beside it', async () => {
      const page = await opened(browser, weighing());
      try {
        await answer(page.tab, (route) => route.fulfill({ status: 204, headers: { 'X-Go-To': '/accounts/login/?next=/weighing/' } }));
        await typed(page.tab, weight, '61');
        await humanPress(page.tab, 'button[type="submit"]');
        await alert(page.tab, TEXTS.signedout);
        const link = page.tab.locator('[data-form-notes] a');
        assert.deepEqual([await link.textContent(), await link.getAttribute('href'), await link.getAttribute('target')],
          [TEXTS.signin, '/accounts/login/', '_blank']);
        assert.equal(await page.tab.inputValue(weight), '61');
      } finally {
        await page.close();
      }
    });

    await t.test('someone signed in since: said in the server\'s words, never sent again by itself; the next press goes as them (COR-2)', async () => {
      const page = await opened(browser, weighing());
      try {
        await answer(page.tab, (route) => route.fulfill({ status: 403, headers: { 'X-Not-Saved': '1', 'X-CSRFToken': 'token-of-now' },
          contentType: 'text/html', body: '<main><h1>Not saved</h1><p class="flash flash-error" data-not-saved>Someone signed in since.</p></main>' }));
        await typed(page.tab, weight, '61');
        await humanPress(page.tab, 'button[type="submit"]');
        await alert(page.tab, 'Someone signed in since.');
        await page.tab.unroute('**/*');
        await pause(300);
        assert.equal(page.posted.length, 0, 'not by itself');
        await humanPress(page.tab, 'button[type="submit"]');
        await page.tab.waitForSelector('#posted', { timeout: 5000 });
        assert.match(page.posted[0] ?? '', /csrfmiddlewaretoken=token-of-now.*avg_weight_g=61/);
      } finally {
        await page.close();
      }
    });

    await t.test('a refused save is drawn in place: the wrong field has the focus, another form keeps what was typed', async () => {
      const page = await opened(browser, design());
      try {
        const wrong = JSON.parse(JSON.stringify(weighing())) as ReturnType<typeof weighing>;
        for (const tab of wrong.form.tabs) {
          tab.hasErrors = true;
          for (const each of tab.fieldsets.flatMap((fieldset) => fieldset.fields)) if (each.name === 'avg_weight_g') Object.assign(each, { errors: ['Too heavy.'] });
        }
        await answer(page.tab, (route) => route.fulfill({ status: 422, contentType: 'text/html',
          body: echo(wrong, fieldsOf(route.request().postData() ?? '', route.request().headers()['content-type'] ?? '')) }));
        await typed(page.tab, 'input[name="factors-0-name"]', 'Diet');
        await typed(page.tab, weight, '99999');
        await humanPress(page.tab, 'form:not([action="/design"]) button[type="submit"]');
        await page.tab.waitForSelector('.errorlist:has-text("Too heavy.")', { timeout: 5000 });
        await savable(page.tab);
        assert.deepEqual([await page.tab.inputValue(weight), await page.tab.inputValue('input[name="factors-0-name"]')], ['99999', 'Diet']);
        assert.equal(await page.tab.evaluate(() => document.activeElement?.getAttribute('name')), 'avg_weight_g');
      } finally {
        await page.close();
      }
    });

    await t.test('a tap on Save right after typing a refresh field (a phone, a tablet): no draft starts (D4-1)', async () => {
      const page = await opened(browser, weighing(), true);
      try {
        await typed(page.tab, 'input[name="avg_weight_g"]', '65');
        await page.tab.tap('button[type="submit"]');
        const bodies = await saved(page.posted);
        // the page's submits as they fired, kept by the test (the page has navigated away since)
        assert.ok(page.submits().length, 'the tap submitted');
        assert.deepEqual(page.submits().filter((each) => each.draft), [], 'no draft in the page');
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
