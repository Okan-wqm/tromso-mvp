// A list that asks for itself again (templates/crud/_followed.html, core/followed.py: Alarms, Live sensor values) in a real browser
// (Playwright on the machine's own Chrome or Edge; skipped where there is none), in both looks: the classic table and the
// list page's island, under the product's Content-Security-Policy:
//   - an answer puts the new row in place and nothing the person has: what is typed or chosen and not sent, the focus, an
//     open dialog or disclosure, the table's own scroll, a row that did not change;
//   - an answer that does not come is said above the list wherever it is scrolled to, and aloud; so is the next that does;
//   - a new critical alarm is said aloud, once; what was there, a warning and a round that brings nothing are not;
//   - on a phone the filters behind their button (core/folded.py) stay as the person left them, open or closed;
//   - a press that comes just after the rows moved is not taken (it was aimed at another alarm); a key's is.
// Test code only.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { existsSync, readFileSync } from 'node:fs';
import { createServer, type Server } from 'node:http';
import { extname, join, resolve } from 'node:path';
import type { Page } from 'playwright-core';

import { BROWSERS, browser as launch, skipWithout } from './browsers.js';
import { CSP } from './csp.js';
import { islandPage, watchCsp } from './island-page.js';

const LOOKS = ['classic', 'next'] as const;
type Look = typeof LOOKS[number];
const FILTERS = { classic: '.ui-filters', next: '.ui-filters-button' };     // the button of the filters on a phone
const TYPES: Record<string, string> = { '.css': 'text/css', '.js': 'text/javascript', '.woff2': 'font/woff2' };
interface Alarm { pk: number; severity: 'critical' | 'warning'; what: string; notified: number }

// The farm behind the stub: its alarms (the newest first), and whether it answers.
let alarms: Alarm[] = [];
let how: 'ok' | 'down' = 'ok';
let round = 0;

/** A template's markup with its English words in it; `parts` are what its {% include %} and its variables stand for. */
function drawn(template: string, parts: Record<string, string>): string {
  return readFileSync(resolve('templates', template), 'utf8').replace(/{% comment %}[^]*?{% endcomment %}/g, '')
    .replace(/{% trans "([^"]*)" %}/g, '$1').replace(/{% asset '([^']*)' %}/g, '/$1')
    .replace(/{{ ([\w.]+) }}|{% include ([\w.]+) %}/g, (_all, name: string, include: string) => parts[name ?? include] ?? '')
    .replace(/{%[^%]*%}/g, '');
}

/** The parts both looks have: from when the list is, the worker's disclosure, the open criticals. */
const head = (polled: boolean): string => `<p data-key="as-of" id="as-of" data-as-of="04:07">The alarms as they were at round ${round}.</p>
<div class="followed-part" data-key="worker"><details class="ui-explain"><summary>The alarm worker</summary>
<dl class="facts" data-poll-rows><div data-key="pass"><dt>Last pass at</dt><dd>round ${round}</dd></div></dl></details></div>
<div hidden data-key="criticals"><ul data-poll-rows>${alarms.filter((each) => each.severity === 'critical')
    .map((each) => `<li data-key="${each.pk}"${polled ? ` data-say>New critical alarm: ${each.what}` : '>'}</li>`).join('')}</ul></div>`;

function classic(polled: boolean): string {
  const form = '<form class="filters" method="get"><details class="ui-filters"><summary class="ui-btn">Filters</summary></details><select name="state" id="f-state"><option value="open">Open</option><option value="all">All</option></select></form>';
  return `${head(polled)}<div class="followed-part" data-key="filter" data-poll-keep>${polled ? '' : form}</div>
<div class="table-wrap" data-key="list"><table class="data-table"><thead><tr><th>What</th><th>Notified</th><th>Acknowledged</th></tr></thead><tbody data-poll-rows>${alarms
    .map((each) => `<tr data-key="${each.pk}"><td><a id="alarm-${each.pk}" href="/alarms/${each.pk}/">${each.what}</a></td><td>${each.notified} notifications</td>
<td><form method="post" action="/alarms/${each.pk}/acknowledge/"><input type="hidden" name="csrfmiddlewaretoken" value="token-${round}"><button type="submit" class="ui-btn" id="acknowledge-${each.pk}">Acknowledge</button></form></td></tr>`).join('')}</tbody></table></div>`;
}

