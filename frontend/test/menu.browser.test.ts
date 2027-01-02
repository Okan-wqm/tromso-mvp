// The menu in a real browser (frontend/menufind.ts, collapse.ts and shell.ts on the template's markup, checked against
// templates/app_base.html), the product's sheets and the server's policy. It holds:
//   - Ctrl+K from anywhere, a few letters, the arrows and Enter open a page by its name or an everyday word; Esc gives the menu back;
//   - with no answer from the server the lines drawn here are searched, and it says so;
//   - the narrow menu opens over the page while somebody searches: the page does not move, and the menu is narrow again after;
//   - what the person folds is kept in the cookie, and the part of the page they are on is not;
//   - the line of the page is in sight when the page opens, however long the menu;
//   - on a phone the box is 48 px high with letters of 16 px (a smaller one makes the phone zoom in).
// Test code only.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { existsSync, readFileSync } from 'node:fs';
import { createServer, type Server } from 'node:http';
import { extname, resolve } from 'node:path';

import type { Page } from 'playwright-core';

import { BROWSERS, browser as launch, skipWithout } from './browsers.js';
import { policy } from './csp.js';
import { linksOf, mirrors } from './sheets.js';

const TEMPLATE = ['<input type="search" id="menu-find"', 'aria-keyshortcuts="Control+K Meta+K" aria-controls="menu-found">', '<p class="sr-only" role="status" data-find-said></p>',
  '<div class="rail-found" id="menu-found" hidden></div>', '<details class="rail-collapse" data-collapse="{{ part.key }}"{% if part.open %} open{% endif %}{% if part.current %} data-current{% endif %}>',
  '<button type="button" class="rail-find-open"'];
const LINES = [
  { label: 'Production units', url: '/went/units', place: 'Production › Operations', words: 'dead fish, mortality, stock' },
  { label: 'Feed plan', url: '/went/plan', place: 'Production › Feeding', words: 'order feed' },
  { label: 'Feeding records', url: '/went/records', place: 'Production › Feeding', words: 'feed given' },
  { label: 'Users', url: '/went/users', place: 'Company › Administration', words: 'password' },
];

const line = (name: string, current = false): string => `<a class="rail-link" href="/went/${encodeURIComponent(name)}"${current ? ' aria-current="page"' : ''}><svg class="icon" viewBox="0 0 24 24"></svg><span class="rail-label">${name}</span></a>`;

function page(lines: string): string {
  const many = Array.from({ length: 40 }, (_, at) => line(`Line ${at + 1}`, at === 33)).join('');
  return `<!doctype html><html lang="en" data-theme="industry" data-ui="next"><head><meta charset="utf-8"><title>menu</title><meta name="viewport" content="width=device-width">
<script src="/static/js/nav-boot.js"></script>${linksOf('app_base.html')}</head><body><div class="shell"><aside class="rail" id="rail">
<div class="rail-head ui-rail-head"><button type="button" class="icon-button rail-toggle" data-nav-toggle data-label-collapse="Collapse" data-label-expand="Expand"><span class="sr-only">Collapse</span></button></div>
<search class="rail-find" data-menu-find="${lines}" data-none="Nothing is called that." data-only-here="Only this panel is searched." data-found-one="1 line found" data-found="# lines found" hidden>
<button type="button" class="rail-find-open" title="Search the menu"><svg class="icon" viewBox="0 0 24 24"></svg></button>
<span class="rail-find-box"><svg class="icon" viewBox="0 0 24 24"></svg><input type="search" id="menu-find" aria-label="Search the menu" placeholder="Search the menu" autocomplete="off" aria-controls="menu-found"><kbd aria-hidden="true">Ctrl K</kbd></span>
<p class="sr-only" role="status" data-find-said></p></search><div class="rail-found" id="menu-found" hidden></div>
<nav class="rail-nav ui-rail-nav"><details class="rail-collapse" data-collapse="production-feeding" open><summary class="rail-section">Feeding</summary>${line('Meal board')}</details>
<details class="rail-collapse" data-collapse="production-setup" open data-current><summary class="rail-section">Setup</summary>${many}</details></nav></aside>
<div class="main"><main class="content" id="content"><h1>Here</h1><input id="other"></main></div><div data-nav-close hidden></div>
<nav class="ui-bottombar"><button type="button" class="ui-bottombar-link" data-nav-open aria-expanded="false">More</button></nav></div>
<script type="module" src="/static/js/shell.js"></script></body></html>`;
}

