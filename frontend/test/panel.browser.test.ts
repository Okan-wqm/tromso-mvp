// A list's side panel, the phone's menu and the phone's small links in a real browser (Playwright on the machine's own
// Chrome or Edge; skipped where there is none), in both looks: the REAL shell (frontend/test/pages/shell-next.html, as Django
// prints it) with the real scripts and sheets, its page's content replaced by a list with a panel as templates/tasks and
// templates/farm write them. It holds: the panel has the focus when its page comes and gives it back to its row when it is
// closed; Escape closes it, but not from a box that is typed in, nor when a menu over it takes the key; nothing behind it is
// reached, and what the page says stands in it when it covers the page (frontend/panel.ts);
// closed, the phone's menu takes no focus (static/css/app.css); every control is 44 px for a gloved thumb, in both looks and
// all six themes, and no row grows (static/css/ds.css). Test code only.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { existsSync, readFileSync } from 'node:fs';
import { createServer, type Server } from 'node:http';
import { extname, join, resolve } from 'node:path';

import type { Page } from 'playwright-core';

import { BROWSERS, browser as launch, skipWithout } from './browsers.js';
import { policy } from './csp.js';
import { lowContrast } from './island-page.js';
import { mirrors } from './sheets.js';

const TYPES: Record<string, string> = { '.css': 'text/css', '.js': 'text/javascript', '.woff2': 'font/woff2', '.png': 'image/png', '.svg': 'image/svg+xml' };
const LOOKS = ['classic', 'next'] as const;
type Look = typeof LOOKS[number];
/** The themes, from the one place that names them (core/theme.py). */
const THEMES = [...(/^THEMES = \((.*)\)$/m.exec(readFileSync(resolve('core/theme.py'), 'utf8'))?.[1] ?? '').matchAll(/\('([a-z]+)',/g)].map((match) => match[1] as string);

/** What a page asks a thumb for: the controls of the lists, the panels, a fact's telephone number, a message's bin. */
const CONTROLS = `<link rel="stylesheet" href="/static/css/messages.css"><div class="toolbar"><form class="ui-search"><input type="search" name="q" aria-label="Search"></form>
<div class="ui-seg filter-group"><a href="/?a" aria-pressed="true">All</a><a href="/?b">TT</a></div><form class="toolbar-filter"><select name="site" aria-label="Site"><option>All sites</option></select>
<label class="date-filter">From <input type="text" name="from"></label></form></div><details><summary>How it is judged</summary><p>Words.</p></details>
<a class="icon-button" href="/edit/" title="Edit"><svg class="icon" viewBox="0 0 24 24"></svg></a><div class="ui-row-actions"><a class="icon-button" href="/open/" title="Open"><svg class="icon" viewBox="0 0 24 24"></svg></a></div>
<dl class="facts"><dt>Telephone</dt><dd><a href="tel:+4700000000">+47 00 00 00 00</a></dd></dl><p class="in-a-sentence">See <a href="/plan/">the plan</a> for the day.</p>
<ul class="chat-messages"><li class="msg msg-mine"><p class="msg-meta"><strong class="msg-author">Me</strong><a class="msg-delete" href="/delete/" title="Delete message"><svg class="icon" viewBox="0 0 24 24"></svg></a></p><p class="msg-body">Words</p></li></ul>
<div class="field"><label class="check tick"><input type="checkbox" name="ok"> Ok</label></div><div class="field"><label for="go">The figures are right</label><input type="checkbox" name="go" id="go"><p class="help">Check them.</p></div><div class="ui-form-grid-rows"><input type="number" name="rows-0-count" aria-label="Count"></div>
<fieldset class="field"><label class="tick"><input type="checkbox" name="unit"> T-01</label></fieldset>
<link rel="stylesheet" href="/static/css/monitor.css"><div class="monitor-unit-list"><label class="tick" id="unit-choice"><input type="checkbox" name="units"> TT-01</label></div>
<p><a class="ui-btn" id="save" href="/save/">Save</a><a class="ui-btn" data-size="coarse" data-variant="primary" id="record" href="/record/">Record</a><button type="button" class="ui-btn" data-variant="link">More</button></p>`;

/** Two questions of a save as the forms draw them (registration/_field.html, ui/FormParts.tsx): the box, its help, what is asked. */
function questions(look: Look): string {
  const asked = ['Go above what the unit or its system may hold', 'Put fish on the site before its fallow is over'].map((label, index) => `<div class="${look === 'next' ? '' : 'notice notice-warning'}">
<div class="field has-error" data-question><label class="check"><input type="checkbox" name="ack-${index}"> ${label}</label><div class="help">Tick it only when that is meant.</div>
<ul class="errorlist"><li>The unit would hold more than it may. Tick the box below to go on anyway.</li></ul></div></div>`).join('');
  return look === 'next' ? `<form><div class="ui-form-grid">${asked}</div><div class="form-notes"></div><div class="ui-form-actions"><button type="button" class="ui-btn">Save</button></div></form>`
    : `<form>${asked}<div class="form-actions"><button type="button" class="button">Save</button></div></form>`;
}

/** The panel's own opening tag and Close link, from the look's template: the test follows the templates' attributes. */
function panel(look: Look, key: string, unit: boolean): string {
  const source = readFileSync(resolve(unit ? 'templates/farm/_unit_drawer.html' : look === 'next' ? 'templates/tasks/_task_drawer_next.html' : 'templates/tasks/_task_drawer.html'), 'utf8');
  const open = /<aside [^>]*>/.exec(source)?.[0].replace(/\{\{ (task|unit)\.pk \}\}/, key);
  const close = /<a class="icon-button"[^>]*href="\{\{ close_url \}\}"/.exec(source)?.[0].replace('{{ close_url }}', '/?view=open');
  assert.ok(open && close, 'the drawer template has its panel and its Close link');
  const head = `<h2 id="drawer-title">Check the net</h2>${close}>Close</a>`;
  const own = /<div class="drawer-head">/.exec(source)?.[0];          // the head of a panel that lies over the page
  return `${open}${own ? `${own}${head}</div>` : head}
<input type="text" id="note" value=""><input type="checkbox" id="tick"><button type="button" id="done">Done</button></aside>`;
}

// What a save says (farm/feeding/views.py): what was recorded, then what the unit holds now
const SAVED = 'Feeding recorded: 12.5 kg of Grower 4 (GR-4) · 4 mm in C-01 on 02.12.2026. C-01 now: 2,000 fish, mean weight 125 g (weighed 02.12.2026), last fed today (08:30); 9,960 cleaner fish, mean weight 50.0 g (as stocked 22.11.2026), no feeding recorded.';
const LISTED = 'Grower 4 (GR-4) is not listed as suitable for Atlantic salmon (SAL) at 125 g (Reference data › Feeds).';

/** The words of what the page says that something else lies over, or that stand off the screen: every line of them is felt for
 *  at its beginning, its middle and its end. */
const hiddenWords = (tab: Page): Promise<string[]> => tab.evaluate(() => [...document.querySelectorAll<HTMLElement>('.flash')]
  .filter((each) => each.getClientRects().length > 0).flatMap((each) => {
    const words = document.createRange();
    words.selectNodeContents(each);
    return [...words.getClientRects()].flatMap((line) => [line.left + 2, (line.left + line.right) / 2, line.right - 2].filter((x) => {
      const at = document.elementFromPoint(x, (line.top + line.bottom) / 2);
      return at?.closest('.flash') !== each || at.closest('[inert]') !== null;
    }).map((x) => `${each.className} at ${Math.round(x)},${Math.round(line.top)}`));
  }));

/** A form with tabs that is a page of its own, as templates/crud/form.html writes it: its tabs' sections carry data-panel. */
const TABBED = `<h1>New feed</h1>${'<p>What the page says first.</p>'.repeat(60)}<form>${['general', 'stock'].map((key) => `<section class="tab-panel" role="tabpanel" data-panel="${key}"><h3 class="panel-title">${key}</h3><input type="text" name="${key}"></section>`).join('')}</form>`;

function content(look: Look, url: URL): string {
  if (url.searchParams.has('tabbed')) return TABBED;
  const picked = url.searchParams.get('task');
  const rows = Array.from({ length: 40 }, (_, index) => String((index + 1) * 11)).map((key) => `<tr><th scope="row"><span class="ui-cell-strong"><a id="row-${key}" href="/?view=open&amp;task=${key}">Task ${key}</a></span></th><td><a class="op-void" href="/void/${key}/">Void</a></td></tr>`).join('');
  const list = `<table class="data-table"><tbody>${rows}</tbody></table>
<p><a class="alone" href="/plan/">The harvest plan</a></p><div class="ui-list-main"><span><a class="alone" href="/entry/">An entry</a></span></div>`;
  const late = url.searchParams.has('late');         // the rows an island draws, after the page
  return `${url.searchParams.has('said') ? `<div class="flash-list" role="status"><p class="flash flash-success">${SAVED}</p><p class="flash flash-warning">${LISTED}</p></div>` : ''}<h1>Tasks</h1>
<div id="rows">${late ? '' : list}</div>${url.searchParams.has('controls') ? CONTROLS : ''}${url.searchParams.has('asked') ? questions(look) : ''}${late ? `<template id="late">${list}</template>` : ''}${picked ? panel(look, picked, url.searchParams.has('unit')) : ''}`;
}

function serve(look: Look): Promise<{ server: Server; origin: string }> {
  const shell = readFileSync(resolve('frontend/test/pages/shell-next.html'), 'utf8')
    .replace('data-ui="next"', look === 'next' ? 'data-ui="next"' : '')
    .replace('class="ui-strip"', look === 'next' ? 'class="ui-strip"' : 'hidden');       // the classic look has no line of state
  const old = /<div class="flash-list" id="page-old"[\s\S]*?<\/div>/.exec(shell)?.[0] ?? '';       // the frame's own lines
  assert.ok(old);
  const start = shell.indexOf('>', shell.indexOf('<main ')) + 1;
  const end = shell.indexOf('</main>');
  assert.ok(start > 0 && end > start);
  const server = createServer((request, response) => {
    const url = new URL(request.url ?? '/', 'http://localhost');
    const headers = { 'Content-Security-Policy': policy('layout') };
    if (url.pathname === '/') {
      response.writeHead(200, { ...headers, 'Content-Type': 'text/html; charset=utf-8' });
      response.end(shell.slice(0, start) + old + content(look, url) + shell.slice(end));
      return;
    }
    const file = resolve(`.${url.pathname}`);
    if (url.pathname.startsWith('/static/') && existsSync(file)) {
      response.writeHead(200, { ...headers, 'Content-Type': TYPES[extname(file)] ?? 'application/octet-stream' });
      response.end(readFileSync(file));
      return;
    }
    response.writeHead(404, headers);
    response.end();
  });
  return new Promise((done) => server.listen(0, '127.0.0.1', () => {
    const address = server.address();
    done({ server, origin: `http://127.0.0.1:${typeof address === 'object' && address ? address.port : 0}` });
  }));
}

const focused = (tab: Page): Promise<string> => tab.evaluate(() => {
  const at = document.activeElement;
  return at?.id || at?.className || at?.tagName || '';
});
const panels = (tab: Page): Promise<number> => tab.locator('aside[aria-labelledby="drawer-title"]').count();

async function each(run: (look: Look, origin: string, browser: Awaited<ReturnType<typeof launch>>) => Promise<void>): Promise<void> {
  assert.ok(existsSync(join('static', 'js', 'shell.js')), 'npm run build first (static/js)');
  const browser = await launch();
  try {
    for (const look of LOOKS) {
      const { server, origin } = await serve(look);
      try { await run(look, origin, browser); } finally { server.closeAllConnections(); server.close(); }
    }
  } finally { await browser.close(); }
}

test('a side panel has the focus when it opens, Escape closes it, and its row has the focus again', { skip: skipWithout(BROWSERS) }, async () => {
  await each(async (look, origin, browser) => {
    for (const viewport of [{ width: 1440, height: 900 }, { width: 390, height: 844 }]) {
      const said = `${look} ${viewport.width}`;
      const tab = await browser.newPage({ viewport });
      await tab.goto(`${origin}/?view=open`);
      await tab.click('#row-22');
      await tab.waitForURL('**task=22');
      await tab.waitForFunction(() => document.activeElement !== document.body, undefined, { timeout: 5000 })
        .catch(() => assert.fail(`${said}: the panel opened and the focus stayed at the top of the page`));
      assert.equal(await tab.evaluate(() => document.activeElement?.getAttribute('aria-labelledby')), 'drawer-title', said);
      const title = await tab.evaluate(() => {
        const box = document.getElementById('drawer-title')?.getBoundingClientRect();
        const at = box ? document.elementFromPoint(box.left + 4, box.top + box.height / 2) : null;
        return at?.id ?? '';
      });
      assert.equal(title, 'drawer-title', `${said}: the panel's title is on the screen, not under the bar`);
      await tab.keyboard.press('Tab');
      assert.equal(await focused(tab), 'icon-button', `${said}: the next Tab is the panel's first control`);
      await tab.focus('#note');
      await tab.keyboard.press('Escape');
      await tab.waitForTimeout(150);
      assert.equal(await panels(tab), 1, `${said}: Escape in a box that is typed in keeps the panel`);
      await tab.focus('#tick');
      await tab.keyboard.press('Escape');
      await tab.waitForURL((url) => !url.searchParams.has('task'), { timeout: 5000 })
        .catch(() => assert.fail(`${said}: Escape did not close the panel`));
      assert.equal(await panels(tab), 0, said);
      await tab.waitForFunction(() => document.activeElement?.id === 'row-22', undefined, { timeout: 5000 })
        .catch(() => assert.fail(`${said}: closed, the focus is not on the row it was opened from`));
      await tab.close();
    }
  });
});

test('a menu over the panel takes Escape first, and a page that says something is not scrolled away', { skip: skipWithout(BROWSERS) }, async () => {
  await each(async (look, origin, browser) => {
    const tab = await browser.newPage({ viewport: { width: 1440, height: 900 } });
    await tab.goto(`${origin}/?task=11`);
    await tab.waitForFunction(() => document.activeElement !== document.body, undefined, { timeout: 5000 });
    await tab.evaluate(() => document.querySelector<HTMLElement>('.user-trigger')?.click());
    await tab.keyboard.press('Escape');
    await tab.waitForTimeout(150);
    assert.equal(await panels(tab), 1, `${look}: the menu closed, the panel under it stays`);
    await tab.keyboard.press('Escape');
    await tab.waitForURL((url) => !url.searchParams.has('task'), { timeout: 5000 });
    // the rows an island draws after the page: the focus waits for them, and gives up when the person goes on
    await tab.goto(`${origin}/?task=33&late`);
    await tab.evaluate(() => { document.querySelector<HTMLAnchorElement>('[data-panel-close]')?.setAttribute('href', '/?late'); });
    await tab.focus('#done');
    await tab.keyboard.press('Escape');
    await tab.waitForURL('**/?late');
    await tab.evaluate(() => { document.getElementById('rows')?.append((document.getElementById('late') as HTMLTemplateElement).content); });
    await tab.waitForFunction(() => document.activeElement?.id === 'row-33', undefined, { timeout: 4000 });
    await tab.setViewportSize({ width: 390, height: 300 });
    await tab.goto(`${origin}/?task=11&said`);
    await tab.waitForFunction(() => document.activeElement !== document.body, undefined, { timeout: 5000 });
    assert.equal(await tab.evaluate(() => (document.querySelector('.flash-success')?.getBoundingClientRect().top ?? -1) >= 0), true, `${look}: what the save said is on the screen`);
    await tab.close();
  });
});

test('a form\'s tabs are no side panel: its page opens at its top, with the focus nowhere', { skip: skipWithout(BROWSERS) }, async () => {
  await each(async (look, origin, browser) => {
    const tab = await browser.newPage({ viewport: { width: 390, height: 844 } });
    await tab.goto(`${origin}/?tabbed`);
    await tab.waitForLoadState('networkidle');
    await tab.evaluate(() => new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(done))));
    assert.deepEqual(await tab.evaluate(() => [window.scrollY, document.activeElement === document.body]), [0, true], look);
    await tab.close();
  });
});