const props = () => ({
  csrfToken: `token-${round}`, tabs: null, notices: [], lines: [], pager: null,
  toolbar: { label: 'Alarms', search: { name: 'q', value: '', label: 'Search', placeholder: '' }, keep: [], submit: 'Apply', fold: { label: 'Filters', rest: null, chips: [], clear: null, takeOff: 'Take off', covered: '' },
    filters: [{ name: 'state', label: 'Show', value: 'open', often: true, options: [{ value: 'open', label: 'Open' }, { value: 'all', label: 'All' }] }] },
  table: { label: 'Alarms', actionsLabel: 'Actions', moreLabel: 'More', columns: [{ key: 'what', label: 'What' }, { key: 'notified', label: 'Notified' }],
    rows: alarms.map((each) => ({ key: String(each.pk), status: each.severity,
      cells: { what: { text: each.what, href: `/alarms/${each.pk}/` }, notified: { text: `${each.notified} notifications` } },
      actions: [{ kind: 'post', href: `/alarms/${each.pk}/acknowledge/`, label: 'Acknowledge', icon: 'check-circle', labelled: true }] })) },
  empty: { title: 'No alarm is open.', text: null, link: null, add: null },
});

function next(polled: boolean, island = ''): string {
  return `${head(polled)}<div class="followed-part" data-key="list" data-poll-keep>${island}</div>${polled
    ? `<div hidden data-key="props"><script id="island-listpage-answer" type="application/json">${JSON.stringify(props())}</script></div>` : ''}`;
}

