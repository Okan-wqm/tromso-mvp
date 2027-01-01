// A form on a page of its own (the classic pages, and the templated forms of the new look: a task's note, an
// acknowledgement, a message) over a slow, broken or missing connection, in a real browser (Playwright on the machine's own
// Chrome or Edge; skipped where there is none). FIELD, point 1: a page that the browser leaves with the form shows its own
// error page when the network is cut, what was typed is gone, and nothing says whether it was saved. It holds:
//   - the page stays until the server has said where to go (X-Go-To), and goes there once, even to a place of the same page;
//   - no answer, a server that broke, no network, signed out, refused: said above the buttons, everything typed kept, the
//     form open again; pressed twice it is sent once;
//   - a refused form is drawn in place with the server's words, the wrong field has the focus, another form of the page and
//     a chosen file are kept;
//   - a field named "action" or "method" does not lead the form astray (UI-9);
//   - Enter in a box presses the form's own button, its last, never one that stands before it. Test code only.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { existsSync, readFileSync } from 'node:fs';
import { createServer, type Server } from 'node:http';
import { join, resolve } from 'node:path';

import type { Page } from 'playwright-core';

import { BROWSERS, browser as launch, skipWithout } from './browsers.js';
import { fieldsOf, TEXTS as ALL } from './island-page.js';

const BUILD = resolve('.build/test');
const TEXTS = { ...ALL, unsaved: 'Not certain; look for the record.', unanswered: 'No answer.' };

interface Answer { how?: 'drop' | 'error' | 'hang'; status?: number; to?: string; html?: string; headers?: Record<string, string> }
let answers: Answer[] = [];
const posts: { path: string; fields: URLSearchParams; stays: boolean }[] = [];
let pages = 0;                                   // how often the page was asked for

const note = (error = '', value = '') => `<form method="post" action="/note/" novalidate><input type="hidden" name="csrfmiddlewaretoken" value="old">
  <p class="field${error ? ' has-error' : ''}"><label for="text">Note</label><input id="text" name="text" value="${value}">
    ${error ? `<ul class="errorlist"><li>${error}</li></ul>` : ''}</p>
  <p class="field"><label for="method">Method</label><select id="method" name="method"><option value="hand">By hand</option></select></p>
  <p class="field"><label for="photo">Photo</label><input id="photo" type="file" name="photo"></p>
  <div class="form-actions"><a href="/list/" id="cancel">Cancel</a><button type="submit" name="action" value="keep" id="save">Save note</button></div></form>`;
const page = (main: string, look = 'classic') => `<!doctype html><html lang="en" data-ui="${look}"><head><meta charset="utf-8"><title>Task</title></head><body>
<form method="post" action="/theme/"><button id="theme">Theme</button></form><main id="content">${main}
<form method="post" action="/done/"><input type="hidden" name="entry_key" value="k-1"><input name="hours"><button id="done">Done</button></form></main><nav><a href="/meals/" id="menu">Meals</a></nav>
<dialog id="modal" ${Object.entries(TEXTS).map(([key, text]) => `data-${key}="${text}"`).join(' ')}><div data-modal-content></div></dialog>
<script type="module" src="/js/components.js"></script></body></html>`;

function serve(): Promise<Server> {
  const server = createServer((request, response) => {
    const url = new URL(request.url ?? '/', 'http://localhost');
    response.setHeader('Connection', 'close');      // Chrome itself sends a form again when a connection it used before is cut
    let body = '';
    request.setEncoding('latin1');
    request.on('data', (part: string) => { body += part; });
    request.on('end', () => {
      const html = (text: string, status = 200, headers = {}) =>
        response.writeHead(status, { 'Content-Type': 'text/html; charset=utf-8', ...headers }).end(text);
      if (url.pathname.startsWith('/js/')) {
        const file = join(BUILD, url.pathname.slice('/js/'.length));
        if (existsSync(file)) response.writeHead(200, { 'Content-Type': 'text/javascript' }).end(readFileSync(file));
        else response.writeHead(404).end();
        return;
      }
      if (request.method !== 'POST') {
        if (url.pathname === '/') pages += 1;
        html(url.pathname === '/saved/' ? '<!doctype html><p id="saved">saved</p>' : page(note(), url.searchParams.get('ui') ?? undefined));
        return;
      }
      posts.push({ path: url.pathname, fields: fieldsOf(body, request.headers['content-type'] ?? ''), stays: request.headers['x-stay'] === '1' });
      const { how, status, to = '/saved/', html: text, headers } = answers.shift() ?? {};
      if (how === 'drop') response.destroy();
      else if (how === 'error') html('Server Error (500)', 500);
      else if (how !== 'hang') {
        if (text !== undefined) html(text, status, headers);
        else response.writeHead(204, { 'X-Go-To': to }).end();
      }
    });
  });
  return new Promise((done) => server.listen(0, '127.0.0.1', () => done(server)));
}

