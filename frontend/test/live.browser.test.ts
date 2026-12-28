// The live form (frontend/poll.ts, data-live; the water calculator) in a real browser when the server does not answer
// (the audit's WAT-2: "Ammonia OK" and a dose of sodium hydroxide stayed beside a new pH, with not a word), with the
// product's sheets and policy on the template's markup. It holds: after a cut connection, a server error or an answer
// that takes more than 2 s, the page says the results are of the values before, dims them and hides the doses and the
// report; the server is asked again by itself, and the answer to the values in the form puts the page right; an answer
// in time says nothing, and a request dropped for a newer one is no failure; a field named "action" does not lead the
// page's address astray (UI-9). Test code only.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { existsSync, readFileSync } from 'node:fs';
import { createServer, type Server } from 'node:http';
import { extname, join, resolve } from 'node:path';

import { BROWSERS, browser as launch, skipWithout } from './browsers.js';
import { policy } from './csp.js';
import { linksOf, mirrors } from './sheets.js';

const parts = (ph: string): string => `<span class="calc-report" data-live-part="actions"><a class="button button-ghost" href="/report/?ph=${ph}">Print report</a></span>
<div class="calc-results ui-marks" data-live-part="results"><p id="for">pH ${ph}</p><section class="calc-card calc-recipes"><p>9.5 g NaOH</p></section></div>`;

const page = (look: string): string => `<!doctype html><html lang="en" data-theme="industry"${look === 'next' ? ' data-ui="next"' : ''}><head><meta charset="utf-8"><title>live</title>
${linksOf('app_base.html')}</head><body><main class="content">
<form method="get" action="/page/${look}" class="calc" data-live="/parts/" novalidate><input type="hidden" name="action" value="ask"><div class="field"><input name="ph" value="7.0"></div>
<div class="calc-late" role="status"><p class="notice notice-warning" data-live-late hidden>These results are of the values before.</p></div>
${parts('7.0')}</form></main><script type="module" src="/static/js/poll.js"></script></body></html>`;

// What the parts' address does with a request now.
let mode: 'answer' | 'error' | 'cut' | 'slow' = 'answer';
let asked = 0;

function serve(): Promise<Server> {
  const server = createServer((request, response) => {
    const url = new URL(request.url ?? '/', 'http://localhost');
    const headers = { 'Content-Security-Policy': policy() };
    const html = (body: string): void => {
      response.writeHead(200, { ...headers, 'Content-Type': 'text/html; charset=utf-8' });
      response.end(body);
    };
    if (url.pathname.startsWith('/page/')) return html(page(url.pathname.slice('/page/'.length)));
    if (url.pathname === '/parts/') {
      asked += 1;
      const answer = (): void => html(parts(url.searchParams.get('ph') ?? ''));
      if (mode === 'answer') return answer();
      if (mode === 'slow') return void setTimeout(answer, 3500);
      if (mode === 'cut') return void request.socket.destroy();
      response.writeHead(500, headers);
      return void response.end();
    }
    const file = /^\/(static|css|fonts)\//.test(url.pathname)
      ? resolve(url.pathname.startsWith('/static/') ? '.' : 'static', `.${url.pathname}`) : '';
    const found = file !== '' && existsSync(file);
    response.writeHead(found ? 200 : 404, { ...headers, 'Content-Type': extname(file) === '.css' ? 'text/css' : extname(file) === '.js' ? 'text/javascript' : 'font/woff2' });
    response.end(found ? readFileSync(file) : undefined);
  });
  return new Promise((done) => server.listen(0, '127.0.0.1', () => done(server)));
}

test('the live form without an answer', { skip: skipWithout(BROWSERS) }, async (t) => {
  assert.deepEqual(mirrors('farm/water_calculator.html', '<div class="calc-late" role="status"><p class="notice notice-warning" data-live-late hidden>'),
    [], 'the markup is the template\'s');
  assert.ok(existsSync(join('static', 'js', 'poll.js')), 'npm run build first (static/js)');
  const server = await serve();
  const address = server.address();
  const origin = `http://127.0.0.1:${typeof address === 'object' && address ? address.port : 0}`;
  const browser = await launch();
  const open = async (look: string) => {
    mode = 'answer';
    const tab = await browser.newPage({ viewport: { width: 1280, height: 800 } });
    await tab.goto(`${origin}/page/${look}`);
    const shown = async (selector: string): Promise<boolean> => tab.locator(selector).isVisible();
    return {
      tab,
      type: (ph: string) => tab.fill('[name="ph"]', ph),
      late: () => tab.waitForSelector('.calc[data-live-state="late"]', { timeout: 6000 }),
      state: async () => ({ words: await shown('[data-live-late]'), doses: await shown('.calc-recipes'), report: await shown('.calc-report a'),
        of: await tab.textContent('#for'), dim: Number(await tab.evaluate(() => getComputedStyle(document.querySelector('.calc-results') as Element).opacity)) < 0.5 }),
      of: (ph: string) => tab.waitForFunction((text) => document.querySelector('#for')?.textContent === text, `pH ${ph}`, { timeout: 12000 }),
    };
  };
  const RIGHT = { words: false, doses: true, report: true, dim: false };
  const LATE = { words: true, doses: false, report: false, dim: true };
  try {
    for (const look of ['next', 'classic']) {
      for (const failure of ['cut', 'error'] as const) {
        await t.test(`${look}: ${failure}: said, the doses gone, asked again until it answers`, async () => {
          const at = await open(look);
          assert.deepEqual(await at.state(), { ...RIGHT, of: 'pH 7.0' });
          mode = failure;
          const before = asked;
          await at.type('9.2');
          await at.late();
          await at.tab.waitForTimeout(400);                                          // the dimming's transition
          assert.deepEqual(await at.state(), { ...LATE, of: 'pH 7.0' });
          await at.tab.waitForTimeout(2600);
          assert.ok(asked >= before + 2, 'asked again by itself');
          mode = 'answer';
          await at.of('9.2');                                                        // nothing touched meanwhile
          await at.tab.waitForTimeout(400);
          assert.deepEqual(await at.state(), { ...RIGHT, of: 'pH 9.2' });
          await at.tab.close();
        });
      }
    }
    await t.test('slow: said after 2 s, right again with the answer', async () => {
      const at = await open('next');
      mode = 'slow';
      await at.type('9.2');
      await at.tab.waitForTimeout(1200);
      assert.equal((await at.state()).words, false);
      await at.late();
      assert.equal((await at.state()).doses, false);
      await at.of('9.2');
      assert.equal((await at.state()).words, false);
      await at.tab.close();
    });
    await t.test('the page\'s address says what is typed, though a field is named "action" (UI-9)', async () => {
      const at = await open('next');
      await at.type('8.0');
      await at.of('8.0');
      assert.equal(at.tab.url(), `${origin}/page/next?action=ask&ph=8.0`);
      await at.tab.close();
    });
    await t.test('a request dropped for a newer one is no failure', async () => {
      const at = await open('next');
      mode = 'slow';
      await at.type('8.0');
      await at.tab.waitForTimeout(600);
      mode = 'answer';
      await at.type('8.5');
      await at.of('8.5');
      await at.tab.waitForTimeout(3500);
      assert.deepEqual(await at.state(), { ...RIGHT, of: 'pH 8.5' });
      await at.tab.close();
    });
  } finally {
    await browser.close();
    server.close();
  }
});
