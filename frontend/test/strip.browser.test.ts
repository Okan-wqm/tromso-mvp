// The new look's status strip in a real browser (Playwright on the machine's own Chrome or Edge; skipped where there is none,
// never under CI=1), with the real frontend/poll.ts and frontend/strip.ts on the template's markup (checked against
// templates/app_base.html), the product's sheets and the server's policy. It holds:
//   - the strip is asked for once the page's scripts have run (poll.ts's start-up gate) and replaced by the answer;
//   - with no answer it says the alarms cannot be read, never "Reading…" for ever and never "no alarms";
//   - after one failed answer it is marked "not updated" (data-poll-stale-after="1"), never an old "No open alarms" unmarked;
//   - it is drawn and asked for at every width, on a phone as a line of its own that stays when the page is scrolled, and no
//     count of the alarms or the critical units is ever cut;
//   - an answer that says the same keeps the item, and the focus on it (data-poll-merge);
//   - a rise of its alarms is said in the live region (critical: the assertive one), a first answer and a fall are not.
// The interval is 1 s here instead of the template's 30, so the test does not wait. Test code only.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { existsSync, readFileSync } from 'node:fs';
import { createServer, type Server } from 'node:http';
import { extname, join, resolve } from 'node:path';

import type { Page } from 'playwright-core';

import { BROWSERS, browser as launch, skipWithout } from './browsers.js';
import { policy } from './csp.js';
import { linksOf, mirrors } from './sheets.js';

const TEMPLATE = ['data-poll-every="30" data-poll-merge="data-strip"{% if not ui_strip.read %} data-poll-state="loading"{% endif %} data-poll-stale-after="1" data-unread-text="',
  'data-strip-said="ui-strip-said" data-strip-alert="ui-strip-alert">{% include "core/_strip.html" with items=ui_strip.items %}</div>',
  '<p class="sr-only" id="ui-strip-said" role="status"></p><p class="sr-only" id="ui-strip-alert" role="alert"></p>'];

const CLOCK = '<span class="ui-strip-item" data-strip="clock" title="06.11.2026, 10:19 · Europe/Oslo"><span class="ui-strip-whole">06.11.2026, </span>10:19<span class="ui-strip-whole ui-strip-zone"> · Europe/Oslo</span></span>';
const words = (text: string): string => `<span class="ui-strip-words">${text}</span>`;
const item = (status: string, text: string): string => `<a class="ui-strip-item" href="/alarms/" data-strip="alarms" data-said="${text}"${status ? ` data-status="${status}"` : ''}>${words(text)}</a>${CLOCK}`;

function page(script: string): string {
  return `<!doctype html><html lang="en" data-theme="industry" data-ui="next"><head><meta charset="utf-8"><title>strip</title>
${linksOf('app_base.html')}</head><body><header class="topbar ui-topbar">
<div class="ui-strip" id="strip" role="group" aria-label="Status" data-poll="/fragment/${script}" data-poll-every="1" data-poll-merge="data-strip" data-poll-state="loading" data-poll-stale-after="1" data-unread-text="Not updated: the alarms cannot be read" data-zone="Europe/Oslo" data-strip-said="ui-strip-said" data-strip-alert="ui-strip-alert">${item('', 'Reading the alarms…')}</div>
<p class="sr-only" id="ui-strip-said" role="status"></p><p class="sr-only" id="ui-strip-alert" role="alert"></p></header>
<script type="module" src="/static/js/poll.js"></script><script type="module" src="/static/js/strip.js"></script></body></html>`;
}

