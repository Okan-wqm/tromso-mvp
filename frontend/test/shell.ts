// The REAL shell (frontend/test/pages/shell-next.html) with the real scripts and sheets under its own Content-Security-
// Policy, its content replaced by what a test hands it, in each look: for the browser tests of the shared parts' rules.
// Test code only.
import { readFileSync } from 'node:fs';
import { createServer } from 'node:http';
import { extname, join, resolve } from 'node:path';

import type { Page } from 'playwright-core';

import { browser as launch } from './browsers.js';
import { policy } from './csp.js';

const TYPES: Record<string, string> = { '.css': 'text/css', '.js': 'text/javascript', '.woff2': 'font/woff2', '.png': 'image/png', '.svg': 'image/svg+xml' };
const LOOKS = ['classic', 'next'] as const;
export type Look = typeof LOOKS[number];

/** Serves the shell with `content(look)` in its main part and hands `run` a way to open it at a width, once per look; with
 *  `touch` as on a phone or a tablet that is held (a coarse pointer). */
export async function each(content: (look: Look) => string, run: (look: Look, open: (width: number, touch?: boolean) => Promise<Page>) => Promise<void>): Promise<void> {
  const browser = await launch();
  try {
    for (const look of LOOKS) {
      const page = readFileSync(resolve('frontend/test/pages/shell-next.html'), 'utf8').replace('data-ui="next"', look === 'next' ? 'data-ui="next"' : '')
        .replace('class="ui-strip"', look === 'next' ? 'class="ui-strip"' : 'hidden')            // the classic look has no line of state
        .replace(/(<main[^>]*>)[\s\S]*?(<\/main>)/, (_all, open: string, close: string) => `${open}${content(look)}${close}`);
      const server = createServer((request, response) => {
        const { pathname } = new URL(request.url ?? '/', 'http://localhost');
        const type = TYPES[extname(pathname)];
        if (type) {
          try {
            response.writeHead(200, { 'Content-Type': type });
            response.end(readFileSync(join(resolve('.'), pathname)));
          } catch { response.end(); }
          return;
        }
        if (pathname !== '/') { response.writeHead(404).end(); return; }      // a poll must not get the page for its answer
        response.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8', 'Content-Security-Policy': policy('layout') });
        response.end(page);
      });
      await new Promise<void>((done) => { server.listen(0, '127.0.0.1', done); });
      const address = server.address();
      const origin = `http://127.0.0.1:${typeof address === 'object' && address ? address.port : 0}`;
      try {
        await run(look, async (width, touch = false) => {
          const tab = await browser.newPage({ viewport: { width, height: 844 }, hasTouch: touch, isMobile: touch });
          await tab.goto(`${origin}/`);
          return tab;
        });
      } finally { server.close(); }
    }
  } finally { await browser.close(); }
}
