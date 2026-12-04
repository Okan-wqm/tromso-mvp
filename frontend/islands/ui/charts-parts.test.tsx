// The finished charts' placing (frontend/islands/ui/charts-parts.ts), without a browser: a series' points put on the
// chart's one x axis (nothing at another series' moment, a break where the server said so), its style as SeriesChart
// draws it, the band between two series, the keys drawn as their series are. The browser tests draw them
// (frontend/test/prodrest.pages.ts, on the props the Django tests keep). Test code only.
import { test } from 'node:test';
import assert from 'node:assert/strict';

import { renderToStaticMarkup } from 'react-dom/server';

import { ChartFrame } from './ChartFrame.js';
import { bandOf, keysOf, markersOf, seriesOf, type FinishedChart } from './charts-parts.js';

const CHART: FinishedChart = {
  key: 'feed', title: 'Feed a day', label: 'Feed a day · T-01 · B-1', span: 6, axis: { kind: 'time', zone: 'Europe/Oslo' },
  unit: 'kg', pattern: '{} kg', decimals: 2, times: [0, 86400, 172800],
  series: [
    { key: 'given', label: 'Feed given', colour: 1, style: 'line', step: false, at: [1, 2], values: [6.08, 0], notes: null },
    { key: 'eaten', label: 'Eaten', colour: 2, style: 'line', step: false, at: [1, 2], values: [4.86, null], notes: null },
    { key: 'measured', label: 'Measured', colour: 2, style: 'hollow', step: false, at: [0], values: [600], notes: ['Weighed'] },
    { key: 'again', label: 'Plan from each measured point', colour: 3, style: 'thin', step: true, at: [0, 1], values: [1, 2], notes: null },
  ],
  band: { low: 'eaten', high: 'given', colour: 3, label: 'Uneaten' },
  guides: [], markers: [{ at: 86400, label: 'Today', listed: true }, { at: 172800, label: 'Target reached', listed: false }],
  spans: [], ahead: 86400, range: [0, 172800],
  keys: [{ label: 'Feed given', colour: 1, style: 'line' }, { label: 'Uneaten', colour: 3, style: 'band' },
    { label: 'Entered', colour: null, style: 'points' }],
  said: [], caption: '', empty: 'No day is planned.',
};

test('a series is put on the chart\'s axis: its values at its points, nothing elsewhere, a break where the server said', () => {
  const [given, eaten, measured, again] = CHART.series.map((each) => seriesOf(CHART, each));
  assert.deepEqual(given?.values, [undefined, 6.08, 0]);
  assert.deepEqual(eaten?.values, [undefined, 4.86, null]);
  assert.deepEqual([measured?.points, measured?.hollow, measured?.notes], [true, true, ['Weighed', undefined, undefined]]);
  assert.deepEqual([again?.thin, again?.step, again?.points], [true, true, undefined]);
  assert.equal(given?.notes, undefined);
});

test('the band lies between its two series; the keys and the markers as the server gave them', () => {
  assert.deepEqual(bandOf(CHART), { low: [undefined, 4.86, null], high: [undefined, 6.08, 0], series: 3 });
  assert.equal(bandOf({ ...CHART, band: null }), undefined);
  assert.deepEqual(keysOf(CHART), [{ label: 'Feed given', style: 'line', series: 1 }, { label: 'Uneaten', style: 'band', series: 3 },
    { label: 'Entered', style: 'points' }]);
  assert.deepEqual(markersOf(CHART), [{ at: 86400, label: 'Today', listed: true }, { at: 172800, label: 'Target reached' }]);
});

test('a key is drawn as its series: its colour, or the ink for a key of every colour, and its style', () => {
  const html = renderToStaticMarkup(<ChartFrame title="Feed" label="Feed" keys={keysOf(CHART)}>x</ChartFrame>);
  assert.match(html, /<li class="ui-chart-key" data-series="1"><span>Feed given<\/span><\/li>/);
  assert.match(html, /<li class="ui-chart-key" data-series="3" data-mark="band"><span>Uneaten<\/span><\/li>/);
  assert.match(html, /<li class="ui-chart-key" data-mark="points"><span>Entered<\/span><\/li>/);
});

test('a dotted series and its key: the third look of a colour (the 11th to 15th unit of a batch plan)', () => {
  // P2-6: five colours plain, then dashed, then dotted: fifteen lines told apart before any repeats
  const dotted = { key: 'unit-11', label: 'T-11', colour: 1 as const, style: 'dotted' as const, step: false, at: [0], values: [60], notes: null };
  assert.deepEqual([seriesOf(CHART, dotted)?.dotted, seriesOf(CHART, dotted)?.dashed], [true, undefined]);
  const html = renderToStaticMarkup(<ChartFrame title="Units" label="Units"
    keys={keysOf({ ...CHART, keys: [{ label: 'T-11', colour: 1, style: 'dotted' }] })}>x</ChartFrame>);
  assert.match(html, /<li class="ui-chart-key" data-series="1" data-mark="dotted"><span>T-11<\/span><\/li>/);
});