test('a form on a page of its own over a slow, broken or missing connection', { skip: skipWithout(BROWSERS) }, async (t) => {
  const server = await serve();
  const address = server.address();
  const origin = `http://127.0.0.1:${typeof address === 'object' && address ? address.port : 0}`;
  const browser = await launch();
  const check = (name: string, body: (tab: Page) => Promise<void>, ...next: Answer[]) => t.test(name, async () => {
    answers = next;
    posts.length = 0;
    pages = 0;
    const tab = await browser.newPage();
    const errors: string[] = [];
    tab.on('pageerror', (error) => errors.push(error.message));
    try {
      await tab.goto(origin);
      await body(tab);
      assert.deepEqual(errors, []);
    } finally {
      await tab.close();
    }
  });
  const said = (tab: Page, text: string) => tab.waitForSelector(`form[action="/note/"] [data-form-notes] [role="alert"]:has-text("${text}")`, { timeout: 5000 });
  const kept = async (tab: Page) => {
    assert.equal(await tab.inputValue('#text'), 'O2 low');
    assert.equal(await tab.isEnabled('#save'), true);
    assert.equal(await tab.evaluate(() => Boolean(document.querySelector('#text')?.closest('[inert]'))), false);
    assert.equal(new URL(tab.url()).pathname, '/');
  };
  try {
    await check('a saved form goes where the server says, once', async (tab) => {
      await tab.fill('#text', 'O2 low');
      await tab.click('#save');
      await tab.waitForSelector('#saved', { timeout: 5000 });
      assert.deepEqual(posts.map(({ path, stays, fields }) => [path, stays, fields.get('text'), fields.get('method'), fields.get('action')]),
        [['/note/', true, 'O2 low', 'hand', 'keep']]);
    });
    // an experiment's places: Randomise stands over the rows placed by hand, Save under them; a chart's head: 6 h before Draw
    const places = page(`<form method="post" action="/places/" novalidate><input name="seed" id="seed"><button type="submit" name="action" value="randomise">Randomise</button>
      <input name="reason" id="reason"><input type="checkbox" name="whole" id="whole"><div class="form-actions"><button type="submit" name="action" value="save" id="save">Save places</button></div></form>
      <form method="get" action="/chart/"><button type="submit" name="range" value="6h">6 h</button><input name="start" id="start"><button type="submit">Draw</button></form>`);
    for (const box of ['seed', 'reason', 'whole']) {
      await check(`Enter in a box presses the form's last button, not the one that stands before it (${box})`, async (tab) => {
        await tab.route(`${origin}/`, (route) => route.fulfill({ contentType: 'text/html', body: places }));
        await tab.reload();
        await tab.fill('#reason', 'nearest the wall');
        await tab.press(`#${box}`, 'Enter');
        await tab.waitForSelector('#saved', { timeout: 5000 });
        assert.deepEqual(posts.map(({ path, fields }) => [path, fields.getAll('action'), fields.get('reason')]), [['/places/', ['save'], 'nearest the wall']]);
      });
    }
    await check('Enter in a box of a form the browser sends does the same, and a box that uses Enter itself keeps it', async (tab) => {
      await tab.route(`${origin}/`, (route) => route.fulfill({ contentType: 'text/html', body: places }));
      await tab.reload();
      await tab.evaluate(() => document.querySelector('#reason')?.addEventListener('keydown', (event) => event.preventDefault()));
      await tab.press('#reason', 'Enter');
      await tab.waitForTimeout(300);
      assert.equal(posts.length, 0);
      await tab.fill('#start', '01.01.2027');
      await tab.press('#start', 'Enter');
      await tab.waitForURL('**/chart/**', { timeout: 5000 });
      assert.equal(new URL(tab.url()).search, '?start=01.01.2027');
    });
    await check('sent to a place of the same page, the page is loaded again and what was sent is not left in it', async (tab) => {
      await tab.fill('#text', 'O2 low');
      await tab.click('#save');
      await tab.waitForFunction(() => window.location.hash === '#latest' && document.querySelector<HTMLInputElement>('#text')?.value === '', undefined, { timeout: 5000 });
      assert.equal(pages, 2);
    }, { to: '/#latest' });
    for (const how of ['drop', 'error'] as const) {
      await check(`no answer (${how}): everything typed is kept, it is said, and it can be sent again`, async (tab) => {
        await tab.fill('#text', 'O2 low');
        await tab.click('#save');
        await said(tab, TEXTS.unsaved);
        await kept(tab);
        await tab.click('#save');
        await tab.waitForSelector('#saved', { timeout: 5000 });
        assert.equal(posts.length, 2);
      }, { how });
    }
    await check('the same in the new look, which has no classic dialog', async (tab) => {
      await tab.goto(`${origin}/?ui=next`);
      await tab.fill('#text', 'O2 low');
      await tab.click('#save');
      await said(tab, TEXTS.unsaved);
      await kept(tab);
    }, { how: 'drop' });
    await check('a form with the key of its first sending says that it can be sent again', async (tab) => {
      await tab.fill('[name="hours"]', '2');
      await tab.click('#done');
      await tab.waitForSelector(`form[action="/done/"] [role="alert"]:has-text("${TEXTS.resend}")`, { timeout: 5000 });
      assert.equal(await tab.inputValue('[name="hours"]'), '2');
    }, { how: 'drop' });
    await check('while it is out it says so, its fields are closed, and a second press sends nothing', async (tab) => {
      await tab.fill('#text', 'O2 low');
      await tab.click('#save');
      await tab.waitForSelector(`[role="status"]:text-is("${TEXTS.saving}")`, { timeout: 5000 });
      assert.equal(await tab.evaluate(() => Boolean(document.querySelector('#text')?.closest('[inert]'))), true);
      await tab.evaluate(() => document.querySelector<HTMLFormElement>('form[action="/note/"]')?.requestSubmit());
      await tab.waitForTimeout(300);
      assert.equal(posts.length, 1);
    }, { how: 'hang' });
    await check('no network at all: it says that nothing is saved', async (tab) => {
      await tab.fill('#text', 'O2 low');
      await tab.context().setOffline(true);
      await tab.click('#save');
      await said(tab, TEXTS.offline);
      await kept(tab);
      assert.equal(posts.length, 0);
    });
    await check('signed out meanwhile: said, with the sign-in beside the page', async (tab) => {
      await tab.fill('#text', 'O2 low');
      await tab.click('#save');
      await said(tab, TEXTS.signedout);
      await kept(tab);
      assert.deepEqual(await tab.locator('[data-form-notes] a').evaluateAll((links) => links.map((link) => [link.getAttribute('href'), link.getAttribute('target')])),
        [['/accounts/login/', '_blank']]);
    }, { to: '/accounts/login/?next=/' });
    await check('someone signed in since: said in the server\'s words, and every form of the page goes as them from then on', async (tab) => {
      await tab.fill('#text', 'O2 low');
      await tab.click('#save');
      await said(tab, 'Someone signed in since.');
      await kept(tab);
      await tab.waitForTimeout(300);
      assert.equal(posts.length, 1, 'never by itself');
      await tab.click('#save');
      await tab.waitForSelector('#saved', { timeout: 5000 });
      assert.deepEqual(posts.map(({ fields }) => fields.get('csrfmiddlewaretoken')), ['old', 'new']);
    }, { status: 403, headers: { 'X-Not-Saved': '1', 'X-CSRFToken': 'new' }, html: '<main><p data-not-saved>Someone signed in since.</p></main>' });
    await check('refused for a field: drawn in place with the focus on it, the other form and the file kept', async (tab) => {
      await tab.fill('[name="hours"]', '2');
      await tab.setInputFiles('#photo', { name: 'gill.jpg', mimeType: 'image/jpeg', buffer: Buffer.from('photo') });
      await tab.fill('#text', 'x');
      await tab.click('#save');
      await tab.waitForSelector('.errorlist:has-text("Too short.")', { timeout: 5000 });
      assert.equal(await tab.evaluate(() => document.activeElement?.id), 'text');
      assert.equal(await tab.inputValue('[name="hours"]'), '2');
      assert.equal(await tab.evaluate(() => document.querySelector<HTMLInputElement>('#photo')?.files?.[0]?.name), 'gill.jpg');
      assert.equal(await tab.textContent('main > .flash-list'), 'Nothing saved.');
      await tab.click('#save');
      await tab.waitForSelector('#saved', { timeout: 5000 });
    }, { status: 422, html: page(`<div class="flash-list" role="status">Nothing saved.</div>${note('Too short.', 'x')}`) });
    await check('refused under a panel that lies over the page: said in the panel, and the lines of an old page stay the ones stale.ts knows', async (tab) => {
      await tab.evaluate(() => {              // as frontend/panel.ts leaves a page with a unit's or a task's panel
        const [main, panel] = [document.querySelector('main') as HTMLElement, document.createElement('aside')];
        panel.dataset.panel = '22';
        panel.innerHTML = '<div class="flash-list" id="page-old" hidden></div><div class="flash-list">Saved before.</div>';
        main.append(panel);
        Object.assign(window, { old: document.getElementById('page-old') });
      });
      await tab.fill('#text', 'x');
      await tab.click('#save');
      await tab.waitForSelector('.errorlist:has-text("Too short.")', { timeout: 5000 });
      assert.deepEqual(await tab.evaluate(() => [...document.querySelectorAll('.flash-list')].map((each) => [each.parentElement?.localName, each.id, each.textContent])),
        [['aside', 'page-old', ''], ['aside', '', 'Nothing saved.']]);
      assert.equal(await tab.evaluate(() => (window as unknown as { old: Element }).old.isConnected), true);
    }, { status: 422, html: page(`<div class="flash-list" id="page-old" hidden></div><div class="flash-list" role="status">Nothing saved.</div>${note('Too short.', 'x')}`) });
    await check('gone or not permitted: the form stays with what was typed, and the server\'s words are said', async (tab) => {
      await tab.fill('#text', 'O2 low');
      await tab.click('#save');
      await said(tab, 'Page not found');
      await kept(tab);
      await tab.click('#save');
      await said(tab, TEXTS.forbidden);
      await kept(tab);
    }, { status: 404, html: '<main><h1>Page not found</h1></main>' }, { status: 403, html: '<main><h1>No</h1></main>' });
    // UI-C2: a tap beside Save, on the menu under it, left the page and what was typed in it without a word
    const asks = (tab: Page, stay: boolean) => {
      const asked: string[] = [];
      tab.on('dialog', (dialog) => { asked.push(dialog.type()); void (stay ? dialog.dismiss() : dialog.accept()); });
      return asked;
    };
    const at = (tab: Page) => new URL(tab.url()).pathname;
    await check('leaving a page with something entered in it is asked first; Cancel and a page with nothing entered are not', async (tab) => {
      const asked = asks(tab, true);
      await tab.locator('#text').pressSequentially('O2 low');
      await tab.click('#menu', { noWaitAfter: true });
      await tab.waitForTimeout(500);
      assert.deepEqual([asked, at(tab), await tab.inputValue('#text')], [['beforeunload'], '/', 'O2 low']);
      await tab.click('#cancel');
      await tab.waitForURL('**/list/', { timeout: 5000 });
      await tab.click('#menu');
      await tab.waitForURL('**/meals/', { timeout: 5000 });
      assert.equal(asked.length, 1);
    });
    await check('a saved form is left without a question', async (tab) => {
      const asked = asks(tab, true);
      await tab.locator('#text').pressSequentially('O2 low');
      await tab.click('#save');
      await tab.waitForSelector('#saved', { timeout: 5000 });
      assert.deepEqual(asked, []);
    });
    await check('what was entered in the page\'s other form is asked about before the saved one leads on; staying, it can be saved', async (tab) => {
      const asked = asks(tab, true);
      await tab.locator('#text').pressSequentially('O2 low');
      await tab.locator('[name="hours"]').pressSequentially('2');
      await tab.click('#save', { noWaitAfter: true });
      await tab.waitForTimeout(500);
      assert.deepEqual([asked, at(tab), await tab.inputValue('[name="hours"]')], [['beforeunload'], '/', '2']);
      await tab.waitForSelector('#save:enabled', { timeout: 8000 });       // never busy for good
      await tab.click('#done');
      await tab.waitForSelector('#saved', { timeout: 5000 });
      assert.deepEqual(posts.map(({ path }) => path), ['/note/', '/done/']);
    });
    await check('a form of the page\'s frame is left to the browser', async (tab) => {
      await tab.click('#theme');
      await tab.waitForTimeout(500);
      assert.deepEqual(posts.map(({ path, stays }) => [path, stays]), [['/theme/', false]]);
    });
  } finally {
    await browser.close();
    server.close();
  }
});
