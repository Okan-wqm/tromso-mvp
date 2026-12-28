// What a page says when what it shows is old, in a real browser (Playwright on the machine's own Chrome or Edge; skipped
// where there is none), over the notices of the real template (templates/app_base.html, templates/monitoring/_windows.html):
//   - UI-8 of the correctness audit of 2026-12-26: "On site now", the conversation, the unread badge and the alarm notice
//     went stale, and after a sign-out stopped for good, without a word;
//   - a chart window whose first answer fails says so at once, not after two minutes;
//   - a page left open over midnight says from when it is.
// Test code only.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { existsSync, readFileSync } from 'node:fs';
import { createServer, type Server } from 'node:http';
import { join, resolve } from 'node:path';
import type { Page } from 'playwright-core';

import { BROWSERS, browser as launch, skipWithout } from './browsers.js';

const BUILD = resolve('.build/test');
/** A template's markup with its English words in it. */
const drawn = (template: string): string => template
  .replace(/{% comment %}[^]*?{% endcomment %}/g, '').replace(/{% trans "([^"]*)" %}/g, '$1')
  .replace(/{% url 'login' %}/g, '/accounts/login/').replace(/{% include [^%]*%}/g, '').replace(/{%[^%]*%}/g, '').replace(/{{[^}]*}}/g, '');
const block = /<div class="flash-list" id="page-old"[^]*?\n {8}<\/div>/.exec(readFileSync(resolve('templates/app_base.html'), 'utf8'))?.[0] ?? '';
const windows = readFileSync(resolve('templates/monitoring/_windows.html'), 'utf8');
const css = ['tokens', 'components', 'app', 'monitor', 'messages'].map((name) => `<link rel="stylesheet" href="/css/${name}.css">`).join('');
const PAGE = `<!doctype html><html lang="en"><head><meta charset="utf-8"><title>today</title>${css}</head><body><main>${drawn(block)}
<div id="board" data-poll="/board" data-poll-every="0.3"><p>On site now 3</p></div>
<div id="own" data-poll="/board" data-poll-every="0.3" data-stale-text="Own words"></div>
<span class="rail-badge" id="badge" data-poll="/board" data-poll-every="0.3">2</span>
<button type="button" id="chart" data-window="/chart" data-window-title="pH">Chart</button></main>${drawn(windows)}
<script type="module" src="/js/poll.js"></script><script type="module" src="/js/windows.js"></script></body></html>`;

let how: 'ok' | 'down' | 'signedout' | 'forbidden' = 'ok';
const TYPES: Record<string, string> = { js: 'text/javascript', css: 'text/css' };

