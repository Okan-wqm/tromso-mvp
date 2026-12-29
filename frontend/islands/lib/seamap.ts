// What the sea chemistry map's island works with, apart from the map itself so the tests can run it without a browser
// (seamap.test.ts): the questions to this server, asked again while it is busy; the tiles' queue; the colour ends a
// person types; days. Nothing here knows Copernicus: every address is this server's.

export interface MapSite {
  id: string; code: string; name: string; latitude: number; longitude: number; region: string;
  /** the depth its history is kept at, what its feeding reads the temperature from, and where that is changed ('' without the right) */
  depth: number; temperatureSource: string; editUrl: string;
  /** whether its history is kept: an open sea cage site's */
  keeps: boolean;
}
export interface Quantity {
  key: string; name: string; unit: string; decimals: number; kind: 'satellite' | 'model'; kindText: string; help: string;
  log: boolean; ranges: Record<string, [number, number]>;
}
export interface LayerRow {
  number: number; name: string; area: [number, number, number, number]; day: string; dayText: string; older: boolean;
  grid: string; forecast: boolean; link: string; doi: string; depth: number | null;
  /** The zoom at which a pixel is about a cell: nearer, the layer can be drawn smoothly from its tiles there. */
  cellZoom: number;
}
/** `colours`: the colour map the tiles are drawn with, lowest first, as the server read it from the service. */
export interface Layers { layers: LayerRow[]; colours: string[]; down: number }
export interface WaterRow {
  key: string; name: string; unit: string; kind: string; kindText: string; value: number | null; text: string;
  reason?: string; failed?: boolean; dayText?: string; older?: boolean; forecast?: boolean; depth?: string; source?: string;
  grid?: string; where?: string; instead?: string; link?: string;
}
export interface DaysOf { days: string[]; values: (number | null)[]; failed: number; empty: number; reason: string; of: WaterRow | null }

/** The kept history of a site: `values` of each quantity go with `days` (null: no figure, or not read yet); `left` days are
 *  still to be read; `spans` go with the page's rows (the last 7 days, today, …). */
export interface HistoryRow {
  key: string; name: string; unit: string; decimals: number; values: (number | null)[]; spans: { text: string; sub: string }[];
  reason: string; source: string; notes: string[];
}
export interface HistoryOf { days: string[]; series: HistoryRow[]; left: number }

/** A site's history as it is kept, then read further part by part until nothing is left; `told` hears of each part. Throws
 *  what the server said when a part does not come; stops (with what is left) when a part brought nothing new. */
export async function readHistory(kept: () => Promise<HistoryOf>, fill: () => Promise<HistoryOf>, told: (now: HistoryOf) => void): Promise<void> {
  let now = await kept();
  told(now);
  while (now.left > 0) {
    const next = await fill();
    told(next);
    if (next.left >= now.left) throw new NoAnswer('');
    now = next;
  }
}

/** The server said why it has no answer (its words), or none came. */
export class NoAnswer extends Error {}

export const BUSY = 503;
const TRIES = 7;
const TURNS = 60;                                    // of a server that is busy with others' questions: about five minutes

const wait = (ms: number, signal: AbortSignal): Promise<void> => new Promise((done, stop) => {
  const timer = setTimeout(done, ms);
  signal.addEventListener('abort', () => { clearTimeout(timer); stop(signal.reason); }, { once: true });
});

/** How long before the `attempt`th new try (0, 1, …): 0.3 s, doubled each time, 5 s at most. */
export const pause = (attempt: number): number => Math.min(5000, 300 * 2 ** attempt);

/** The answer to a GET of this server; a 503 is asked again: a few times when Copernicus does not answer, for as long as it
 *  takes when the server only waits its turn (a 503 with Retry-After: other people's questions come first). */
export async function ask(url: string, signal: AbortSignal, get: typeof fetch = fetch, sleep = wait): Promise<Response> {
  for (let attempt = 0; ; attempt += 1) {
    const response = await get(url, { signal, credentials: 'same-origin' });
    if (response.status !== BUSY || attempt + 1 >= (response.headers.has('retry-after') ? TURNS : TRIES)) return response;
    await sleep(pause(attempt), signal);
  }
}

export async function askJson<T>(url: string, signal: AbortSignal, get: typeof fetch = fetch, sleep = wait): Promise<T> {
  const response = await ask(url, signal, get, sleep);
  const isJson = (response.headers.get('content-type') ?? '').includes('application/json');
  if (!isJson) throw new NoAnswer('');
  const body = await response.json() as T & { error?: string };
  if (!response.ok) throw new NoAnswer(body.error ?? '');
  return body;
}

/** At most `limit` jobs at once, in the order they came; a job whose signal is aborted before its turn never starts. */
export class Queue {
  private running = 0;
  private readonly waiting: (() => void)[] = [];

  constructor(private readonly limit: number) {}

