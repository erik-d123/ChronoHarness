import assert from 'node:assert/strict';
import test from 'node:test';
import { fairCalls } from '../embodied/fair_calls.mjs';

test('immediately fulfilled helpers cannot starve an external stop signal', async () => {
  let stopped = false;
  const calls = fairCalls({ lookup: async n => n + 1, chat: () => false });
  setImmediate(() => { stopped = true; });
  let n = 0;
  while (!stopped && n < 10000) n = await calls.lookup(n);
  assert.equal(n, 33);
  assert.equal(calls.chat(), false);
});

test('bursts preserve arguments, result order and failures', async () => {
  const calls = fairCalls({ check: async n => { if (n < 0) throw Error('invalid'); return n; } }, 2);
  const ns = Array.from({length:50}, (_, i) => i);
  assert.deepEqual(await Promise.all(ns.map(n => calls.check(n))), ns);
  await assert.rejects(calls.check(-1), /invalid/);
});
