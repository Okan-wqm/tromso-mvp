// The rest of Production and Sensors in a real browser (Playwright on the machine's own Chrome or Edge): the Sensors lists
// (the shared list page), Sensors › Overview, Production › Overview, Production units (its table, and its drawer as the
// server draws it) and System › Water, the read pages, the admin and knowledge lists, the sign-in frame and the error pages
// (`read-*`, `admin-*`, `auth-*`, served on the style sheets of their own base template), each mounted as Django mounts it
// (`{% island %}`: its root, its props as a JSON block, the built module of static/islands) with the props the real views
// gave in the test run's database on THE test world (sensors/tests/test_pages_next.py and the Production tests keep them
// in .build/island-props as {island, props}, core/island_props.py: never a recording of a real database), on the
// product's style sheets in the new look and under the product's Content-Security-Policy. Run by `npm run test:pages`
// after the Django tests (CI's Django job); missing props or build fail it, never skip it. It holds, at 1440 and 390 px:
//   - the page drawn (a table, tiles or the empty state);
//   - nothing opens the classic dialog;
//   - a list in groups draws a table per group, a water page of several points a heading per point;
//   - no CSP violation, no critical or serious axe finding, every text at 4.5:1;
//   - nothing scrolls sideways.
// With SHOTS=<folder> it writes the screenshots.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { existsSync, mkdirSync, readdirSync, readFileSync } from 'node:fs';
import { createServer, type Server } from 'node:http';
import { extname, join, resolve } from 'node:path';

import { BROWSERS, browser as launch, skipWithout } from './browsers.js';
import { axeFindings, CSP, lowContrast, watchCsp } from './checks.js';
import { linksOf } from './sheets.js';

const ISLANDS = resolve('static/islands');
const PROPS = resolve('.build/island-props');
const TYPES: Record<string, string> = { '.css': 'text/css', '.js': 'text/javascript', '.woff2': 'font/woff2', '.png': 'image/png', '.svg': 'image/svg+xml' };
// the pages of this test: the props files their Django tests keep, by name
const PREFIXES = ['sensors-', 'production-', 'feeding-', 'harvest-', 'health-', 'dialog-', 'setup-', 'read-', 'admin-', 'auth-'];
const LANGUAGES = ['en', 'nb', 'tr'];
const everyLanguage = (names: string[], prefix: string) => names.flatMap((name) => LANGUAGES.map((language) => `${prefix}-${name}-${language}`));
// The keys each Django test keeps, by test: a test that ran keeps all of its keys (a renamed or lost page fails here,
// never passes silently); a test left out of a labels run keeps none.
const EXPECTED: Record<string, string[]> = {
  'sensors.tests.test_pages_next': ['bindings', 'channels', 'connections', 'credentials', 'dead-all', 'devices', 'events',
    'formats', 'home', 'live', 'rules'].map((name) => `sensors-${name}-en`)
    .concat(['sensors-devices-nb', 'sensors-devices-tr', 'sensors-live-nb', 'sensors-live-tr', 'sensors-bindings-channel-en']),
  'farm.tests.test_production_overview_next': ['en', 'nb', 'tr'].map((language) => `production-overview-${language}`),
  'farm.tests.test_production_units_next': ['en', 'nb', 'tr'].map((language) => `production-units-${language}`)
    .concat(['production-units-drawer-en']),
  'farm.tests.test_system_water_next': ['production-system-water-en'],
  'farm.tests.test_systems_next': ['production-systems-en'],
  // the dialogs drawn by core/dialogs.py in each app, and Opening balances as the shared list page (branch newlook-dialogs)
  'farm.tests.test_stock_dialogs_next': ['weighing', 'stock-input', 'opening', 'batch']
    .flatMap((name) => [`dialog-${name}-en`, `dialog-${name}-nb`]).concat(['setup-opening-balances-en', 'setup-opening-balances-nb']),
  'tasks.tests.test_dialogs_next': ['task-complete', 'task-cancel'].flatMap((name) => [`dialog-${name}-en`, `dialog-${name}-nb`]),
  'hr.tests.test_dialogs_next': ['leave-approve', 'leave-reject'].flatMap((name) => [`dialog-${name}-en`, `dialog-${name}-nb`]),
  'experiments.tests.test_dialogs_next': ['experiment-start', 'experiment-copy', 'experiment-sharing']
    .flatMap((name) => [`dialog-${name}-en`, `dialog-${name}-nb`]),
  'experiments.tests.test_amend': ['experiment-release', 'experiment-replace'].flatMap((name) => [`dialog-${name}-en`, `dialog-${name}-nb`]),
  'farm.tests.test_setup_lists_next': ['sites', 'storage', 'departments', 'equipment', 'tanks', 'sampling', 'species', 'feeds',
    'limits', 'freshness', 'medicines', 'handling', 'slaughter', 'suppliers', 'boards', 'cardtemplates', 'cardrules', 'phscales']
    .map((name) => `setup-${name}-en`)
    .concat(['setup-sites-nb', 'setup-sites-tr', 'setup-limits-nb', 'setup-limits-tr']),
  'farm.tests.test_water_page_next': ['production-water-latest-en', 'production-water-latest-nb', 'production-water-latest-tr',
    'production-water-history-en'],
  // Operations › Feeding (farm/feeding/pages.py)
  'farm.tests.test_feeding_pages_next': ['meal-board-en', 'meal-board-nb', 'meal-board-tr', 'records-en', 'records-days-en', 'protocols-en',
    'assignments-en', 'choose-en']
    .map((name) => `feeding-${name}`),
  // Operations › Harvest (farm/harvest/pages.py, lists.py) and Health (farm/health/pages.py, lists.py)
  'farm.tests.test_harvest_pages_next': ['harvested-en', 'harvested-nb', 'harvested-tr', 'harvested-batch-en', 'plan-en',
    'targets-en', 'growth-plan-en'].map((name) => `harvest-${name}`),
  // the farm's operation dialogs opened as pages (farm/dialogs.py)
  'farm.tests.test_farm_dialogs_next': ['feed', 'meal', 'feed-void', 'treat', 'last-day', 'treat-void', 'event-void', 'lice',
    'lice-void', 'harvest', 'transfer', 'stock-void'].map((name) => `dialog-${name}-en`).concat(['dialog-treat-nb', 'dialog-treat-tr']),
  'farm.tests.test_health_pages_next': ['treatments', 'events', 'lice'].flatMap((name) => ['en', 'nb', 'tr']
    .map((language) => `health-${name}-${language}`)),
  // the read pages, the admin and knowledge lists, the sign-in frame and the error pages (branch newlook-reads-admin)
  'core.tests_newlook_reads': everyLanguage(['document', 'entry', 'report', 'employee', 'team-employee', 'leave', 'team-leave',
    'experiment', 'experiment-data', 'experiment-team', 'alarm', 'text', 'settings'], 'read'),
  'core.tests_newlook_lists': everyLanguage(['roles', 'users', 'documents', 'entries', 'recipients', 'severity', 'deadbands',
    'alarms', 'snoozes', 'database', 'activity', 'table'], 'admin'),
  'core.tests_newlook_auth': everyLanguage(['login', 'reset', 'reset-done', 'reset-link', 'reset-dead-link', 'reset-complete',
    'change', 'change-done', '404-out', '403-in', '404-in'], 'auth').concat(['auth-500-en']),
};

