// The kept history of the sea's temperature and oxygen at a site (seamap/views.py `history`), on the sea chemistry map's
// page: what the feeding of the days ahead is planned from. A table of the days that count for it (the last week, today,
// tomorrow, the next week, the same week a year ago) and a chart of each quantity on one time axis, the days ahead dashed.
// What is kept is drawn at once; what is not read yet is read part by part, with how much is left.
import { useEffect, useState } from 'react';

import { ChartFrame, EmptyState, ErrorState, LinkButton, LoadingState, Notice, Plate, Table } from '../ui/index.js';
import { SeriesChart } from '../ui/SeriesChart.js';
import { askJson, finer, query, readHistory, say, seconds, type HistoryOf, type MapSite, type Queue } from './seamap.js';

export interface HistoryWords {
  title: string; back: { days: number; label: string }[]; spans: string[]; left: string; stopped: string; period: string;
  reads: string; change: string; about: string;
}
interface Shared { failed: string; again: string; reading: string; csv: string; noDays: string; ahead: string; point: string }

export function SeaHistory({ site, home, today, locale, csrfToken, queue, history, words }: {
  site: MapSite; home: string; today: string; locale: string; csrfToken: string; queue: Queue; history: HistoryWords; words: Shared;
}) {
  const [found, setFound] = useState<HistoryOf | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [turn, setTurn] = useState(0);
  const [back, setBack] = useState(history.back[1]?.days ?? 365);

  useEffect(() => {
    const leave = new AbortController();
    const post: typeof fetch = (url, init) => fetch(url, { ...init, method: 'POST', body: new URLSearchParams({ site: site.id, csrfmiddlewaretoken: csrfToken }) });
    setFound(null);
    setError(null);
    readHistory(
      () => askJson<HistoryOf>(`${home}history/?${query({ site: site.id })}`, leave.signal),
      // a part at a time in the page's one line for values: the map's own questions go between two parts
      () => queue.run(() => askJson<HistoryOf>(`${home}history/fill/`, leave.signal, post), leave.signal),
      (now) => { if (!leave.signal.aborted) setFound(now); },
    ).catch((reason: Error) => { if (!leave.signal.aborted) setError(reason.message); });
    return () => leave.abort();
  }, [site.id, home, csrfToken, queue, turn]);

  const retry = () => setTurn((now) => now + 1);
  const start = found ? Math.max(0, found.days.indexOf(today) - back) : 0;
  const days = found?.days.slice(start) ?? [];
  const times = days.map(seconds);
  const range: [number, number] = [times[0] ?? 0, times[times.length - 1] ?? 1];
  const some = found?.series.filter((row) => row.values.some((value) => value !== null)) ?? [];
  return (
    <Plate title={history.title} span={12} meta={`${site.name} · ${site.depth} m`}>
      <div className="ui-toolbar">
        <span className="ui-segmented" role="group" aria-label={history.period}>
          {history.back.map((each) => <button key={each.days} type="button" className="ui-btn" aria-pressed={each.days === back} onClick={() => setBack(each.days)}>{each.label}</button>)}
        </span>
        {some.length ? <LinkButton href={`${home}history/csv/?${query({ site: site.id })}`} icon="download">{words.csv}</LinkButton> : null}
      </div>
      <div className="sea-history">
        <p>{say(history.reads, { source: site.temperatureSource })}{site.editUrl ? <> <a href={site.editUrl}>{history.change}</a></> : null}</p>
        {found && found.left > 0 && error === null ? <Notice><span role="status">{say(history.left, { days: found.left })}</span></Notice> : null}
        {error !== null ? <ErrorState title={found ? history.stopped : words.failed} retryLabel={words.again} onRetry={retry}>{error}</ErrorState> : null}
        {found === null && error === null ? <LoadingState label={words.reading} /> : null}
      </div>
      {found && some.length ? (
        <Table label={history.title} rows={history.spans.map((label, index) => ({ label, index }))} rowKey={(row) => row.label}
          columns={[
            { key: 'period', label: history.period, render: (row) => row.label },
            ...found.series.map((each) => ({
              key: each.key, label: `${each.name} (${each.unit})`, numeric: true,
              render: (row: { index: number }) => <>{each.spans[row.index]?.text || '–'}{each.spans[row.index]?.sub ? <span className="ui-sub">{each.spans[row.index]?.sub}</span> : null}</>,
            })),
          ]} />
      ) : null}
      {found ? (
        <div className="sea-history-charts">
          {found.series.map((each, index) => {
            const values = each.values.slice(start);
            const title = [each.name, each.source].filter(Boolean).join(' · ');
            if (each.reason) return <EmptyState key={each.key} title={each.name}>{each.reason}</EmptyState>;
            if (values.every((value) => value === null)) return null;
            return (
              <ChartFrame key={each.key} title={title} label={title} caption={[words.ahead, ...each.notes].join(' ')}
                values={history.spans.map((label, row) => [label, [each.spans[row]?.text, each.spans[row]?.sub].filter(Boolean).join(' · ') || '–'] as [string, string])}>
                <SeriesChart times={times} range={range} unit={each.unit} emptyLabel={words.noDays} height={220} daily zone="UTC" locale={locale}
                  readout={words.point} pattern={`{} ${each.unit}`}
                  decimals={finer(values, each.decimals)} ahead={seconds(today)} series={[{ label: each.name, series: index === 0 ? 1 : 2, values }]} />
              </ChartFrame>
            );
          })}
        </div>
      ) : null}
      <p className="help sea-history-about">{history.about}</p>
    </Plate>
  );
}
