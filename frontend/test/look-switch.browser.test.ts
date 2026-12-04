// The way into the new look from the classic look (templates/app_base.html's user menu, core.ui.switch_url) in a real
// browser (Playwright on the machine's own Chrome or Edge; skipped where there is none, never under CI=1), with the real
// frontend/shell.ts on the template's markup (checked against templates/app_base.html), the product's sheets and the
// server's policy. It holds, on a phone (390 px) and at the desk (1440 px):
//   - the user menu opens by keyboard (Enter on its button), and Tab reaches "Switch to the new look" in it;
//   - the item and its whole menu are drawn inside the window, never under its edge;
//   - its address is the page's own with its query kept and `ui=next` last.
// Test code only.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { existsSync, readFileSync } from 'node:fs';
import { createServer, type Server } from 'node:http';
import { extname, resolve } from 'node:path';

import { BROWSERS, browser as launch, skipWithout } from './browsers.js';
import { policy } from './csp.js';
import { linksOf, mirrors } from './sheets.js';

// the markup this page copies from the template: the user menu's button, its panel and the two ways between the looks
const TEMPLATE = ['<div class="menu user-menu" data-menu>',
  '<button type="button" class="user-trigger" data-menu-toggle aria-haspopup="true" aria-expanded="false" aria-controls="user-panel">',
  '<div class="menu-panel menu-panel-right" id="user-panel" data-menu-panel hidden>',
  '<a class="menu-item" href="{% look_switch %}" data-look="classic">{% trans "Back to the classic look" %}</a>',
  '<a class="menu-item" href="{% look_switch %}" data-look="next">{% trans "Switch to the new look" %}</a>'];

// what the server prints at /operations/monitoring/?mode=big in the classic look
const HREF = '/operations/monitoring/?mode=big&amp;ui=next';
const THEMES = ['Industry', 'Fjord', 'Polarnatt', 'Nordlys', 'Tang', 'Laks'];

function page(): string {
  return `<!doctype html><html lang="en" data-theme="fjord"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>look switch</title>${linksOf('app_base.html')}</head>
<body><div class="shell">
<aside class="rail" id="rail" aria-label="Main navigation"><div class="rail-head ui-rail-head">
<button type="button" class="icon-button rail-toggle" data-nav-toggle aria-controls="rail" aria-expanded="true" title="Collapse menu" data-label-collapse="Collapse menu" data-label-expand="Expand menu"><span class="sr-only">Collapse menu</span></button>
</div></aside>
<div class="scrim" data-nav-close hidden></div>
<div class="console"><header class="topbar ui-topbar">
<nav class="ui-crumbs" aria-label="You are here"><p class="eyebrow">Operations</p></nav>
<div class="topbar-language"><form class="language-switch"><div role="group" aria-label="Language"><button type="button" aria-current="true">EN</button><button type="button">TR</button><button type="button">NB</button></div></form></div>
<div class="menu user-menu" data-menu>
<button type="button" class="user-trigger" data-menu-toggle aria-haspopup="true" aria-expanded="false" aria-controls="user-panel"><span class="initials ui-avatar" aria-hidden="true">TE</span><span class="user-name">test.person</span></button>
<div class="menu-panel menu-panel-right" id="user-panel" data-menu-panel hidden>
<p class="menu-head"><strong>Test Person</strong><span>test.person@example.com</span></p>
<div class="menu-language menu-theme"><span>Theme</span><form class="theme-switch"><div role="group" aria-label="Theme">${THEMES.map((name, at) => `<button type="button" aria-pressed="${at === 1}">${name}</button>`).join('')}</div></form></div>
<a class="menu-item" href="${HREF}" data-look="next">Switch to the new look</a>
<a class="menu-item" href="/accounts/password_change/">Change password</a>
<form><button type="button" class="menu-item">Sign out</button></form>
</div></div></header>
<main class="content" id="content" data-measure="fluid"><div class="page-head ui-head"><div class="page-title"><h1>Monitoring</h1></div></div></main>
</div></div>
<nav class="ui-bottombar" aria-label="Main pages"><button type="button" class="ui-bottombar-link" data-nav-open aria-controls="rail" aria-expanded="false"><span class="ui-bottombar-label">More</span></button></nav>
<script type="module" src="/static/js/shell.js"></script></body></html>`;
}

function serve(): Promise<Server> {
  const server = createServer((request, response) => {
    const url = new URL(request.url ?? '/', 'http://localhost');
    const headers = { 'Content-Security-Policy': policy() };
    if (url.pathname === '/page/') {
      response.writeHead(200, { ...headers, 'Content-Type': 'text/html; charset=utf-8' });
      response.end(page());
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

test('the way into the new look from the classic look\'s user menu', { skip: skipWithout(BROWSERS) }, async (t) => {
  assert.deepEqual(mirrors('app_base.html', ...TEMPLATE), [], 'the markup is the template\'s');
  assert.ok(existsSync(resolve('static', 'js', 'shell.js')), 'npm run build first (static/js)');
  const server = await serve();
  const address = server.address();
  const origin = `http://127.0.0.1:${typeof address === 'object' && address ? address.port : 0}`;
  const browser = await launch();
  try {
    for (const width of [390, 1440]) {
      await t.test(`${width} px: the menu opens by keyboard and Tab reaches the item, drawn inside the window`, async () => {
        const tab = await browser.newPage({ viewport: { width, height: 800 } });
        await tab.goto(`${origin}/page/`);
        await tab.focus('.user-trigger');
        await tab.keyboard.press('Enter');
        assert.equal(await tab.getAttribute('.user-trigger', 'aria-expanded'), 'true');
        let reached = false;
        for (let presses = 0; presses < 12 && !reached; presses += 1) {
          await tab.keyboard.press('Tab');
          reached = await tab.evaluate(() => document.activeElement?.getAttribute('data-look') === 'next');
        }
        assert.ok(reached, 'Tab reaches "Switch to the new look"');
        const link = tab.locator('[data-look="next"]');
        assert.ok(await link.isVisible(), 'drawn');
        const box = await link.boundingBox();
        assert.ok(box && box.x >= 0 && box.y >= 0 && box.x + box.width <= width + 0.5, `inside the window: ${JSON.stringify(box)}`);
        assert.equal(await link.getAttribute('href'), '/operations/monitoring/?mode=big&ui=next');
        // the whole menu lies inside the window (the page around it is this test's own frame, not a page of the product)
        const panel = await tab.locator('#user-panel').boundingBox();
        assert.ok(panel && panel.x >= 0 && panel.x + panel.width <= width + 0.5, `the menu inside the window: ${JSON.stringify(panel)}`);
        await tab.close();
      });
    }
  } finally {
    await browser.close();
    server.close();
  }
});
