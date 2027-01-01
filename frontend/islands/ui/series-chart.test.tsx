// SeriesChart's own rules (frontend/islands/ui/SeriesChart.tsx), without a browser: the time axis on the site's clock, the
// value axis that always holds the limits, and the marks over the canvas (a link and a named mark reached with Tab; the
// marks of moments listed beside the chart for the pointer only, with no Tab stop; a 24 px handle the only part that
// takes the pointer). The browser test (islands.browser.test.ts, the gallery's series) holds the drawing. Test code only.
import { test } from 'node:test';
import assert from 'node:assert/strict';

import { renderToStaticMarkup } from 'react-dom/server';

import { clockText, dayText, extent, figure, hasValues, linesOf, lonePoints, Marks, pointFill, readoutText, spacedLabels, withinScale, type Overlay } from './series-parts.js';

test('the time axis says a day at the site\'s midnight and a time otherwise, never a day twice', () => {
  const midnight = Date.UTC(2026, 10, 20, 23, 0) / 1000;          // 00:00 on 21.11 in Oslo (UTC+1)
  assert.equal(clockText(midnight, 'Europe/Oslo'), '21.11');
  assert.equal(clockText(midnight + 5400, 'Europe/Oslo'), '01:30');
  assert.equal(clockText(midnight, 'UTC'), '23:00');
});

test('the value axis holds every value, the envelope and every limit, with a margin; nothing to draw is 0 to 1', () => {
  const [low, high] = extent([{ label: 'Sensor', series: 1, values: [7, null, 8, undefined] }],
    { low: [6.8, null, 7.9, undefined], high: [7.2, null, 8.1, undefined], series: 1 },
    [{ value: 6, status: 'critical', label: 'Critical 6' }]);
  assert.ok(low < 6 && high > 8.1, `${low} ${high}`);
  assert.deepEqual(extent([], undefined, []), [0, 1]);
  assert.equal(hasValues([{ label: 'Sensor', series: 1, values: [null, undefined] }]), false);
});

const OVERLAY: Overlay = {
  width: 400, height: 220, top: 10, bottom: 190,
  marks: [{ marker: { at: 60, label: '01:00 · Calibrated', href: '/calibrations/' }, x: 100 },
    { marker: { at: 120, label: '02:00 · O₂ 5.8 mg/L', status: 'critical' }, x: 300 }],
};

test('a mark is a link or a named mark reached with Tab, a handle 24 px across its only target, its label beside it', () => {
  const html = renderToStaticMarkup(<Marks overlay={OVERLAY} />);
  assert.match(html, /<a class="ui-chart-mark" href="\/calibrations\/" aria-label="01:00 · Calibrated">/);
  assert.match(html, /<g class="ui-chart-mark" tabindex="0" role="img" aria-label="02:00 · O₂ 5.8 mg\/L" data-status="critical">/);
  assert.equal(html.match(/<circle class="ui-chart-mark-handle"[^>]* r="12"/g)?.length, 2);
  assert.match(html, /text-anchor="end"[^>]*>02:00 · O₂ 5.8 mg\/L<\/text>/);   // the right half reads to the left
  assert.doesNotMatch(html, /style=/);
});

test('marks whose moments are listed beside the chart are for the pointer only: no link, no Tab stop, hidden from a reader', () => {
  const html = renderToStaticMarkup(<Marks overlay={OVERLAY} listed />);
  assert.doesNotMatch(html, /<a /);
  assert.doesNotMatch(html, /tabindex/);
  assert.equal(html.match(/<g class="ui-chart-mark" aria-hidden="true"/g)?.length, 2);
  assert.match(html, /<title>01:00 · Calibrated<\/title>/);                     // its label on hover
});

test('a marker listed beside the chart is for the pointer only; the own marker of the chart keeps its Tab stop', () => {
  const overlay: Overlay = { ...OVERLAY, marks: [OVERLAY.marks[0]!, { marker: { ...OVERLAY.marks[1]!.marker, listed: true }, x: 300 }] };
  const html = renderToStaticMarkup(<Marks overlay={overlay} />);
  assert.match(html, /<a class="ui-chart-mark" href="\/calibrations\/" aria-label="01:00 · Calibrated">/);
  assert.equal(html.match(/<g class="ui-chart-mark" aria-hidden="true"/g)?.length, 1);
  assert.equal(html.match(/tabindex/g), null);
});

