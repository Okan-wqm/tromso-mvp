// The shared date box (frontend/date-input.ts, on core.widgets.DayInput, ClockInput and MomentInput): a date in the European shape,
// dd.mm.yyyy and HH:MM, is put with its leading zeros, the way the server reads it (owner rule); ISO is put so too, and a time
// that can only mean one (7.30, 0730). Any other shape (a slash, a dash, a two-digit year, a day's digits run together) is never
// reinterpreted: it stays as typed, for the server to refuse with the shape it wants, so 11/06/2026 can never silently become
// 11 June or 6 November. A moment needs its time.
import { test } from 'node:test';
import assert from 'node:assert/strict';

import { tidy } from './date-input.js';

test('a day in the European shape or ISO is put as dd.mm.yyyy', () => {
  for (const [typed, put] of [['6.11.2026', '06.11.2026'], ['06.11.2026', '06.11.2026'], [' 6.1.2026 ', '06.01.2026'],
    ['2026-11-06', '06.11.2026']]) {
    assert.equal(tidy(typed, 'day'), put, typed);
  }
});

test('a moment is put as dd.mm.yyyy HH:MM on the 24-hour clock', () => {
  for (const [typed, put] of [['6.11.2026 9:19', '06.11.2026 09:19'], ['06.11.2026 09:19', '06.11.2026 09:19'],
    ['2026-11-06T09:19', '06.11.2026 09:19'], ['2026-11-06 09:19', '06.11.2026 09:19'], ['6.11.2026 9.19', '06.11.2026 09:19'],
    ['6.11.2026 0919', '06.11.2026 09:19']]) {
    assert.equal(tidy(typed, 'moment'), put, typed);
  }
});

test('a time is put as HH:MM on the 24-hour clock, and what may mean two stays as typed', () => {
  for (const [typed, put] of [['7:30', '07:30'], ['7.30', '07:30'], [' 0730 ', '07:30'], ['23:59', '23:59'], ['', ''], ['730', '730'],
    ['7:30 pm', '7:30 pm'], ['24:00', '24:00'], ['7,30', '7,30'], ['6.11.2026', '6.11.2026']]) {
    assert.equal(tidy(typed, 'time'), put, typed);
  }
});

test('another shape, a two-digit year, an impossible day or a moment without its time stays as typed', () => {
  for (const typed of ['', '11/06/2026', '6/11/2026', '6-11-2026', '06112026', '6.11.26', '1.2.85', '31.02.2026',
    '6.13.2026', 'tomorrow', '6.11.2026 9:19']) {
    assert.equal(tidy(typed, 'day'), typed.trim(), typed);
  }
  for (const typed of ['6.11.2026', '6.11.2026 24:10', '6.11.2026 24:00', '6.11.2026 2400', '6.11.2026 919', '6.11.2026 9:5',
    '11/06/2026 09:19']) {
    assert.equal(tidy(typed, 'moment'), typed, typed);
  }
});