function serve(): Promise<Server> {
  const types: Record<string, string> = { '.css': 'text/css', '.js': 'text/javascript' };
  const server = createServer((request, response) => {
    const { pathname } = new URL(request.url ?? '/', 'http://localhost');
    const answer = (status: number, type: string, body: string | Buffer): void => {
      response.writeHead(status, { 'Content-Security-Policy': policy(), 'Content-Type': type });
      response.end(body);
    };
    const file = pathname.startsWith('/static/') ? resolve(`.${pathname}`) : /^\/(css|fonts)\//.test(pathname) ? resolve('static', `.${pathname}`) : '';
    if (pathname.startsWith('/page/')) answer(200, 'text/html; charset=utf-8', page(`/${pathname.slice(6)}`));
    else if (pathname === '/lines') answer(200, 'application/json', JSON.stringify({ lines: LINES }));
    else if (pathname.startsWith('/went/')) answer(200, 'text/html', 'there');
    else if (file && existsSync(file)) answer(200, types[extname(file)] ?? 'font/woff2', readFileSync(file));
    else answer(pathname === '/broken' ? 503 : 404, 'text/plain', '');
  });
  return new Promise((done) => server.listen(0, '127.0.0.1', () => done(server)));
}

test('the menu in a browser', { skip: skipWithout(BROWSERS) }, async (t) => {
  assert.deepEqual(mirrors('app_base.html', ...TEMPLATE), [], 'the markup is the template\'s');
  const server = await serve();
  const address = server.address();
  const origin = `http://127.0.0.1:${typeof address === 'object' && address ? address.port : 0}`;
  const browser = await launch();
  const open = async (lines = 'lines', width = 1440): Promise<Page> => {
    const tab = await browser.newPage({ viewport: { width, height: 844 }, reducedMotion: 'reduce' });
    await tab.goto(`${origin}/page/${lines}`);
    await tab.waitForSelector('.rail-find:not([hidden])', { state: 'attached' });
    return tab;
  };
  const found = (tab: Page): Promise<string[]> => tab.locator('.rail-found-line > span').allTextContents();
  const focused = (tab: Page): Promise<string> => tab.evaluate(() => document.activeElement?.id || document.activeElement?.querySelector('span')?.textContent || '');
  try {
    await t.test('from a field of the page: Ctrl+K, a few letters, the arrows, Enter', async () => {
      const tab = await open();
      await tab.focus('#other');
      await tab.keyboard.press('Control+k');
      await tab.keyboard.type('feed');
      await tab.waitForFunction(() => document.querySelectorAll('.rail-found-line').length === 2);
      assert.deepEqual(await found(tab), ['Feed plan', 'Feeding records']);
      assert.equal(await tab.textContent('[data-find-said]'), '2 lines found');
      assert.equal(await tab.locator('.rail-nav').isVisible(), false);
      await tab.keyboard.press('ArrowDown');
      await tab.keyboard.press('ArrowDown');
      assert.equal(await focused(tab), 'Feeding records');
      await tab.keyboard.press('ArrowUp');
      await tab.keyboard.press('ArrowUp');
      assert.equal(await focused(tab), 'menu-find');
      await tab.keyboard.press('Escape');
      assert.equal(await tab.locator('.rail-nav').isVisible(), true);
      await tab.keyboard.type('dead fish');
      assert.match(await tab.textContent('.rail-found-line small') ?? '', /Production › Operations · “dead fish”/);
      await tab.keyboard.press('Enter');
      await tab.waitForURL('**/went/units');
      await tab.close();
    });
    await t.test('a word nobody has: said, in the page and to a screen reader', async () => {
      const tab = await open();
      await tab.fill('#menu-find', 'zebra');
      await tab.waitForSelector('.rail-found-note');
      assert.equal(await tab.textContent('.rail-found-note'), 'Nothing is called that.');
      assert.equal(await tab.textContent('[data-find-said]'), 'Nothing is called that.');
      await tab.close();
    });
    await t.test('no answer: the lines here are searched, and it says so', async () => {
      const tab = await open('broken');
      await tab.fill('#menu-find', 'meal');
      await tab.waitForSelector('.rail-found-note');
      assert.deepEqual(await found(tab), ['Meal board']);
      assert.equal(await tab.textContent('.rail-found-note'), 'Only this panel is searched.');
      await tab.close();
    });
    await t.test('the narrow menu opens over the page and is narrow again after', async () => {
      const tab = await open();
      await tab.click('[data-nav-toggle]');
      const left = () => tab.evaluate(() => document.querySelector('h1')?.getBoundingClientRect().left);
      const width = () => tab.evaluate(() => document.querySelector('.rail')?.getBoundingClientRect().width ?? 0);
      const [before, narrow] = [await left(), await width()];
      await tab.click('.rail-find-open');
      assert.equal(await focused(tab), 'menu-find');
      assert.ok(await width() > 2 * narrow);
      assert.equal(await left(), before);
      await tab.keyboard.press('Escape');
      assert.equal(await width(), narrow);
      assert.equal(await left(), before);
      await tab.close();
    });
    await t.test('what is folded is kept, and the page\'s own part is not', async () => {
      const tab = await open();
      const kept = async () => (await tab.context().cookies()).find((each) => each.name === 'menu')?.value;
      assert.equal(await kept(), undefined);                       // drawn open is not "opened"
      await tab.click('[data-collapse="production-feeding"] > summary');
      assert.equal(await kept(), 'production-feeding:c');
      await tab.focus('[data-collapse="production-feeding"] > summary');
      await tab.keyboard.press('Enter');
      assert.equal(await kept(), 'production-feeding:o');
      await tab.click('[data-collapse="production-setup"] > summary');
      assert.equal(await kept(), 'production-feeding:o');
      await tab.close();
    });
    const inSight = (tab: Page) => tab.evaluate(() => {
      const [frame, at] = ['.rail-nav', '[aria-current="page"]'].map((each) => document.querySelector(each)?.getBoundingClientRect());
      return frame !== undefined && at !== undefined && at.top >= frame.top && at.bottom <= frame.bottom;
    });
    await t.test('the line of the page is in sight', async () => {
      const tab = await open();
      assert.equal(await inSight(tab), true);
      await tab.close();
    });
    await t.test('on a phone: the same menu and search in More, for a thumb', async () => {
      const tab = await open('lines', 390);
      await tab.click('[data-nav-open]');
      assert.equal(await inSight(tab), true);
      const box = await tab.evaluate(() => {
        const input = document.querySelector('#menu-find') as HTMLInputElement;
        return [input.parentElement?.getBoundingClientRect().height ?? 0, parseFloat(getComputedStyle(input).fontSize)];
      });
      assert.ok((box[0] ?? 0) >= 48 && (box[1] ?? 0) >= 16, String(box));
      await tab.fill('#menu-find', 'pass');
      await tab.waitForSelector('.rail-found-line');
      assert.deepEqual(await found(tab), ['Users']);
      assert.ok(await tab.evaluate(() => (document.querySelector('.rail-found-line')?.getBoundingClientRect().height ?? 0) >= 48));
      await tab.close();
    });
  } finally {
    await browser.close();
    server.close();
  }
});
