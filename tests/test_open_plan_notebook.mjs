import test from 'node:test';
import assert from 'node:assert/strict';
import { createTeamNotebook } from '../embodied/open_plan_notebook.mjs';

test('snapshots track source versions and do not alias published data', () => {
  const book = createTeamNotebook(() => 7);
  const a = book.forBot('red_1'), b = book.forBot('red_2');
  const value = { x: 10 };
  a.put('route', value);
  value.x = 0;
  b.read().route.x = 4;
  assert.deepEqual(b.read(), { route: { x: 10 } });
  b.put('route', { x: 6 });
  assert.deepEqual(a.read(), { route: { x: 6 } });
  assert.deepEqual(book.events.map(e => e.versions ?? e.key), ['route', [1], [1], 'route', [4]]);
  assert.throws(() => a.put('large', 'a'.repeat(512)));
  assert.equal(book.events.length, 5);
  assert.deepEqual(createTeamNotebook().forBot('blue_1').read(), {});
});
