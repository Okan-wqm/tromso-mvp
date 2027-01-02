// An island page in a real browser for the page islands' tests (frontend/test/company.browser.test.ts,
// recordform.browser.test.ts): the island built into the gallery (.build/gallery, `npm run build:gallery`) mounted with
// given props in a page on the product's style sheets, in the new look, served under the product's Content-Security-
// Policy; a watch on CSP violations, axe, and the contrast of the texts. Test code only.
import { existsSync, readFileSync } from 'node:fs';
import { createServer, type Server } from 'node:http';
import { extname, join, resolve } from 'node:path';

import type { Page } from 'playwright-core';

import { CSP } from './csp.js';
import { linksOf } from './sheets.js';

const GALLERY = resolve('.build/gallery');
const TYPES: Record<string, string> = { '.css': 'text/css', '.js': 'text/javascript', '.woff2': 'font/woff2', '.png': 'image/png', '.svg': 'image/svg+xml' };

function entry(name: string): { file: string; css: string[] } {
  const manifest = join(GALLERY, 'manifest.json');   // vite.config.mjs: not a dot-folder
  if (!existsSync(manifest)) throw new Error('.build/gallery has no build: run `npm run build:gallery` (npm test does)');
  const found = Object.values(JSON.parse(readFileSync(manifest, 'utf8')) as Record<string, { file: string; css?: string[]; name?: string; isEntry?: boolean }>)
    .find((chunk) => chunk.name === name && chunk.isEntry);
  if (!found) throw new Error(`${name} is not in .build/gallery/manifest.json`);
  return { file: found.file, css: found.css ?? [] };
}

/** What a form says about itself: the texts the server puts on the page's dialog element (templates/app_base.html). */
export const TEXTS = { unsaved: 'No answer to the save.', undrawn: 'Still the earlier choice.', retry: 'Try again', updating: 'Updating…',
  changed: 'Look at it, then save.', unkept: 'Not in the form any more:', saving: 'Saving…', offline: 'No network, not saved.',
  resend: 'No answer; save it again.', refused: 'The server did not accept this.', forbidden: 'Not permitted.',
  signedout: 'Signed out, not saved.', signin: 'Sign in', search: 'Search', nothing: 'Nothing fits what you typed.', close: 'Close' };

/** What the server writes beside every island, as its template says it (core/templatetags/assets.py), with the ways left given. */
export function lost(ways: { href: string; label: string }[] = []): string {
  const html = readFileSync(resolve('templates/ui/_lost.html'), 'utf8')
    .replace(/\{% load i18n %\}/, '').replace(/\{% comment %\}[\s\S]*?\{% endcomment %\}/g, '').replace(/\{% trans "([^"]*)" %\}/g, '$1')
    .replace(/\{% for way in ways %\}([\s\S]*?)\{% endfor %\}/, (_whole, each: string) => ways.map((way) =>
      each.replace('{{ way.href }}', way.href).replace('{{ way.label }}', way.label)).join(''));
  if (/\{[%{]/.test(html)) throw new Error('templates/ui/_lost.html has a tag this helper does not draw');
  return html.trim();
}

/** The page of island `name` with `props`, in `theme` and `language`. */
export function islandPage(name: string, props: unknown, theme: string, language: string, heading: string): string {
  const island = entry(name);
  return `<!doctype html><html lang="${language}" data-theme="${theme}" data-ui="next"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>${heading}</title>${linksOf('app_base.html')}${island.css.map((css) => `<link rel="stylesheet" href="/gallery/${css}">`).join('')}</head>
<body><main class="content" id="content" data-measure="fluid"><div class="page-head ui-head"><div class="page-title"><h1>${heading}</h1></div></div>
<div class="ui-island" data-island="${name}" data-props="island-${name}-1"><p class="ui-loading" role="status">Loading…</p></div>${lost([{ href: '/new/', label: 'Add a record' }])}
<script id="island-${name}-1" type="application/json">${JSON.stringify(props).replaceAll('<', '\\u003C')}</script>
<script type="module" src="/gallery/${island.file}"></script></main>
<dialog id="modal" ${Object.entries(TEXTS).map(([key, text]) => `data-${key}="${text}"`).join(' ')}><div data-modal-content></div></dialog></body></html>`;
}

/** The text fields of a body, URL-encoded or multipart (what a fetch of a FormData sends). */
export function fieldsOf(body: string, type: string): URLSearchParams {
  const boundary = /boundary=(.+)$/.exec(type)?.[1];
  if (!boundary) return new URLSearchParams(body);
  const fields = new URLSearchParams();
  for (const part of body.split(`--${boundary}`)) {
    const found = /^\r\nContent-Disposition: form-data; name="([^"]*)"\r\n\r\n([\s\S]*)\r\n$/.exec(part);
    if (found) fields.append(found[1] ?? '', found[2] ?? '');
  }
  return fields;
}

/** A server of /page/<theme>/<language> (the page `page` gives) and the style sheets, fonts, gallery build and axe. With
 * `posts`, every POST's body is kept there, in the order the server read them, and answered with the way to /posted, as the
 * product's server answers a form the page sends itself (X-Stay): what a
 * browser really sent, whatever the engine (a request the browser cancelled before sending is not there), a multipart body
 * written as a URL-encoded one. A draft (a body with the `_draft` marker) is answered two seconds late, as on a slow
 * floor network, with the page `drawn` makes of it; a save with `_refused` in it is answered the same way at once. The
 * classic look's scripts are served under /js/ (the test build). */
