// The classic dialog (frontend/components.ts, Modal) over a slow, broken or missing connection, in a real browser
// (Playwright on the machine's own Chrome or Edge; skipped where there is none, never under CI=1). Any dialog whose fields
// draw the form again (`data-refresh`) could be saved while that draft was still on its way, or after it was lost: "Count a
// location" recorded the figures typed for one location's lots as another's (INV-V1 of the correctness audit of
// 2026-12-26). It holds:
//   - nothing is saved while a draft is out or lost, by the button or the Enter key; the draft drawn, it can be;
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

const TYPES: Record<string, string> = { '.css': 'text/css', '.js': 'text/javascript', '.woff2': 'font/woff2', '.svg': 'image/svg+xml' };
// The texts templates/app_base.html writes on the dialog. Written first here, so they are the ones the browser reads.
const TEXTS = { unanswered: 'No answer.', unsaved: 'Perhaps not saved.', undrawn: 'Still the earlier choice.', retry: 'Try again' };
const HEADERS = { 'Content-Security-Policy': policy('layout') };

type Answer = { wait?: number; how?: 'drop' | 'error' };
interface Post { draft: string; location: string; quantity: string }
const posts: Post[] = [];        // what the dialog sent, in order
let answers: Answer[] = [];      // how the next requests are answered: late, cut off, or with a server error (else at once)

function form(location: string, quantity = ''): string {
  const option = (value: string) => `<option value="${value}"${value === location ? ' selected' : ''}>${value}</option>`;
  return `<div class="modal-head"><h2 id="modal-title">Count</h2><button type="button" data-modal-close>Close</button></div>
    <div class="modal-body"><form method="post" action="/count/" class="record-form">
      <select name="location" data-refresh="_draft">${['store', 'silo', 'shed'].map(option).join('')}</select>
      <p id="listed">lots of ${location}</p><input name="quantity" value="${quantity}">
      <div class="form-actions"><button type="submit" id="save">Save</button></div></form></div>`;
}

const field = (body: string, name: string) => new RegExp(`name="${name}"\r\n\r\n([^\r]*)`).exec(body)?.[1] ?? '';

function page(): string {
  const texts = Object.entries(TEXTS).map(([key, text]) => ` data-${key}="${text}"`).join('');
  return readFileSync(resolve('frontend/test/pages/shell-next.html'), 'utf8')
    .replace(' data-ui="next"', '')
    .replace(/(<main[^>]*>)/, '$1<a class="button" id="opener" href="/count/" data-modal>Count</a>')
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
      const sent: Post = { draft: field(body, '_draft'), location: field(body, 'location'), quantity: field(body, 'quantity') };
      if (request.method === 'POST') posts.push(sent);
      setTimeout(() => {
        if (answer.how === 'drop') {
          // cut off in the middle of its answer: Chrome sends a request again by itself when a kept connection closes
          // before the first byte
          response.writeHead(200, { ...HEADERS, 'Content-Length': '1000' });
          response.write('<div', () => request.socket.destroy());
        } else if (answer.how === 'error') html('<!doctype html><title>500</title><h1>Server error</h1>', 500);
        else if (request.method !== 'POST') html(form('store'));
        else if (sent.draft) html(form(sent.location, sent.quantity));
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
const sent = (count: number) => assert.equal(posts.length, count, JSON.stringify(posts));

test('the classic dialog over a slow, broken or missing connection', { skip: skipWithout(BROWSERS) }, async (t) => {
  assert.ok(existsSync(resolve('static/js/components.js')), 'npm run build first (static/js)');
  const base = readFileSync(resolve('templates/app_base.html'), 'utf8');
  for (const key of Object.keys(TEXTS)) assert.match(base, new RegExp(`id="modal"[^>]* data-${key}="{% trans "`), `app_base.html says data-${key}`);
  await new Promise<void>((done) => { server.listen(0, '127.0.0.1', done); });
  const address = server.address();
  const origin = `http://127.0.0.1:${typeof address === 'object' && address ? address.port : 0}`;
  const browser = await launch();
  const check = (name: string, body: (tab: Page) => Promise<void>, opens = true) => t.test(name, async () => {
    const tab = await browser.newPage({ viewport: { width: 1280, height: 800 } });
    try {
      posts.length = 0;
      answers = [];
      await tab.goto(`${origin}/`);
      if (opens) {
        await tab.click('#opener');
        await listed(tab, 'store');
        await tab.fill('[name="quantity"]', '990');
      }
      await body(tab);
    } finally {
      await tab.close();
    }
  });
  try {
    await check('nothing is saved while a draft is on its way', async (tab) => {
      answers = [{ wait: 600 }];
      await tab.selectOption('[name="location"]', 'silo');
      await tab.waitForSelector('#save:disabled', { timeout: 5000 });
      await tab.press('[name="quantity"]', 'Enter');
      await tab.evaluate(() => document.querySelector<HTMLFormElement>('dialog form')?.requestSubmit());
      await listed(tab, 'silo');
      assert.deepEqual(posts, [{ draft: 'location', location: 'silo', quantity: '990' }]);
      await tab.click('#save');
      await tab.waitForSelector('#saved', { timeout: 5000 });
      sent(2);
    });
    await check('of two drafts the later one is drawn', async (tab) => {
      answers = [{ wait: 700 }, { wait: 50 }];
      await tab.selectOption('[name="location"]', 'silo');
      await tab.waitForSelector('#save:disabled', { timeout: 5000 });
      await tab.selectOption('[name="location"]', 'shed');
      await listed(tab, 'shed');
      await tab.waitForTimeout(900);
      await listed(tab, 'shed');
      assert.equal(await savable(tab), true);
      sent(2);
    });
    for (const how of ['drop', 'error'] as const) {
      await check(`a lost draft (${how}) keeps the form, says so and can be asked for again`, async (tab) => {
        answers = [{ how }];
        await tab.selectOption('[name="location"]', 'silo');
        await said(tab, TEXTS.undrawn);
        await listed(tab, 'store');
        assert.equal(await tab.inputValue('[name="quantity"]'), '990');
        assert.equal(await savable(tab), false, 'the lots shown are still the store\'s');
        await tab.evaluate(() => document.querySelector<HTMLFormElement>('dialog form')?.requestSubmit());
        await tab.click(`button:text-is("${TEXTS.retry}")`);
        await listed(tab, 'silo');
        assert.equal(await savable(tab), true);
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
      await tab.selectOption('[name="location"]', 'silo');
      await listed(tab, 'silo');
      assert.deepEqual(posts.map((post) => [post.draft, post.location]), [['', 'store'], ['location', 'silo']]);
    });
    await check('a dialog closed while a draft is out stays closed and opens again', async (tab) => {
      answers = [{ wait: 400 }];
      await tab.selectOption('[name="location"]', 'silo');
      await tab.waitForSelector('#save:disabled', { timeout: 5000 });
      await tab.click('[data-modal-close]');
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
