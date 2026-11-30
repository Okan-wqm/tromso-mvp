// A page's finished charts (core/chartprops.py): each a plate holding a ChartFrame (its title, the chart in words for a
// screen reader, its keys and caption) round a SeriesChart, in the plates' grid (a chart of span 6 beside another from
// 1100 px, the whole width below). The growth plan's charts (farm/harvest/plan_charts.py: in the list page, ListPage
// `charts`, and in the classic look's `charts` island) and a feeding table's values over the weight (a record's page,
// core/formpanels.py `charts`). The server finishes everything; this only places and draws.
import { ChartFrame } from './ChartFrame.js';
import { Plate, Plates } from './Plate.js';
import { SeriesChart } from './SeriesChart.js';
import { bandOf, keysOf, markersOf, seriesOf, type ChartsProps, type FinishedChart } from './charts-parts.js';

export type { ChartsProps, FinishedChart } from './charts-parts.js';

function Drawn({ chart, locale, readout }: { chart: FinishedChart; locale: string; readout: string }) {
  const series = chart.series.map((each) => seriesOf(chart, each));
  const markers = markersOf(chart);
  const envelope = bandOf(chart);
  const axis = chart.axis.kind === 'quantity' ? chart.axis : undefined;
  return (
    <Plate span={chart.span} label={chart.title}>
      <ChartFrame title={chart.title} label={chart.label} values={chart.said} keys={keysOf(chart)} caption={chart.caption}
        interactive={markers.some((marker) => !marker.listed)}>
        <SeriesChart times={chart.times} series={series} unit={chart.unit} decimals={chart.decimals} pattern={chart.pattern}
          locale={locale} readout={readout} emptyLabel={chart.empty} markers={markers} guides={chart.guides} spans={chart.spans}
          {...(chart.axis.kind === 'time' ? { zone: chart.axis.zone, daily: Boolean(chart.axis.daily) } : {})} {...(axis ? { axis } : {})}
          {...(chart.ahead !== null ? { ahead: chart.ahead } : {})} {...(chart.range ? { range: chart.range } : {})}
          {...(envelope ? { envelope } : {})} {...(typeof chart.floor === 'number' ? { floor: chart.floor } : {})} />
      </ChartFrame>
    </Plate>
  );
}

export function Charts({ label, charts, locale, readout }: ChartsProps) {
  return (
    <div className="ui-charts" role="group" aria-label={label}>
      <Plates>
        {charts.map((chart) => <Drawn key={chart.key} chart={chart} locale={locale} readout={readout} />)}
      </Plates>
    </div>
  );
}
