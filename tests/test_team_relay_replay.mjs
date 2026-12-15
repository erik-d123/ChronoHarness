import { existsSync } from 'node:fs';
import test from 'node:test';

test('saved team programs replay to their recorded messages and actions', {
  skip: !existsSync(new URL('../results/exp14_team_programs.jsonl', import.meta.url))
    && 'Requires private historical team programs',
}, () => import('../embodied/team_relay_verify.mjs'));