test('nothing behind a panel is reached: on a phone nothing at all, on a desk not by Tab', { skip: skipWithout(BROWSERS) }, async () => {
  await each(async (look, origin, browser) => {
    for (const viewport of [{ width: 390, height: 844 }, { width: 1440, height: 900 }]) {
      const said = `${look} ${viewport.width}`;
      const tab = await browser.newPage({ viewport });
      await tab.goto(`${origin}/?task=22&unit`);          // a unit's panel lies over the page in both looks
      await tab.waitForFunction(() => document.activeElement?.hasAttribute('data-panel'), undefined, { timeout: 5000 });
      const behind = (): Promise<string> => tab.evaluate(() => {
        const at = document.activeElement;
        return at === null || at === document.body || at.closest('[data-panel]') ? '' : at.outerHTML.slice(0, 60);
      });
      for (const key of ['Tab', 'Shift+Tab']) {
        const seen = new Set<string>();
        for (let press = 0; press < 12; press += 1) {
          await tab.keyboard.press(key);
          assert.equal(await behind(), '', `${said}: ${key} ${press + 1} went behind the panel`);
          seen.add(await focused(tab));
        }
        assert.ok(seen.has('icon-button') && seen.has('done'), `${said}: ${key} goes through the panel: ${[...seen].join(' ')}`);
      }
      const covered = await tab.evaluate(() => document.getElementById('row-33')?.closest('[inert]') != null);
      assert.equal(covered, viewport.width === 390, `${said}: a covered list takes no focus and is not read out; a list beside the panel does`);
      if (viewport.width === 390) {                         // turned on its side the list stands beside the panel again
        await tab.setViewportSize({ width: 844, height: 390 });
        await tab.waitForFunction(() => document.querySelector('[inert]') === null, undefined, { timeout: 5000 });
        await tab.setViewportSize(viewport);
        await tab.waitForFunction(() => document.querySelector('[inert]') !== null, undefined, { timeout: 5000 });
      } else {                                              // the mouse picks another row
        await tab.click('#row-33');
        await tab.waitForURL('**task=33');
      }
      await tab.close();
    }
  });
});

