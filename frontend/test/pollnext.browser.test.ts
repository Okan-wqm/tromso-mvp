// A conversation's poll on a farm's network, in a real browser (Playwright on the machine's own Chrome or Edge; skipped
// where there is none): new messages come with the address of the next request (X-Poll-Next). An answer that is cut off
// after its head has come is asked for again, so no message is passed over (UI-4 and COM-2 of the correctness audit of
// 2026-12-26: the address moved on first, and the message was never shown); an answer dropped because the person asked
// for something else changes neither the address nor the rows. A part that came after the page (an island's) is asked for
// once it says so, and an answer whose next address is empty is the last. Test code only.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { existsSync, readFileSync } from 'node:fs';
import { createServer, type Server } from 'node:http';
import { join, resolve } from 'node:path';

import { BROWSERS, browser as launch, skipWithout } from './browsers.js';

const BUILD = resolve('.build/test');
const MESSAGES = ['O2 low in T-04', 'Aeration on', 'O2 back at 92 %'];
const PAGE = `<!doctype html><html lang="en"><head><meta charset="utf-8"><title>inbox</title></head><body>
<div id="rows" data-poll="/rows?after=0" data-poll-every="0.3" data-poll-append></div>
<script type="module" src="/js/poll.js"></script></body></html>`;

// What the stub does with the next answers: cut off in the middle of the rows, or slow in coming whole.
let plan: ('cut' | 'slow')[] = [];
const asked: string[] = [];
let parts = 0;
let lists = 0;

function serve(): Promise<Server> {
  const server = createServer((request, response) => {
    const url = new URL(request.url ?? '/', 'http://localhost');
    const file = join(BUILD, url.pathname.replace(/^\/js\//, ''));
    if (url.pathname === '/') {
      response.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8' }).end(PAGE);
    } else if (url.pathname === '/rows') {
      asked.push(url.search);
      const after = Number(url.searchParams.get('after'));
      if (after >= MESSAGES.length) {
        response.writeHead(204).end();
        return;
      }
      const rows = `<p>${MESSAGES[after]}</p>`;
      response.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8', 'Content-Length': Buffer.byteLength(rows),
        'X-Poll-Next': `/rows?after=${after + 1}` });
      const how = plan.shift();
      if (!how) {
        response.end(rows);
        return;
      }
      response.write(rows.slice(0, 5));
      setTimeout(() => {
        if (how === 'cut') response.destroy();
        else response.end(rows.slice(5));
      }, how === 'cut' ? 100 : 800);
    } else if (url.pathname === '/part') {
      parts += 1;
      response.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8', ...(parts === 3 ? { 'X-Poll-Next': '' } : {}) })
        .end(`<p>answer ${parts}</p>`);
    } else if (url.pathname === '/list') {
      lists += 1;
      response.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8' }).end(`<p data-key="t4"><button type="button">Acknowledge</button> ${lists} min</p>`);
    } else if (url.pathname.startsWith('/js/') && file.startsWith(BUILD) && existsSync(file)) {
      response.writeHead(200, { 'Content-Type': 'text/javascript' }).end(readFileSync(file));
    } else {
      response.writeHead(404).end();
    }
  });
  return new Promise((done) => server.listen(0, '127.0.0.1', () => done(server)));
}

test('new messages on a network that breaks off', { skip: skipWithout(BROWSERS) }, async (t) => {
  const server = await serve();
  const address = server.address();
  const origin = `http://127.0.0.1:${typeof address === 'object' && address ? address.port : 0}`;
  const browser = await launch();
  const open = async (next: typeof plan) => {
    plan = [...next];
    asked.length = 0;
    const tab = await browser.newPage();
    await tab.goto(origin);
    return tab;
  };
  try {
    await t.test('an answer cut off after its head is asked for again: every message is shown once, in order', async () => {
      const tab = await open(['cut']);
      await tab.waitForFunction((count) => document.querySelectorAll('#rows p').length >= count, MESSAGES.length - 1, { timeout: 8000 });
      await tab.waitForTimeout(800);
      assert.deepEqual(await tab.locator('#rows p').allTextContents(), MESSAGES);
      assert.deepEqual(asked.slice(0, 2), ['?after=0', '?after=0']);
      assert.equal(await tab.getAttribute('#rows', 'data-poll-state'), 'live');
      await tab.close();
    });
    await t.test('an answer dropped for a newer request moves nothing', async () => {
      const tab = await open(['slow']);
      const deadline = Date.now() + 5000;
      while (!asked.length && Date.now() < deadline) await tab.waitForTimeout(20);
      await tab.waitForTimeout(200);          // its head is here, its rows are not
      await tab.evaluate(() => document.querySelector('#rows')?.dispatchEvent(new CustomEvent('poll:now', { detail: { url: '/rows?after=1' } })));
      await tab.waitForTimeout(1500);
      assert.deepEqual(await tab.locator('#rows p').allTextContents(), MESSAGES.slice(1));
      await tab.close();
    });
    await t.test('a part that came after the page is asked for once it says so, until the answer that is the last', async () => {
      const tab = await open([]);
      await tab.evaluate(() => {
        const part = document.createElement('div');
        for (const [name, value] of Object.entries({ poll: '/part', pollEvery: '0.2', pollState: 'loading' })) part.dataset[name] = value;
        part.id = 'part';
        document.body.append(part);
      });
      await tab.waitForTimeout(500);
      assert.equal(parts, 0);
      await tab.evaluate(() => document.querySelector('#part')?.dispatchEvent(new CustomEvent('poll:watch', { bubbles: true })));
      await tab.waitForFunction(() => document.querySelector('#part')?.textContent === 'answer 3', undefined, { timeout: 8000 });
      await tab.waitForTimeout(800);
      assert.equal(parts, 3);
      assert.equal(await tab.locator('#part').textContent(), 'answer 3');
      assert.equal(await tab.getAttribute('#part', 'data-poll-state'), 'live');
      await tab.close();
    });
    await t.test('a row that changes is not drawn again under a press: the button pressed is there when it is let go', async () => {
      const tab = await open([]);
      await tab.evaluate(() => {
        const list = document.createElement('div');
        for (const [name, value] of Object.entries({ poll: '/list', pollEvery: '0.2', pollMerge: 'data-key' })) list.dataset[name] = value;
        list.id = 'list';
        list.addEventListener('click', () => { list.dataset.pressed = String(Number(list.dataset.pressed ?? 0) + 1); });
        document.body.prepend(list);
        list.dispatchEvent(new CustomEvent('poll:watch', { bubbles: true }));
      });
      await tab.waitForFunction(() => document.querySelector('#list button') !== null);
      const at = await tab.locator('#list button').boundingBox();
      assert.ok(at);
      await tab.mouse.move(at.x + at.width / 2, at.y + at.height / 2);
      await tab.mouse.down();
      const words = await tab.locator('#list p').textContent();
      await tab.waitForTimeout(900);
      assert.equal(await tab.locator('#list p').textContent(), words, 'the row stands as it was while it is pressed');
      await tab.mouse.up();
      assert.equal(await tab.getAttribute('#list', 'data-pressed'), '1', 'the press counts');
      await tab.waitForFunction((was) => document.querySelector('#list p')?.textContent !== was, words, { timeout: 3000 });
      await tab.close();
    });
  } finally {
    await browser.close();
    server.close();
  }
});
