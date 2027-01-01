// An interactive time series (frontend redesign, decision 3: uPlot, the one library for every interactive chart), drawn
// inside a ChartFrame. The values come from the server's series readers, finished: times in seconds, values or null.
// A null is a gap and is never bridged (spanGaps off); a value with a gap on both sides is a dot, its bucket's lowest to
// highest a bar behind it (a line or a band of one point draws nothing: `lonePoints`). Colours are the chart roles read from the page (--chart-s1 …
// --chart-s5, --chart-grid, --chart-tick-ink, --chart-warn, --chart-crit, --chart-stale), so the chart follows the
// person's theme; nothing is written as a style attribute (uPlot sizes its canvas through the CSSOM, which the
// Content-Security-Policy allows). No series with a value says `emptyLabel` in words instead of drawing an empty frame.
//
// What a water or sensor chart needs beyond the lines, all optional and all finished by the server:
//   - `envelope`: each bucket's lowest and highest, a light band behind its mean;
//   - `zones` and `limits`: the fish's limits, the band beyond each bound tinted (warning, critical) and each bound a
//     line with its label (warning dashed, critical solid);
//   - `gaps`: the stretches without a value, tinted and named, so a missing stretch is seen, never read as a flat line;
//   - `markers`: moments (a sensor moved, calibrated; a feeding, a treatment, an alarm), a vertical line each, and over
//     it a mark of its own (an SVG drawn over the canvas, placed by uPlot's valToPos): a handle at the top of its line,
//     24 px across (the line under it takes no pointer, so the cursor and the drag-zoom reach the whole plot), its label
//     shown on hover and on focus; named for a screen reader, reached with Tab and a link where the marker has an
//     address, unless `marksListed`: the same moments are listed beside the chart (Tank › Water's events, every one a
//     link there), which is then the keyboard's and the screen reader's path, and the marks are for the pointer only (a
//     window of many events never fills the Tab order with a stop per event per chart);
//   - a series `dashed` (a line) or `hollow` (points): a value worked out, not measured (NH₃-N);
//   - `range`: the window's edges, so charts on one time axis line up whatever their values;
//   - `zone` and `decimals`: the site's clock on the time axis (dd.mm at midnight, HH:MM otherwise) and the quantity's
//     decimals on the values.
// What a plan's chart needs besides (the growth plan, a feeding table over the weight), all optional:
//   - `ahead`: the moment from which a line is the plan ahead: each plain line is drawn as it is up to it and dashed from
//     it on (the past and the measured are never drawn like the plan ahead);
//   - a series `thin` (a line worked out again from another start: thin and dashed) or `step` (a value held up to the next
//     point, a step there);
//   - `guides`: labelled lines across the chart at a value (a target), in the ink, dotted;
//   - `spans`: labelled stretches of the x axis (the fasting days), tinted in the ink, the label over them when it fits;
//   - `axis`: an x axis of a quantity instead of time (a fish's weight; `asinh`: logarithmic away from zero);
//   - `readout` with `locale` and `pattern`: a line under the drawing that says, while the pointer is on the chart, the
//     x there and each series' value as the page writes it (the readout's words when it is not), with the words of a
//     point (`notes`: how a weight was measured). For the pointer only: the chart in words (ChartFrame `values`) and the
//     page's table are the screen reader's and the keyboard's path.
import { useEffect, useRef, useState } from 'react';
import uPlot from 'uplot';
import 'uplot/dist/uPlot.min.css';

import { clockText, dayText, extent, figure, hasValues, linesOf, lonePoints, Marks, pointFill, readoutText, spacedLabels, withinScale, type Envelope, type Guide, type Limit,
  type Marker, type Overlay, type QuantityAxis, type Series, type Span, type Zone } from './series-parts.js';

export { clockText, extent, hasValues, Marks };
export type { Envelope, Guide, Limit, Marker, Overlay, QuantityAxis, Series, SeriesColour, Severity, Span, Zone } from './series-parts.js';

