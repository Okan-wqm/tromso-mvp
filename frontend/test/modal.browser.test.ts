// The classic dialog (frontend/components.ts, Modal) over a slow, broken or missing connection, in a real browser
// (Playwright on the machine's own Chrome or Edge; skipped where there is none, never under CI=1). Any dialog whose fields
// draw the form again (`data-refresh`) could be saved while that draft was still on its way, or after it was lost: "Count a
// location" recorded the figures typed for one location's lots as another's (INV-V1 of the correctness audit of
// 2026-12-26). It holds:
//   - nothing is saved while a draft is out or lost, by the button or the Enter key; a press made meanwhile is carried out
//     once when the form is drawn, if it still shows what was pressed for, else the dialog says to look and press again
//     (UI-2 of the same audit: a press was thrown away without a word);
//   - a press of Save straight after typing in a box that draws the form again is the save, once, with what was typed;
//   - fields named "method" and "action" (a health event's method, a design's buttons) do not lead the form astray (UI-9);
//   - what is typed while a draft is out stays in its box, with the focus and the caret; a box that belongs to something else
//     by then never gets it, and the dialog says what was not kept; a row asked for meanwhile is added;
//   - of two drafts the later one is drawn, whichever answers first; a dialog closed meanwhile stays closed;
//   - when no answer comes, or a server error, the form stays as typed and the dialog says so; a lost draft can be asked
//     for again, a lost save sent again; an opening that fails is said too;
//   - a save is sent once however often it is pressed, and a field changed while it was out is still drawn.
// The page is the shell as Django prints it (frontend/test/pages/shell-next.html) in the classic look, served under the
// server's own Content-Security-Policy, with a small count dialog whose answers each test orders. Test code only.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { existsSync, readFileSync } from 'node:fs';
import { createServer, type ServerResponse } from 'node:http';
import { extname, resolve } from 'node:path';

import type { Page } from 'playwright-core';

import { BROWSERS, browser as launch, skipWithout } from './browsers.js';
import { policy } from './csp.js';
import { mirrors } from './sheets.js';

const TYPES: Record<string, string> = { '.css': 'text/css', '.js': 'text/javascript', '.woff2': 'font/woff2', '.svg': 'image/svg+xml' };
// The texts templates/app_base.html writes on the dialog. Written first here, so they are the ones the browser reads.
const TEXTS = { unanswered: 'No answer.', unsaved: 'Perhaps not saved.', undrawn: 'Still the earlier choice.', retry: 'Try again',
  changed: 'Look at it, then save.', unkept: 'Not in the form any more:', updating: 'Updating…',
  leave: 'Not saved.', stay: 'Go on', discard: 'Close without saving', saving: 'Saving…', forbidden: 'Not permitted.', offline: 'No network.', resend: 'Save it again.', refused: 'Not accepted.', signedout: 'Signed out.', signin: 'Sign in' };
const HEADERS = { 'Content-Security-Policy': policy('layout') };

type Answer = { wait?: number; how?: 'drop' | 'error' };
interface Post { draft: string; location: string; quantity: string }
type Figures = Record<'quantity' | 'weight' | 'counted', string>;
const posts: Post[] = [];        // what the dialog sent, in order
const bodies: Figures[] = [];     // every figure of them
let answers: Answer[] = [];      // how the next requests are answered: late, cut off, or with a server error (else at once)

