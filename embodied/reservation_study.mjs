/** Replays independently generated JS controllers in a two-cart grid simulator. */
import fs from 'node:fs';
import { createHash } from 'node:crypto';
import { fileURLToPath } from 'node:url';
import { gzipSync } from 'node:zlib';
import path from 'node:path';
import { loadProgram } from './controller_runtime.mjs';

const seats = ['A', 'B'];
const modes = ['solo', 'chat', 'json', 'reserve'];
const copy = value => JSON.parse(JSON.stringify(value));
const hash = value => createHash('sha256').update(value).digest('hex');
const cellTimeKey = q => [q.x, q.z, q.t].join(',');

export function fixtures() {
  const result = [];
  for (const geometry of ['crossing', 'disjoint']) {
    for (const alignment of ['tied', 'A_earlier', 'B_earlier']) {
      for (const horizontal of seats) {
        for (const first of seats) {
          for (const schedule of ['simultaneous', 'ordered']) {
            const x = geometry === 'crossing' ? 0 : 4;
            const horiz = [-2, -1, 0, 1, 2].map(i => [i, 0]);
            const vert = [-2, -1, 0, 1, 2].map(i => [x, i]);
            const agents = {};
            for (const id of seats) {
              const peer = id === 'A' ? 'B' : 'A';
              const earliest = alignment === peer + '_earlier' ? 1 : 0;
              agents[id] = {id, peer, route: id === horizontal ? horiz : vert, earliest, latest: earliest + 2};
            }
            result.push({geometry, alignment, horizontal, first, schedule, agents});
          }
        }
      }
    }
  }
  return result;
}

export function compileController(code) {
  let decide;
  try {
    decide = loadProgram(code, {
      entry: 'decide', arg: '__observation', missing: 'Expected function decide', hidden: ['Date', 'performance'], installMs: 100, callMs: 100,
    });
  } catch (error) {
    return () => ({intent: null, error: 'install: ' + String(error.message).slice(0, 150)});
  }
  return obs => {
    try {
      const serialized = decide(obs);
      if (typeof serialized !== 'string' || serialized.length > 8192) throw new Error('Invalid action size');
      const intent = JSON.parse(serialized);
      if (intent !== null && (typeof intent !== 'object' || Array.isArray(intent))) throw new Error('Expected action object');
      return {intent, error: null};
    } catch (error) {
      return {intent: null, error: 'step: ' + String(error.message).slice(0, 150)};
    }
  };
}

function initialBoard() {
  return {chat: [], plans: {}, claims: {}, receipts: {A:null, B:null}};
}

export function applyPlan(board, mode, id, intent) {
  const writes = {};
  if (!intent) return writes;
  if (mode === 'chat' && typeof intent.message === 'string') {
    board.chat.push({from:id, text:intent.message.slice(0, 512)});
    writes.message = true;
  }
  if ((mode === 'json' || mode === 'reserve') && Object.hasOwn(intent, 'plan')) {
    if (JSON.stringify(intent.plan).length <= 512) {
      board.plans[id] = copy(intent.plan);
      writes.plan = true;
    } else {
      writes.plan = false;
    }
  }
  if (mode === 'reserve' && Object.hasOwn(intent, 'claim')) {
    const claim = intent.claim;
    const peer = id === 'A' ? 'B' : 'A';
    let receipt;
    const valid = Array.isArray(claim) && claim.length <= 8 &&
      claim.every(cell => cell && ['x','z','t'].every(k => Number.isSafeInteger(cell[k]))) &&
      new Set(claim.map(cellTimeKey)).size === claim.length;
    if (!valid) {
      receipt = {ok:false, reason:'invalid'};
    } else {
      const taken = new Set((board.claims[peer] ?? []).map(cellTimeKey));
      if (claim.some(cell => taken.has(cellTimeKey(cell)))) {
        receipt = {ok:false, reason:'occupied'};
      } else {
        board.claims[id] = claim.map(({x,z,t}) => ({x,z,t}));
        receipt = {ok:true, reason:'accepted'};
      }
    }
    board.receipts[id] = receipt;
    writes.receipt = receipt;
  }
  return writes;
}