test('a plain line is cut at the moment the plan is ahead: the past as it is, the plan ahead dashed, both meeting there', () => {
  const times = [0, 10, 20, 30];
  const lines = linesOf(times, [
    { label: 'Planned', series: 1, values: [1, 2, 3, 4] },
    { label: 'Measured', series: 2, points: true, values: [1, undefined, undefined, undefined] },
    { label: 'Plan from a weighing', series: 3, thin: true, values: [undefined, 2, 2.5, undefined] },
  ], 20);
  assert.deepEqual(lines, [
    { of: 0, values: [1, 2, 3, null], ahead: false },
    { of: 0, values: [null, null, 3, 4], ahead: true },
    { of: 1, values: [1, undefined, undefined, undefined], ahead: false },
    { of: 2, values: [undefined, 2, 2.5, undefined], ahead: false },
  ]);
  // a plan wholly ahead is one dashed line; without `ahead` every series is drawn as it is
  assert.deepEqual(linesOf(times, [{ label: 'Planned', series: 1, values: [1, 2, 3, 4] }], 0),
    [{ of: 0, values: [1, 2, 3, 4], ahead: true }]);
  assert.equal(linesOf(times, [{ label: 'Planned', series: 1, values: [1, 2, 3, 4] }], undefined)[0]?.ahead, false);
});

test('a value with a gap on both sides stands alone, the first and the last of a line beside a gap too', () => {
  assert.deepEqual(lonePoints([7.1, null, 6.2, null, 7.3]), [0, 2, 4]);
  assert.deepEqual(lonePoints([7.1, 7.0, null, 6.2, null, 7.2, 7.3]), [3]);
  assert.deepEqual(lonePoints([undefined, 6.2, undefined]), [1]);                 // the one value of its series
  assert.deepEqual(lonePoints([7.1, undefined, 7.0, null, undefined, 6.2, undefined, null]), [5]);      // another series' moment is no gap
  assert.deepEqual(lonePoints([7.1, 7.0]), []);
  assert.deepEqual(lonePoints([null, undefined]), []);
  assert.deepEqual(lonePoints([0, null]), [0]);                                   // a zero is a value
});

test('the readout says the day and each value there as the page writes it, with the words of a measured point', () => {
  const series = [
    { label: 'Planned', series: 1 as const, values: [60.8, 61.3] },
    { label: 'Measured', series: 2 as const, points: true, values: [60, undefined], notes: ['Weighed 20.11.2026, Manual sample', undefined] },
  ];
  const format = (value: number) => figure(value, 1, 'nb', '{} g');
  const at = Date.UTC(2026, 10, 19, 23, 0) / 1000;                  // 00:00 on 20.11 in Oslo
  assert.equal(readoutText(0, [at, at + 86400], series, format, (x) => dayText(x, 'Europe/Oslo')),
    '20.11.2026: Planned 60,8 g · Measured 60,0 g (Weighed 20.11.2026, Manual sample)');
  assert.equal(readoutText(1, [at, at + 86400], series, format, (x) => dayText(x, 'Europe/Oslo')), '21.11.2026: Planned 61,3 g');
  assert.equal(readoutText(5, [at], series, format, String), '');
  assert.equal(figure(1234.5, 1, 'tr', '%{}'), '%1.234,5');
  assert.equal(dayText(at + 5400, 'Europe/Oslo'), '20.11.2026 01:30');
});

test('a guide counts in the value axis\'s extent, as a limit does', () => {
  const [, high] = extent([{ label: 'Planned', series: 1, values: [60, 61] }], undefined, [{ value: 63, label: 'Target 63 g' }]);
  assert.ok(high > 63, String(high));
});

test('a measured point is filled with its colour, a point worked out hollow (the surface inside)', () => {
  // P1-5: the key draws a measured point filled; the chart does too, so measured and worked out never look alike
  assert.equal(pointFill({ label: 'Measured', series: 2, points: true, values: [] }, '#123', '#fff'), '#123');
  assert.equal(pointFill({ label: 'Worked out', series: 2, points: true, hollow: true, values: [] }, '#123', '#fff'), '#fff');
});