test('every word the page says of a save, or of being signed out, is seen while a panel is open, at every width', { skip: skipWithout(BROWSERS) }, async () => {
  await each(async (look, origin, browser) => {
    const tab = await browser.newPage();
    for (const width of [390, 481, 640, 768, 1024, 1280, 1440, 1600]) {
      await tab.setViewportSize({ width, height: 900 });
      const closes: number[] = [];
      for (const query of ['task=22&unit', 'task=22&unit&said', 'task=22&said', 'said']) {        // over the page in both looks; a task's own panel; none
        const said = `${look} ${width} ?${query}`;
        await tab.goto(`${origin}/?${query}`);
        if (query.startsWith('task')) await tab.waitForFunction(() => document.activeElement?.hasAttribute('data-panel'), undefined, { timeout: 5000 });
        await tab.evaluate(() => {                          // as frontend/stale.ts shows it
          for (const line of document.querySelectorAll<HTMLElement>('#page-old, #page-old [data-old="signedout"]')) line.hidden = false;
        });
        assert.equal(await tab.locator('.flash:visible').count(), query.includes('said') ? 3 : 1, said);
        assert.deepEqual(await hiddenWords(tab), [], `${said}: words the panel lies over`);
        if (query.includes('unit')) closes.push(await tab.evaluate(() => document.querySelector('[data-panel-close]')?.getBoundingClientRect().top ?? -1));
      }
      assert.equal(closes[1], closes[0], `${look} ${width}: what a save says moves the panel's Close`);
    }
    await tab.close();
  });
});

