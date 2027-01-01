// The parts of a series chart that need no browser and no style sheet (frontend/islands/ui/SeriesChart.tsx draws
// with them): its types, the value and time axes' rules and the marks over the canvas. Apart from SeriesChart, which
// loads uPlot's style sheet, so that the tests can render them without a bundler (series-chart.test.tsx).
import uPlot from 'uplot';

export interface Series {
  label: string;
  /** the categorical colour 1..5 */
  series: 1 | 2 | 3 | 4 | 5;
  /** points only (manual samples), or a line (a sensor) */
  points?: boolean;
  /** a value worked out, not measured: a line drawn dashed */
  dashed?: boolean;
  /** points drawn hollow (a value worked out per sample, not measured) */
  hollow?: boolean;
  /** a line worked out again from another start (the plan re-anchored at a measured point): thin and dashed */
  thin?: boolean;
  /** a line in its colour's third look, dotted (a batch plan's 11th to 15th unit, after the plain and the dashed) */
  dotted?: boolean;
  /** a value held up to the next point, then a step (a feeding table read with a step at each band's edge) */
  step?: boolean;
  /** null: a gap, the line breaks there; undefined: no value of this series at that moment (another series has one) */
  values: (number | null | undefined)[];
  /** the words of a value, said in the readout when the pointer is at its moment (how a weight was measured) */
  notes?: (string | null | undefined)[];
}

export type Severity = 'warning' | 'critical';

export interface Zone {
  /** the lower edge (null: the bottom of the chart) */
  from: number | null;
  /** the upper edge (null: the top of the chart) */
  to: number | null;
  status: Severity;
}

export interface Limit {
  value: number;
  status: Severity;
  label: string;
}

export interface Marker {
  at: number;
  /** what happened, in words: the mark's accessible name and its hover and focus label */
  label: string;
  status?: Severity;
  /** where the record is read (a feeding's list, an alarm's detail): the mark is then a link */
  href?: string;
  /** the moment is listed beside the chart, a link there (Tank › Water's events): its mark is for the pointer only, no
   *  Tab stop; a marker of the chart's own (a sensor moved, calibrated) keeps its Tab stop */
  listed?: boolean;
}

/** A marker placed on the drawing, in CSS pixels of the chart's box. */
interface PlacedMark {
  marker: Marker;
  x: number;
}

export interface Overlay {
  width: number;
  height: number;
  top: number;
  bottom: number;
  marks: PlacedMark[];
}

export type SeriesColour = 1 | 2 | 3 | 4 | 5;

/** A chart's envelope: each bucket's lowest and highest, a light band behind its mean. */
export interface Envelope { low: (number | null | undefined)[]; high: (number | null | undefined)[]; series: SeriesColour }

export function hasValues(series: Series[]): boolean {
  return series.some((each) => each.values.some((value) => value !== null && value !== undefined));
}

const two = (value: number): string => String(value).padStart(2, '0');

/** A tick of the time axis on the site's clock: dd.mm at a midnight, HH:MM at any other time (never one day twice). */
export function clockText(seconds: number, zone: string | undefined): string {
  const date = zone ? uPlot.tzDate(new Date(seconds * 1000), zone) : new Date(seconds * 1000);
  const day = `${two(date.getDate())}.${two(date.getMonth() + 1)}`;
  const time = `${two(date.getHours())}:${two(date.getMinutes())}`;
  return time === '00:00' ? day : time;
}

/** The value axis's extent: the values, and every limit or guide the person must see the values against. */
export function extent(series: Series[], envelope: Envelope | undefined, limits: (Limit | Guide)[]): [number, number] {
  const values = [...series.flatMap((each) => each.values), ...(envelope ? [...envelope.low, ...envelope.high] : []),
    ...limits.map((limit) => limit.value)].filter((value): value is number => typeof value === 'number' && Number.isFinite(value));
  if (!values.length) return [0, 1];
  const low = Math.min(...values);
  const high = Math.max(...values);
  const margin = (high - low) * 0.08 || Math.max(Math.abs(high) * 0.05, 0.5);
  return [low - margin, high + margin];
}

/** The markers' marks over the canvas: a handle at the top of the line to hover or focus (24 px across), the line lit and
 *  the label beside it while it is. `listed` (every mark) or a marker's own `listed`: the moment is listed beside the
 *  chart, its mark is for the pointer only.
 *  Exported for its tests. */
