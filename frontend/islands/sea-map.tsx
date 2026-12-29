// Operations › Sea chemistry map (seamap/views.py `page`): Copernicus Marine's oxygen, pH, chlorophyll and more at the
// farm's sites, and the kept history of the temperature and the oxygen their feeding is planned from (lib/seahistory.tsx).
// Three plates from one choice (a site, a quantity, a day, a depth), which is the address: a map of the
// water round the site in the quantity's colours, the site's water (every quantity, each with its source, day and
// distance; a row chooses what the map shows), and the quantity day by day with the forecast dashed. The place is always a
// site's own, given on its page: the map stays on it, closer or wider, and is not moved about. Every word and figure of a
// value comes from the server; the browser asks no other address.
import { useEffect, useId, useRef, useState } from 'react';
import { circleMarker, control, LatLngBounds, map as leafletMap, tooltip, type LayerGroup, layerGroup, type Map as LeafletMap } from 'leaflet';
import 'leaflet/dist/leaflet.css';

import { Button, ChartFrame, Chip, EmptyState, ErrorState, LinkButton, LoadingState, Notice, Plate, Plates } from './ui/index.js';
import { mount } from './ui/mount.js';
import { SeriesChart } from './ui/SeriesChart.js';
import { useDateInputs } from './lib/dates.js';
import { formatNumber } from './lib/series.js';
import { SeaHistory, type HistoryWords } from './lib/seahistory.js';
import { ServerTiles } from './lib/seatiles.js';
import { addDays, askJson, finer, meets, middle, query, Queue, readDay, readEnds, say, seconds, shown, type DaysOf, type Layers,
  type MapSite, type Quantity, type WaterRow } from './lib/seamap.js';

type Words = Record<'site' | 'quantity' | 'day' | 'depth' | 'today' | 'earlier' | 'later' | 'waterAt'
  | 'reading' | 'readingMap' | 'mapIncomplete' | 'again' | 'failed' | 'noLayer' | 'forecast' | 'colours' | 'to' | 'reset'
  | 'badColours' | 'badColoursLog' | 'days' | 'back' | 'csv' | 'noDays' | 'ahead' | 'daysEmpty' | 'drawn' | 'smooth' | 'cells' | 'smoothNote' | 'daysFailed' | 'map' | 'zoomIn' | 'zoomOut'
  | 'unplaced' | 'unknownSite' | 'point' | 'noSites' | 'sites' | 'credit' | 'baseCredit' | 'about' | 'noValue' | 'badDay' | 'lowest' | 'highest', string>;

export interface SeaMapProps {
  sites: MapSite[]; unplaced: number; sitesUrl: string; quantities: Quantity[]; depths: { value: number; label: string }[];
  back: number[]; today: string; locale: string; chosen: Record<'site' | 'quantity' | 'day' | 'depth', string>;
  home: string; csrfToken: string; words: Words; history: HistoryWords;
}

const TILES_AT_ONCE = 4;              // the base map's and the layers' together: the server has few places (SEAMAP_TILE_SLOTS)
const ZOOM = { site: 7, least: 3, most: 12 };

/** What a question gave: nothing yet, the answer, or why there is none (kept with the question it belongs to). */
interface Asked<T> { of: string; answer: T | null; error: string | null }

/** Asks `url` (null: nothing to ask) and asks again when it changes or `turn` moves; an answer to an older question is dropped. */
function useAnswer<T>(url: string | null, turn: number, queue: Queue): Asked<T> {
  const [state, setState] = useState<Asked<T>>({ of: '', answer: null, error: null });
  useEffect(() => {
    if (url === null) return undefined;
    const leave = new AbortController();
    setState({ of: url, answer: null, error: null });
    queue.run(() => askJson<T>(url, leave.signal), leave.signal).then(
      (answer) => { if (!leave.signal.aborted) setState({ of: url, answer, error: null }); },
      (error: Error) => { if (!leave.signal.aborted) setState({ of: url, answer: null, error: error.message }); });
    return () => leave.abort();
  }, [url, turn, queue]);
  return state;
}

