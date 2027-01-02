// The rest of Production and Sensors in a real browser (Playwright on the machine's own Chrome or Edge): the Sensors lists
// (the shared list page), Sensors › Sensors overview, Production › Overview, Production units (its table, and its drawer as the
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
//   - nothing scrolls sideways;
//   - a page's finished charts (core/chartprops.py: the growth plan's, a batch plan's, a feeding table's curves) each
//     drawn: a chart with values a canvas named by its accessible name, a chart without one its words instead (never
//     an empty frame), its keys there; a page kept in the classic look (`look: 'classic'`) drawn in the classic frame.
// The feed plan's table besides, in both looks, in the real shell on an office screen of 1280 px: all of it in sight, what to
// order and the status too. And the other lists that have more to say than such a screen has room for (`wide-*`, kept by
// core/tests_wide_tables.py with the columns a person decides on), with the menu open and closed.
// With SHOTS=<folder> it writes the screenshots.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { existsSync, mkdirSync, readdirSync, readFileSync } from 'node:fs';
import { createServer, type Server } from 'node:http';
import { extname, join, resolve } from 'node:path';

import { BROWSERS, browser as launch, skipWithout } from './browsers.js';
import { axeFindings, CSP, cutByCards, lowContrast, watchCsp } from './checks.js';
import { linksOf } from './sheets.js';
import { each } from './shell.js';

const ISLANDS = resolve('static/islands');
const PROPS = resolve('.build/island-props');
const TYPES: Record<string, string> = { '.css': 'text/css', '.js': 'text/javascript', '.woff2': 'font/woff2', '.png': 'image/png', '.svg': 'image/svg+xml' };
// the pages of this test: the props files their Django tests keep, by name
const PREFIXES = ['sensors-', 'production-', 'feeding-', 'harvest-', 'health-', 'dialog-', 'setup-', 'read-', 'admin-', 'auth-', 'store-',
  'messaging-', 'reports-'];
