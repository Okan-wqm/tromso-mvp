// The finished charts' types and their placing (core/chartprops.py writes them; Charts.tsx draws them), apart from the
// component so that the tests read them without a browser or uPlot's style sheet. Nothing is worked out here: every value,
// word and figure's pattern is the server's; a series' points are only put on the chart's one x axis.
import type { ChartKey } from './ChartFrame.js';
import type { Envelope, Guide, Marker, QuantityAxis, Series, SeriesColour, Span } from './series-parts.js';

export type ChartStyle = 'line' | 'dashed' | 'dotted' | 'thin' | 'points' | 'hollow';

export interface FinishedSeries {
  key: string;
  label: string;
  colour: SeriesColour;
  style: ChartStyle;
  step: boolean;
  /** the indexes of its points in the chart's `times` */
  at: number[];
  /** its value at each of them; null: a break, never bridged */
  values: (number | null)[];
  notes: (string | null)[] | null;
}

export interface FinishedChart {
  key: string;
  title: string;
  /** the drawing's accessible name */
  label: string;
  span: 12 | 6;
  axis: { kind: 'time'; zone: string; daily?: boolean } | ({ kind: 'quantity' } & QuantityAxis);
  unit: string;
  /** a value as the page writes it, '{}' the figure */
  pattern: string;
  decimals: number;
  times: number[];
  series: FinishedSeries[];
  band: { low: string; high: string; colour: SeriesColour; label: string } | null;
  guides: Guide[];
  markers: { at: number; label: string; listed: boolean }[];
  spans: Span[];
  ahead: number | null;
  range: [number, number] | null;
  /** the lowest the value axis goes (a share or an amount: 0); null: the values' own */
  floor?: number | null;
  keys: { label: string; colour: SeriesColour | null; style: ChartStyle | 'band' }[];
  said: [string, string][];
  caption: string;
  empty: string;
}

export interface ChartsProps {
  /** the charts' group name for a screen reader */
  label: string;
  charts: FinishedChart[];
  locale: string;
  /** the readout's words while the pointer is not on a chart */
  readout: string;
}

/** A series on the chart's x axis: its value at each of its points, nothing (undefined) at another series' moment. */
export function seriesOf(chart: FinishedChart, each: FinishedSeries): Series {
  const values: (number | null | undefined)[] = chart.times.map(() => undefined);
  const notes: (string | null | undefined)[] = chart.times.map(() => undefined);
  each.at.forEach((index, position) => {
    values[index] = each.values[position] ?? null;
    if (each.notes) notes[index] = each.notes[position] ?? null;
  });
  return {
    label: each.label, series: each.colour, values,
    ...(each.notes ? { notes } : {}),
    ...(each.style === 'points' || each.style === 'hollow' ? { points: true } : {}),
    ...(each.style === 'hollow' ? { hollow: true } : {}),
    ...(each.style === 'dashed' ? { dashed: true } : {}),
    ...(each.style === 'thin' ? { thin: true } : {}),
    ...(each.style === 'dotted' ? { dotted: true } : {}),
    ...(each.step ? { step: true } : {}),
  };
}

/** The band between two of the chart's series (the uneaten feed between the feed given and the feed eaten). */
export function bandOf(chart: FinishedChart): Envelope | undefined {
  if (!chart.band) return undefined;
  const low = chart.series.find((each) => each.key === chart.band?.low);
  const high = chart.series.find((each) => each.key === chart.band?.high);
  if (!low || !high) return undefined;
  return { low: seriesOf(chart, low).values, high: seriesOf(chart, high).values, series: chart.band.colour };
}

export function keysOf(chart: FinishedChart): ChartKey[] {
  return chart.keys.map((each) => ({ label: each.label, style: each.style, ...(each.colour ? { series: each.colour } : {}) }));
}

export function markersOf(chart: FinishedChart): Marker[] {
  return chart.markers.map((each) => ({ at: each.at, label: each.label, ...(each.listed ? { listed: true } : {}) }));
}