function Legend({ colours, quantity, ends, locale }: { colours: Layers['colours']; quantity: Quantity; ends: [number, number]; locale: string }) {
  const id = useId();
  const say3 = [ends[0], middle(ends[0], ends[1], quantity.log), ends[1]].map((value) => formatNumber(value, quantity.decimals, locale));
  const some = colours.filter((_colour, index) => index % 8 === 0 || index === colours.length - 1);
  return (
    <div className="sea-legend">
      <svg className="sea-legend-bar" viewBox="0 0 100 6" preserveAspectRatio="none" aria-hidden="true">
        <defs><linearGradient id={id}>
          {some.map((colour, index) => <stop key={index} offset={index / Math.max(1, some.length - 1)} stopColor={colour} />)}
        </linearGradient></defs>
        <rect width="100" height="6" fill={`url(#${id})`} />
      </svg>
      <div className="sea-legend-figures">{say3.map((text, index) => <span key={index}>{text}{index === 2 && quantity.unit ? ` ${quantity.unit}` : ''}</span>)}</div>
    </div>
  );
}

function Water({ rows, chosen, choose, words }: { rows: WaterRow[]; chosen: string; choose: (key: string) => void; words: Words }) {
  return (
    <ul className="sea-water">
      {rows.map((row) => (
        <li key={row.key}>
          <button type="button" className="sea-water-row" aria-pressed={row.key === chosen} onClick={() => choose(row.key)}>
            <span className="sea-water-name">{row.name}</span>
            <span className="sea-water-value">
              {row.value === null ? <Chip kind="nodata">{words.noValue}</Chip> : <><strong>{row.text}</strong>{row.unit ? ` ${row.unit}` : ''}</>}
            </span>
            <span className="sea-water-source">
              {row.value === null ? row.reason : [row.kindText, row.older ? '' : row.dayText, row.depth, row.where, row.instead].filter(Boolean).join(' · ')}
            </span>
            {row.older || row.forecast ? (
              <span className="sea-water-mark">{row.older ? <Chip kind="stale">{row.dayText}</Chip> : <Chip kind="note">{words.forecast}</Chip>}</span>
            ) : null}
          </button>
        </li>
      ))}
    </ul>
  );
}

function SeaMap(props: SeaMapProps) {
  const { words, sites } = props;
  const first = sites.find((each) => each.id === props.chosen.site) ?? sites[0];
  if (first) return <SiteWater {...props} first={first} />;
  return <EmptyState title={words.noSites}>{props.sitesUrl ? <a href={props.sitesUrl}>{words.sites}</a> : null}</EmptyState>;
}