const LANGUAGES = ['en', 'nb', 'tr'];
/** the lists held on an office screen only (the test below), each in both looks: `sight`, the headers that must stand in sight */
const WIDE = ['overview', 'meal-board', 'units', 'feedings', 'harvested', 'harvest-plan', 'targets', 'treatments', 'tanks', 'tasks', 'equipment',
  'systems', 'questions', 'users', 'severity'];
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
  // the store's, Messages', Regulatory reports' and Sensors' dialogs and pages (branch newlook-store-messages)
  'inventory.tests.test_dialogs_next': ['store-receive', 'store-issue', 'store-void'].flatMap((name) => [`dialog-${name}-en`, `dialog-${name}-nb`])
    .concat(['store-write-off', 'store-return', 'store-transfer'].map((name) => `dialog-${name}-en`))
    .concat(everyLanguage(['item', 'lot'], 'store')),
  'messaging.tests.test_dialogs_next': ['message-start', 'message-channel', 'channel-leave', 'message-delete']
    .flatMap((name) => [`dialog-${name}-en`, `dialog-${name}-nb`]).concat(everyLanguage(['members'], 'messaging')),
  'reports.tests.test_pages_next': ['report-close', 'duty-done'].flatMap((name) => [`dialog-${name}-en`, `dialog-${name}-nb`])
    .concat(everyLanguage(['outside-duties'], 'reports')),
  'sensors.tests.test_dialogs_next': ['dialog-device-move-en', 'dialog-device-move-nb']
    .concat(everyLanguage(['credential-secret'], 'sensors')),
  'farm.tests.test_setup_lists_next': ['sites', 'storage', 'departments', 'equipment', 'tanks', 'sampling', 'species', 'lice', 'feeds',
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
  'farm.tests.test_farm_dialogs_next': ['feed', 'meal', 'meal-stand-in', 'feed-void', 'treat', 'last-day', 'treat-void', 'event-void', 'lice',
    'lice-void', 'harvest', 'transfer', 'stock-void'].map((name) => `dialog-${name}-en`).concat(['dialog-treat-nb', 'dialog-treat-tr']),
  'farm.tests.test_health_pages_next': ['treatments', 'events', 'lice'].flatMap((name) => ['en', 'nb', 'tr']
    .map((language) => `health-${name}-${language}`)),
  // Operations › Feeding › Feed plan (inventory/feed_plan_page.py): the list page in three languages, its charts, a feed at
  // a site
  'inventory.tests.test_feed_plan': ['feeding-feed-plan-en', 'feeding-feed-plan-nb', 'feeding-feed-plan-tr',
    'feeding-feed-plan-charts-en', 'feeding-feed-plan-line-en'].concat(everyLanguage(['feed-plan-wide', 'feed-plan-classic'], 'feeding')),
  // the growth plan drawn, a batch's plan, a feeding table's curves (farm/harvest/plan_charts.py, batch_plan.py,
  // farm/feeding/curves.py)
  'farm.tests.test_plan_charts': ['growth-plan-charts-en', 'growth-plan-charts-nb', 'growth-plan-charts-tr',
    'growth-plan-classic-en', 'growth-plan-stopped-en', 'batch-plan-en', 'batch-plan-nb', 'batch-plan-tr',
    'batch-plan-classic-en', 'batch-plan-empty-en', 'targets-filtered-en'].map((name) => `harvest-${name}`)
    .concat(['feeding-protocol-curves-en']),
  // the read pages, the admin and knowledge lists, the sign-in frame and the error pages (branch newlook-reads-admin)
  // a report of every way its figures are drawn (core/tests_newlook_reads.py REPORTS), each by its kind, never by its id
  'core.tests_newlook_reads': everyLanguage(['document', 'entry', 'report-sea-lice', 'report-smolt', 'report-biomass',
    'report-biomass-filed', 'report-land-stock', 'report-slaughter-planned', 'report-site-in-use', 'report-welfare',
    'employee', 'team-employee', 'leave', 'team-leave', 'experiment', 'experiment-data', 'experiment-team', 'alarm', 'text',
    'settings'], 'read'),
  'core.tests_newlook_lists': everyLanguage(['roles', 'users', 'documents', 'entries', 'recipients', 'severity', 'deadbands',
    'alarms', 'snoozes', 'database', 'activity', 'table'], 'admin'),
  'core.tests_newlook_auth': everyLanguage(['login', 'reset', 'reset-done', 'reset-link', 'reset-dead-link', 'reset-complete',
    'change', 'change-done', '404-out', '403-in', '404-in'], 'auth').concat(['auth-500-en']),
};

/** an island's page ({island, props}), or a page the server draws in its `look`, the new one by default ({html}: its <main>, scripts left out;
 * `base` the template whose style sheets it is served on, the console's by default: the sign-in frame's and the 500 page's
 * are their own) */
interface Kept { island?: string; props?: unknown; html?: string; look?: 'classic'; base?: string; sight?: string[] }
interface Chart { label: string; empty: string; keys: unknown[]; axis: { kind: string }; series: { values: (number | null)[] }[] }
interface ChartsProps { charts: Chart[] }

/** The finished charts a kept page draws: a list page's, the charts island's own, or a record page's panels'. */
function chartsOf(kept: Kept): Chart[] {
  const props = (kept.props ?? {}) as { charts?: ChartsProps | null; panels?: { blocks: ({ kind: string } & Partial<ChartsProps>)[] }[] };
  if (kept.island === 'charts') return (kept.props as ChartsProps).charts;
  if (props.charts) return props.charts.charts;
  return (props.panels ?? []).flatMap((panel) => panel.blocks.flatMap((block) => (block.kind === 'charts' ? block.charts ?? [] : [])));
}
interface Chunk { file: string; css?: string[]; imports?: string[]; name?: string; isEntry?: boolean }

function pages(prefixes = PREFIXES): string[] {
  return existsSync(PROPS) ? readdirSync(PROPS).filter((name) => prefixes.some((prefix) => name.startsWith(prefix)) && name.endsWith('.json'))
    .map((name) => name.slice(0, -'.json'.length)).sort() : [];
}

function kept(key: string): Kept {
  return JSON.parse(readFileSync(join(PROPS, `${key}.json`), 'utf8')) as Kept;
}