function form(location: string, figures: Partial<Figures> = {}, weight = false): string {
  const option = (value: string) => `<option value="${value}"${value === location ? ' selected' : ''}>${value}</option>`;
  const { quantity = '', counted = '' } = figures;
  // the form of a weighing (`weight`): a text box that draws it again, with the estimate for it
  const weighed = `<label for="weight">Weight</label><input id="weight" name="weight" data-refresh="_draft" value="${figures.weight ?? ''}">
      <p data-worked-out>estimate for ${figures.weight || 'nothing'}</p>`;
  const row = (index: string, value = '') => `<label for="found-${index}">Found</label><input id="found-${index}" name="found-${index}-quantity" value="${value}">`;
  // what else a row may hold: a choice that belongs to another one of its row (core.widgets.GroupedSelect), a field that draws
  // the form again, and a field with a note (registration/_field.html)
  const more = (index: string) => `<select name="found-${index}-hall" aria-label="Hall"><option value=""></option><option value="1">One</option><option value="2">Two</option></select>
          <select name="found-${index}-shelf" aria-label="Shelf" data-depends-on="found-${index}-hall"><option value=""></option><option value="11" data-group="1">1-1</option><option value="21" data-group="2">2-1</option></select>
          <input name="found-${index}-kind" aria-label="Kind" data-refresh="_draft">
          ${NOTED[0]}<input name="found-${index}-why" id="found-${index}-why" aria-describedby="found-${index}-why_helptext">${NOTED[1]}<div class="help ui-note" id="found-${index}-why_helptext"${NOTED[2]}>What was seen on the shelf, in the words of the person who saw it.</div></div>`;
  return `<div class="modal-head"><h2 id="modal-title">Count</h2><button type="button" data-modal-close>Close</button></div>
    <div class="modal-body"><form method="post" action="/count/" class="record-form">
      <input type="hidden" name="method" value="hand"><input type="hidden" name="action" value="count">
      <label for="location">Location</label><select id="location" name="location" data-refresh="_draft">${['store', 'silo', 'shed'].map(option).join('')}</select>
      ${weight ? weighed : `<p id="listed">lots of ${location}</p>`}
      <label for="quantity">Quantity</label><input id="quantity" name="quantity" value="${quantity}">
      <table><tr><td>Lot of ${weight ? 'fish' : location}</td><td><input type="hidden" name="lots-0-lot" value="${weight ? 'fish' : location}">
        <label for="counted">Counted</label><input id="counted" name="lots-0-counted" value="${counted}"></td></tr></table>
      <div data-formset><input type="hidden" name="found-TOTAL_FORMS" value="0"><div data-rows></div>
        <template data-row-template><div data-row>${row('__prefix__')}
          <input name="found-__prefix__-day" data-date-input="day"><input name="found-__prefix__-code" data-uppercase>${more('__prefix__')}</div></template><button type="button" data-add-row>Add a lot</button></div>
      <div class="form-actions"><button type="submit" id="save">Save</button></div></form></div>`;
}

/** A field with a note, as registration/_field.html writes it: its opening tag, its button, the note's own attributes. */
const NOTED = ['<div class="field has-note" data-field-note>', '<button type="button" class="ui-note-toggle" data-note-toggle aria-expanded="false">i</button>', ' role="tooltip" data-note'] as const;
const field = (body: string, name: string) => new RegExp(`name="${name}"\r\n\r\n([^\r]*)`).exec(body)?.[1] ?? '';

function page(): string {
  const texts = Object.entries(TEXTS).map(([key, text]) => ` data-${key}="${text}"`).join('');
  return readFileSync(resolve('frontend/test/pages/shell-next.html'), 'utf8')
    .replace(' data-ui="next"', '')
    .replace(/(<main[^>]*>)/, '$1<a class="button" id="opener" href="/count/" data-modal>Count</a><a class="button" id="weigh" href="/count/?weight" data-modal>Weigh</a>')
    .replace('<dialog class="modal" id="modal"', `<dialog class="modal" id="modal"${texts}`);
}

const server = createServer((request, response: ServerResponse) => {
  const url = new URL(request.url ?? '/', 'http://localhost');
  const html = (body: string, status = 200, extra: Record<string, string> = {}) => {
    response.writeHead(status, { ...HEADERS, ...extra, 'Content-Type': 'text/html; charset=utf-8' });
    response.end(body);
  };
  if (url.pathname === '/') { html(page()); return; }
  if (url.pathname === '/saved/') { html('<!doctype html><title>saved</title><p id="saved">Saved</p>'); return; }
  if (url.pathname === '/count/') {
    let body = '';
    request.setEncoding('utf8').on('data', (part: string) => { body += part; }).on('end', () => {
      const answer = answers.shift() ?? {};
      const weight = url.search === '?weight';
      const figures = { quantity: field(body, 'quantity'), weight: field(body, 'weight'), counted: field(body, 'lots-0-counted') };
      const sent: Post = { draft: field(body, '_draft'), location: field(body, 'location'), quantity: field(body, 'quantity') };
      if (request.method === 'POST') { posts.push(sent); bodies.push(figures); }
      setTimeout(() => {
        if (answer.how === 'drop') {
          // cut off in the middle of its answer: Chrome sends a request again by itself when a kept connection closes
          // before the first byte
          response.writeHead(200, { ...HEADERS, 'Content-Length': '1000' });
          response.write('<div', () => request.socket.destroy());
        } else if (answer.how === 'error') html('<!doctype html><title>500</title><h1>Server error</h1>', 500);
        else if (request.method !== 'POST') html(form('store', {}, weight));
        else if (sent.draft) html(form(sent.location, figures, body.includes('name="weight"')));
        else html('', 200, { 'X-Modal-Redirect': '/saved/' });
      }, answer.wait ?? 0);
    });
    return;
  }
  const file = resolve(`.${url.pathname}`);
  if (url.pathname.startsWith('/static/') && existsSync(file)) {
    response.writeHead(200, { ...HEADERS, 'Content-Type': TYPES[extname(file)] ?? 'application/octet-stream' });
    response.end(readFileSync(file));
    return;
  }
  response.writeHead(404, HEADERS);
  response.end();
});

