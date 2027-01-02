// The announcer of the line of state (frontend/strip.ts): only a rise is said, of the alarms and of whether they are checked; the
// clock's zone. Test code only.
import { test } from 'node:test';
import assert from 'node:assert/strict';

import { elsewhere, risen } from './strip.js';

test('a rise is said, a fall, the same and the first answer are not', () => {
  const at = (alarms: string, watch = ''): Record<string, string> => ({ alarms, watch });
  assert.deepEqual(risen(at(''), at('warning')), ['alarms']);
  assert.deepEqual(risen(at(''), at('critical')), ['alarms']);
  assert.deepEqual(risen(at('warning'), at('critical')), ['alarms']);
  assert.deepEqual(risen(at('critical'), at('warning')), []);
  assert.deepEqual(risen(at('warning'), at('')), []);
  assert.deepEqual(risen(at('critical'), at('critical')), []);
  assert.deepEqual(risen(null, at('critical', 'critical')), []);                  // the first answer after the page was drawn
  assert.deepEqual(risen(at('critical'), at('critical', 'critical')), ['watch']);  // the alarm worker stopped
  assert.deepEqual(risen(at('', 'warning'), at('', 'critical')), ['watch']);
  assert.deepEqual(risen(at('', 'critical'), at('')), []);
});

test('the clock says its zone only where it keeps another time', () => {
  const at = new Date('2027-01-01T12:00:00Z');
  const own = Intl.DateTimeFormat().resolvedOptions().timeZone;
  assert.equal(elsewhere(own, at), false);
  assert.equal(elsewhere('Pacific/Kiritimati', at) && elsewhere('Pacific/Pago_Pago', at), true);
  assert.equal(elsewhere('', at), true);                                           // none said: the clock says it whole
});
