// A classic dialog link (`data-modal`) in the new look opens its page, never the classic dialog (COVERAGE.md C1), in a real
// browser (Playwright on the machine's own Chrome or Edge; skipped where there is none, never under CI=1). The page is
// templates/app_base.html's new shell as Django prints it (frontend/test/pages/shell-next.html, written by manage.py
// layout_pages: the classic dialog element, components.js and the rest of the shell's scripts) with one link of the kind
// the Production units drawer prints (farm/_unit_drawer.html: an operation's `data-modal` link) put into its <main>,
// served under the server's own Content-Security-Policy. It holds:
//   - in the new look the link is a plain link: the page it names opens as a page (the dialog island of the new look,
//     core/dialogs.py), and the classic dialog stays closed;
//   - in the classic look (the same page without data-ui) the link still opens the classic dialog, the page staying.
// Test code only.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { existsSync, readFileSync } from 'node:fs';
import { createServer, type Server } from 'node:http';
import { extname, resolve } from 'node:path';

import { BROWSERS, browser as launch, skipWithout } from './browsers.js';
import { policy } from './csp.js';
import { mirrors } from './sheets.js';

const TYPES: Record<string, string> = { '.css': 'text/css', '.js': 'text/javascript', '.woff2': 'font/woff2', '.svg': 'image/svg+xml' };
// an operation link as the drawer prints it (its href aside)
const OPENER = '<a class="button button-ghost" id="opener" href="/opened/" data-modal>Mortality</a>';

function shell(look: 'next' | 'classic'): string {
  const page = readFileSync(resolve('frontend/test/pages/shell-next.html'), 'utf8')
    .replace(/(<main[^>]*>)/, `$1${OPENER}`);
  return look === 'next' ? page : page.replace(' data-ui="next"', '');
}

function serve(): Promise<Server> {
  const server = createServer((request, response) => {
    const url = new URL(request.url ?? '/', 'http://localhost');
    const headers = { 'Content-Security-Policy': policy('layout') };
    const html = (body: string) => {
      response.writeHead(200, { ...headers, 'Content-Type': 'text/html; charset=utf-8' });
      response.end(body);
    };
    if (url.pathname === '/') return html(shell('next'));
    if (url.pathname === '/classic/') return html(shell('classic'));
    if (url.pathname === '/opened/') {
      // the classic dialog asks with X-Modal and gets the dialog's body; a page gets a whole page
      return html(request.headers['x-modal'] === '1' ? '<div class="modal-body"><p id="in-dialog">In the dialog</p></div>'
        : '<!doctype html><html lang="en"><head><meta charset="utf-8"><title>opened</title></head><body><main><p id="as-page">As a page</p></main></body></html>');
    }
    const file = resolve(`.${url.pathname}`);
    if (url.pathname.startsWith('/static/') && existsSync(file)) {
      response.writeHead(200, { ...headers, 'Content-Type': TYPES[extname(file)] ?? 'application/octet-stream' });
      response.end(readFileSync(file));
      return undefined;
    }
    response.writeHead(404, headers);
    response.end();
    return undefined;
  });
  return new Promise((done) => server.listen(0, '127.0.0.1', () => done(server)));
}

test('a classic dialog link opens its page in the new look, the classic dialog in the classic look', { skip: skipWithout(BROWSERS) }, async (t) => {
  assert.ok(existsSync(resolve('static/js/components.js')), 'npm run build first (static/js)');
  assert.deepEqual(mirrors('farm/_unit_drawer.html', '" data-modal>'), [], 'the drawer still prints such links');
  assert.match(readFileSync(resolve('frontend/test/pages/shell-next.html'), 'utf8'), /<dialog class="modal" id="modal"[^>]*><div data-modal-content>/);
  const server = await serve();
  const address = server.address();
  const origin = `http://127.0.0.1:${typeof address === 'object' && address ? address.port : 0}`;
  const browser = await launch();
  try {
    await t.test('new look: the page opens, the classic dialog stays closed', async () => {
      const tab = await browser.newPage({ viewport: { width: 1440, height: 900 } });
      await tab.goto(`${origin}/`);
      await tab.waitForFunction(() => document.querySelector('script[src="/static/js/components.js"]') !== null);
      await tab.waitForLoadState('load');
      await tab.click('#opener');
      await tab.waitForSelector('#as-page', { timeout: 5000 });
      assert.equal(new URL(tab.url()).pathname, '/opened/');
      await tab.close();
    });
    await t.test('classic look: the classic dialog opens over the page', async () => {
      const tab = await browser.newPage({ viewport: { width: 1440, height: 900 } });
      await tab.goto(`${origin}/classic/`);
      await tab.waitForLoadState('load');
      await tab.click('#opener');
      await tab.waitForSelector('dialog#modal[open] #in-dialog', { timeout: 5000 });
      assert.equal(new URL(tab.url()).pathname, '/classic/');
      await tab.close();
    });
  } finally {
    await browser.close();
    server.close();
  }
});