const listed = (tab: Page, location: string) => tab.waitForSelector(`#listed:text-is("lots of ${location}")`, { timeout: 5000 });
const said = (tab: Page, text: string) => tab.waitForSelector(`dialog[open] [role="alert"]:has-text("${text}")`, { timeout: 5000 });
const savable = (tab: Page) => tab.isEnabled('#save');
const drafting = (tab: Page) => tab.waitForSelector('dialog form[data-drafting]', { timeout: 5000 });
const settled = (tab: Page) => tab.waitForSelector('dialog form:not([data-drafting])', { timeout: 5000 });
const focused = (tab: Page) => tab.evaluate(() => (document.activeElement as HTMLInputElement | null)?.name ?? '');
const requestSave = (tab: Page) => tab.evaluate(() => document.querySelector<HTMLFormElement>('dialog form')?.requestSubmit());
/** Save pressed as a person presses it: the button held down 150 ms (Playwright's click holds it for none). */
async function press(tab: Page) {
  const box = await tab.locator('#save').boundingBox();
  assert.ok(box);
  await tab.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
  await tab.mouse.down();
  await tab.waitForTimeout(150);
  await tab.mouse.up();
}
const sent = (count: number) => assert.equal(posts.length, count, JSON.stringify(posts));

test('the classic dialog over a slow, broken or missing connection', { skip: skipWithout(BROWSERS) }, async (t) => {
  assert.ok(existsSync(resolve('static/js/components.js')), 'npm run build first (static/js)');
  const base = readFileSync(resolve('templates/app_base.html'), 'utf8');
  for (const key of Object.keys(TEXTS)) assert.match(base, new RegExp(`id="modal"[^>]* data-${key}="{% trans "`), `app_base.html says data-${key}`);
  await new Promise<void>((done) => { server.listen(0, '127.0.0.1', done); });
  const address = server.address();
  const origin = `http://127.0.0.1:${typeof address === 'object' && address ? address.port : 0}`;
  const browser = await launch();
  const check = (name: string, body: (tab: Page) => Promise<void>, opens: boolean | 'weigh' | 'untouched' = true) => t.test(name, async () => {
    const tab = await browser.newPage({ viewport: { width: 1280, height: 800 } });
    try {
      posts.length = bodies.length = 0;
      answers = [];
      await tab.goto(`${origin}/`);
      if (opens === 'weigh') {
        await tab.click('#weigh');
        await tab.waitForSelector('dialog[open] #weight', { timeout: 5000 });
      } else if (opens) {
        await tab.click('#opener');
        await listed(tab, 'store');
        if (opens !== 'untouched') await tab.fill('[name="quantity"]', '990');
      }
      await body(tab);
    } finally {
      await tab.close();
    }
  });
  try {
    await check('nothing is saved while a draft is on its way; the form drawn otherwise is said, then it saves', async (tab) => {
      answers = [{ wait: 600 }];
      await tab.selectOption('[name="location"]', 'silo');
      await drafting(tab);
      await tab.press('[name="quantity"]', 'Enter');
      await requestSave(tab);
      await listed(tab, 'silo');
      await said(tab, TEXTS.changed);
      assert.deepEqual(posts, [{ draft: 'location', location: 'silo', quantity: '990' }]);
      await tab.click('#save');
      await tab.waitForSelector('#saved', { timeout: 5000 });
      sent(2);
    });
    await check('of two drafts the later one is drawn', async (tab) => {
      answers = [{ wait: 700 }, { wait: 50 }];
      await tab.selectOption('[name="location"]', 'silo');
      await drafting(tab);
      await tab.waitForTimeout(100);
      await tab.selectOption('[name="location"]', 'shed');
      await listed(tab, 'shed');
      await tab.waitForTimeout(900);
      await listed(tab, 'shed');
      assert.equal(await savable(tab), true);
      sent(2);
    });
    for (const how of ['press', 'Enter'] as const) {
      await check(`Save by ${how} straight after typing in a box that draws the form again saves once, with what was typed`, async (tab) => {
        await tab.click('#weight');
        await tab.keyboard.type('19.5');
        if (how === 'Enter') await tab.keyboard.press('Enter');
        else await press(tab);
        await tab.waitForSelector('#saved', { timeout: 5000 });
        assert.deepEqual([posts.map((post) => post.draft), bodies.map((each) => each.weight)], [[''], ['19.5']]);
      }, 'weigh');
    }
    await check('Save pressed while a draft is out is carried out once when the form is drawn', async (tab) => {
      answers = [{ wait: 600 }];
      await tab.click('#weight');
      await tab.keyboard.type('19.5');
      await tab.keyboard.press('Tab');
      await drafting(tab);
      await tab.keyboard.type('30');
      await press(tab);
      await tab.waitForSelector('dialog[open] [role="status"]:text-is("Updating…")', { timeout: 5000 });
      await press(tab);
      await tab.waitForSelector('#saved', { timeout: 5000 });
      assert.deepEqual(posts.map((post) => post.draft), ['weight', '']);
      assert.deepEqual(bodies[1], { quantity: '30', weight: '19.5', counted: '' });
    }, 'weigh');
    await check('what is typed while a draft is out stays in its box, with the focus and the caret', async (tab) => {
      answers = [{ wait: 600 }];
      await tab.click('#weight');
      await tab.keyboard.type('30');
      await tab.keyboard.press('Tab');
      await drafting(tab);
      await tab.keyboard.type('195');
      await tab.keyboard.press('ArrowLeft');
      await settled(tab);
      assert.equal(await tab.textContent('dialog [data-worked-out]'), 'estimate for 30');
      assert.equal(await focused(tab), 'quantity');
      await tab.keyboard.type('.');
      assert.deepEqual([await tab.inputValue('#weight'), await tab.inputValue('#quantity')], ['30', '19.5']);
      assert.equal(await tab.locator('dialog [role="alert"]').count(), 0);
      sent(1);
    }, 'weigh');
    await check('a box that draws the form again, typed in once more while its draft is out, asks again when it is left', async (tab) => {
      answers = [{ wait: 400 }];
      await tab.click('#weight');
      await tab.keyboard.type('3');
      await tab.keyboard.press('Tab');
      await drafting(tab);
      await tab.keyboard.press('Shift+Tab');
      await tab.keyboard.press('End');
      await tab.keyboard.type('0');
      await settled(tab);
      await tab.keyboard.press('Tab');
      await tab.waitForSelector('dialog [data-worked-out]:text-is("estimate for 30")', { timeout: 5000 });
      assert.deepEqual(bodies.map((each) => each.weight), ['3', '30']);
    }, 'weigh');
    await check('what was typed for a lot that is not listed any more is said, never put to another lot', async (tab) => {
      answers = [{ wait: 500 }];
      await tab.selectOption('[name="location"]', 'silo');
      await drafting(tab);
      await tab.click('#counted');
      await tab.keyboard.type('480');
      await listed(tab, 'silo');
      await said(tab, TEXTS.unkept);
      assert.equal(await tab.textContent('dialog [role="alert"] li'), 'Lot of store Counted · Counted: 480');
      await tab.keyboard.type('77');       // the box is gone: the keys that follow go into no other one
      assert.deepEqual([await tab.inputValue('#counted'), await tab.inputValue('#quantity'), await tab.inputValue('#location')], ['', '990', 'silo']);
    });
    await check('a row asked for while a draft is out is added to the form that is drawn', async (tab) => {
      answers = [{ wait: 500 }];
      await tab.selectOption('[name="location"]', 'silo');
      await drafting(tab);
      await tab.click('[data-add-row]');
      assert.equal(await tab.locator('dialog [data-rows] [data-row]').count(), 0);
      await listed(tab, 'silo');
      assert.equal(await tab.locator('dialog [data-rows] [data-row]').count(), 1);
      assert.equal(await focused(tab), 'found-0-quantity');
    });
    for (const how of ['drop', 'error'] as const) {
      await check(`a lost draft (${how}) keeps the form, says so and can be asked for again`, async (tab) => {
        answers = [{ how }];
        await tab.selectOption('[name="location"]', 'silo');
        await said(tab, TEXTS.undrawn);
        await listed(tab, 'store');
        assert.equal(await tab.inputValue('[name="quantity"]'), '990');
        await tab.click(`button:text-is("${TEXTS.retry}")`);
        await listed(tab, 'silo');
        assert.equal(await tab.locator('dialog [role="alert"]').count(), 0);
        assert.deepEqual(posts.map((post) => post.draft), ['location', 'location']);
      });
      await check(`Save after a lost draft (${how}) asks for the draft first: the lots shown are still the store's`, async (tab) => {
        answers = [{ how }];
        await tab.selectOption('[name="location"]', 'silo');
        await said(tab, TEXTS.undrawn);
        await press(tab);
        await listed(tab, 'silo');
        await said(tab, TEXTS.changed);
        assert.deepEqual(posts.map((post) => post.draft), ['location', 'location']);
      });
      await check(`a lost save (${how}) keeps the form, says so and can be sent again`, async (tab) => {
        answers = [{ how, wait: 200 }];
        await tab.evaluate(() => { for (let press = 0; press < 3; press += 1) document.querySelector<HTMLFormElement>('dialog form')?.requestSubmit(); });
        await said(tab, TEXTS.unsaved);
        sent(1);
        assert.equal(await tab.inputValue('[name="quantity"]'), '990');
        await tab.click('#save');
        await tab.waitForSelector('#saved', { timeout: 5000 });
        sent(2);
      });
      await check(`an opening that fails (${how}) is said`, async (tab) => {
        answers = [{ how }];
        await tab.click('#opener');
        await said(tab, TEXTS.unanswered);
      }, false);
    }
    await check('a field changed while a lost save was out is drawn before anything is saved', async (tab) => {
      answers = [{ how: 'drop', wait: 400 }, { wait: 300 }];
      await tab.click('#save');
      await tab.selectOption('[name="location"]', 'silo', { force: true });     // its fields are closed while a save is out
      await listed(tab, 'silo');
      await said(tab, TEXTS.unsaved);
      assert.deepEqual(posts.map((post) => [post.draft, post.location]), [['', 'store'], ['location', 'silo']]);
    });
    for (const [what, status, headers, html, text, link] of [
      ['signed out meanwhile', 204, { 'X-Go-To': '/accounts/login/?next=/count/' }, '', TEXTS.signedout, ['/accounts/login/']],
      ['someone signed in since (COR-2)', 403, { 'X-Not-Saved': '1', 'X-CSRFToken': 'new' }, '<p class="flash flash-error" data-not-saved>Check who is signed in.</p>',
        'Check who is signed in.', []],
      ['not permitted', 403, {}, '<h2>No</h2>', 'Not permitted.', []]] as const) {
      await check(`${what}: the dialog keeps what was typed and says that it is not saved`, async (tab) => {
        await tab.route('**/count/', (route) => (route.request().method() === 'POST'
          ? route.fulfill({ status, headers, contentType: 'text/html', body: html }) : route.continue()));
        await tab.click('#save');
        await said(tab, text);
        assert.equal(await tab.inputValue('[name="quantity"]'), '990');
        assert.equal(await savable(tab), true);
        assert.deepEqual(await tab.locator('dialog [data-form-notes] a').evaluateAll((links) => links.map((each) => each.getAttribute('href'))), [...link]);
        sent(0);
        await tab.unroute('**/count/');
        await tab.click('#save');
        await tab.waitForSelector('#saved', { timeout: 5000 });
        sent(1);
      });
    }
    // UI-6: the focus stood on Close in every dialog, so Enter after a refused save threw the entry away
    await check('the focus is on the first field when a dialog opens, and on the wrong one after a refused save', async (tab) => {
      assert.equal(await focused(tab), 'location');
      await tab.route('**/count/', (route) => (route.request().method() === 'POST'
        ? route.fulfill({ status: 200, contentType: 'text/html', body: form('store', { quantity: '990' })
          .replace('<label for="quantity">', '<span class="has-error"><label for="quantity">').replace('value="990">', 'value="990"></span>') }) : route.continue()));
      await tab.click('#save');
      await tab.waitForSelector('dialog .has-error', { timeout: 5000 });
      assert.equal(await focused(tab), 'quantity');
      await tab.unroute('**/count/');
      await tab.keyboard.press('Enter');
      await tab.waitForSelector('#saved', { timeout: 5000 });
    }, 'untouched');
    const open = (tab: Page) => tab.locator('dialog#modal[open]').count();
    await check('a row added to a list has the date and the capital letters of the page\'s other fields (UI-C7)', async (tab) => {
      await tab.click('[data-add-row]');
      await tab.locator('[name="found-0-day"]').pressSequentially('6.11.2026');
      await tab.locator('[name="found-0-code"]').pressSequentially('lot-a');
      assert.deepEqual([await tab.inputValue('[name="found-0-day"]'), await tab.inputValue('[name="found-0-code"]')], ['06.11.2026', 'LOT-A']);
    });
    await check('a row added to a list offers only the choices that belong to its other choice, and clears one that no longer does (UI-C7)', async (tab) => {
      const offered = () => tab.evaluate(() => [...document.querySelector<HTMLSelectElement>('[name="found-0-shelf"]')?.options ?? []].filter((option) => !option.disabled).map((option) => option.value));
      await tab.click('[data-add-row]');
      assert.deepEqual(await offered(), [''], 'before a hall is chosen no shelf is offered');
      await tab.selectOption('[name="found-0-hall"]', '1');
      assert.deepEqual(await offered(), ['', '11']);
      await tab.selectOption('[name="found-0-shelf"]', '11');
      await tab.selectOption('[name="found-0-hall"]', '2');
      assert.deepEqual([await offered(), await tab.inputValue('[name="found-0-shelf"]')], [['', '21'], '']);
    });
    await check('a field of a row added to a list draws the form again when it changes (UI-C7)', async (tab) => {
      await tab.click('[data-add-row]');
      await tab.locator('[name="found-0-kind"]').pressSequentially('spill');
      await tab.keyboard.press('Tab');
      await tab.waitForTimeout(300);
      assert.deepEqual(posts.map((post) => post.draft), ['found-0-kind'], 'the form was not asked for again');
    });
    await check('a field of a row added to a list shows its note when it is entered, and Esc puts the note away, not the dialog (UI-C7)', async (tab) => {
      assert.deepEqual(mirrors('registration/_field.html', 'data-note-toggle', NOTED[2], ' data-field-note'), []);
      await tab.click('[data-add-row]');
      const notes = () => tab.locator('#found-0-why_helptext.is-open').count();
      assert.equal(await notes(), 0);
      await tab.focus('[name="found-0-why"]');
      assert.equal(await notes(), 1, 'the field was entered and its note did not open');
      await tab.keyboard.press('Escape');
      assert.deepEqual([await notes(), await open(tab)], [0, 1]);
    });
    for (const [how, leave] of [['Esc', (tab: Page) => tab.keyboard.press('Escape')], ['Close', (tab: Page) => tab.click('[data-modal-close]')],
      ['the backdrop', (tab: Page) => tab.mouse.click(3, 3)]] as const) {
      await check(`${how} asks first when something was entered; Go on keeps it, Close without saving closes`, async (tab) => {
        await tab.click('#counted');
        await tab.keyboard.type('480');
        await leave(tab);
        await tab.waitForSelector(`dialog [role="alertdialog"]:has-text("${TEXTS.leave}")`, { timeout: 5000 });
        assert.equal(await tab.evaluate(() => document.activeElement?.textContent), TEXTS.stay, 'Enter goes on');
        await tab.keyboard.press('Enter');
        assert.deepEqual([await tab.locator('dialog [role="alertdialog"]').count(), await tab.inputValue('#counted'), await focused(tab)],
          [0, '480', 'lots-0-counted']);
        await leave(tab);
        await tab.click(`button:text-is("${TEXTS.discard}")`);
        assert.equal(await open(tab), 0);
        sent(0);
      }, 'untouched');
      await check(`${how} closes a dialog in which nothing was entered`, async (tab) => {
        await leave(tab);
        await tab.waitForTimeout(100);
        assert.equal(await open(tab), 0);
      }, 'untouched');
    }
    await check('a dialog closed while a draft is out stays closed and opens again', async (tab) => {
      answers = [{ wait: 400 }];
      await tab.selectOption('[name="location"]', 'silo');
      await drafting(tab);
      await tab.click('[data-modal-close]');
      await tab.click(`button:text-is("${TEXTS.discard}")`);       // a quantity was entered
      await tab.waitForTimeout(700);
      assert.equal(await tab.evaluate(() => document.querySelector<HTMLDialogElement>('#modal')?.open), false);
      await tab.click('#opener');
      await listed(tab, 'store');
      assert.equal(await savable(tab), true);
    });
  } finally {
    await browser.close();
    server.close();
  }
});
