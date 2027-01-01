// The pages Django printed for the browser tests (core/tests_paper.py, in .build/island-props), served whole under the
// policy they were sent with: frontend/test/paper.pages.ts and structure.pages.ts open each. Test code only.
import assert from 'node:assert/strict';
import { existsSync, readdirSync, readFileSync } from 'node:fs';
import { createServer } from 'node:http';
import { extname, join, resolve } from 'node:path';

import type { Browser, Page } from 'playwright-core';

import { browser as launch } from './browsers.js';
import { policy } from './csp.js';

const KEPT = resolve('.build/island-props');
const TYPES: Record<string, string> = { '.css': 'text/css', '.js': 'text/javascript', '.woff2': 'font/woff2', '.png': 'image/png', '.svg': 'image/svg+xml' };
const AXE = resolve('node_modules/axe-core/axe.min.js');

/** Opens a kept page and waits until every island on it is drawn. A page kept before the scripts were built again asks for
    files that are gone and would stand there with its loading line: that fails, it is never measured as a page. */
export async function openKept(tab: Page, origin: string, name: string): Promise<void> {
  const gone: string[] = [];
  tab.on('response', (response) => { if (response.status() === 404 && new URL(response.url()).pathname.startsWith('/static/')) gone.push(new URL(response.url()).pathname); });
  await tab.goto(`${origin}/page/${name}`);
  assert.deepEqual(gone, [], `${name} was kept before the last build: run core.tests_paper again`);
  await tab.waitForFunction(() => [...document.querySelectorAll<HTMLElement>('.ui-island')].every((root) => root.dataset.mounted && root.childElementCount && !root.querySelector('.ui-loading')));
}

/** Hands `run` the browser, the address and every kept page whose name begins with `prefix`; missing pages fail, never skip. */
export async function withPages(prefix: string, least: number, run: (browser: Browser, origin: string, names: string[]) => Promise<void>): Promise<void> {
  const names = existsSync(KEPT) ? readdirSync(KEPT).filter((name) => name.startsWith(prefix) && name.endsWith('.html')).map((name) => name.slice(0, -'.html'.length)) : [];
  assert.ok(names.length >= least, `${names.length} pages kept: run core.tests_paper first`);
  const server = createServer((request, response) => {
    const { pathname } = new URL(request.url ?? '/', 'http://localhost');
    const page = /^\/page\/([\w-]+)$/.exec(pathname)?.[1];
    if (page && names.includes(page)) {
      const html = readFileSync(join(KEPT, `${page}.html`), 'utf8');
      response.writeHead(200, { 'Content-Security-Policy': policy(/nonce="([^"]+)"/.exec(html)?.[1] ?? ''), 'Content-Type': 'text/html; charset=utf-8' });
      response.end(html);
      return;
    }
    const file = pathname === '/axe.js' ? AXE : join(resolve('.'), pathname);
    if (file !== AXE && (!pathname.startsWith('/static/') || !file.startsWith(resolve('static')) || !existsSync(file))) { response.writeHead(404).end(); return; }      // a poll has no server behind it
    response.writeHead(200, { 'Content-Type': TYPES[extname(file)] ?? 'application/octet-stream' });
    response.end(readFileSync(file));
  });
  await new Promise<void>((done) => { server.listen(0, '127.0.0.1', done); });
  const address = server.address();
  const browser = await launch();
  try {
    await run(browser, `http://127.0.0.1:${typeof address === 'object' && address ? address.port : 0}`, names);
  } finally {
    server.close();
    await browser.close();
  }
}