export interface SeriesChartProps {
  /** the moments, seconds since 1970, shared by every series */
  times: number[];
  series: Series[];
  /** the unit of the values, on the axis ("mg/L") */
  unit: string;
  emptyLabel: string;
  height?: number;
  envelope?: Envelope;
  zones?: Zone[];
  limits?: Limit[];
  gaps?: [number, number][];
  gapLabel?: string;
  markers?: Marker[];
  /** the markers are listed beside the chart, each a link there: the marks are for the pointer only (no Tab stop) */
  marksListed?: boolean;
  range?: [number, number];
  /** the IANA zone the times are read on (the site's clock) */
  zone?: string;
  decimals?: number;
  /** the moment from which a plain line is the plan ahead, drawn dashed */
  ahead?: number;
  guides?: Guide[];
  spans?: Span[];
  /** an x axis of a quantity instead of time */
  axis?: QuantityAxis;
  /** the readout under the drawing: its words while the pointer is not on the chart (none: no readout) */
  readout?: string;
  /** the page's language, for the readout's and the axes' figures */
  locale?: string;
  /** a value as the page writes it ('{} g') */
  pattern?: string;
  /** the times are whole days: the time axis ticks whole days, never hours between them */
  daily?: boolean;
  /** the lowest the value axis goes (0 for a share or an amount that is never below it) */
  floor?: number;
}

function role(element: Element, name: string): string {
  return getComputedStyle(element).getPropertyValue(name).trim();
}


// The defaults: one identity each, so a chart without them is not built again on every render (they are in the effect's
// dependencies).
const NO_ZONES: Zone[] = [];
const NO_LIMITS: Limit[] = [];
const NO_GAPS: [number, number][] = [];
const NO_MARKERS: Marker[] = [];
const NO_GUIDES: Guide[] = [];
const DAY = 86400;
// a time axis of whole days: a tick a day at the closest, then 2, 3 days, a week, two, a month (uPlot reads 30 days as a
// month and 365 as a year, so those land on the first of the month and of the year on the site's clock)
const DAY_STEPS = [DAY, 2 * DAY, 3 * DAY, 7 * DAY, 14 * DAY, 30 * DAY, 60 * DAY, 90 * DAY, 180 * DAY, 365 * DAY];

/** The value axis's width for its longest figure in the tick's font ("10,400" never runs into the axis's label), never
 *  narrower than uPlot's own (50 px). */
/** The widths in px of `texts` in `font` (0 each without a canvas). */
function textWidths(font: string, texts: string[]): number[] {
  const context = document.createElement('canvas').getContext('2d');
  if (!context) return texts.map(() => 0);
  context.font = font;
  return texts.map((text) => context.measureText(text).width);
}

function valuesWidth(font: string, texts: string[]): number {
  const widths = textWidths(font, texts);
  return widths.every((width) => width === 0) ? 50 : Math.max(50, Math.ceil(Math.max(...widths)) + 26);
}
const NO_SPANS: Span[] = [];