export function Marks({ overlay, listed = false }: { overlay: Overlay; listed?: boolean }) {
  return (
    <svg className="ui-chart-marks" width={overlay.width} height={overlay.height}
      viewBox={`0 0 ${overlay.width} ${overlay.height}`}>
      {overlay.marks.map(({ marker, x }, index) => {
        const end = x > overlay.width / 2;            // a label in the right half reads to the left of its line
        const body = (
          <>
            <title>{marker.label}</title>
            <line className="ui-chart-mark-hit" x1={x} y1={overlay.top} x2={x} y2={overlay.bottom} />
            <circle className="ui-chart-mark-handle" cx={x} cy={overlay.top + 4} r="12" />
            <text className="ui-chart-mark-label" x={end ? x - 14 : x + 14} y={overlay.top + 8}
              textAnchor={end ? 'end' : 'start'} aria-hidden="true">{marker.label}</text>
          </>
        );
        const key = `${marker.at}-${index}`;
        if (listed || marker.listed) {
          return <g key={key} className="ui-chart-mark" aria-hidden="true" data-status={marker.status}>{body}</g>;
        }
        return marker.href ? (
          <a key={key} className="ui-chart-mark" href={marker.href} aria-label={marker.label} data-status={marker.status}>
            {body}
          </a>
        ) : (
          <g key={key} className="ui-chart-mark" tabIndex={0} role="img" aria-label={marker.label} data-status={marker.status}>
            {body}
          </g>
        );
      })}
    </svg>
  );
}

/** A labelled line across the chart at a value (a target weight): in the ink, dotted, its label at the right end. */
export interface Guide {
  value: number;
  label: string;
}

/** A labelled stretch of the x axis (the fasting days), tinted in the ink behind the values, its label over it when it fits. */
export interface Span {
  from: number;
  to: number;
  label: string;
}

/** An x axis of a quantity instead of time (a fish's weight): its unit on the axis, its decimals, its value as the page
 *  writes it ('{} g'), and its scale (`asinh`: logarithmic away from zero, linear near it, so 0.2 g and 5 kg are both
 *  legible). */
export interface QuantityAxis {
  unit: string;
  decimals: number;
  pattern: string;
  scale?: 'linear' | 'asinh';
}

/** A figure as the page's language writes it, with its decimals, in its pattern ('{} g', Turkish '%{}'). */
export function figure(value: number, decimals: number, locale: string, pattern = '{}'): string {
  const text = new Intl.NumberFormat(locale, { minimumFractionDigits: decimals, maximumFractionDigits: decimals }).format(value);
  return pattern.replace('{}', text);
}

/** A moment as a day on the site's clock, dd.mm.yyyy, with HH:MM when it is not the day's start. */
export function dayText(seconds: number, zone: string | undefined, dateOnly = false): string {
  const date = zone ? uPlot.tzDate(new Date(seconds * 1000), zone) : new Date(seconds * 1000);
  const day = `${two(date.getDate())}.${two(date.getMonth() + 1)}.${date.getFullYear()}`;
  const time = `${two(date.getHours())}:${two(date.getMinutes())}`;
  return time === '00:00' || dateOnly ? day : `${day} ${time}`;
}

/** A point's fill: a value measured filled with its colour (as its key draws it), one worked out hollow, the surface
 *  inside: the two never look alike. */
export function pointFill(series: Series, colour: string, surface: string): string {
  return series.hollow ? surface : colour;
}

/** A quantity axis's ticks with none below the axis's lowest value labelled (an arcsinh scale puts ticks either side of
 *  0: no weight under 0 g), null where uPlot labels none. */
export function withinScale(splits: (number | null)[], lowest: number | undefined): (number | null)[] {
  return splits.map((split) => (split === null || (lowest !== undefined && split < lowest) ? null : split));
}

/** A split of a log-like axis (arcsinh: uPlot splits it at every 1–9 × 10ⁿ) by its rank: 0 a power of ten (or 0), 1 a
 *  5 × 10ⁿ, 2 a 2 × 10ⁿ, null any other (never labelled). */
function roundRank(split: number): number | null {
  if (split === 0) return 0;
  const size = Math.abs(split);
  const mantissa = size / 10 ** Math.floor(Math.log10(size) + 1e-9);
  const near = (value: number) => Math.abs(mantissa - value) < 1e-6;
  return near(1) || near(10) ? 0 : near(5) ? 1 : near(2) ? 2 : null;
}

/** The labels of a quantity axis that can be read (P2-3, P3-5); the rest '' (uPlot keeps their gridline). Labelled by
 *  priority, each only where its label clears every label already chosen by `gap` px: the top of the axis's range
 *  first (on a log-like axis the weights of the bands lie there), then, on a log-like (arcsinh) axis, the powers of ten,
 *  the 5s and the 2s, from the top down (no other split is labelled), and on a linear axis the bottom, then the rest in
 *  order. `at`: each split's x in px (NaN where uPlot has none yet: then every candidate is labelled); `widths`: each
 *  label's width in px. */