test('a quantity axis labels no tick below its lowest value (no weight under 0 g)', () => {
  // P1-6: the arcsinh scale puts ticks either side of 0; only those within the axis are labelled
  assert.deepEqual(withinScale([-1, 0, 1, 10, 100, null], 0), [null, 0, 1, 10, 100, null]);
  assert.deepEqual(withinScale([5, 10], undefined), [5, 10]);
});

test('a log-like axis labels 1, 2 and 5 times a power of ten only, and none over another', () => {
  // P2-3: uPlot splits an arcsinh axis at every 1–9 × 10ⁿ; labelled, they ran into one another ("5.06.07.08.09.010.0").
  // Their gridlines stay; a label is '' where it would not be read.
  const log = { logLike: true };
  const splits = [null, 0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 20, 30, 40, 50, 60, 70, 80, 90, 100, 200];
  const texts = splits.map((split) => (split === null ? '' : String(split)));
  const wide = splits.map((_split, index) => index * 100);              // plenty of room: every 1, 2, 5 labelled
  assert.deepEqual(spacedLabels(splits, texts, wide, texts.map(() => 20), log),
    ['', '0', '1', '2', '', '', '5', '', '', '', '', '10', '20', '', '', '50', '', '', '', '', '100', '200']);
  // crowded: 10 px apart, labels 24 px wide with 8 px between: never two closer than 32 px, the top always labelled
  const near = splits.map((_split, index) => index * 10);
  const shown = spacedLabels(splits, texts, near, texts.map(() => 24), log);
  const at = shown.flatMap((text, index) => (text ? [near[index]] : []));
  assert.ok(at.length >= 3, shown.join('|'));
  at.slice(1).forEach((x, index) => assert.ok(x - (at[index] ?? 0) >= 32, `${at[index]} → ${x}`));
  assert.equal(shown.at(-1), '200');
  // where uPlot gives no position yet, the 1, 2 and 5 are labelled as they are
  assert.deepEqual(spacedLabels([1, 3, 5], ['1', '3', '5'], [NaN, NaN, NaN], [9, 9, 9], log), ['1', '', '5']);
  assert.deepEqual(spacedLabels([0.2, 0.25, 0.5], ['0.2', '0.25', '0.5'], [0, 50, 100], [9, 9, 9], log), ['0.2', '', '0.5']);
});

test('a crowded log-like axis keeps the top of its range, then the decades, then the 5s and 2s (P3-5)', () => {
  // a phone: the weights of the bands (50–200 g) at the right of the axis keep their labels; 30 px labels, 8 px apart
  const splits = [0, 1, 2, 5, 10, 20, 50, 100];
  const texts = splits.map(String);
  assert.deepEqual(spacedLabels(splits, texts, [0, 40, 60, 90, 120, 160, 200, 230], texts.map(() => 30), { logLike: true }),
    ['0', '1', '', '', '10', '20', '', '100']);
});

test('a linear quantity axis labels its own splits, whatever they are, none over another (P3-5)', () => {
  const splits = [120, 140, 160, 180];
  const texts = splits.map(String);
  assert.deepEqual(spacedLabels(splits, texts, [0, 100, 200, 300], [30, 30, 30, 30]), texts);
  assert.deepEqual(spacedLabels(splits, texts, [NaN, NaN, NaN, NaN], [30, 30, 30, 30]), texts);
  // crowded: the top and the bottom of the range first
  assert.deepEqual(spacedLabels([0, 10, 20, 30], ['0', '10', '20', '30'], [0, 20, 40, 60], [30, 30, 30, 30]), ['0', '', '', '30']);
});

test('a plan of whole days reads its day in the readout, never a time of it', () => {
  const noon = Date.UTC(2026, 10, 20, 11, 0) / 1000;                  // 12:00 on 20.11 in Oslo
  assert.equal(dayText(noon, 'Europe/Oslo'), '20.11.2026 12:00');
  assert.equal(dayText(noon, 'Europe/Oslo', true), '20.11.2026');
});