function serve(): Promise<Server> {
  const server = createServer((request, response) => {
    const { pathname } = new URL(request.url ?? '/', 'http://localhost');
    const kind = pathname.split('/')[1] ?? '';
    const file = kind === 'css' ? resolve(`static${pathname}`) : join(BUILD, pathname.replace(/^\/js\//, ''));
    const say = (status: number, body = '', headers = {}) => {
      response.writeHead(status, { 'Content-Type': 'text/html; charset=utf-8', Connection: 'close', ...headers }).end(body);
    };
    if (pathname === '/') say(200, PAGE);
    else if (pathname === '/accounts/login/') say(200, 'Sign in');
    else if (pathname === '/board' || pathname === '/chart') {
      if (how === 'ok') say(200, '<p>On site now 4</p>');
      else if (how === 'signedout') say(302, '', { Location: '/accounts/login/' });
      else say(how === 'down' ? 503 : 403);
    } else if (TYPES[kind] && existsSync(file)) say(200, readFileSync(file, 'utf8'), { 'Content-Type': TYPES[kind] });
    else say(404);
  });
  return new Promise((done) => server.listen(0, '127.0.0.1', () => done(server)));
}

/** What is drawn before (or after) an element by the style sheet, '' when nothing is. */
const printed = (tab: Page, selector: string, side = '::before') => tab.evaluate(([at, where]) => {
  const { content } = getComputedStyle(document.querySelector(at ?? '') as Element, where);
  return content === 'none' ? '' : content.replace(/^"|"$/g, '');
}, [selector, side]);
const state = (tab: Page, selector: string, value: string) => tab.waitForSelector(`${selector}[data-poll-state="${value}"]`, { state: 'attached', timeout: 8000 });

test('a page says when what it shows is old', { skip: skipWithout(BROWSERS) }, async (t) => {
  assert.ok(block, 'app_base.html has the notices');
  const server = await serve();
  const address = server.address();
  const origin = `http://127.0.0.1:${typeof address === 'object' && address ? address.port : 0}`;
  const browser = await launch();
  const check = (name: string, body: (tab: Page) => Promise<void>) => t.test(name, async () => {
    how = 'ok';
    const tab = await browser.newPage();
    try {
      await tab.goto(origin);
      await tab.waitForSelector('#board :text("On site now 4")', { timeout: 5000 });
      await body(tab);
    } finally {
      await tab.close();
    }
  });
  const notices = (tab: Page) => tab.locator('#page-old [data-old]:visible').allInnerTexts();
  try {
    await check('not updated since when, on the part and on the badge; gone again with the next answer', async (tab) => {
      assert.equal(await printed(tab, '#board'), '');
      how = 'down';
      await state(tab, '#board', 'stale');
      await state(tab, '#badge', 'stale');
      await state(tab, '#own', 'stale');
      assert.match(await printed(tab, '#board'), /^Not updated since \d\d:\d\d$/);
      assert.equal(await printed(tab, '#badge', '::after'), '?');
      assert.match(await tab.getAttribute('#badge', 'title') ?? '', /^Not updated since/);
      assert.equal(await printed(tab, '#own'), '', 'a part with words of its own keeps them');
      assert.deepEqual(await notices(tab), []);
      how = 'ok';
      await state(tab, '#board', 'live');
      assert.equal(await printed(tab, '#board'), '');
    });
    await check('signed out: said on the part and over the page, with the way back in', async (tab) => {
      await tab.evaluate(() => { history.replaceState(null, '', '?tab=water&unit=2'); });      // the page as it is now, not as it was asked for
      how = 'signedout';
      await state(tab, '#board', 'gone');
      assert.equal(await printed(tab, '#board'), 'Signed out, or no longer available');
      assert.deepEqual(await notices(tab), ['You are signed out, and this page is no longer updated. Sign in']);
      await tab.click('#page-old a:visible');
      await tab.waitForURL('**/accounts/login/**', { timeout: 5000 });
      assert.match(new URL(tab.url()).searchParams.get('next') ?? '', /\?tab=water&unit=2$/);
    });
    await check('a part the person may no longer read is not a sign-out', async (tab) => {
      how = 'forbidden';
      await state(tab, '#board', 'gone');
      assert.equal(await printed(tab, '#board'), 'Signed out, or no longer available');
      assert.deepEqual(await notices(tab), []);
    });
    await check('a chart whose first answer fails says so at once, and is drawn when it comes', async (tab) => {
      how = 'down';
      await tab.click('#chart');
      await tab.waitForSelector('.monitor-window :text("This cannot be read just now.")', { timeout: 2000 });
      how = 'ok';
      await tab.waitForSelector('.monitor-window :text("On site now 4")', { timeout: 30000 });
      assert.equal(await tab.locator('.monitor-window [data-unread]').count(), 0);
    });
    await t.test('a page left open over midnight says from when it is; before midnight nothing', async () => {
      how = 'ok';
      const tab = await browser.newPage();
      await tab.clock.install({ time: new Date(2026, 11, 27, 22, 10) });
      await tab.goto(origin);
      await tab.clock.runFor('01:00:00');
      assert.deepEqual(await notices(tab), []);
      await tab.clock.runFor('01:00:00');
      assert.deepEqual(await notices(tab),
        ['This page may show what was true on another day. It was opened: 27.12.2026 22:10. Load it again']);
      await Promise.all([tab.waitForNavigation({ timeout: 10000 }), tab.click('[data-old="day"] a')]);
      assert.deepEqual(await notices(tab), []);
      await tab.close();
    });
  } finally {
    await browser.close();
    server.close();
  }
});