export function spacedLabels(splits: (number | null)[], texts: string[], at: number[], widths: number[],
  { logLike = false, gap = 8 }: { logLike?: boolean; gap?: number } = {}): string[] {
  const candidates = splits.flatMap((split, index) => {
    if (split === null || !texts[index]) return [];
    const rank = logLike ? roundRank(split) : 0;
    return rank === null ? [] : [{ index, split, rank }];
  });
  if (!candidates.length) return splits.map(() => '');
  const top = candidates.reduce((best, each) => (each.split > best.split ? each : best));
  const bottom = candidates.reduce((best, each) => (each.split < best.split ? each : best));
  const rest = candidates.filter((each) => each !== top);
  const order = [top, ...(logLike ? rest.sort((a, b) => a.rank - b.rank || b.split - a.split)
    : [...rest.filter((each) => each === bottom), ...rest.filter((each) => each !== bottom)])];
  const chosen = new Set<number>();
  const boxes: [number, number][] = [];
  for (const { index } of order) {
    const x = at[index] ?? NaN;
    if (!Number.isFinite(x)) { chosen.add(index); continue; }
    const half = (widths[index] ?? 0) / 2;
    const box: [number, number] = [x - half, x + half];
    if (boxes.some(([left, right]) => box[0] < right + gap && box[1] > left - gap)) continue;
    boxes.push(box);
    chosen.add(index);
  }
  return splits.map((_split, index) => (chosen.has(index) ? texts[index] ?? '' : ''));
}

/** One line uPlot draws: a series, or the part of a series' line before or from `ahead`. */
export interface DrawnLine {
  /** the index of its series in `series` */
  of: number;
  values: (number | null | undefined)[];
  /** the part ahead of `ahead`: drawn dashed */
  ahead: boolean;
}

/** The lines uPlot draws for `series`: a series as it is, but a plain line (not points, not already dashed or thin) is
 *  cut at `ahead` into the part up to it (drawn as it is) and the part from it on (drawn dashed), the moment `ahead`
 *  in both so the two parts meet. Nothing is worked out: each part holds the series' own values, the other moments none. */
export function linesOf(times: number[], series: Series[], ahead: number | undefined): DrawnLine[] {
  return series.flatMap((each, of): DrawnLine[] => {
    if (ahead === undefined || each.points || each.dashed || each.thin || each.dotted) return [{ of, values: each.values, ahead: false }];
    const part = (keep: (time: number) => boolean) => each.values.map((value, index) => {
      const time = times[index];
      return time !== undefined && keep(time) ? value : (value === undefined ? undefined : null);
    });
    // a part is drawn when it has a value on its own side of `ahead` (the moment itself only joins the two)
    const has = (keep: (time: number) => boolean) => each.values.some((value, index) => {
      const time = times[index];
      return value !== null && value !== undefined && time !== undefined && keep(time);
    });
    return [...(has((time) => time < ahead) ? [{ of, values: part((time) => time <= ahead), ahead: false }] : []),
      ...(has((time) => time > ahead) ? [{ of, values: part((time) => time >= ahead), ahead: true }] : [])];
  });
}

/** The indexes of a line's values that stand alone: the value before and the one after are a gap (null), or there is none (the
 *  line's first or last). A line through one point draws nothing, so each is drawn as a dot of its own: a pH of 6.2 between
 *  two hours without a value is seen. Another series' moment (undefined) is no gap. */
export function lonePoints(values: (number | null | undefined)[]): number[] {
  const own = values.flatMap((value, index) => (value === undefined ? [] : [{ index, value }]));
  return own.filter(({ value }, at) => value !== null && (own[at - 1]?.value ?? null) === null && (own[at + 1]?.value ?? null) === null)
    .map(({ index }) => index);
}

/** What the readout under a chart says for the moment at `index`: its x, then each series with a value there, its value
 *  as the page writes it and the words of that point (how a weight was measured). '' where no series has a value. */
export function readoutText(index: number, times: number[], series: Series[], format: (value: number) => string,
  xText: (x: number) => string): string {
  const x = times[index];
  if (x === undefined) return '';
  const said = series.flatMap((each) => {
    const value = each.values[index];
    if (value === null || value === undefined) return [];
    const note = each.notes?.[index];
    return [`${each.label} ${format(value)}${note ? ` (${note})` : ''}`];
  });
  return said.length ? `${xText(x)}: ${said.join(' · ')}` : '';
}