  async run<T>(job: () => Promise<T>, signal: AbortSignal): Promise<T> {
    if (this.running >= this.limit) await new Promise<void>((turn) => { this.waiting.push(turn); });
    else this.running += 1;
    try {
      signal.throwIfAborted();
      return await job();
    } finally {
      const next = this.waiting.shift();
      if (next) next();                         // the place is handed over, never free in between
      else this.running -= 1;
    }
  }
}

export function query(values: Record<string, string | number>): string {
  return new URLSearchParams(Object.entries(values).map(([key, value]) => [key, String(value)])).toString();
}

/** The decimals a chart's axis needs so that two of its lines never read the same: more than the figure's own when the days
 *  lie close together, 4 at most, and one more where the lines may stand a quarter apart (8.75 is not 8.8). */
export function finer(values: readonly (number | null)[], decimals: number): number {
  const known = values.filter((value): value is number => value !== null);
  const range = Math.max(...known) - Math.min(...known);
  if (!(range > 0)) return decimals;
  const apart = Math.ceil(-Math.log10(range / 8));
  const quarters = range / (2.5 * 10 ** -apart);              // how many such lines the range would hold; the axis draws 3 to 5
  return Math.max(decimals, Math.min(4, quarters > 3.2 && quarters < 5.5 ? apart + 1 : apart));
}

const SIDE = 256;
const MARGIN = 2;                                    // pixels round the part drawn, so the colours meet across its edges

export interface Part { x: number; y: number; left: number; top: number }
export interface Source { side: number; parts: Part[]; left: number; top: number; scale: number }

/** What a tile of `zoom` is drawn from in the tiles of a lower zoom `from`: a square of `side` pixels put together from
 *  `parts` (the tiles, each with its place on it), then drawn `scale` times as large with its corner at `left`, `top`. */
export function sourceOf(x: number, y: number, zoom: number, from: number): Source {
  const scale = 2 ** (zoom - from);
  const count = 2 ** from;
  const [across, down] = [(x * SIDE) / scale, (y * SIDE) / scale];
  const [west, north] = [Math.floor(across) - MARGIN, Math.floor(down) - MARGIN];
  const side = Math.ceil(SIDE / scale) + 1 + 2 * MARGIN;
  const parts: Part[] = [];
  for (let row = Math.floor(north / SIDE); row * SIDE < north + side; row += 1) {
    if (row < 0 || row >= count) continue;                          // past the map's top or bottom
    for (let column = Math.floor(west / SIDE); column * SIDE < west + side; column += 1) {
      parts.push({ x: ((column % count) + count) % count, y: row, left: column * SIDE - west, top: row * SIDE - north });
    }
  }
  return { side, parts, left: (west - across) * scale, top: (north - down) * scale, scale };
}

/** A number as a person types it, with a comma or a point; null for anything else. */
export function readNumber(text: string): number | null {
  const plain = text.trim().replace(',', '.');
  return /^-?\d+(\.\d+)?$/.test(plain) ? Number(plain) : null;
}

/** The two ends of the colours as typed, or null when they are not a range (`log`: both above zero). */
export function readEnds(low: string, high: string, log: boolean): [number, number] | null {
  const ends = [readNumber(low), readNumber(high)];
  if (ends[0] === null || ends[1] === null || ends[0] >= ends[1] || (log && ends[0] <= 0)) return null;
  return [ends[0], ends[1]];
}

/** The figure halfway along the colours. */
export const middle = (low: number, high: number, log: boolean): number => (log ? Math.sqrt(low * high) : (low + high) / 2);

type Area = [number, number, number, number];         // west, south, east, north
/** Whether two areas share water. */
export const meets = (a: Area, b: Area): boolean => a[0] < b[2] && b[0] < a[2] && a[1] < b[3] && b[1] < a[3];

const DAY = 86400000;
export const addDays = (iso: string, days: number): string => new Date(Date.parse(`${iso}T00:00:00Z`) + days * DAY).toISOString().slice(0, 10);
export const seconds = (iso: string): number => Date.parse(`${iso}T00:00:00Z`) / 1000;
export const shown = (iso: string): string => iso.split('-').reverse().join('.');

/** dd.mm.yyyy (or ISO) as ISO; null when it is no day. */
export function readDay(text: string): string | null {
  const parts = /^(\d{1,2})\.(\d{1,2})\.(\d{4})$/.exec(text.trim());
  const iso = parts ? `${parts[3]}-${String(parts[2]).padStart(2, '0')}-${String(parts[1]).padStart(2, '0')}` : text.trim();
  if (!/^\d{4}-\d{2}-\d{2}$/.test(iso)) return null;
  const at = Date.parse(`${iso}T00:00:00Z`);
  return Number.isNaN(at) || new Date(at).toISOString().slice(0, 10) !== iso ? null : iso;
}

/** Fills %(name)s in the server's words. */
export const say = (text: string, values: Record<string, string | number>): string =>
  text.replace(/%\((\w+)\)s/g, (whole, name: string) => (name in values ? String(values[name]) : whole));