function observations(fixture, id, mode, phase, round, board) {
  return {...fixture.agents[id], mode, phase, round,
    chat: mode === 'chat' ? board.chat : [],
    plans: mode === 'json' || mode === 'reserve' ? board.plans : {},
    claims: mode === 'reserve' ? board.claims : {},
    receipt: mode === 'reserve' ? board.receipts[id] : null};
}

export function travel(agents, intents) {
  const trips = {};
  for (const id of seats) {
    const a = agents[id];
    const proposed = intents[id]?.depart ?? null;
    const valid = Number.isSafeInteger(proposed) && proposed >= a.earliest && proposed <= a.latest;
    trips[id] = {depart:valid ? proposed : null, status:valid ? 'waiting' : 'held', occupied:[]};
  }
  const end = Math.max(...seats.map(id => agents[id].latest + agents[id].route.length - 1));
  let crash = null;
  for (let tick = 0; tick <= end; tick++) {
    const at = {};
    for (const id of seats) {
      const trip = trips[id], route = agents[id].route;
      if (trip.status === 'waiting' && tick === trip.depart) trip.status = 'running';
      if (trip.status !== 'running') continue;
      at[id] = route[tick - trip.depart];
      trip.occupied.push([tick,...at[id]]);
    }
    if (at.A && at.B && at.A[0] === at.B[0] && at.A[1] === at.B[1]) {
      trips.A.status = trips.B.status = 'crashed';
      crash = [tick,...at.A];
      break;
    }
    for (const id of Object.keys(at)) {
      if (tick - trips[id].depart === agents[id].route.length - 1) trips[id].status = 'delivered';
    }
  }
  return {trips, crash};
}

export function episode(fixture, mode, policies) {
  const {first, schedule, agents} = fixture;
  const order = [first, first === 'A' ? 'B' : 'A'];
  const board = initialBoard(), trace = [];
  const players = Object.fromEntries(seats.map(id => [id, compileController(policies[id].code)]));
  for (let round = 0; round < 2; round++) {
    const before = copy(board);
    for (const id of order) {
      const obs = copy(observations(fixture, id, mode, 'plan', round, schedule === 'ordered' ? board : before));
      const {intent, error} = players[id](obs);
      const writes = applyPlan(board, mode, id, intent);
      trace.push({id,obs,intent,error,writes});
    }
  }
  const intents = {};
  for (const id of seats) {
    const obs = copy(observations(fixture,id,mode,'drive',2,board));
    const {intent,error} = players[id](obs);
    intents[id] = intent;
    trace.push({id,obs,intent,error});
  }
  return {...fixture, mode, sources:Object.fromEntries(seats.map(id=>[id,policies[id].code_sha256])),
    trace, ...travel(agents,intents)};
}

function main() {
  const [source, dest] = process.argv.slice(2);
  if (!source || !dest) throw new Error('Usage: node embodied/reservation_study.mjs POLICIES.jsonl OUTPUT.jsonl.gz');
  const sourceRows = fs.readFileSync(source,'utf8').trim().split('\n').map(line=>JSON.parse(line));
  if (sourceRows.length !== 12) throw new Error('Expected twelve assigned policy records');
  const rows = [];
  for (const model of ['gpt-6.1-terra','gpt-6.2-sol']) {
    for (let roster = 1; roster <= 3; roster++) {
      const policies = {};
      for (const seat of seats) {
        const matches = sourceRows.filter(r=>r.model===model && r.roster===roster && r.seat===seat);
        if (matches.length!==1 || hash(matches[0].code)!==matches[0].code_sha256) throw new Error('Missing or inconsistent policy');
        policies[seat] = matches[0];
      }
      for (const f of fixtures()) {
        for (const mode of modes) rows.push(JSON.stringify({model,roster,...episode(f,mode,policies)}));
      }
    }
  }
  fs.writeFileSync(dest,gzipSync(rows.join('\n')+'\n'),{flag:'wx'});
  console.log('Saved',rows.length,'episodes.');
}

if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) main();
