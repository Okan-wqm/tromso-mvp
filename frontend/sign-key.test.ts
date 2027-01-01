// The ± button's own rule (frontend/sign-key.ts): the other sign of what is typed, a minus in an empty box.
import { test } from 'node:test';
import assert from 'node:assert/strict';

import { otherSign } from './sign-key.js';

test('the button changes the sign of what is typed, and puts the minus when nothing is', () => {
  for (const [typed, other] of [['1,5', '-1,5'], ['-1,5', '1,5'], ['−1,5', '1,5'], ['+3', '-3'], ['', '-'], ['-', ''], [' 0.4 ', '-0.4'], ['- 2', '2']]) {
    assert.equal(otherSign(typed as string), other, typed);
  }
});