test('closed, the phone\'s menu takes no focus; open, it has it', { skip: skipWithout(BROWSERS) }, async () => {
  await each(async (look, origin, browser) => {
    const tab = await browser.newPage({ viewport: { width: 390, height: 844 } });
    await tab.goto(`${origin}/`);
    const railed = (): Promise<boolean> => tab.evaluate(() => document.activeElement?.closest('.rail') != null);
    for (let press = 0; press < 6; press += 1) {
      await tab.keyboard.press('Tab');
      assert.equal(await railed(), false, `${look}: Tab ${press + 1} went to a link of the closed menu, off the screen`);
    }
    await tab.click('[data-nav-open]');
    assert.equal(await railed(), true, `${look}: the menu that opened has the focus`);
    await tab.keyboard.press('Escape');
    assert.equal(await tab.evaluate(() => document.activeElement?.hasAttribute('data-nav-open')), true, look);
    await tab.waitForFunction(() => getComputedStyle(document.querySelector('.rail') as Element).visibility === 'hidden');
    await tab.close();
  });
});

test('for a gloved thumb every control is 44 px each way, in both looks and all six themes, and no row grows', { skip: skipWithout(BROWSERS) }, async () => {
  await each(async (look, origin, browser) => {
    const heights: Record<string, number[]> = {};
    for (const touch of [true, false]) {
      const context = await browser.newContext({ viewport: { width: 390, height: 844 }, hasTouch: touch, isMobile: touch });
      const tab = await context.newPage();
      await tab.goto(`${origin}/?controls`);
      heights[String(touch)] = await tab.evaluate(() => [...document.querySelectorAll('#rows tbody tr')].map((row) => Math.round(row.getBoundingClientRect().height)));
      for (const theme of touch ? THEMES : []) {
        const small = await tab.evaluate((name) => {
          document.documentElement.dataset.theme = name;
          return [...document.querySelectorAll<HTMLElement>('.topbar button, main a[href], main button, main input, main select, main summary')]
            .filter((control) => control.getClientRects().length > 0 && !control.closest('[hidden], .in-a-sentence, .menu-panel'))
            .map((control) => {
              // a box to tick is as large as its words, where they are beside it
              const box = control.getBoundingClientRect();
              const words = control.closest('label.tick') ?? (control.id ? document.querySelector(`label[for="${control.id}"]`) : null);
              const all = words?.getBoundingClientRect();
              const { width, height } = all && all.top <= box.top && all.bottom >= box.bottom && all.left <= box.left ? all : box;
              return [control.textContent?.trim() || control.className || control.tagName, Math.round(width), Math.round(height)] as const;
            }).filter(([, width, height]) => width < 44 || height < 44);
        }, theme);
        assert.deepEqual(small, [], `${look} ${theme}`);
        // the page's own buttons keep the size they had: 48 px, and 56 for the first thing to do in the field
        assert.deepEqual(await tab.evaluate(() => ['save', 'record'].map((id) => Math.round(document.getElementById(id)?.getBoundingClientRect().height ?? 0) >= (id === 'record' ? 56 : 48))),
          [true, true], `${look} ${theme}: a button became smaller`);
      }
      assert.ok(await tab.evaluate(() => {              // Monitoring's Choose units: the box beside its unit's code, not above it
        const words = document.createRange();
        words.selectNodeContents((document.getElementById('unit-choice') as HTMLElement).lastChild as Text);
        const box = document.querySelector('#unit-choice input')?.getBoundingClientRect() as DOMRect;
        return words.getBoundingClientRect().top < box.bottom && words.getBoundingClientRect().left >= box.right;
      }), `${look}: a unit's box stands above its code`);
      assert.ok(await tab.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth), `${look}: nothing is wider than the phone`);
      await context.close();
    }
    assert.deepEqual(heights['true'], heights['false'], `${look}: the rows are as high as before`);
  });
});

