// The sea chemistry map's questions, tile queue, colour ends and days (frontend/islands/lib/seamap.ts). Test code only.
import { test } from 'node:test';
import assert from 'node:assert/strict';

import { addDays, ask, askJson, finer, meets, middle, NoAnswer, pause, Queue, readDay, readEnds, readHistory, readNumber, say, seconds, shown, sourceOf, type HistoryOf } from './seamap.js';

const never = new AbortController().signal;
const answering = (...statuses: number[]) => {
  const asked: string[] = [];
  const get = (async (url: string) => {
    asked.push(url);
    const status = statuses[Math.min(asked.length, statuses.length) - 1] ?? 200;
    return new Response(JSON.stringify(status === 200 ? { ok: 1 } : { error: 'why' }), { status, headers: { 'content-type': 'application/json' } });
  }) as unknown as typeof fetch;
  return { asked, get };
};

test('a busy server is asked again, later each time, and its answer is taken', async () => {
  const { asked, get } = answering(503, 503, 200);
  const pauses: number[] = [];
  const response = await ask('/x', never, get, async (ms) => { pauses.push(ms); });
  assert.equal(response.status, 200);
  assert.equal(asked.length, 3);
  assert.deepEqual(pauses, [300, 600]);
  assert.equal(pause(20), 5000);
});

test('a server busy for good is given up, its own words are the error', async () => {
  const { asked, get } = answering(503);
  await assert.rejects(askJson('/x', never, get, async () => {}), (error: Error) => error instanceof NoAnswer && error.message === 'why');
  assert.equal(asked.length, 7);
});

test('a server that waits its turn is asked for as long as that takes, minutes', async () => {
  let asked = 0;
  const get = (async () => {
    asked += 1;
    return asked < 40 ? new Response('{}', { status: 503, headers: { 'retry-after': '1' } }) : new Response('{}', { status: 200 });
  }) as unknown as typeof fetch;
  assert.equal((await ask('/x', never, get, async () => {})).status, 200);
  assert.equal(asked, 40);
});

test('a refusal is not asked again', async () => {
  const { asked, get } = answering(400);
  await assert.rejects(askJson('/x', never, get), NoAnswer);
  assert.equal(asked.length, 1);
});

test('a page instead of an answer (signed out meanwhile) is no answer', async () => {
  const get = (async () => new Response('<html>', { status: 200, headers: { 'content-type': 'text/html' } })) as unknown as typeof fetch;
  await assert.rejects(askJson('/x', never, get), NoAnswer);
});

test('the queue runs no more than its limit at once, and a job left before its turn never starts', async () => {
  const queue = new Queue(2);
  let now = 0;
  let most = 0;
  const started: number[] = [];
  const job = (n: number) => async () => {
    started.push(n);
    now += 1;
    most = Math.max(most, now);
    await new Promise((done) => { setTimeout(done, 5); });
    now -= 1;
    return n;
  };
  const left = new AbortController();
  const jobs = [1, 2, 3, 4, 5].map((n) => queue.run(job(n), n === 4 ? left.signal : never).catch(() => 'left'));
  left.abort();
  assert.deepEqual(await Promise.all(jobs), [1, 2, 3, 'left', 5]);
  assert.equal(most, 2);
  assert.deepEqual(started, [1, 2, 3, 5]);
  assert.equal(await queue.run(job(6), never), 6);          // the places are free again
});

test('the colour ends are two numbers, the lower first, above zero on a logarithmic scale', () => {
  assert.equal(readNumber(' 7,5 '), 7.5);
  assert.equal(readNumber('7,5,1'), null);
  assert.equal(readNumber(''), null);
  assert.deepEqual(readEnds('7', '11', false), [7, 11]);
  assert.equal(readEnds('11', '7', false), null);
  assert.equal(readEnds('0', '10', true), null);
  assert.deepEqual(readEnds('0', '10', false), [0, 10]);
  assert.equal(middle(7, 11, false), 9);
  assert.equal(middle(0.1, 10, true), 1);
});

test('a layer counts where its area and the map share water', () => {
  const aegean: [number, number, number, number] = [22, 35, 30, 41];
  assert.equal(meets([-5.6, 30.1, 36.3, 46], aegean), true);
  assert.equal(meets([-180, 50, 180, 90], aegean), false);
  assert.equal(meets([30, 35, 40, 41], aegean), false);          // side by side
});

test('a near tile is drawn from the tile its cells are a pixel in, with its neighbours round an edge', () => {
  // zoom 7 from zoom 4: 8 times as large, 32 of the source's pixels and a margin
  const inside = sourceOf(66, 33, 7, 4);
  assert.deepEqual(inside.parts, [{ x: 8, y: 4, left: 2 - 64, top: 2 - 32 }]);
  assert.deepEqual([inside.side, inside.scale, inside.left, inside.top], [37, 8, -16, -16]);
  // a tile at the source tile's corner needs the three beside it, so the colours meet across the edge
  assert.deepEqual(sourceOf(64, 32, 7, 4).parts.map(({ x, y }) => [x, y]), [[7, 3], [8, 3], [7, 4], [8, 4]]);
  // round the back of the world, and nothing above its top
  assert.deepEqual(sourceOf(0, 0, 5, 4).parts.map(({ x, y }) => [x, y]), [[15, 0], [0, 0]]);
  // two tiles side by side sample the same source at their common edge
  const [one, next] = [sourceOf(66, 33, 7, 4), sourceOf(67, 33, 7, 4)];
  const at = (source: typeof one, pixel: number) => (pixel - source.left) / source.scale - (source.parts[0]?.left ?? 0);
  assert.equal(at(one, 256), at(next, 0));
});

test('an axis over days that lie close together has the decimals to tell its lines apart', () => {
  assert.equal(finer([8.7, null, 8.87], 1), 2);
  assert.equal(finer([8.06, 8.09], 2), 3);
  assert.equal(finer([2, 14], 1), 1);
  assert.equal(finer([8.5, 9.6], 1), 2);                         // lines at 8.75 and 9.25
  assert.equal(finer([5, 5], 1), 1);
  assert.equal(finer([null], 1), 1);
  assert.equal(finer([1, 1.0000001], 1), 4);
});

test('a history is read part by part, each part told, until nothing is left', async () => {
  const kept = (left: number): HistoryOf => ({ days: [], series: [], left });
  const told: number[] = [];
  const parts = [kept(90), kept(0)];
  await readHistory(async () => kept(180), async () => parts.shift() ?? kept(-1), (now) => told.push(now.left));
  assert.deepEqual(told, [180, 90, 0]);
  // what is all kept is not asked for
  await readHistory(async () => kept(0), async () => assert.fail('asked'), () => undefined);
  // a part that brings nothing new ends it, it is not asked for ever; what was told stays
  let asked = 0;
  await assert.rejects(readHistory(async () => kept(5), async () => { asked += 1; return kept(5); }, () => undefined), NoAnswer);
  assert.equal(asked, 1);
});

test('days', () => {
  assert.equal(addDays('2026-12-31', 1), '2027-01-01');
  assert.equal(addDays('2026-03-01', -1), '2026-02-28');
  assert.equal(readDay('5.1.2027'), '2027-01-05');
  assert.equal(readDay('31.02.2026'), null);
  assert.equal(readDay('01/02/2026'), null);
  assert.equal(shown('2026-12-28'), '28.12.2026');
  assert.equal(seconds('1970-01-02'), 86400);
  assert.equal(say('%(days)s days at %(site)s', { days: 3, site: 'A%(days)s' }), '3 days at A%(days)s');
});
