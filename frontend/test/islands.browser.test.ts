// The islands' component library in a real browser (Playwright on the machine's own Chrome or Edge; skipped where there is
// none, never under CI=1): the component gallery (frontend/test/gallery, built by `npm run build:gallery`) mounted as a
// page mounts an island, on the product's style sheets in the order app_base.html links them, under the product's
// Content-Security-Policy (config/settings.py, SECURE_CSP), in the new look and in every theme. It holds:
//   - no CSP violation, at load and after pressing, typing and switching tabs (React Aria's press rule ships in ds.css);
//   - no critical or serious axe finding;
//   - the text of every button, chip, tile and notice at 4.5:1 on what it stands on, in every theme;
//   - a visible focus on every button and field; a busy button refuses the press; the first invalid field gets the focus;
//   - no horizontal scroll at 390 px.
// With SHOTS=<folder> it also writes screenshots of the gallery at 1440 and 390 px. Test code only.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { existsSync, mkdirSync, readFileSync } from 'node:fs';
import { createServer, type Server } from 'node:http';
import { extname, join, resolve } from 'node:path';

import { BROWSERS, browser as launch, skipWithout } from './browsers.js';
import { linksOf } from './sheets.js';
import { CSP, lowContrast, watchCsp } from './checks.js';

const THEMES = ['industry', 'fjord', 'polarnatt', 'nordlys', 'tang', 'laks'];
const GALLERY = resolve('.build/gallery');
const TYPES: Record<string, string> = { '.css': 'text/css', '.js': 'text/javascript', '.woff2': 'font/woff2', '.png': 'image/png', '.svg': 'image/svg+xml' };

// The gallery's entry in the build's manifest, as {% island %} reads it: its module and its stylesheets (uPlot's).
function galleryEntry(): { file: string; css: string[] } {
  const manifest = join(GALLERY, 'manifest.json');
  if (!existsSync(manifest)) throw new Error('.build/gallery has no gallery: run `npm run build:gallery` (npm test does)');
  const chunks = JSON.parse(readFileSync(manifest, 'utf8')) as Record<string, { file: string; css?: string[]; name?: string; imports?: string[] }>;
  const entry = Object.values(chunks).find((chunk) => chunk.name === 'gallery');
  if (!entry) throw new Error('the gallery is not in .build/gallery/manifest.json');
  // every stylesheet of the chunks it imports, at any depth, as `{% island %}` links them (core/templatetags/assets.py
  // `_imports`): uPlot's comes with the shared SeriesChart chunk once more than one island draws a series
  const css = [...(entry.css ?? [])];
  const seen = new Set<string>();
  const walk = (keys: string[] = []) => {
    for (const key of keys) {
      if (seen.has(key)) continue;
      seen.add(key);
      css.push(...(chunks[key]?.css ?? []));
      walk(chunks[key]?.imports);
    }
  };
  walk(entry.imports);
  return { file: entry.file, css };
}

export function page(theme: string, props: unknown): string {
  const entry = galleryEntry();
  return `<!doctype html><html lang="en" data-theme="${theme}" data-ui="next"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>Gallery</title>${linksOf('app_base.html')}${entry.css.map((css) => `<link rel="stylesheet" href="/gallery/${css}">`).join('')}</head>
<body><main class="content" id="content" data-measure="fluid"><div class="page-head ui-head"><div class="page-title"><h1>Gallery</h1></div></div>
<div class="ui-island" data-island="gallery" data-props="island-gallery-1"></div>
<script id="island-gallery-1" type="application/json">${JSON.stringify(props).replaceAll('<', '\\u003C')}</script>
<script type="module" src="/gallery/${entry.file}"></script></main></body></html>`;
}