test('a question of a save is read whole on a phone, above the box that answers it, and clear of the buttons', { skip: skipWithout(BROWSERS) }, async () => {
  await each(async (look, origin, browser) => {
    const tab = await browser.newPage({ viewport: { width: 390, height: 844 } });
    await tab.goto(`${origin}/?asked`);
    const drawn = await tab.evaluate(() => [...document.querySelectorAll('[data-question]')].map((field) => {
      const words = document.createRange();
      words.selectNodeContents(field.querySelector('.check') as Element);
      const said = field.querySelector('.errorlist')?.getBoundingClientRect() as DOMRect;
      return { cut: words.getBoundingClientRect().right > field.getBoundingClientRect().right + 1,
        above: said.bottom <= (field.querySelector('input')?.getBoundingClientRect().top ?? 0) };
    }));
    assert.deepEqual(drawn, [{ cut: false, above: true }, { cut: false, above: true }], look);
    const clear = await tab.evaluate(() => (document.querySelector('form:has([data-question]) button')?.getBoundingClientRect().top ?? 0)
      - ([...document.querySelectorAll('[data-question]')].at(-1)?.getBoundingClientRect().bottom ?? 0));
    assert.ok(clear >= 12, `${look}: ${clear} px between the last question and the buttons`);
    await tab.close();
  });
});