// The answers, by script: each request takes the next one (the last one repeats); a number is a failed answer.
const both = (long: string, short: string): string => words(`<span class="ui-strip-long">${long}</span><span class="ui-strip-short">${short}</span>`);
const WATCH = `<a class="ui-strip-item" href="/alarms/" data-strip="watch" data-said="Alarmene blir IKKE kontrollert" data-status="critical">${words('Alarmene blir IKKE kontrollert')}</a>`;
const PARTS = '<span class="ui-strip-item ui-strip-split" data-strip="alarms" data-said="12 åpne alarmer · 13 enheter kritiske · 9 enheter med advarsel" data-status="critical">'
  + `<a class="ui-strip-link" href="/a/" data-strip-part="alarms">${both('12 åpne alarmer', '12 alarmer')}</a><span aria-hidden="true"> · </span>`
  + `<a class="ui-strip-link" href="/b/" data-strip-part="units">${both('13 enheter kritiske', '13 kritiske')}<span aria-hidden="true"> · </span>${words('29 enheter til trenger et blikk')}</a></span>`
  + `<a class="ui-strip-item" href="/hr/" data-strip="on_site" data-said="23 på stedet">${words('23 på stedet')}</a>${CLOCK}`;
const SCRIPTS: Record<string, (string | number)[]> = {
  crowded: [PARTS],
  crowdedwatch: [WATCH + PARTS],
  crowdedstale: [PARTS, 503],
  changed: [item('', 'No open alarms'), item('', 'No open alarms'), item('critical', '1 unit critical')],
  watched: [item('', 'No open alarms'), WATCH + item('', 'No open alarms'), item('', 'No open alarms')],
  ok: [item('critical', '1 unit critical')],
  down: [503],
  stale: [item('', 'No open alarms'), 503],
  rise: [item('', 'No open alarms'), item('warning', '1 unit with no recent data'), item('critical', '1 unit critical'), item('', 'No open alarms')],
};

function serve(): Promise<Server> {
  const asked: Record<string, number> = {};
  const server = createServer((request, response) => {
    const url = new URL(request.url ?? '/', 'http://localhost');
    const headers = { 'Content-Security-Policy': policy() };
    if (url.pathname.startsWith('/page/')) {
      response.writeHead(200, { ...headers, 'Content-Type': 'text/html; charset=utf-8' });
      response.end(page(url.pathname.slice('/page/'.length)));
      return;
    }
    if (url.pathname.startsWith('/fragment/')) {
      const name = url.pathname.slice('/fragment/'.length);
      const answers = SCRIPTS[name] ?? [503];
      const answer = answers[Math.min(asked[name] ?? 0, answers.length - 1)];
      asked[name] = (asked[name] ?? 0) + 1;
      if (typeof answer === 'number') {
        response.writeHead(answer, headers);
        response.end();
      } else {
        response.writeHead(200, { ...headers, 'Content-Type': 'text/html; charset=utf-8' });
        response.end(answer);
      }
      return;
    }
    const file = url.pathname.startsWith('/static/') ? resolve(`.${url.pathname}`)
      : url.pathname.startsWith('/css/') || url.pathname.startsWith('/fonts/') ? resolve('static', `.${url.pathname}`) : '';
    if (file && existsSync(file)) {
      response.writeHead(200, { ...headers, 'Content-Type': extname(file) === '.css' ? 'text/css' : extname(file) === '.js' ? 'text/javascript' : 'font/woff2' });
      response.end(readFileSync(file));
    } else {
      response.writeHead(404, headers);
      response.end();
    }
  });
  return new Promise((done) => server.listen(0, '127.0.0.1', () => done(server)));
}