const PROPS = {
  rows: [
    { code: 'FS-01', name: 'Feed store 1', site: 'Test Site South', capacity: '120,000 kg', status: 'ok', word: 'Active' },
    { code: 'SI-02', name: 'Silo 2', site: 'Test Site North', capacity: '5,000 kg', status: 'warning', word: 'Below the reorder level' },
    { code: 'CR-01', name: 'Cold room', site: 'Test Site South', capacity: '8 m³', status: 'neutral', word: 'Inactive' },
  ],
  errors: { organisation_number: ['Enter nine digits, with or without spaces.'] },
};

function serve(): Promise<Server> {
  const server = createServer((request, response) => {
    const url = new URL(request.url ?? '/', 'http://localhost');
    let file = '';
    if (url.pathname.startsWith('/css/') || url.pathname.startsWith('/fonts/') || url.pathname.startsWith('/img/')) file = resolve('static', `.${url.pathname}`);
    else if (url.pathname.startsWith('/gallery/')) file = join(GALLERY, url.pathname.slice('/gallery/'.length));
    else if (url.pathname === '/axe.js') file = resolve('node_modules/axe-core/axe.min.js');     // from its own address, as the policy allows
    const headers = { 'Content-Security-Policy': CSP };
    if (url.pathname.startsWith('/page/')) {
      response.writeHead(200, { ...headers, 'Content-Type': 'text/html; charset=utf-8' });
      response.end(page(url.pathname.slice('/page/'.length), PROPS));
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

test('the islands\' component library in a browser', { skip: skipWithout(BROWSERS) }, async (t) => {
  const server = await serve();
  const address = server.address();
  const origin = `http://127.0.0.1:${typeof address === 'object' && address ? address.port : 0}`;
  const browser = await launch();
  try {
    for (const theme of THEMES) {
      await t.test(`${theme}: mounted, no CSP violation, no serious axe finding, every text at 4.5:1`, async () => {
        const tab = await browser.newPage({ viewport: { width: 1440, height: 900 } });
        const violations = await watchCsp(tab);
        await tab.goto(`${origin}/page/${theme}`);
        await tab.waitForSelector('[data-island="gallery"][data-mounted] .ui-plate');
        await tab.click('#b-busy');
        await tab.keyboard.press('Tab');
        await tab.click('.ui-tabs [role="tab"]:nth-child(2)');
        await tab.fill('input[name="name"]', 'Test Site East');
        assert.deepEqual(violations, [], 'CSP violations');
        assert.deepEqual(await lowContrast(tab), [], 'text under 4.5:1');
        await tab.addScriptTag({ url: `${origin}/axe.js` });
        const found = await tab.evaluate(async () => {
          const axe = (window as unknown as { axe: { run: (context: unknown, options: unknown) => Promise<{ violations: { id: string; impact: string; nodes: unknown[] }[] }> } }).axe;
          const result = await axe.run(document, { resultTypes: ['violations'] });
          return result.violations.filter((v) => v.impact === 'critical' || v.impact === 'serious').map((v) => `${v.id} (${v.nodes.length})`);
        });
        assert.deepEqual(found, [], 'axe');
        assert.deepEqual(violations, [], 'CSP violations after axe');
        await tab.close();
      });
    }

    await t.test('states: busy refuses a second press, the first invalid field has the focus, focus is visible', async () => {
      const tab = await browser.newPage({ viewport: { width: 1440, height: 900 } });
      await tab.goto(`${origin}/page/industry`);
      await tab.waitForSelector('[data-mounted] .ui-plate');
      assert.equal(await tab.evaluate(() => document.activeElement?.getAttribute('name')), 'organisation_number');
      assert.equal(await tab.getAttribute('input[name="organisation_number"]', 'aria-invalid'), 'true');
      await tab.click('#b-busy');
      assert.equal(await tab.getAttribute('#b-busy', 'data-pending'), 'true');
      assert.equal(await tab.getAttribute('#b-busy', 'aria-disabled'), 'true');
      assert.equal(await tab.locator('#b-busy .ui-spinner').count(), 1);
      await tab.click('#b-busy', { force: true });                  // a second press while busy is refused
      await tab.focus('#b-busy');
      await tab.keyboard.press('Enter');
      assert.equal(await tab.textContent('#b-busy-presses'), '1');
      assert.equal(await tab.$eval('#b-busy', (button) => getComputedStyle(button).opacity), '1');   // full contrast
      // the series is drawn by uPlot on a canvas; a frame without values says so in words
      await tab.waitForSelector('.ui-series canvas');
      assert.equal(await tab.locator('.ui-chart-empty').first().textContent(), 'No values in this range.');
      // the full series: its marks over the canvas, a link with a Tab stop and a named one; listed marks take no Tab stop;
      // a mark's label shows on hover of its handle, and the plot under the marks is free for the cursor
      await tab.waitForSelector('#series-full .ui-chart-mark');
      assert.equal(await tab.locator('#series-full a.ui-chart-mark[href="#calibrated"]').count(), 1);
      assert.equal(await tab.locator('#series-full g.ui-chart-mark[tabindex="0"][aria-label="04:30 · O₂ 6.2 mg/L"]').count(), 1);
      // a value with a gap on both sides is a dot of its own, the first and the last beside a gap too: three, read from the
      // pixels in the line's colour (a line through one point draws nothing)
      await tab.waitForSelector('#series-alone canvas');
      assert.deepEqual(await tab.$eval('#series-alone canvas', (drawn) => {
        const canvas = drawn as HTMLCanvasElement;
        const colour = getComputedStyle(canvas).getPropertyValue('--chart-s1').trim();
        const [r, g, b] = [1, 3, 5].map((at) => parseInt(colour.slice(at, at + 2), 16)) as [number, number, number];
        const { data, width } = (canvas.getContext('2d') as CanvasRenderingContext2D).getImageData(0, 0, canvas.width, canvas.height);
        const columns = new Set<number>();
        for (let at = 0; at < data.length; at += 4) {
          if (data[at + 3]! > 200 && Math.abs(data[at]! - r) + Math.abs(data[at + 1]! - g) + Math.abs(data[at + 2]! - b) < 12) columns.add((at / 4) % width);
        }
        const sorted = [...columns].sort((left, right) => left - right);
        return sorted.filter((column, at) => at === 0 || column - sorted[at - 1]! > 2).length;
      }), 3);
      await tab.waitForSelector('#series-listed .ui-chart-mark');
      assert.equal(await tab.locator('#series-listed .ui-chart-mark[aria-hidden="true"]:not([tabindex])').count(), 1);
      assert.equal(await tab.locator('#series-listed a').count(), 0);
      const handle = tab.locator('#series-full g.ui-chart-mark .ui-chart-mark-handle');
      await handle.hover();
      assert.equal(await tab.locator('#series-full g.ui-chart-mark .ui-chart-mark-label').evaluate((label) => getComputedStyle(label).visibility), 'visible');
      assert.equal(await tab.locator('#series-full .ui-chart-mark-hit').first().evaluate((line) => getComputedStyle(line).pointerEvents), 'none');
      await tab.mouse.move(0, 0);
      // a plan's chart: its readout says, on the pointer, the day and each value there as the page writes it (nb: a decimal
      // comma) with the words of a measured point; its words without the pointer; a chart over the weight draws too
      await tab.waitForSelector('#series-plan canvas');
      assert.equal(await tab.textContent('#series-plan .ui-chart-readout'), 'Point at the chart to read a day.');
      assert.equal(await tab.getAttribute('#series-plan .ui-chart-readout', 'aria-hidden'), 'true');
      await tab.locator('#series-plan .u-over').hover({ position: { x: 2, y: 40 } });
      assert.match(await tab.textContent('#series-plan .ui-chart-readout') ?? '', /^01\.01\.1970: Planned 60,0 g · Measured 60,0 g \(Weighed, Manual sample\) · Plan from each measured point 60,0 g$/);
      await tab.mouse.move(0, 0);
      await tab.waitForSelector('#series-weight canvas');
      assert.equal(await tab.locator('#series-plan .ui-chart-mark[aria-hidden="true"]').count(), 1);
      for (const selector of ['#b-primary', '#b-secondary', '#b-ghost', '#b-danger', 'input[name="name"]', 'select[name="site"]']) {
        await tab.focus(selector);
        await tab.keyboard.press('Shift+Tab');
        await tab.keyboard.press('Tab');
        // the focused look differs from the resting one, and its ring stands at 3:1 or more against the sheet (WCAG 2.4.7, 1.4.11)
        const seen = await tab.evaluate((s) => {
          const element = document.querySelector(s) as HTMLElement;
          const look = (style: CSSStyleDeclaration) => `${style.outlineStyle} ${style.outlineWidth} ${style.outlineColor} ${style.boxShadow}`;
          const focused = getComputedStyle(element);
          const ring = focused.outlineStyle !== 'none' && focused.outlineWidth !== '0px' ? focused.outlineColor
            : (focused.boxShadow.match(/rgba?\([^)]*\)/g)?.pop() ?? '');      // the outer ring of a double one
          const was = look(focused);
          element.blur();
          const resting = look(getComputedStyle(element));
          const parse = (value: string) => (value.match(/[\d.]+/g) ?? []).map(Number).slice(0, 3);
          const lum = ([r = 0, g = 0, b = 0]: number[]) => [r, g, b].map((v) => { const c = v / 255; return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4; })
            .reduce((sum, c, i) => sum + c * [0.2126, 0.7152, 0.0722][i]!, 0);
          const sheet = parse(getComputedStyle(document.body).getPropertyValue('--surface-sheet').trim().replace(/^#(..)(..)(..)$/, (_m, r, g, b) => `${parseInt(r, 16)} ${parseInt(g, 16)} ${parseInt(b, 16)}`));
          const [high, low] = [lum(parse(ring)), lum(sheet)].sort((a, b) => b - a);
          return { changed: was !== resting, contrast: ((high ?? 0) + 0.05) / ((low ?? 0) + 0.05) };
        }, selector);
        assert.ok(seen.changed, `${selector} looks different when focused`);
        assert.ok(seen.contrast >= 3, `${selector} focus ring at ${seen.contrast.toFixed(2)}:1`);
      }
      // the registration marks of the new look: a plate and the primary button draw them, a secondary does not
      const marks = await tab.evaluate(() => ['.ui-plate', '#b-primary', '#b-secondary'].map((s) => getComputedStyle(document.querySelector(s) as Element, '::before').backgroundImage.includes('linear-gradient')));
      assert.deepEqual(marks, [true, true, false]);
      await tab.close();
    });

    await t.test('keyboard: tabs move with the arrows, Home and End; link tabs are links in reading order', async () => {
      const tab = await browser.newPage({ viewport: { width: 1440, height: 900 } });
      await tab.goto(`${origin}/page/industry`);
      await tab.waitForSelector('[data-mounted] [role="tab"]');
      const selected = () => tab.evaluate(() => [...document.querySelectorAll('[role="tablist"] [role="tab"]')].findIndex((each) => each.getAttribute('aria-selected') === 'true'));
      await tab.focus('[role="tablist"] [role="tab"][aria-selected="true"]');
      await tab.keyboard.press('ArrowRight');
      assert.equal(await selected(), 1);
      await tab.keyboard.press('End');
      assert.equal(await selected(), 2);
      await tab.keyboard.press('Home');
      assert.equal(await selected(), 0);
      await tab.keyboard.press('ArrowLeft');                       // wraps to the last
      assert.equal(await selected(), 2);
      assert.equal(await tab.evaluate(() => document.activeElement?.getAttribute('aria-selected')), 'true');
      // LinkTabs: plain links (each view its own address): Tab reaches them in order, Enter follows one
      await tab.focus('nav[aria-label="Views"] a[aria-current="page"]');
      await tab.keyboard.press('Tab');
      assert.equal(await tab.evaluate(() => document.activeElement?.textContent), 'Every alarm');
      await tab.keyboard.press('Enter');
      await tab.waitForURL(/#all$/);          // a same-document navigation: its URL arrives after the press (review of batch 1)
      await tab.close();
    });

    await t.test('the watch sees a violation: an inline style, as React Aria would add without its marker, is refused and reported', async () => {
      const tab = await browser.newPage();
      const violations = await watchCsp(tab);
      await tab.goto(`${origin}/page/industry`);
      await tab.waitForSelector('[data-mounted] .ui-plate');
      await tab.evaluate(() => { const style = document.createElement('style'); style.textContent = '[data-x] { color: red; }'; document.head.append(style); });
      await tab.waitForTimeout(200);
      assert.ok(violations.some((line) => line.includes('style-src')), violations.join('\n'));
      await tab.close();
    });

    for (const width of [1440, 390]) {
      await t.test(`${width} px: nothing scrolls sideways${process.env.SHOTS ? ', screenshot written' : ''}`, async () => {
        const tab = await browser.newPage({ viewport: { width, height: 900 } });
        await tab.goto(`${origin}/page/industry`);
        await tab.waitForSelector('[data-mounted] .ui-plate');
        const overflow = await tab.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
        assert.equal(overflow, 0);
        // six tiles of a whole-width plate: one row at 1440 px (as the design), two to a row on a phone
        const rows = await tab.evaluate(() => new Set([...document.querySelectorAll('[aria-label="Company today"] .ui-tile')]
          .map((tile) => Math.round(tile.getBoundingClientRect().top))).size);
        assert.equal(rows, width === 1440 ? 1 : 3);
        // from a small tablet's width a tile's label has a slot of two lines: the figures of a row stand level whatever their
        // labels' length, and a label longer than its slot is clamped with its whole text kept as its title
        const level = await tab.evaluate(() => {
          const tiles = [...document.querySelectorAll('[aria-label="Label slot"] .ui-tile')];
          const byRow = new Map<number, Set<number>>();
          for (const tile of tiles) {
            const top = Math.round(tile.getBoundingClientRect().top);
            const figure = tile.querySelector('.ui-tile-figure')?.getBoundingClientRect().top ?? -1;
            byRow.set(top, (byRow.get(top) ?? new Set()).add(Math.round(figure - top)));
          }
          const long = tiles[2]?.querySelector<HTMLElement>('.ui-tile-label-text');
          return { offsets: [...byRow.values()].map((each) => each.size), clamped: long ? long.scrollHeight > long.clientHeight : false,
            title: long?.title ?? '' };
        });
        if (width === 390) {
          // a touch opens no title: there the label is written whole, and its figure stands under it (FPG-19)
          assert.ok(!level.clamped, 'the long label is cut on a phone');
        } else {
          assert.ok(level.offsets.every((size) => size === 1), `figures not level: ${JSON.stringify(level.offsets)}`);
          assert.ok(level.clamped, 'the long label is not clamped');
        }
        assert.match(level.title, /^QoS 0 messages dropped on a full queue of the ingest/);
        if (process.env.SHOTS) {
          mkdirSync(process.env.SHOTS, { recursive: true });
          await tab.screenshot({ path: join(process.env.SHOTS, `gallery-${width}.png`), fullPage: true });
          for (const theme of ['polarnatt', 'laks']) {
            await tab.evaluate((name) => { document.documentElement.dataset.theme = name; }, theme);
            await tab.screenshot({ path: join(process.env.SHOTS, `gallery-${width}-${theme}.png`), fullPage: true });
          }
        }
        await tab.close();
      });
    }
  } finally {
    await browser.close();
    server.close();
  }
});