/** an island's page ({island, props}), or a page the server draws in the new look ({html}: its <main>, scripts left out;
 * `base` the template whose style sheets it is served on, the console's by default: the sign-in frame's and the 500 page's
 * are their own) */
interface Kept { island?: string; props?: unknown; html?: string; base?: string }
interface Chunk { file: string; css?: string[]; imports?: string[]; name?: string; isEntry?: boolean }

function pages(): string[] {
  return existsSync(PROPS) ? readdirSync(PROPS).filter((name) => PREFIXES.some((prefix) => name.startsWith(prefix)) && name.endsWith('.json'))
    .map((name) => name.slice(0, -'.json'.length)).sort() : [];
}

function kept(key: string): Kept {
  return JSON.parse(readFileSync(join(PROPS, `${key}.json`), 'utf8')) as Kept;
}

function entry(name: string): { file: string; css: string[] } {
  const manifest = JSON.parse(readFileSync(join(ISLANDS, 'manifest.json'), 'utf8')) as Record<string, Chunk>;
  const found = Object.entries(manifest).find(([, chunk]) => chunk.isEntry && chunk.name === name);
  if (!found) throw new Error(`no island ${name} in static/islands: run npm run build`);
  const [key, chunk] = found;
  return { file: chunk.file, css: [...(chunk.css ?? []), ...(manifest[key]?.imports ?? []).flatMap((child) => manifest[child]?.css ?? [])] };
}

function html(key: string): string {
  const { island, props, html: main, base } = kept(key);
  const lang = key.split('-').at(-1) ?? 'en';
  if (main !== undefined) {
    return `<!doctype html><html lang="${lang}" data-theme="industry" data-ui="next"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>${key}</title>${linksOf(base ?? 'app_base.html')}</head>
<body>${main.replace(/<script[\s\S]*?<\/script>/g, '')}</body></html>`;
  }
  if (!island) throw new Error(`${key}: neither an island nor a page`);
  const { file, css } = entry(island);
  return `<!doctype html><html lang="${lang}" data-theme="industry" data-ui="next"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>${key}</title>${linksOf('app_base.html')}${css.map((sheet) => `<link rel="stylesheet" href="/islands/${sheet}">`).join('')}</head>
<body><main class="content" id="content" data-measure="fluid"><div class="page-head ui-head"><div class="page-title"><h1>${key}</h1></div></div>
<div class="ui-island" data-island="${island}" data-props="island-${island}-1"></div>
<script id="island-${island}-1" type="application/json">${JSON.stringify(props).replaceAll('<', '\\u003C')}</script>
<script type="module" src="/islands/${file}"></script></main></body></html>`;
}