test('the number on an entry of the phone\'s bar can be read, in both looks and every theme', { skip: skipWithout(BROWSERS) }, async () => {
  const badge = '<span class="rail-badge';
  assert.deepEqual(mirrors('app_base.html', `<span class="ui-bottombar-label">{{ entry.label }}</span>{% if entry.badge.text %}${badge}`), []);
  await each(async (look, origin, browser) => {
    const tab = await browser.newPage({ viewport: { width: 390, height: 844 } });
    await tab.goto(`${origin}/?view=open`);
    await tab.evaluate((html) => document.querySelector('.ui-bottombar a')?.insertAdjacentHTML('beforeend', html), `${badge}">1</span>`);
    assert.equal(await tab.locator('.ui-bottombar .rail-badge:visible').count(), 1, look);
    for (const theme of THEMES) {
      await tab.evaluate((name) => { document.documentElement.dataset.theme = name; }, theme);
      assert.deepEqual(await lowContrast(tab, '.ui-bottombar .rail-badge'), [], `${look} ${theme}`);
    }
    await tab.close();
  });
});

test('of Clock in and Clock out only the one that can be done is on the page, in both looks', { skip: skipWithout(BROWSERS) }, async () => {
  // the two forms as the page writes them; the server hides the one that does not apply (hr/today.html, hr/today_next.html)
  const punches = (look: Look, clockedIn: boolean): string => {
    const text = readFileSync(resolve(look === 'next' ? 'templates/hr/today_next.html' : 'templates/hr/today.html'), 'utf8');
    const bar = /<div class="[^"]*(?:toolbar|ui-head-actions)[^"]*">/.exec(text)?.[0];
    const forms = [...text.matchAll(/<form method="post" action="\{% url 'hr:punch'\|mounted:request '(in|out)' %\}" \{% if (not )?open_punch %\}hidden\{% endif %\}>.*?<button type="submit" class="([^"]*)"/g)];
    assert.ok(bar && forms.length === 2, `${look}: the page has its two forms`);
    return `${bar}${forms.map(([, way, not, button]) => `<form method="post" action="/${way}/" ${clockedIn === !not ? 'hidden' : ''}><button type="submit" class="${button}">Clock ${way}</button></form>`).join('')}</div>`;
  };
  await each(async (look, origin, browser) => {
    const tab = await browser.newPage({ viewport: { width: 390, height: 844 } });
    await tab.goto(`${origin}/?view=open`);
    for (const clockedIn of [false, true]) {
      await tab.evaluate((html) => { (document.getElementById('rows') as HTMLElement).innerHTML = html; }, punches(look, clockedIn));
      assert.deepEqual(await tab.locator('#rows button:visible').allInnerTexts(), [clockedIn ? 'Clock out' : 'Clock in'], look);
    }
    await tab.close();
  });
});