function entry(name: string): { file: string; css: string[] } {
  const manifest = JSON.parse(readFileSync(join(ISLANDS, 'manifest.json'), 'utf8')) as Record<string, Chunk>;
  const found = Object.entries(manifest).find(([, chunk]) => chunk.isEntry && chunk.name === name);
  if (!found) throw new Error(`no island ${name} in static/islands: run npm run build`);
  const [, chunk] = found;
  // every stylesheet of the chunks it imports, at any depth, as `{% island %}` links them (core/templatetags/assets.py
  // `_imports`: uPlot's is two chunks deep under the charts island)
  const css = [...(chunk.css ?? [])];
  const seen = new Set<string>();
  const walk = (keys: string[] = []) => {
    for (const child of keys) {
      if (seen.has(child)) continue;
      seen.add(child);
      css.push(...(manifest[child]?.css ?? []));
      walk(manifest[child]?.imports);
    }
  };
  walk(chunk.imports);
  return { file: chunk.file, css };
}

function html(key: string): string {
  const { island, props, html: main, look, base } = kept(key);
  const lang = key.split('-').at(-1) ?? 'en';
  const ui = look === 'classic' ? '' : ' data-ui="next"';
  if (main !== undefined) {
    return `<!doctype html><html lang="${lang}" data-theme="industry"${ui}><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>${key}</title>${linksOf(base ?? 'app_base.html')}</head>
<body>${main.replace(/<script[\s\S]*?<\/script>/g, '')}</body></html>`;
  }
  if (!island) throw new Error(`${key}: neither an island nor a page`);
  const { file, css } = entry(island);
  return `<!doctype html><html lang="${lang}" data-theme="industry"${ui}><head><meta charset="utf-8">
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
    if (asked && pages([...PREFIXES, 'wide-']).includes(asked)) {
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
  // the one list of the test modules that keep pages (a run with labels runs them, CI checks it against the modules that
  // kept pages): every test this one reads is in it, for this test
  const producers = JSON.parse(readFileSync(resolve('frontend/test/page-producers.json'), 'utf8')) as { producers: Record<string, string[]> };
  assert.deepEqual([...Object.keys(EXPECTED), 'core.tests_wide_tables'].filter((source) => !(producers.producers[source] ?? []).includes('prodrest.pages.ts')), [],
    'a test this one reads pages of is not in frontend/test/page-producers.json for prodrest.pages.ts');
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
          // a list in groups (Live sensor values) is a table per group; a water page of several points a heading per point
          const given = (kept(key).props ?? {}) as { groups?: unknown[] | null; places?: unknown[]; timeline?: { lanes: unknown[] } | null };
          if (given.timeline) assert.equal(await tab.locator('.ui-timeline-track').count(), given.timeline.lanes.length, 'a lane per place');
          if (island === 'list-page' && given.groups?.length) assert.equal(await tab.locator('main table').count(), given.groups.length, 'a table per group');
          if (island === 'water') assert.equal(await tab.locator('.ui-plates-head').count(), (given.places?.length ?? 0) > 1 ? given.places?.length : 0, 'a heading per point');
          // the finished charts: each drawn (a canvas named by its label) or said empty in words, with its keys
          // a batch's plan: every figure of every tank in sight on a phone too (its tanks are cards: no column under
          // the actions)
          if (/^harvest-batch-plan-(en|nb|tr)$/.test(key)) {
            const hidden = await tab.evaluate(() => [...document.querySelectorAll('.ui-list-card dd')].flatMap((cell) => {
              cell.scrollIntoView({ block: 'center' });
              const box = cell.getBoundingClientRect();
              const at = document.elementFromPoint(box.left + Math.min(box.width / 2, 8), box.top + Math.min(box.height / 2, 8));
              return box.left >= 0 && box.right <= window.innerWidth + 1 && at && cell.contains(at) ? [] : [cell.textContent ?? ''];
            }));
            assert.deepEqual(hidden, [], 'every figure of a tank is in sight');
            // and its feed by feed product reads without a sideways scroll (P2-10)
            const scrolled = await tab.evaluate(() => [...document.querySelectorAll('.ui-table-wrap')]
              .filter((wrap) => wrap.scrollWidth > wrap.clientWidth + 1).map((wrap) => wrap.textContent?.slice(0, 60)));
            assert.deepEqual(scrolled, [], 'no table of the batch plan scrolls sideways');
            assert.ok(await tab.locator('.ui-list-card').count() > 0, 'the tanks as cards');
          }
          // a table over four columns is cards under 640 px (the brief): a delivery's lines, each site's annual duties
          // (review M2, L5); every field and link of such a table in sight on a phone, never past a sideways scroll
          if (/^(dialog-store-receive|reports-outside-duties)-(en|nb|tr)$/.test(key)) {
            assert.ok(await tab.locator('table[data-cards]').count() > 0, 'its wide table is drawn as cards on a phone');
          }
          if (width === 390) assert.deepEqual(await cutByCards(tab), [], 'every field and link of a table drawn as cards is whole');
          // Move device: each channel's landing after the fields, as the classic dialog draws it, its title in sight, in a
          // polite live region a draft's answer fills (review M1)
          if (/^dialog-device-move-(en|nb)$/.test(key)) {
            await tab.locator('[aria-live="polite"] table').waitFor();
            assert.ok(await tab.evaluate(() => {
              const fields = document.querySelector('.ui-form-body');
              const table = document.querySelector('[aria-live="polite"] table');
              return Boolean(fields && table && fields.compareDocumentPosition(table) & Node.DOCUMENT_POSITION_FOLLOWING);
            }), 'the landing comes after the fields');
            const title = String((kept(key).props as { after: { label: string }[] }).after[0]?.label);
            assert.ok(await tab.locator('[aria-live="polite"]').getByText(title, { exact: true }).isVisible(), 'its title in sight');
          }
          const charts = chartsOf(kept(key));
          if (charts.length) {
            // a record page's charts stand on a tab of their own (a feeding table's): it is opened first
            const panels = ((kept(key).props ?? {}) as { panels?: { label: string | null; blocks: { kind: string }[] }[] }).panels ?? [];
            const opens = panels.find((panel) => panel.blocks.some((block) => block.kind === 'charts'))?.label;
            if (opens) await tab.getByRole('tab', { name: opens }).click();
            await tab.waitForSelector('.ui-charts .ui-chart');            // the list page loads the charts on demand
            assert.equal(await tab.locator('.ui-charts .ui-chart').count(), charts.length, 'a frame per chart');
            for (const chart of charts) {
              const drawn = chart.series.some((each) => each.values.some((value) => value !== null));
              const frame = tab.locator('.ui-chart', { has: tab.locator(`.ui-chart-draw[aria-label="${chart.label.replaceAll('"', '\\"')}"]`) });
              assert.equal(await frame.count(), 1, `one frame named "${chart.label}"`);
              if (drawn) {
                await frame.locator('.ui-series canvas').first().waitFor();
                // the plot stays inside its frame: uPlot's stylesheet is linked (without it the layers stack downwards)
                assert.ok(await frame.locator('.ui-series').first().evaluate((series) => {
                  const over = series.querySelector('.u-over')?.getBoundingClientRect();
                  return Boolean(over && over.bottom <= series.getBoundingClientRect().bottom + 1);
                }), `the plot of "${chart.label}" stays in its frame`);
                assert.equal(await frame.locator('.ui-chart-key').count(), chart.keys.length, `the keys of "${chart.label}"`);
                // a quantity x axis (a weight on an arcsinh scale) labels its ticks so they are read (P2-3, P3-5): read
                // from the pixels drawn, not from what chose them. Under the plot, the dark ink of the tick labels (the
                // gridlines and ticks are lighter) falls into runs, one per label; labels run together make a run wider
                // than any one label. At least two, none wider than 48 px, and one in the right third of the plot (the
                // top of the range, where the bands are, is labelled).
                if (chart.axis.kind === 'quantity') {
                  const found = await frame.locator('.ui-series-plot').first().evaluate((plot) => {
                    const canvas = plot.querySelector('canvas');
                    const over = plot.querySelector('.u-over');
                    const context = canvas?.getContext('2d');
                    if (!canvas || !over || !context) return null;
                    const box = canvas.getBoundingClientRect();
                    const area = over.getBoundingClientRect();
                    const scale = canvas.width / box.width;
                    const top = Math.round((area.bottom - box.top + 6) * scale);
                    const rows = Math.round(22 * scale);
                    const { data, width: across } = context.getImageData(0, top, canvas.width, rows);
                    const inked = Array.from({ length: across }, (_, x) => {
                      for (let y = 0; y < rows; y += 1) {
                        const at = (y * across + x) * 4;
                        const lum = 0.2126 * (data[at] ?? 255) + 0.7152 * (data[at + 1] ?? 255) + 0.0722 * (data[at + 2] ?? 255);
                        if ((data[at + 3] ?? 0) > 128 && lum < 150) return true;
                      }
                      return false;
                    });
                    const runs: [number, number][] = [];
                    inked.forEach((ink, x) => {
                      if (!ink) return;
                      const last = runs.at(-1);
                      if (last && x - last[1] <= 3 * scale) last[1] = x;
                      else runs.push([x, x]);
                    });
                    return { runs: runs.map(([from, to]) => [Math.round(from / scale), Math.round(to / scale)] as [number, number]),
                      right: Math.round(area.left - box.left + (area.width * 2) / 3) };
                  });
                  assert.ok(found, `"${chart.label}" is drawn on a canvas`);
                  const said = `"${chart.label}" at ${width} px: label runs ${JSON.stringify(found.runs)}`;
                  assert.ok(found.runs.length >= 2, `${said}: its x axis is labelled`);
                  assert.ok(found.runs.every(([from, to]) => to - from <= 48), `${said}: labels run into one another`);
                  assert.ok(found.runs.some(([from, to]) => (from + to) / 2 >= found.right), `${said}: nothing labelled in the right third`);
                }
              } else {
                assert.equal((await frame.locator('.ui-chart-empty').textContent())?.trim(), chart.empty, `"${chart.label}" says it is empty`);
                assert.equal(await frame.locator('canvas').count(), 0, `"${chart.label}" draws no empty frame`);
              }
            }
          }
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

test('the feed plan on an office screen: what to order and the status in sight, nothing past the frame', { skip: skipWithout(BROWSERS) }, async () => {
  if (!pages().some((key) => key.startsWith('feeding-feed-plan-'))) return;          // a labels run without its Django test
  // the table as each look draws it: the island's of its props, the server's of its page
  const tables: Record<'next' | 'classic', string[]> = { next: [], classic: [] };
  const server = await serve();
  const address = server.address();
  const browser = await launch();
  try {
    for (const language of LANGUAGES) {
      for (const [look, name] of [['next', 'wide'], ['classic', 'classic']] as const) {
        const tab = await browser.newPage({ viewport: { width: 1280, height: 900 } });
        await tab.goto(`http://127.0.0.1:${typeof address === 'object' && address ? address.port : 0}/page/feeding-feed-plan-${name}-${language}`);
        tables[look].push(await tab.locator('.ui-table-wrap').first().evaluate((wrap) => wrap.outerHTML));
        await tab.close();
      }
    }
  } finally {
    await browser.close();
    server.close();
  }
  await each((look) => tables[look].join(''), async (look, open) => {
    const tab = await open(1280);
    await tab.evaluate(() => document.fonts.ready);
    const drawn = await tab.evaluate(() => [...document.querySelectorAll<HTMLElement>('.ui-table-wrap')].map((wrap) => {
      const table = wrap.querySelector('table') as HTMLTableElement;
      const frame = wrap.clientWidth;
      const past = [...table.querySelectorAll('th, td')].filter((cell) => cell.getBoundingClientRect().right > wrap.getBoundingClientRect().right + 1).length;
      const scrolls = wrap.scrollWidth > frame + 1;
      wrap.style.width = '300px';
      return { frame, scrolls, past, least: table.offsetWidth, heads: table.tHead?.rows[0]?.cells.length, rows: table.tBodies[0]?.rows.length };
    }));
    await tab.close();
    const said = drawn.map((each, at) => `${LANGUAGES[at]} ${each.least} of ${each.frame} px`).join(', ');
    assert.equal(drawn.length, LANGUAGES.length, look);
    for (const each of drawn) {
      assert.ok(each.frame > 900 && each.frame < 1040, `${look}: the frame beside the menu on a screen of 1280 px: ${said}`);
      assert.deepEqual([each.scrolls, each.past, each.heads, each.rows], [false, 0, 8, 5], `${look}: ${said}`);
      // and a longer figure or name still fits: the least the table can be drawn in leaves some room
      assert.ok(each.least + 16 <= each.frame, `${look}: no room to spare: ${said}`);
    }
  });
});

