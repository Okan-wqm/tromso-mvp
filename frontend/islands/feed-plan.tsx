// Operations › Feeding › Feed plan, its charts (inventory/feed_plan_page.py `charts_props`), in both looks: a chart per
// site and feed of the projected stock at the end of each day, from today to the horizon, against 0 (critical) and the
// reorder level (warning), the order-by day and the day it runs out marked. Every value is the server's, finished: the
// days' moments on the site's clock, the kilos rounded, the words. The island only places them; a projected stock is a
// line of the days planned, never bridged past them, on a time axis of whole days (FP1-8).
import { ChartFrame, Chip, Plate, Plates } from './ui/index.js';
import { mount } from './ui/mount.js';
import { SeriesChart, type Limit, type Marker } from './ui/SeriesChart.js';

type Status = 'critical' | 'warning' | 'ok';

interface FeedChart {
  key: string;
  title: string;
  href: string;
  label: string;
  now: string;
  status: Status;
  statusText: string;
  times: number[];
  stock: number[];
  limits: Limit[];
  markers: Marker[];
  said: [string, string][];
  unit: string;
  zone: string;
  range: [number, number];
  caption: string;
  height?: number;
}

export interface FeedPlanProps {
  charts: FeedChart[];
  words: { stock: string; empty: string; open: string };
}

function FeedPlan({ charts, words }: FeedPlanProps) {
  const span = charts.length === 1 ? 12 : 6;
  return (
    <Plates>
      {charts.map((chart) => (
        <Plate key={chart.key} span={span} title={chart.title}
          badge={<Chip kind={chart.status}>{chart.statusText}</Chip>}
          {...(charts.length > 1 ? { link: { href: chart.href, label: words.open } } : {})}>
          <ChartFrame title={words.stock} now={chart.now}
            {...(chart.status !== 'ok' ? { nowStatus: chart.status } : {})}
            values={chart.said} keys={[{ label: words.stock, series: 1 }]} caption={chart.caption}
            label={chart.label} interactive={chart.markers.length > 0}>
            <SeriesChart times={chart.times} series={[{ label: words.stock, series: 1, values: chart.stock }]}
              unit={chart.unit} emptyLabel={words.empty} limits={chart.limits} markers={chart.markers}
              range={chart.range} zone={chart.zone} decimals={1} daily height={chart.height ?? 220} />
          </ChartFrame>
        </Plate>
      ))}
    </Plates>
  );
}

mount('feed-plan', FeedPlan);
