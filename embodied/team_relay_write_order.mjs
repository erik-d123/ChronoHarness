// Hold the notebook schema and reader fixed while changing one storage rule.
import assert from 'node:assert/strict';
import {createHash} from 'node:crypto';
import {writeFileSync} from 'node:fs';
import {createActor, records} from './team_relay_actor.mjs';

function replay(scene, program) {
  assert.equal(createHash('sha256').update(program.code).digest('hex'), scene.source_sha256);
  assert.equal(scene.handoff, true);
  const arrival = {}, guarded = {}, capture = {};
  let rejected = 0;
  for (const index of scene.order) {
    const {obs, value} = scene.scout_reports[index];
    assert.equal(scene.scout_reports[index].valid_json, true);
    arrival[obs.station] = value;
    if (Object.hasOwn(capture, obs.station) && obs.epoch < capture[obs.station]) {
      rejected++;
      continue;
    }
    guarded[obs.station] = value;
    capture[obs.station] = obs.epoch;
  }
  const physical = scene.operators.find(o => o.channel === 'json_plan');
  const go = physical.go;
  assert.deepEqual(arrival, go.plan);
  const baseline = createActor(program.code)(go);
  assert.equal(baseline, physical.requested);
  assert.equal(baseline, physical.actual);
  const target = scene.final[0] === scene.final[1] ? 'LEFT' : 'RIGHT';
  assert.equal(target, scene.target);
  const alternate = createActor(program.code)({...go, plan: guarded});
  return {team: scene.team, scene: scene.scene, target, arrival, guarded, baseline, alternate, rejected};
}

function summarize(rows) {
  return {
    scenes: rows.length,
    arrival_correct: rows.filter(r => r.baseline === r.target).length,
    guarded_correct: rows.filter(r => r.alternate === r.target).length,
    improved: rows.filter(r => r.baseline !== r.target && r.alternate === r.target).length,
    worsened: rows.filter(r => r.baseline === r.target && r.alternate !== r.target).length,
    rejected_old_writes: rows.reduce((n, r) => n + r.rejected, 0),
  };
}

const programs = new Map();
for (const [cohort, file] of [['original', 'exp14_team_programs.jsonl'], ['fresh', 'exp14_variable_programs.jsonl']]) {
  for (const program of records(file)) programs.set(program.team, {...program, cohort});
}
const pairs = records('exp14_team_transfer.jsonl').map(scene => replay(scene, programs.get(scene.team)));
assert.equal(programs.size, 12);
const teams = {};
for (const [name] of programs) {
  const trials = pairs.filter(r => r.team === name);
  assert.deepEqual(trials.map(r => r.scene).sort((a, b) => a - b), Array.from({length: 16}, (_, i) => i));
  teams[name] = summarize(trials);
}
const cohorts = {};
for (const cohort of ['original', 'fresh']) {
  cohorts[cohort] = summarize(pairs.filter(r => programs.get(r.team).cohort === cohort));
}
const targetFile = process.argv[2];
if (!targetFile) throw Error('Expected a destination JSON filename');
writeFileSync(targetFile, JSON.stringify({cohorts, teams, pairs}, null, 2) + '\n');
console.log(JSON.stringify(cohorts));