test('the strip in a browser', { skip: skipWithout(BROWSERS) }, async (t) => {
  assert.deepEqual(mirrors('app_base.html', ...TEMPLATE), [], 'the markup is the template\'s');
  assert.ok(existsSync(join('static', 'js', 'strip.js')), 'npm run build first (static/js)');
  const server = await serve();
  const address = server.address();
  const origin = `http://127.0.0.1:${typeof address === 'object' && address ? address.port : 0}`;
  const browser = await launch();
  const open = async (name: string, width = 1440) => {
    const tab = await browser.newPage({ viewport: { width, height: 900 } });
    await tab.goto(`${origin}/page/${name}`);
    return tab;
  };
  /** The bar's other parts beside the line, as app_base.html has them: the place, the language, the person. */
  const furnish = (tab: Page) => tab.evaluate(() => {
    document.querySelector('header')?.insertAdjacentHTML('afterbegin', '<nav class="ui-crumbs"><p class="eyebrow ui-way"><span class="ui-way-to"><span class="ui-way-part">Produksjon</span><span class="ui-way-sep">›</span><span class="ui-way-part">Fôring</span><span class="ui-way-sep">›</span></span><span class="ui-way-here">Fôringsregistreringer</span></p></nav>');
    document.querySelector('header')?.insertAdjacentHTML('beforeend', '<div class="topbar-language"><div class="segmented"><button type="button">EN</button><button type="button">TR</button><button type="button">NB</button></div></div>'
      + '<div class="menu user-menu"><button type="button" class="user-trigger"><span class="initials ui-avatar">TE</span><span class="user-name">test.admin</span></button></div>');
  });
  try {
    await t.test('asked for after the gate and replaced by the answer', async () => {
      const tab = await open('ok');
      await tab.waitForSelector('#strip[data-poll-state="live"]');
      assert.equal((await tab.textContent('[data-strip="alarms"]'))?.trim(), '1 unit critical');
      assert.equal(await tab.getAttribute('[data-strip="alarms"]', 'data-status'), 'critical');
      assert.equal((await tab.textContent('#ui-strip-alert'))?.trim(), '');         // a first answer is not said
      await tab.close();
    });
    await t.test('no answer: "not updated" in words, the alarms item never left saying "Reading…"', async () => {
      const tab = await open('down');
      await tab.waitForSelector('#strip[data-poll-state="unread"]');
      assert.equal(await tab.evaluate(() => getComputedStyle(document.querySelector('#strip') as Element, '::before').content),
        '"Not updated: the alarms cannot be read"');
      assert.equal(await tab.locator('[data-strip="alarms"]').isVisible(), false);
      await tab.close();
    });
    await t.test('one failed answer after "No open alarms": marked not updated at once', async () => {
      const tab = await open('stale');
      await tab.waitForSelector('#strip[data-poll-state="live"]');
      await tab.waitForSelector('#strip[data-poll-state="stale"]', { timeout: 5000 });
      assert.equal(await tab.evaluate(() => getComputedStyle(document.querySelector('#strip') as Element, '::before').content),
        '"Not updated: the alarms cannot be read"');
      await tab.close();
    });
    await t.test('no count of the alarms or the critical units is cut and the page is never wider than the window, at any width', async () => {
      for (const name of ['crowded', 'crowdedwatch', 'crowdedstale']) {
        const tab = await open(name, 360);
        await furnish(tab);
        await tab.waitForSelector(`#strip[data-poll-state="${name === 'crowdedstale' ? 'stale' : 'live'}"]`, { timeout: 8000 });
        for (const width of [320, 360, 390, 430, 639, 640, 768, 1023, 1024, 1100, 1280, 1360, 1440, 1600, 1920]) {
          await tab.setViewportSize({ width, height: 900 });
          await tab.evaluate((menu) => { document.body.style.paddingLeft = menu ? '240px' : '0'; }, width >= 1024);     // the menu's column
          assert.deepEqual(await tab.evaluate(() => {
            const range = document.createRange();
            const seen = [...document.querySelectorAll<HTMLElement>('[data-strip="watch"] .ui-strip-words, .ui-strip-long, .ui-strip-short')]
              .filter((each) => each.getClientRects().length);
            const wide = document.documentElement.scrollWidth - innerWidth;
            return [seen.length >= 2, wide, ...seen.filter((each) => {
              range.selectNodeContents(each);
              const word = range.getBoundingClientRect();
              for (let box = each.parentElement; box && box.tagName !== 'HEADER'; box = box.parentElement) {
                const around = box.getBoundingClientRect();
                if (getComputedStyle(box).overflow !== 'visible' && (word.left < around.left - 1 || word.right > around.right + 1)) return true;
              }
              return word.left < 0 || word.right > innerWidth;
            }).map((each) => each.textContent)];
          }), [true, 0], `${name} at ${width} px`);
        }
        await tab.close();
      }
    });
    await t.test('on a phone the line stays when the page is scrolled and its links are as high as a finger', async () => {
      const tab = await open('crowdedwatch', 390);
      await furnish(tab);
      await tab.waitForSelector('#strip[data-poll-state="live"]');
      await tab.evaluate(() => {
        const column = document.createElement('div');
        column.className = 'console';
        document.body.append(column);
        column.append(document.querySelector('header') as HTMLElement);
        column.insertAdjacentHTML('beforeend', `<main class="content">${'<p>a line</p>'.repeat(200)}</main>`);
        scrollTo(0, 1500);
      });
      const at = await tab.evaluate(() => [...document.querySelectorAll('#strip a')].filter((each) => each.getClientRects().length)
        .map((each) => { const box = each.getBoundingClientRect(); return { top: box.top, height: box.height }; }));
      assert.ok(at.length >= 3 && at.every(({ top, height }) => top >= 0 && top < 120 && height >= 43), JSON.stringify(at));
      await tab.close();
    });
    await t.test('an answer that says the same keeps the item and the focus; that they are not checked is said aloud once', async () => {
      const tab = await open('watched');
      await tab.waitForSelector('#strip[data-poll-state="live"]');
      await tab.focus('[data-strip="alarms"]');
      await tab.evaluate(() => { Object.assign(window, { kept: document.querySelector('[data-strip="alarms"]') }); });
      await tab.waitForFunction(() => document.querySelector('#ui-strip-alert')?.textContent === 'Alarmene blir IKKE kontrollert', null, { timeout: 8000 });
      await tab.waitForFunction(() => !document.querySelector('[data-strip="watch"]'), null, { timeout: 8000 });
      assert.ok(await tab.evaluate(() => document.activeElement === (window as unknown as { kept: Element }).kept && document.activeElement?.isConnected));
      await tab.close();
      const other = await open('changed');                    // the item is drawn again with another count: the focus goes to the new one
      await other.waitForSelector('#strip[data-poll-state="live"]');
      await other.focus('[data-strip="alarms"]');
      await other.waitForSelector('[data-strip="alarms"][data-status="critical"]', { timeout: 8000 });
      assert.equal(await other.evaluate(() => (document.activeElement as HTMLElement).dataset.strip), 'alarms');
      await other.close();
    });
    await t.test('what Tab brings into view does not lie under the top bar (UI-C8)', async () => {
      const tab = await open('ok', 1440);
      await tab.evaluate(() => {        // a long list in a box that can be scrolled, as every table's: its first link is by its top
        document.querySelector('header')?.insertAdjacentHTML('afterend', '<main class="content"><p><a id="before" href="#x">Before</a></p>' + '<p>a line</p>'.repeat(12)
          + `<div class="ui-table-wrap" tabindex="0"><p><a id="first" href="#x">Test oxygen round</a></p>${'<p>a row</p>'.repeat(120)}</div></main>`);
        const column = document.createElement('div');      // the frame's own column: the bar stays at the top of it
        column.className = 'console';
        document.body.append(column);
        column.append(...document.querySelectorAll('body > header, body > main'));
        document.querySelector<HTMLElement>('#before')?.focus();
      });
      for (let i = 0; i < 2; i += 1) await tab.keyboard.press('Tab');
      assert.deepEqual(await tab.evaluate(() => {
        const [link, bar] = [document.activeElement as HTMLElement, document.querySelector('header') as HTMLElement];
        return [link.id, link.getBoundingClientRect().top >= bar.getBoundingClientRect().bottom];
      }), ['first', true]);
      await tab.close();
    });
    await t.test('a rise is said, a critical one assertively; a fall is not', async () => {
      const tab = await open('rise');
      await tab.waitForFunction(() => document.querySelector('#ui-strip-said')?.textContent === '1 unit with no recent data', null, { timeout: 8000 });
      await tab.waitForFunction(() => document.querySelector('#ui-strip-alert')?.textContent === '1 unit critical', null, { timeout: 8000 });
      await tab.waitForFunction(() => document.querySelector('[data-strip="alarms"]')?.textContent?.trim() === 'No open alarms', null, { timeout: 8000 });
      assert.equal(await tab.textContent('#ui-strip-said'), '1 unit with no recent data');   // the fall said nothing
      await tab.close();
    });
  } finally {
    await browser.close();
    server.close();
  }
});