function serve(): Promise<Server> {
  const server = createServer((request, response) => {
    const url = new URL(request.url ?? '/', 'http://localhost');
    const headers = { 'Content-Security-Policy': CSP };
    const asked = /^\/page\/([\w-]+)$/.exec(url.pathname)?.[1];
    let file = '';
    if (url.pathname.startsWith('/css/') || url.pathname.startsWith('/fonts/') || url.pathname.startsWith('/img/')) file = resolve('static', `.${url.pathname}`);
    else if (url.pathname.startsWith('/islands/')) file = join(ISLANDS, url.pathname.slice('/islands/'.length));
    else if (url.pathname === '/axe.js') file = resolve('node_modules/axe-core/axe.min.js');
    if (asked && pages().includes(asked)) {
      response.writeHead(200, { ...headers, 'Content-Type': 'text/html; charset=utf-8' });
      response.end(html(asked));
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

test('the rest of Production and Sensors in a browser', { skip: skipWithout(BROWSERS) }, async (t) => {
  assert.ok(existsSync(join(ISLANDS, 'manifest.json')), 'static/islands has no build: run npm run build');
  const keys = pages();
  assert.ok(keys.some((key) => key.startsWith('sensors-')), 'no Sensors props: sensors.tests.test_pages_next writes them');
  for (const [source, wanted] of Object.entries(EXPECTED)) {
    if (wanted.some((key) => keys.includes(key))) {
      assert.deepEqual(wanted.filter((key) => !keys.includes(key)), [], `${source} kept only part of its pages`);
    }
  }
  assert.deepEqual(keys.filter((key) => !Object.values(EXPECTED).flat().includes(key)), [], 'a page no test is known to keep');
  const server = await serve();
  const address = server.address();
  const origin = `http://127.0.0.1:${typeof address === 'object' && address ? address.port : 0}`;
  const browser = await launch();
  try {
    for (const key of keys) {
      const { island } = kept(key);
      const drawn = island ? `[data-island="${island}"][data-mounted] :is(table, .ui-tiles, .ui-empty, .ui-plate, .ui-list-cards, form)` : 'main :is(.ui-sheet, .ui-plate, table, .empty, .ui-empty)';
      for (const width of [1440, 390]) {
        await t.test(`${key} at ${width} px: drawn, no dialog link, no CSP violation, no serious axe finding, 4.5:1, no sideways scroll`, async () => {
          const tab = await browser.newPage({ viewport: { width, height: 900 } });
          const violations = await watchCsp(tab);
          await tab.goto(`${origin}/page/${key}`);
          await tab.waitForSelector(drawn);
          // an island's page opens no classic dialog; a page the server draws keeps the dialogs of forms not redrawn yet
          if (island) assert.equal(await tab.locator('[data-modal]').count(), 0, 'nothing opens the classic dialog');
          // a list in groups (Live values) is a table per group; a water page of several points a heading per point
          const given = (kept(key).props ?? {}) as { groups?: unknown[] | null; places?: unknown[]; timeline?: { lanes: unknown[] } | null };
          if (given.timeline) assert.equal(await tab.locator('.ui-timeline-track').count(), given.timeline.lanes.length, 'a lane per place');
          if (island === 'list-page' && given.groups?.length) assert.equal(await tab.locator('main table').count(), given.groups.length, 'a table per group');
          if (island === 'water') assert.equal(await tab.locator('.ui-plates-head').count(), (given.places?.length ?? 0) > 1 ? given.places?.length : 0, 'a heading per point');
          assert.deepEqual(violations, [], 'CSP violations');
          assert.deepEqual(await lowContrast(tab), [], 'text under 4.5:1');
          assert.deepEqual(await axeFindings(tab, origin), [], 'axe');
          assert.deepEqual(violations, [], 'CSP violations after axe');
          assert.ok(await tab.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1), 'no sideways scroll');
          if (process.env.SHOTS) {
            mkdirSync(process.env.SHOTS, { recursive: true });
            await tab.screenshot({ path: join(process.env.SHOTS, `${key}-${width}.png`), fullPage: true });
          }
          await tab.close();
        });
      }
    }
  } finally {
    await browser.close();
    server.close();
  }
});