function SiteWater(props: SeaMapProps & { first: MapSite }) {
  const { words, quantities, sites, home, today } = props;
  const [site, setSite] = useState(props.first);
  const stranger = props.chosen.site !== '' && props.chosen.site !== props.first.id && site === props.first;      // an old link
  const region = site.region;
  const [key, setKey] = useState(() => (quantities.some((each) => each.key === props.chosen.quantity) ? props.chosen.quantity : quantities[0]?.key ?? ''));
  const [day, setDay] = useState(() => readDay(props.chosen.day) ?? today);
  const [typed, setTyped] = useState(() => shown(day));
  const [badDay, setBadDay] = useState(false);
  const [depth, setDepth] = useState(() => (props.depths.some((each) => String(each.value) === props.chosen.depth) ? Number(props.chosen.depth) : 0));
  const [back, setBack] = useState(props.back[0] ?? 30);
  const [turn, setTurn] = useState(0);
  const [tiles, setTiles] = useState({ asked: 0, failed: 0 });
  const [smooth, setSmooth] = useState(true);
  const [ground, setGround] = useState({ asked: 0, failed: 0 });             // the same of the base map's tiles
  const base = useRef<ServerTiles | null>(null);
  const [view, setView] = useState<[number, number, number, number] | null>(null);       // what the map shows: west, south, east, north
  const [own, setOwn] = useState<Record<string, [number, number]>>({});           // colours a person set, per quantity and waters
  const quantity = quantities.find((each) => each.key === key) as Quantity;
  const endsKey = `${key}/${region}`;
  const standard = quantity.ranges[region] ?? Object.values(quantity.ranges)[0] as [number, number];
  const ends = own[endsKey] ?? standard;
  const [endsTyped, setEndsTyped] = useState<[string, string] | null>(null);
  const badEnds = endsTyped !== null && readEnds(endsTyped[0], endsTyped[1], quantity.log) === null;

  const [data] = useState(() => new Queue(1));                 // one question of values at a time: the server has few places
  const [pictures] = useState(() => new Queue(TILES_AT_ONCE));
  const box = useRef<HTMLDivElement>(null);
  const map = useRef<LeafletMap | null>(null);
  const drawn = useRef<LayerGroup | null>(null);
  const marks = useRef<LayerGroup | null>(null);
  const bar = useDateInputs<HTMLDivElement>();

  const layersUrl = `${home}layers/?${query({ quantity: key, day, depth, low: ends[0], high: ends[1] })}`;
  const at = { site: site.id, day, depth };
  const daysQuery = query({ quantity: key, ...at, back });
  const layers = useAnswer<Layers>(layersUrl, turn, data);
  const water = useAnswer<{ rows: WaterRow[] }>(`${home}water/?${query(at)}`, turn, data);
  const days = useAnswer<DaysOf>(`${home}days/?${daysQuery}`, turn, data);

  // the choice is the address
  useEffect(() => {
    const address = new URL(window.location.href);
    const values: Record<string, string> = { site: site.id, quantity: key, day: day === today ? '' : day, depth: depth ? String(depth) : '' };
    for (const [name, value] of Object.entries(values)) {
      if (value) address.searchParams.set(name, value);
      else address.searchParams.delete(name);
    }
    window.history.replaceState(window.history.state, '', address);
  }, [site, key, day, depth, today]);

  // the map itself, once: it stays on its site, so nothing drags it (the page scrolls past it), + and − bring it closer or wider
  useEffect(() => {
    if (!box.current) return undefined;
    const made = leafletMap(box.current, { zoomControl: false, minZoom: ZOOM.least, maxZoom: ZOOM.most, dragging: false, keyboard: false,
      boxZoom: false, doubleClickZoom: false, scrollWheelZoom: false, touchZoom: 'center' });
    made.attributionControl.setPrefix(false);
    control.zoom({ zoomInTitle: words.zoomIn, zoomOutTitle: words.zoomOut }).addTo(made);
    control.scale({ imperial: false }).addTo(made);
    const told = {
      asked: () => setGround((now) => ({ ...now, asked: now.asked + 1 })),
      ended: (failed: boolean) => setGround((now) => ({ asked: now.asked - 1, failed: now.failed + (failed ? 1 : 0) })),
    };
    base.current = new ServerTiles((c) => `${home}base/${c.z}/${c.x}/${c.y}.png`, pictures, told,
      { zIndex: 1, className: 'sea-base', attribution: words.baseCredit });
    base.current.addTo(made);
    drawn.current = layerGroup().addTo(made);
    marks.current = layerGroup().addTo(made);
    made.on('moveend', () => {
      const seen = made.getBounds();
      setView([seen.getWest(), seen.getSouth(), seen.getEast(), seen.getNorth()]);
    });
    made.setView([site.latitude, site.longitude], ZOOM.site);
    map.current = made;
    return () => { map.current = null; made.remove(); };
    // eslint-disable-next-line react-hooks/exhaustive-deps -- the map is made once; what changes on it is drawn below
  }, []);

  // the quantity's layers, the first of the catalogue on top
  const rows = layers.of === layersUrl ? layers.answer?.layers : undefined;
  useEffect(() => {
    const group = drawn.current;
    if (!group) return undefined;
    group.clearLayers();
    setTiles({ asked: 0, failed: 0 });
    if (!rows) return undefined;
    let mine = true;
    const told = {
      asked: () => { if (mine) setTiles((now) => ({ ...now, asked: now.asked + 1 })); },
      ended: (failed: boolean) => { if (mine) setTiles((now) => ({ asked: now.asked - 1, failed: now.failed + (failed ? 1 : 0) })); },
    };
    for (const row of rows) {
      const [west, south, east, north] = row.area;
      const asks = query({ day: row.day, depth, low: ends[0], high: ends[1] });
      group.addLayer(new ServerTiles((c) => `${home}tile/${key}/${row.number}/${c.z}/${c.x}/${c.y}.png?${asks}`, pictures, told, {
        zIndex: 100 - row.number, className: 'sea-layer', attribution: words.credit,
        bounds: new LatLngBounds([south, west], [Math.min(north, 85), east]) }, smooth ? row.cellZoom : undefined));
    }
    return () => { mine = false; };
    // the ends, the depth and the quantity are in `rows` (its question holds them)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [rows, turn, smooth]);

  // the sites and the chosen point
  useEffect(() => {
    const group = marks.current;
    if (!group) return;
    group.clearLayers();
    for (const each of sites) {
      const isChosen = each.id === site.id;
      const name = document.createElement('span');
      name.textContent = each.name;                    // text, never markup: a site's name is a person's words
      const mark = circleMarker([each.latitude, each.longitude], { radius: isChosen ? 9 : 7, className: isChosen ? 'sea-site sea-site-chosen' : 'sea-site', bubblingMouseEvents: false })
        .bindTooltip(tooltip({ permanent: isChosen, direction: 'top', offset: [0, -8] }).setContent(name))
        .on('click', () => { setSite(each); })
        .addTo(group);
      mark.getElement()?.setAttribute('tabindex', '-1');        // for the pointer: the keyboard's way is the list of sites
    }
  }, [sites, site]);

  // on another site the map is that site's
  useEffect(() => { map.current?.setView([site.latitude, site.longitude], ZOOM.site); }, [site]);

  const goDay = (iso: string) => { setDay(iso); setTyped(shown(iso)); setBadDay(false); };
  const typeDay = (text: string) => {
    const read = readDay(text);
    setBadDay(read === null);
    if (read !== null) goDay(read);
  };
  const setEnds = () => {
    const read = endsTyped && readEnds(endsTyped[0], endsTyped[1], quantity.log);
    if (read) { setOwn({ ...own, [endsKey]: read }); setEndsTyped(null); }
  };
  const again = () => {
    setTurn((now) => now + 1);
    if (ground.failed > 0) { setGround((now) => ({ ...now, failed: 0 })); base.current?.redraw(); }
  };
  const chooseQuantity = (next: string) => { setKey(next); setEndsTyped(null); };

  const legendColours = layers.answer?.colours ?? [];
  const inView = (rows ?? []).filter((row) => view === null || meets(row.area, view));
  const drawing = layers.error === null && (layers.answer === null || tiles.asked + ground.asked > 0);
  const chart = days.answer;
  const figures = (chart?.values ?? []).filter((value): value is number => value !== null);
  const figure = (value: number) => `${formatNumber(value, quantity.decimals, props.locale)} ${quantity.unit}`.trim();
  return (
    <>
      <div ref={bar} className="ui-toolbar">
        <label>{words.site}
          <select value={site.id} onChange={(event) => { const next = sites.find((each) => each.id === event.target.value); if (next) setSite(next); }}>
            {sites.map((each) => <option key={each.id} value={each.id}>{each.name}</option>)}
          </select>
        </label>
        <label>{words.quantity}
          <select value={key} onChange={(event) => chooseQuantity(event.target.value)}>
            {quantities.map((each) => <option key={each.key} value={each.key}>{each.name}</option>)}
          </select>
        </label>
        <label>{words.day}
          <input type="text" data-date-input="day" autoComplete="off" value={typed} aria-invalid={badDay || undefined}
            onChange={(event) => setTyped(event.target.value)} onBlur={(event) => typeDay(event.target.value)}
            onKeyDown={(event) => { if (event.key === 'Enter') typeDay(event.currentTarget.value); }} />
        </label>
        <span className="ui-segmented" role="group" aria-label={words.day}>
          <button type="button" className="ui-btn" aria-label={words.earlier} onClick={() => goDay(addDays(day, -1))}>−1</button>
          <button type="button" className="ui-btn" aria-pressed={day === today} onClick={() => goDay(today)}>{words.today}</button>
          <button type="button" className="ui-btn" aria-label={words.later} onClick={() => goDay(addDays(day, 1))}>+1</button>
        </span>
        <label>{words.depth}
          <select value={depth} onChange={(event) => setDepth(Number(event.target.value))}>
            {props.depths.map((each) => <option key={each.value} value={each.value}>{each.label}</option>)}
          </select>
        </label>
      </div>
      {badDay ? <Notice tone="critical">{words.badDay}</Notice> : null}
      {stranger ? <Notice tone="warning">{say(words.unknownSite, { site: props.first.name })}</Notice> : null}
      <Plates>
        <Plate title={quantity.name} span={8} badge={<Chip kind="neutral">{quantity.kindText}</Chip>} meta={site.name}>
          <div className="sea-frame">
            <div ref={box} className="sea-map" role="region" aria-label={words.map} />
            <p className="sea-state" role="status">{drawing ? words.readingMap : ''}</p>
          </div>
          <div className="sea-foot">
            <Legend colours={legendColours} quantity={quantity} ends={ends} locale={props.locale} />
            <div className="ui-toolbar sea-ends">
              <span className="ui-segmented" role="group" aria-label={words.drawn}>
                <button type="button" className="ui-btn" aria-pressed={smooth} onClick={() => setSmooth(true)}>{words.smooth}</button>
                <button type="button" className="ui-btn" aria-pressed={!smooth} onClick={() => setSmooth(false)}>{words.cells}</button>
              </span>
              <label>{words.colours}
                <input type="text" inputMode="decimal" size={6} value={endsTyped?.[0] ?? formatPlain(ends[0], props.locale)} aria-invalid={badEnds || undefined}
                  onChange={(event) => setEndsTyped([event.target.value, endsTyped?.[1] ?? formatPlain(ends[1], props.locale)])}
                  onBlur={setEnds} onKeyDown={(event) => { if (event.key === 'Enter') setEnds(); }} />
              </label>
              <label>{words.to}
                <input type="text" inputMode="decimal" size={6} value={endsTyped?.[1] ?? formatPlain(ends[1], props.locale)} aria-invalid={badEnds || undefined}
                  onChange={(event) => setEndsTyped([endsTyped?.[0] ?? formatPlain(ends[0], props.locale), event.target.value])}
                  onBlur={setEnds} onKeyDown={(event) => { if (event.key === 'Enter') setEnds(); }} />
              </label>
              {own[endsKey] || endsTyped ? (
                <Button onPress={() => { const rest = { ...own }; delete rest[endsKey]; setOwn(rest); setEndsTyped(null); }}>{words.reset}</Button>
              ) : null}
            </div>
            {badEnds ? <p className="ui-field-error">{quantity.log ? words.badColoursLog : words.badColours}</p> : null}
            {layers.error !== null ? <ErrorState title={words.mapIncomplete} retryLabel={words.again} onRetry={again}>{layers.error}</ErrorState> : null}
            {layers.error === null && tiles.failed + ground.failed + (layers.answer?.down ?? 0) > 0 ? (
              <ErrorState title={words.mapIncomplete} retryLabel={words.again} onRetry={again} />
            ) : null}
            {rows && inView.length === 0 ? <Notice tone="warning">{words.noLayer}</Notice> : null}
            {smooth ? <p className="help">{words.smoothNote}</p> : null}
            {quantity.help ? <p className="help">{quantity.help}</p> : null}
            {inView.length ? (
              <ul className="sea-sources">
                {inView.map((row) => (
                  <li key={row.number}><a href={row.link} rel="noreferrer">{row.name}</a> · {row.dayText}{row.forecast ? ` (${words.forecast})` : ''} · {row.grid}{row.depth !== null ? ` · ${formatNumber(row.depth, row.depth < 10 && row.depth % 1 ? 1 : 0, props.locale)} m` : ''} · doi:{row.doi}</li>
                ))}
              </ul>
            ) : null}
          </div>
        </Plate>
        <Plate title={say(words.waterAt, { site: site.name })} span={4} meta={shown(day)}>
          {water.error !== null ? <ErrorState title={words.failed} retryLabel={words.again} onRetry={again}>{water.error}</ErrorState>
              : water.answer === null ? <LoadingState label={words.reading} lines={8} />
                : <Water rows={water.answer.rows} chosen={key} choose={chooseQuantity} words={words} />}
          <p className="help">{words.about}</p>
          {props.unplaced ? <p className="help">{say(words.unplaced, { count: props.unplaced })}{props.sitesUrl ? <> <a href={props.sitesUrl}>{words.sites}</a></> : null}</p> : null}
        </Plate>
        {site.keeps ? <SeaHistory site={site} home={home} today={today} locale={props.locale} csrfToken={props.csrfToken} queue={data} history={props.history} words={words} /> : null}
        <Plate title={say(words.days, { quantity: quantity.name })} span={12} meta={site.name}>
          <div className="ui-toolbar">
            <span className="ui-segmented" role="group" aria-label={words.day}>
              {props.back.map((each) => <button key={each} type="button" className="ui-btn" aria-pressed={each === back} onClick={() => setBack(each)}>{say(words.back, { days: each })}</button>)}
            </span>
            {figures.length ? <LinkButton href={`${home}days/csv/?${daysQuery}`} icon="download">{words.csv}</LinkButton> : null}
          </div>
          {days.error !== null ? <ErrorState title={words.failed} retryLabel={words.again} onRetry={again}>{days.error}</ErrorState>
              : chart === null ? <LoadingState label={words.reading} />
                : figures.length === 0 ? <EmptyState title={words.noDays}>{chart.reason}</EmptyState> : (
                  <>
                    {chart.failed ? <Notice tone="warning">{say(words.daysFailed, { days: chart.failed })}</Notice> : null}
                    {chart.empty ? <Notice>{say(words.daysEmpty, { days: chart.empty })}</Notice> : null}
                    <ChartFrame title={[quantity.name, chart.of?.source].filter(Boolean).join(' · ')} label={say(words.days, { quantity: quantity.name })}
                      values={[[words.lowest, figure(Math.min(...figures))], [words.highest, figure(Math.max(...figures))]]}
                      caption={[chart.of?.kindText, chart.of?.grid, chart.of?.depth, chart.of?.where, quantity.kind === 'model' ? words.ahead : ''].filter(Boolean).join(' · ')}>
                      <SeriesChart times={chart.days.map(seconds)} unit={quantity.unit} emptyLabel={words.noDays} height={240} daily zone="UTC"
                        decimals={finer(chart.values, quantity.decimals)} locale={props.locale} readout={words.point} pattern={`{} ${quantity.unit}`} {...(quantity.kind === 'model' ? { ahead: seconds(today) } : {})}
                        series={[{ label: quantity.name, series: 1, values: chart.values }]} />
                    </ChartFrame>
                  </>
                )}
        </Plate>
      </Plates>
      <p className="help">{words.credit}. {words.baseCredit}.</p>
    </>
  );
}

/** A number as its own digits in the page's language, for a box it is typed in. */
function formatPlain(value: number, locale: string): string {
  return new Intl.NumberFormat(locale, { useGrouping: false, maximumFractionDigits: 6 }).format(value);
}

mount('sea-map', SeaMap);