/** The page as the server draws it: the real templates/crud/_followed.html around the list, and a dialog of the page. */
function page(look: Look): string {
  const whole = islandPage('listpage', props(), 'industry', 'en', 'Alarms');
  const [, island] = /(<div class="ui-island"[^]*?<\/script>)\n<script type="module"/.exec(whole) ?? [];
  assert.ok(island, 'the island of island-page.ts');
  const old = '<div class="flash-list" id="page-old" hidden data-stale="Not updated since %s" data-gone="Signed out, or no longer available"></div>';
  const list = drawn('crud/_followed.html', { 'follow.url': `/part/${look}`, 'follow.seconds': '0.4',
    'follow.template': look === 'classic' ? classic(false) : next(false, island) });
  const page = whole.replace(island, `${old}${list}`).replace('<dialog id="modal"', '<dialog id="mine"><input id="typed"></dialog><dialog id="modal"')
    .replace('</main>', '<script type="module" src="/js/poll.js"></script></main>');
  return look === 'next' ? page
    : page.replace(' data-ui="next"', '').replace(/<script type="module" src="\/gallery[^>]*><\/script>/, '');
}

const acknowledged: string[] = [];
function serve(): Promise<Server> {
  const server = createServer((request, response) => {
    const { pathname } = new URL(request.url ?? '/', 'http://localhost');
    const say = (status: number, body: string | Buffer = '', type = 'text/html; charset=utf-8') => {
      response.writeHead(status, { 'Content-Type': type, 'Content-Security-Policy': CSP, Connection: 'close' }).end(body);
    };
    const [, kind, look] = pathname.split('/');
    if (kind === 'page') say(200, page(look as Look));
    else if (kind === 'part') {
      if (how === 'down') { say(503); return; }
      round += 1;
      say(200, look === 'classic' ? classic(true) : next(true));
    } else if (kind === 'alarms') {
      acknowledged.push(pathname);
      say(204);
    } else {
      const file = kind === 'js' ? join(resolve('.build/test'), pathname.slice(3))
        : kind === 'gallery' ? join(resolve('.build'), pathname) : resolve('static', `.${pathname}`);
      if (existsSync(file) && extname(file) in TYPES) say(200, readFileSync(file), TYPES[extname(file)]);
      else say(404);
    }
  });
  return new Promise((done) => server.listen(0, '127.0.0.1', () => done(server)));
}

const T1: Alarm = { pk: 1, severity: 'critical', what: 'T-01 oxygen 5.1 mg/L', notified: 1 };
const T2: Alarm = { pk: 2, severity: 'warning', what: 'T-02 pH 6.4', notified: 1 };
const T3: Alarm = { pk: 3, severity: 'critical', what: 'T-03 oxygen 4.0 mg/L', notified: 1 };
const T4: Alarm = { pk: 4, severity: 'warning', what: 'T-04 pH 6.3', notified: 1 };
const row = (alarm: Alarm) => `tr:has-text("${alarm.what}")`;
const said = (tab: Page) => tab.evaluate(() => (window as unknown as { said: string[] }).said);
/** The next answer after now is in place. */
const answered = async (tab: Page) => {
  await tab.waitForFunction((after) => Number(/round (\d+)/.exec(document.getElementById('as-of')?.textContent ?? '')?.[1]) > after, round, { timeout: 8000 });
};
const note = (tab: Page) => tab.evaluate(() => {
  const { content } = getComputedStyle(document.querySelector('.followed') as Element, '::before');
  return content === 'none' ? '' : content.replace(/^"|"$/g, '');
});

test('a list that asks for itself again', { skip: skipWithout(BROWSERS) }, async (t) => {
  const server = await serve();
  const address = server.address();
  const origin = `http://127.0.0.1:${typeof address === 'object' && address ? address.port : 0}`;
  const browser = await launch();
  const check = (name: string, body: (tab: Page, look: Look) => Promise<void>, width = 1280) => t.test(name, async (each) => {
    for (const look of LOOKS) {
      await each.test(look, async () => {
        how = 'ok';
        alarms = [{ ...T2 }, { ...T1 }];
        acknowledged.length = 0;
        const tab = await browser.newPage({ viewport: { width, height: 700 } });
        const violations = await watchCsp(tab);
        await tab.addInitScript(() => {
          const kept: string[] = [];
          Object.assign(window, { said: kept });
          document.addEventListener('DOMContentLoaded', () => {
            const region = document.querySelector('.followed-said') as Element;
            new MutationObserver(() => { kept.push(region.textContent ?? ''); }).observe(region, { childList: true, characterData: true, subtree: true });
          });
        });
        try {
          await tab.goto(`${origin}/page/${look}`);
          await tab.waitForSelector(row(T1), { timeout: 8000 });
          await body(tab, look);
          assert.deepEqual(violations, []);
        } finally {
          await tab.close();
        }
      });
    }
  });
  try {
    await check('an answer brings its rows and takes nothing of the person', async (tab, look) => {
      await tab.selectOption('select[name="state"]', 'all');                        // chosen, not sent
      if (look === 'next') await tab.fill('input[name="q"]', 'T-0');
      await tab.click('.ui-explain summary');
      await tab.evaluate((text) => {                                                // T-01's row as an object of the page
        const mine = [...document.querySelectorAll('tbody tr')].find((each) => each.textContent?.includes(text));
        Object.assign(window, { mine });
        mine?.querySelector('button')?.focus();
        (document.getElementById('mine') as HTMLDialogElement).show();
      }, T1.what);
      alarms = [{ ...T3 }, { ...T2, notified: 2 }, { ...T1 }];
      await tab.waitForSelector(row(T3), { timeout: 8000 });
      await tab.waitForSelector(`${row(T2)}:has-text("2 notifications")`);
      assert.deepEqual(await tab.locator('tbody tr a').allInnerTexts(), [T3.what, T2.what, T1.what]);
      assert.equal(await tab.inputValue('select[name="state"]'), 'all');
      if (look === 'next') assert.equal(await tab.inputValue('input[name="q"]'), 'T-0');
      assert.equal(await tab.locator('details[open] dd').innerText(), await tab.locator('#as-of').innerText().then((text) => text.replace(/.*(round \d+)\./, '$1')),
        'the disclosure is open still, its figures the answer’s');
      assert.ok(await tab.evaluate((text) => {
        const mine = (window as unknown as { mine: HTMLElement }).mine;
        return mine.isConnected && mine.textContent?.includes(text);
      }, T1.what), 'a row that did not change is the same row');
      assert.equal(await tab.evaluate(() => (window as unknown as { mine: HTMLElement }).mine.querySelector<HTMLInputElement>('input[name="csrfmiddlewaretoken"]')?.value),
        await tab.locator('#as-of').innerText().then((text) => `token-${/\d+/.exec(text)?.[0]}`), 'with the token of the answer');
      // the focus: of the dialog's box while it is open; of a row's button, whose row an answer changes
      await tab.fill('#typed', 'half a sentence');
      await answered(tab);
      assert.deepEqual(await tab.evaluate(() => [document.activeElement?.id, (document.getElementById('typed') as HTMLInputElement).value,
        (document.getElementById('mine') as HTMLDialogElement).open]), ['typed', 'half a sentence', true]);
      await tab.evaluate(() => { (document.getElementById('mine') as HTMLDialogElement).close(); });
      await tab.locator(`${row(T2)} button`).focus();
      alarms = [{ ...T4 }, { ...T3 }, { ...T2, notified: 3 }, { ...T1 }];
      await tab.waitForSelector(`${row(T2)}:has-text("3 notifications")`, { timeout: 8000 });
      assert.ok(await tab.evaluate((text) => document.activeElement?.closest('tr')?.textContent?.includes(text), T2.what), 'the focus is on its alarm still');
    });

    await check('the table keeps its own scroll on a phone', async (tab, look) => {
      if (look === 'next') return;                                                  // (a card a row: nothing to scroll)
      await tab.evaluate(() => { (document.querySelector('.table-wrap') as HTMLElement).style.maxWidth = '120px'; });
      await tab.evaluate(() => { (document.querySelector('.table-wrap') as HTMLElement).scrollLeft = 60; });
      alarms = [{ ...T3 }, { ...T2 }, { ...T1 }];
      await tab.waitForSelector(row(T3), { timeout: 8000 });
      assert.equal(await tab.evaluate(() => (document.querySelector('.table-wrap') as HTMLElement).scrollLeft), 60);
    }, 390);

    await check('an answer that does not come is said, in sight and aloud, and so is the next that does', async (tab) => {
      await answered(tab);
      assert.equal(await note(tab), '');
      how = 'down';
      await tab.waitForSelector('.followed[data-poll-state="stale"]', { state: 'attached', timeout: 8000 });
      assert.equal(await note(tab), 'Not updated since 04:07', 'on the clock the list says its moment on');
      await tab.evaluate(() => { (document.querySelector('main') as HTMLElement).style.minHeight = '3000px'; window.scrollTo(0, 1500); });
      const top = await tab.evaluate(() => {
        const list = document.querySelector('.followed') as HTMLElement;
        const style = getComputedStyle(list, '::before');
        return [style.position, list.parentElement?.getBoundingClientRect().bottom ?? 0];
      });
      assert.equal(top[0], 'sticky');
      assert.ok(Number(top[1]) > 700, 'and what it sticks to reaches below the screen');
      assert.deepEqual(await said(tab), ['Not updated since 04:07']);
      how = 'ok';
      await tab.waitForSelector('.followed[data-poll-state="live"]', { state: 'attached', timeout: 12000 });
      assert.equal(await note(tab), '');
      await tab.waitForFunction(() => (window as unknown as { said: string[] }).said.length === 2, undefined, { timeout: 8000 });
      assert.equal((await said(tab))[1], 'Updated again.');
    });

    await check('a new critical alarm is said once; what was there, a warning and a round are not', async (tab) => {
      await answered(tab);
      await answered(tab);
      assert.deepEqual(await said(tab), []);
      alarms = [{ ...T4 }, { ...T2 }, { ...T1 }];                                      // a warning
      await tab.waitForSelector(row(T4), { timeout: 8000 });
      assert.deepEqual(await said(tab), []);
      alarms = [{ ...T3 }, { ...T4 }, { ...T2 }, { ...T1 }];
      await tab.waitForSelector(row(T3), { timeout: 8000 });
      await answered(tab);
      await answered(tab);
      assert.deepEqual(await said(tab), [`New critical alarm: ${T3.what}`]);
    });

    await check('a press just after the rows moved is not taken, a key and a later press are', async (tab) => {
      await answered(tab);
      await tab.evaluate((text) => {
        const press = (detail: number) => [...document.querySelectorAll('tbody tr')].find((each) => each.textContent?.includes(text))
          ?.querySelector('button')?.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true, detail }));
        const kept: string[] = [];
        Object.assign(window, { taken: kept, press });
        document.addEventListener('submit', (event) => { event.preventDefault(); kept.push((event.target as HTMLFormElement).getAttribute('action') ?? ''); });
        (document.querySelector('.followed') as Element).addEventListener('poll:merged', () => {
          const rows = document.querySelectorAll('tbody tr').length;
          window.setTimeout(() => { if (rows === 3 && !kept.includes('looked')) { kept.push('looked'); press(1); kept.push('pressed'); press(0); } }, 0);
        });
      }, T2.what);
      const taken = () => tab.evaluate(() => (window as unknown as { taken: string[] }).taken);
      await tab.evaluate(() => { (window as unknown as { press: (detail: number) => void }).press(1); });
      assert.deepEqual(await taken(), ['/alarms/2/acknowledge/'], 'nothing has moved: taken');
      alarms = [{ ...T3 }, { ...T2 }, { ...T1 }];
      await tab.waitForFunction(() => (window as unknown as { taken: string[] }).taken.includes('pressed'), undefined, { timeout: 8000 });
      assert.deepEqual(await taken(), ['/alarms/2/acknowledge/', 'looked', 'pressed', '/alarms/2/acknowledge/'], 'the finger’s is not, the key’s is');
      await tab.waitForTimeout(600);
      await tab.evaluate(() => { (window as unknown as { press: (detail: number) => void }).press(1); });
      assert.equal((await taken()).length, 5, 'half a second later it is');
    });
  } finally {
    await browser.close();
    server.close();
  }
});