export function serve(page: (theme: string, language: string) => string, posts?: string[],
  drawn?: (body: URLSearchParams) => string | Promise<string>): Promise<Server> {
  const server = createServer((request, response) => {
    const url = new URL(request.url ?? '/', 'http://localhost');
    const headers = { 'Content-Security-Policy': CSP };
    if (posts && request.method === 'POST') {
      let body = '';
      request.on('data', (chunk: Buffer) => { body += chunk.toString('utf8'); });
      request.on('end', () => {
        const fields = fieldsOf(body, request.headers['content-type'] ?? '');
        posts.push(fields.toString());
        const draft = fields.has('_draft');
        setTimeout(() => {
          if (!drawn || (!draft && !fields.has('_refused'))) {
            response.writeHead(204, { ...headers, 'X-Go-To': '/posted' }).end();
            return;
          }
          void Promise.resolve(drawn(fields)).then((html) => {
            if (response.destroyed) return;
            response.writeHead(200, { ...headers, 'Content-Type': 'text/html; charset=utf-8' });
            response.end(html);
          });
        }, draft ? 2000 : 0);
      });
      return;
    }
    const asked = /^\/page\/([a-z]+)\/([a-z]+)$/.exec(url.pathname);
    let file = '';
    if (url.pathname.startsWith('/css/') || url.pathname.startsWith('/fonts/') || url.pathname.startsWith('/img/')) file = resolve('static', `.${url.pathname}`);
    else if (url.pathname.startsWith('/gallery/')) file = join(GALLERY, url.pathname.slice('/gallery/'.length));
    else if (url.pathname.startsWith('/js/')) file = join(resolve('.build/test'), url.pathname.slice('/js/'.length));
    else if (url.pathname === '/axe.js') file = resolve('node_modules/axe-core/axe.min.js');
    if (url.pathname === '/posted') {
      response.writeHead(200, { ...headers, 'Content-Type': 'text/html; charset=utf-8' });
      response.end('<!doctype html><title>posted</title><p id="posted">posted</p>');
    } else if (asked) {
      response.writeHead(200, { ...headers, 'Content-Type': 'text/html; charset=utf-8' });
      response.end(page(asked[1] ?? 'industry', asked[2] ?? 'en'));
    } else if (file && existsSync(file)) {
      response.writeHead(200, { ...headers, 'Content-Type': TYPES[extname(file)] ?? 'application/octet-stream' });
      response.end(readFileSync(file));
    } else {
      response.writeHead(404, headers);
      response.end();
    }
  });
  return new Promise((done) => server.listen(0, '127.0.0.1', () => done(server)));
}

export async function watchCsp(tab: Page): Promise<string[]> {
  const violations: string[] = [];
  tab.on('console', (message) => { if (/Content.Security.Policy|Refused to/i.test(message.text())) violations.push(message.text()); });
  await tab.exposeFunction('__cspViolation', (text: string) => { violations.push(text); });
  await tab.addInitScript(() => {
    document.addEventListener('securitypolicyviolation', (event) => {
      (window as unknown as { __cspViolation: (text: string) => void }).__cspViolation(`${event.violatedDirective} ${event.blockedURI}`);
    });
  });
  return violations;
}

export async function axe(tab: Page, origin: string): Promise<string[]> {
  await tab.addScriptTag({ url: `${origin}/axe.js` });
  return tab.evaluate(async () => {
    const run = (window as unknown as { axe: { run: (context: unknown, options: unknown) => Promise<{ violations: { id: string; impact: string; nodes: unknown[] }[] }> } }).axe;
    const result = await run.run(document, { resultTypes: ['violations'] });
    return result.violations.filter((v) => v.impact === 'critical' || v.impact === 'serious').map((v) => `${v.id} (${v.nodes.length})`);
  });
}

/** [element "text" ratio] of every text under 4.5:1 on what it stands on, among `selector`'s elements. */
export async function lowContrast(tab: Page, selector: string): Promise<string[]> {
  return tab.evaluate((wanted) => {
    const parse = (value: string): number[] => (value.match(/[\d.]+/g) ?? []).map(Number);
    const lum = ([r = 0, g = 0, b = 0]: number[]): number => {
      const c = [r, g, b].map((v) => { const s = v / 255; return s <= 0.03928 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4; });
      return 0.2126 * (c[0] ?? 0) + 0.7152 * (c[1] ?? 0) + 0.0722 * (c[2] ?? 0);
    };
    const ground = (element: Element): number[] => {
      for (let at: Element | null = element; at; at = at.parentElement) {
        const value = parse(getComputedStyle(at).backgroundColor);
        if (value.length === 3 || (value[3] ?? 0) > 0.5) return value.slice(0, 3);
      }
      return parse(getComputedStyle(document.body).backgroundColor).slice(0, 3);
    };
    const low: string[] = [];
    for (const element of document.querySelectorAll(wanted)) {
      if (!element.textContent?.trim() || !(element as HTMLElement).offsetParent) continue;
      const fore = parse(getComputedStyle(element).color).slice(0, 3);
      const [high, lower] = [lum(fore), lum(ground(element))].sort((a, b) => b - a);
      const ratio = ((high ?? 0) + 0.05) / ((lower ?? 0) + 0.05);
      if (ratio < 4.5) low.push(`${element.className || element.tagName} "${element.textContent.trim().slice(0, 30)}" ${ratio.toFixed(2)}`);
    }
    return low;
  }, selector);
}