export function SeriesChart({ times, series, unit, emptyLabel, height = 220, envelope, zones = NO_ZONES, limits = NO_LIMITS,
  gaps = NO_GAPS, gapLabel = '', markers = NO_MARKERS, marksListed = false, range, zone, decimals, ahead, guides = NO_GUIDES,
  spans = NO_SPANS, axis, readout, locale, pattern = '{}', daily = false, floor }: SeriesChartProps) {
  const box = useRef<HTMLDivElement>(null);
  const [overlay, setOverlay] = useState<Overlay | null>(null);
  const [hovered, setHovered] = useState<number | null>(null);
  const empty = !hasValues(series);
  useEffect(() => {
    const element = box.current;
    if (!element || empty) return undefined;
    const ink = role(element, '--chart-tick-ink');
    const grid = role(element, '--chart-grid');
    // the canvas's text in the product's face at the chart steps (--fs-chart-tick, --fs-chart-axis), not uPlot's system font
    const face = role(element, '--font-text');
    const tick = `${role(element, '--fs-chart-tick')} ${face}`;
    const axisFont = `600 ${role(element, '--fs-chart-axis')} ${face}`;
    const status = { warning: role(element, '--chart-warn'), critical: role(element, '--chart-crit') };
    const stale = role(element, '--chart-stale');
    const [lowest, high] = extent(series, envelope, [...limits, ...guides]);
    const low = floor !== undefined ? Math.max(lowest, floor) : lowest;
    // a quantity's axis runs over the values' own x (a log scale would round it out to the next power of ten)
    const xs = axis && times.length ? [times[0] ?? 0, times[times.length - 1] ?? 0] as [number, number] : undefined;
    const lines = linesOf(times, series, ahead);
    const shade = (u: uPlot, colour: string, alpha: number, x0: number, x1: number, y0: number, y1: number) => {
      const ctx = u.ctx;
      ctx.save();
      ctx.globalAlpha = alpha;
      ctx.fillStyle = colour;
      ctx.fillRect(Math.min(x0, x1), Math.min(y0, y1), Math.abs(x1 - x0), Math.abs(y1 - y0));
      ctx.restore();
    };
    const fillEnvelope = (u: uPlot) => {
      if (!envelope) return;
      const ctx = u.ctx;
      ctx.save();
      ctx.globalAlpha = 0.18;
      ctx.fillStyle = role(element, `--chart-s${envelope.series}`);
      let first = -1;
      const close = (last: number) => {
        for (let back = last; back >= first; back -= 1) {
          const value = envelope.low[back];
          const time = times[back];
          if (value !== null && value !== undefined && time !== undefined) {
            ctx.lineTo(u.valToPos(time, 'x', true), u.valToPos(value, 'y', true));
          }
        }
        ctx.closePath();
        ctx.fill();
        first = -1;
      };
      times.forEach((time, index) => {
        const upper = envelope.high[index];
        if (upper === undefined) return;                       // another series' moment: skipped, not a break
        if (upper === null) {                                  // a gap: the band ends here, never bridged
          if (first >= 0) close(index - 1);
          return;
        }
        const x = u.valToPos(time, 'x', true);
        const y = u.valToPos(upper, 'y', true);
        if (first < 0) { ctx.beginPath(); ctx.moveTo(x, y); first = index; } else ctx.lineTo(x, y);
      });
      if (first >= 0) close(times.length - 1);
      const wide = 4 * (devicePixelRatio || 1);
      for (const index of lonePoints(envelope.high)) {
        const x = u.valToPos(times[index] ?? 0, 'x', true);
        const [top, bottom] = [envelope.high[index] ?? 0, envelope.low[index] ?? 0].map((value) => u.valToPos(value, 'y', true)) as [number, number];
        ctx.fillRect(x - wide / 2, top, wide, bottom - top);
      }
      ctx.restore();
    };
    const behind = (u: uPlot) => {
      const { left, top, width, height: tall } = u.bbox;
      for (const each of zones) {
        const y0 = each.to === null ? top : u.valToPos(each.to, 'y', true);
        const y1 = each.from === null ? top + tall : u.valToPos(each.from, 'y', true);
        shade(u, status[each.status], each.status === 'critical' ? 0.14 : 0.12, left, left + width, y0, y1);
      }
      for (const [from, to] of gaps) shade(u, stale, 0.16, u.valToPos(from, 'x', true), u.valToPos(to, 'x', true), top, top + tall);
      for (const each of spans) shade(u, ink, 0.1, u.valToPos(each.from, 'x', true), u.valToPos(each.to, 'x', true), top, top + tall);
      fillEnvelope(u);
    };
    const over = (u: uPlot) => {
      const { left, top, width, height: tall } = u.bbox;
      const ctx = u.ctx;
      const scale = devicePixelRatio || 1;
      ctx.save();
      ctx.font = `${12 * scale}px ${getComputedStyle(element).fontFamily}`;
      for (const limit of limits) {
        const y = u.valToPos(limit.value, 'y', true);
        ctx.strokeStyle = status[limit.status];
        ctx.fillStyle = status[limit.status];
        ctx.lineWidth = scale;
        ctx.setLineDash(limit.status === 'warning' ? [6 * scale, 4 * scale] : []);
        ctx.beginPath();
        ctx.moveTo(left, y);
        ctx.lineTo(left + width, y);
        ctx.stroke();
        ctx.textAlign = 'right';                            // at the right end: the values' ticks stand at the left
        ctx.fillText(limit.label, left + width - 6 * scale, y - 4 * scale);
        ctx.textAlign = 'left';
      }
      ctx.strokeStyle = ink;
      ctx.fillStyle = ink;
      ctx.lineWidth = scale;
      ctx.setLineDash([2 * scale, 4 * scale]);
      for (const guide of guides) {
        const y = u.valToPos(guide.value, 'y', true);
        ctx.beginPath();
        ctx.moveTo(left, y);
        ctx.lineTo(left + width, y);
        ctx.stroke();
        ctx.textAlign = 'right';
        ctx.fillText(guide.label, left + width - 6 * scale, y - 4 * scale);
        ctx.textAlign = 'left';
      }
      for (const each of spans) {
        const x0 = u.valToPos(each.from, 'x', true);
        const x1 = u.valToPos(each.to, 'x', true);
        if (x1 - x0 > ctx.measureText(each.label).width + 8 * scale) {
          ctx.textAlign = 'center';
          ctx.fillText(each.label, (x0 + x1) / 2, top + 14 * scale);
          ctx.textAlign = 'left';
        }
      }
      ctx.setLineDash([2 * scale, 3 * scale]);
      for (const marker of markers) {
        const x = u.valToPos(marker.at, 'x', true);
        ctx.strokeStyle = marker.status ? status[marker.status] : ink;
        ctx.beginPath();
        ctx.moveTo(x, top);
        ctx.lineTo(x, top + tall);
        ctx.stroke();
      }
      if (gapLabel) {
        ctx.fillStyle = ink;
        ctx.setLineDash([]);
        for (const [from, to] of gaps) {
          const x0 = u.valToPos(from, 'x', true);
          const x1 = u.valToPos(to, 'x', true);
          if (x1 - x0 > ctx.measureText(gapLabel).width + 8 * scale) {
            ctx.textAlign = 'center';
            ctx.fillText(gapLabel, (x0 + x1) / 2, top + tall / 2);
            ctx.textAlign = 'left';
          }
        }
      }
      ctx.restore();
      placeMarks(u);
    };
    // The marks over the canvas: each marker inside the drawn time, at uPlot's own position of its moment (CSS pixels,
    // the plotting area's offset in the box added), redrawn with the chart (a zoom, a resize).
    const placeMarks = (u: uPlot) => {
      const host = element.getBoundingClientRect();
      const area = u.over.getBoundingClientRect();
      const left = area.left - host.left;
      const top = area.top - host.top;
      const [from, to] = [u.scales.x.min ?? -Infinity, u.scales.x.max ?? Infinity];
      const next: Overlay = {
        width: Math.round(host.width), height: Math.round(host.height), top: Math.round(top),
        bottom: Math.round(top + area.height),
        marks: markers.filter((marker) => marker.at >= from && marker.at <= to)
          .map((marker) => ({ marker, x: Math.round((left + u.valToPos(marker.at, 'x')) * 10) / 10 })),
      };
      setOverlay((was) => (was && JSON.stringify(was) === JSON.stringify(next) ? was : next));
    };
    const chart = new uPlot({
      width: Math.max(element.clientWidth, 200),
      height,
      legend: { show: false },
      cursor: { drag: { x: true, y: false } },
      ...(zone && !axis ? { tzDate: (seconds: number) => uPlot.tzDate(new Date(seconds * 1000), zone) } : {}),
      scales: {
        x: { time: !axis, ...(axis?.scale === 'asinh' ? { distr: 4 as const, asinh: 1, log: 10 as const } : {}),
          ...(range ? { range: (): uPlot.Range.MinMax => [range[0], range[1]] }
            : xs ? { range: (): uPlot.Range.MinMax => [xs[0], xs[1]] } : {}) },
        y: { range: (): uPlot.Range.MinMax => [low, high] },
      },
      axes: [
        axis ? { stroke: ink, font: tick, labelFont: axisFont, grid: { stroke: grid, width: 1 }, ticks: { stroke: grid, width: 1 },
          space: 56, label: axis.unit, filter: (u: uPlot, splits: number[]) => withinScale(splits, u.scales.x?.min ?? undefined),
          values: (u: uPlot, splits: (number | null)[]) => {
            // only the labels that can be read: none over another, the top of the range first (on an arcsinh axis a
            // 1, 2 or 5 × 10ⁿ only); the browser test reads them from the pixels drawn
            const texts = splits.map((split) => (split === null ? '' : figure(split, axis.decimals, locale ?? 'en')));
            const at = splits.map((split) => (split === null ? NaN : u.valToPos(split, 'x')));
            return spacedLabels(splits, texts, at, textWidths(tick, texts), { logLike: axis.scale === 'asinh' });
          } }
          : { stroke: ink, font: tick, grid: { stroke: grid, width: 1 }, ticks: { stroke: grid, width: 1 }, space: 64,
            ...(daily ? { incrs: DAY_STEPS } : {}),
            values: (_u: uPlot, splits: number[]) => splits.map((split) => clockText(split, zone)) },
        { stroke: ink, font: tick, labelFont: axisFont, grid: { stroke: grid, width: 1 }, ticks: { stroke: grid, width: 1 }, label: unit,
          ...(locale && decimals !== undefined ? { size: valuesWidth(tick, [low, high].map((value) => figure(value, decimals, locale))) } : {}),
          ...(decimals !== undefined ? { values: (_u: uPlot, splits: number[]) => splits.map((split) => (locale ? figure(split, decimals, locale) : split.toFixed(decimals))) } : {}) },
      ],
      hooks: { drawClear: [behind], draw: [over], ...(readout !== undefined ? { setCursor: [(u: uPlot) => setHovered(u.cursor.idx ?? null)] } : {}) },
      series: [
        {},
        ...lines.map(({ of, values, ahead: isAhead }) => {
          const each = series[of] as Series;
          const alone = lonePoints(values);
          return {
            label: each.label,
            stroke: role(element, `--chart-s${each.series}`),
            width: each.thin ? 1 : 2,
            spanGaps: false,
            ...(each.dashed || isAhead ? { dash: [6, 4] } : each.thin ? { dash: [3, 3] } : each.dotted ? { dash: [2, 3] } : {}),
            ...(each.points
              ? { paths: () => null, points: { show: true, size: 7, width: 2,
                fill: pointFill(each, role(element, `--chart-s${each.series}`), role(element, '--surface-sheet')) } }
              : { points: { show: false, filter: () => (alone.length ? alone : null), size: 6, width: 1,
                fill: role(element, `--chart-s${each.series}`) }, ...(each.step && uPlot.paths.stepped ? { paths: uPlot.paths.stepped({ align: 1 }) } : {}) }),
          };
        }),
      ],
    }, [times, ...lines.map((line) => line.values)], element);
    const resize = new ResizeObserver(() => chart.setSize({ width: Math.max(element.clientWidth, 200), height }));
    resize.observe(element);
    return () => { resize.disconnect(); chart.destroy(); };
  }, [times, series, unit, height, empty, envelope, zones, limits, gaps, gapLabel, markers, range, zone, decimals, ahead, guides,
    spans, axis, readout, locale, daily, floor]);
  if (empty) return <p className="ui-empty-text ui-chart-empty">{emptyLabel}</p>;
  const said = readout !== undefined && hovered !== null
    ? readoutText(hovered, times, series, (value) => figure(value, decimals ?? 2, locale ?? 'en', pattern),
      (x) => (axis ? figure(x, axis.decimals, locale ?? 'en', axis.pattern) : dayText(x, zone, daily)))
    : '';
  return (
    <div className="ui-series">
      <div ref={box} className="ui-series-plot" />
      {overlay && overlay.marks.length ? <Marks overlay={overlay} listed={marksListed} /> : null}
      {readout !== undefined ? <p className="ui-chart-readout" aria-hidden="true">{said || readout}</p> : null}
    </div>
  );
}