test('on a phone the filters stay open or closed, as the person left them, while the list asks again', { skip: skipWithout(BROWSERS) }, async () => {
  const browser = await launch();
  const server = await serve();
  const address = server.address();
  const origin = `http://127.0.0.1:${typeof address === 'object' && address ? address.port : 0}`;
  how = 'ok';
  try {
    for (const look of LOOKS) {
      alarms = [T2];
      const tab = await browser.newPage({ viewport: { width: 390, height: 844 } });
      await tab.goto(`${origin}/page/${look}`);
      await tab.waitForSelector(FILTERS[look]);
      const filter = tab.locator('select[name="state"]');
      assert.equal(await filter.isVisible(), false, `${look}: closed`);
      await tab.locator(`${FILTERS[look]} summary`).click();
      await tab.selectOption('select[name="state"]', 'all');
      alarms = [T1, T2];
      await answered(tab);
      await tab.waitForSelector(row(T1));
      assert.ok(await filter.isVisible(), `${look}: still open`);
      assert.equal(await filter.inputValue(), 'all', `${look}: still chosen`);
      await tab.waitForTimeout(600);      // past the moment in which a press is taken for one at what stood there
      await tab.locator(`${FILTERS[look]} summary`).click();
      alarms = [T3, T1, T2];
      await answered(tab);
      await tab.waitForSelector(row(T3));
      assert.equal(await filter.isVisible(), false, `${look}: still closed`);
      await tab.close();
    }
  } finally {
    await browser.close();
    server.close();
  }
});