test('lists with much to say on an office screen: what a person decides on in sight, no header, code or figure broken', { skip: skipWithout(BROWSERS) }, async () => {
  const keys = pages(['wide-']);
  if (!keys.length) return;                                                          // a labels run without its Django test
  assert.deepEqual(keys, WIDE.flatMap((name) => LANGUAGES.flatMap((language) => [`wide-${name}-next-${language}`, `wide-${name}-classic-${language}`])).sort(),
    'core.tests_wide_tables kept only part of its pages');
  // each page's own part as its look draws it, one under the other in the shell
  const drawn: Record<'next' | 'classic', string[]> = { next: [], classic: [] };
  const server = await serve();
  const address = server.address();
  const browser = await launch();
  const sheets = new Set<string>();
  try {
    for (const key of keys) {
      const { island } = kept(key);
      if (island) entry(island).css.forEach((sheet) => sheets.add(`<link rel="stylesheet" href="/static/islands/${sheet}">`));
      const tab = await browser.newPage({ viewport: { width: 1280, height: 900 } });
      await tab.goto(`http://127.0.0.1:${typeof address === 'object' && address ? address.port : 0}/page/${key}`);
      await tab.waitForSelector(island ? '[data-island][data-mounted] :is(table, .ui-list-cards)' : 'main :is(table, .ui-list-cards)');
      const part = await tab.locator(island ? '[data-island]' : 'main').first().evaluate((each) => {
        each.querySelectorAll('script').forEach((script) => script.remove());
        return each.innerHTML;
      });
      drawn[key.includes('-next-') ? 'next' : 'classic'].push(`<section data-page="${key}">${part}</section>`);
      await tab.close();
    }
  } finally {
    await browser.close();
    server.close();
  }
  const wrong: string[] = [];
  await each((look) => [...(look === 'next' ? sheets : []), ...drawn[look]].join(''), async (look, open) => {
    const tab = await open(1280);
    for (const menu of ['expanded', 'collapsed']) {
      await tab.evaluate((state) => localStorage.setItem('suderra.nav', state), menu);
      await tab.reload();
      await tab.evaluate(() => document.fonts.ready);
      const found = await tab.evaluate(() => [...document.querySelectorAll<HTMLElement>('[data-page]')].map((page) => {
        const words = (cell: Element) => (cell.textContent ?? '').replace(/\s+/g, ' ').trim();
        const heads: string[] = [];
        const hidden: string[] = [];
        const broken: string[] = [];
        for (const table of page.querySelectorAll<HTMLTableElement>('table')) {
          const wrap = (table.closest('.ui-table-wrap, .table-wrap') ?? table.parentElement) as HTMLElement;
          const row = [...(table.tHead?.rows[0]?.cells ?? [])];
          // a column of actions that stays at the frame's edge covers what is under it
          const last = row.at(-1);
          const kept = [...table.querySelectorAll<HTMLElement>('tbody td:last-child')].find((cell) => getComputedStyle(cell).position === 'sticky');
          const edge = wrap.getBoundingClientRect().left + wrap.clientLeft + wrap.clientWidth - (kept ? kept.offsetWidth : 0);
          for (const head of row) {
            heads.push(words(head));
            if (!(kept && head === last) && head.getBoundingClientRect().right > edge + 1) hidden.push(words(head));
            const walker = document.createTreeWalker(head, NodeFilter.SHOW_TEXT);
            for (let text = walker.nextNode(); text; text = walker.nextNode()) {
              for (const word of (text.textContent ?? '').matchAll(/[^\s\-–/]+/g)) {
                const range = document.createRange();
                range.setStart(text, word.index);
                range.setEnd(text, word.index + word[0].length);
                if (new Set([...range.getClientRects()].filter((box) => box.width > 1).map((box) => Math.round(box.top))).size > 1) broken.push(word[0]);
              }
            }
          }
        }
        const cards = page.querySelectorAll('.ui-list-card').length;
        // the line boxes of what is read as one: a code (B-2026-001), a figure with its unit (12.0 °C), and a chip's words
        const lines = (range: Range) => new Set([...range.getClientRects()].filter((box) => box.width > 1).map((box) => Math.round(box.top / 4))).size;
        const torn: string[] = [];
        const tall: string[] = [];
        const ONE = /(?<![\p{L}\d-])[\p{Lu}\d][\p{L}\d]*(?:-[\p{L}\d]*\d[\p{L}\d]*)+|\d[\d.,\u00a0]* (?:%|°C|mg\/L|kg\/m³|m³|kg|g|t|mm|L)(?![\p{L}\d])/gu;
        for (const part of page.querySelectorAll('tbody, .ui-list-card')) {
          const walker = document.createTreeWalker(part, NodeFilter.SHOW_TEXT);
          for (let text = walker.nextNode(); text; text = walker.nextNode()) {
            if (!text.parentElement?.checkVisibility() || text.parentElement.closest('.sr-only, title')) continue;
            for (const one of (text.textContent ?? '').matchAll(ONE)) {
              const range = document.createRange();
              range.setStart(text, one.index);
              range.setEnd(text, one.index + one[0].length);
              if (lines(range) > 1) torn.push(one[0]);
            }
          }
          for (const chip of part.querySelectorAll('.ui-chip, .badge')) {
            if (!chip.checkVisibility()) continue;
            const tops = new Set<number>();                 // of its words, not of its sign
            const inside = document.createTreeWalker(chip, NodeFilter.SHOW_TEXT);
            for (let text = inside.nextNode(); text; text = inside.nextNode()) {
              if (text.parentElement?.closest('svg, .sr-only')) continue;
              const range = document.createRange();
              range.selectNodeContents(text);
              for (const box of range.getClientRects()) if (box.width > 1) tops.add(Math.round(box.top / 4));
            }
            if (tops.size > 3) tall.push(`${words(chip)} (${tops.size} lines)`);
          }
        }
        return { page: page.dataset.page ?? '', heads, hidden, broken, torn: [...new Set(torn)], tall: [...new Set(tall)], cards, frame: page.clientWidth };
      }));
      assert.equal(found.length, WIDE.length * LANGUAGES.length, `${look}: every page is drawn`);
      for (const { page, heads, hidden, broken, torn, tall, cards, frame } of found) {
        const said = `${page}, menu ${menu}, ${frame} px`;
        const sight = kept(page).sight ?? [];
        if (!sight.length && !(cards >= 2 && !heads.length)) wrong.push(`${said}: not drawn as cards`);
        const gone = sight.filter((head) => !heads.includes(head));
        if (gone.length) wrong.push(`${said}: no column ${gone.join(', ')} among ${heads.join(', ')}`);
        if (hidden.length) wrong.push(`${said}: past the edge: ${hidden.join(', ')}`);
        if (broken.length) wrong.push(`${said}: a header broken inside: ${broken.join(', ')}`);
        if (torn.length) wrong.push(`${said}: a code or a figure and its unit on two lines: ${torn.join(', ')}`);
        if (tall.length) wrong.push(`${said}: a chip of more than three lines: ${tall.join(', ')}`);
      }
    }
    if (process.env.SHOTS) await tab.screenshot({ path: join(process.env.SHOTS, `wide-${look}.png`), fullPage: true });
    await tab.close();
  });
  assert.deepEqual(wrong, []);
});
