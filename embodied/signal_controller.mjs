import mineflayer from 'mineflayer';
import { Vec3 } from 'vec3';
import { loadProgram, serve } from './controller_runtime.mjs';

const COLORS = { red_concrete: 'RED', blue_concrete: 'BLUE', gray_concrete: 'GRAY' };
const lanes = [];
const port = Number(process.argv[2]);
const host = '127.0.0.1';

function compilePolicy(code) {
  // Only JSON and language builtins cross the policy boundary. Each lane gets a new context.
  const step = loadProgram(code, {
    entry: 'step', arg: '__obs', missing: 'Expected function step(obs, state)', installMs: 100, callMs: 75, json: false,
    hidden: ['Date', 'Intl', 'performance', 'WeakRef', 'FinalizationRegistry', 'SharedArrayBuffer', 'Atomics'],
  });
  return (obs) => {
    const value = step(obs);
    if (value !== 'LEFT' && value !== 'RIGHT' && value !== null && value !== undefined)
      throw new Error('Return LEFT, RIGHT or null');
    return value ?? null;
  };
}

function decide(lane, phase, signal, history) {
  const obs = { rule: lane.rule, phase, signal, history };
  lane.inputs.push(obs);
  if (!lane.program) return null;
  try {
    return lane.program(obs);
  } catch (err) {
    lane.errors.push(String(err.message).slice(0, 200));
    return null;
  }
}

async function connect(i) {
  const x = 8 * i;
  const bot = mineflayer.createBot({
    host, port, username: `SignalLane${i}`, version: '1.21.4', auth: 'offline',
  });
  const lane = { bot, online: false, x, cue: new Vec3(x, 130, 2), armed: false };
  await new Promise((resolve, reject) => {
    const timer = setTimeout(() => reject(new Error(`lane ${i}: login timeout`)), 75000);
    bot.once('spawn', () => { clearTimeout(timer); lane.online = true; resolve(); });
    bot.once('error', reject);
    bot.once('kicked', reason => reject(new Error(`lane ${i} kicked: ${String(reason)}`)));
  });
  bot.on('end', () => { lane.online = false; });
  bot.on('error', err => process.stderr.write(`lane ${i}: ${err.message}\n`));
  bot.on('blockUpdate', (oldBlock, nextBlock) => {
    if (!lane.armed || !nextBlock || !nextBlock.position.equals(lane.cue)) return;
    const color = COLORS[nextBlock.name];
    if (!color || color === lane.last) return;
    lane.last = color;
    lane.trace.push(color);
    if (lane.sampling) lane.transitions.push([performance.now() - lane.armMs, color]);
    if (lane.condition === 'live') {
      // Actions are never dispatched before GO, including when a policy returns a side here.
      decide(lane, 'WAIT', color, []);
      lane.waitCalls++;
    }
  });
  return lane;
}

function signal(lane) {
  return COLORS[lane.bot.blockAt(lane.cue)?.name] ?? null;
}

async function rpc(msg) {
  switch (msg.op) {
    case 'connect':
      lanes.push(...await Promise.all(Array.from({ length: 4 }, (_, i) => connect(i))));
      return { online: lanes.map(l => l.online) };
    case 'ready':
      return lanes.map(l => ({
        online: l.online, cue: signal(l),
        x: l.bot.entity.position.x, y: l.bot.entity.position.y, z: l.bot.entity.position.z,
        left: l.bot.blockAt(new Vec3(l.x - 1, 129, 1))?.name,
        right: l.bot.blockAt(new Vec3(l.x + 1, 129, 1))?.name,
        left_powered: l.bot.blockAt(new Vec3(l.x - 1, 129, 1))?.getProperties().powered,
        right_powered: l.bot.blockAt(new Vec3(l.x + 1, 129, 1))?.getProperties().powered,
      }));
    case 'arm': {
      const armMs = performance.now();
      for (const [i, l] of lanes.entries()) {
        if (!l.online || signal(l) !== 'GRAY') throw new Error(`Lane ${i} is not ready`);
        l.condition = msg.conditions[i];
        l.rule = msg.rule;
        l.last = 'GRAY';
        l.trace = [];
        l.waitCalls = 0;
        l.errors = [];
        l.inputs = [];
        l.program = null;
        try { l.program = compilePolicy(msg.code); }
        catch (e) { l.errors.push(String(e.message).slice(0, 200)); }
        l.armed = true;
        l.sampling = Boolean(msg.sampling);
        l.samples = [];
        l.transitions = [];
        l.armMs = armMs;
        l.sampledColor = 'GRAY';
        const interval = { poll5: 200, poll10: 100, poll20: 50 }[l.condition];
        if (interval) {
          // Read the actual Mineflayer block cache at each wall-clock opportunity.
          l.timer = setInterval(() => {
            if (!l.armed) return;
            const value = signal(l);
            l.samples.push([performance.now() - armMs, value]);
            if (value && value !== l.sampledColor) {
              l.sampledColor = value;
              decide(l, 'WAIT', value, []);
              l.waitCalls++;
            }
          }, interval);
        }
      }
      return true;
    }
    case 'go': {
      // Snapshot every lane and collect decisions before sending any clicks.
      const goStart = performance.now();
      const decisions = lanes.map(l => {
        l.armed = false;
        clearInterval(l.timer);
        l.timer = null;
        const depth = { buffer2: 2, buffer4: 4 }[l.condition] ?? 0;
        const history = depth === 0 ? [] : l.trace.slice(-depth);
        const current = signal(l);
        const decisionStart = performance.now();
        const requested = decide(l, 'GO', current, history);
        const decisionMs = performance.now() - decisionStart;
        return {
          decision_ms: decisionMs, dispatch_start_ms: null, dispatch_done_ms: null,
          requested_action: requested, signal_at_go: current, history_at_go: history,
          received_changes: l.trace, wait_calls: l.waitCalls, go_delivered: l.online,
          policy_errors: l.errors, dispatch_error: null,
          go_obs: l.inputs.at(-1), policy_inputs: l.inputs,
          ...(l.sampling ? { client_transitions_ms: l.transitions, client_samples_ms: l.samples } : {}),
        };
      });
      await Promise.all(decisions.map(async (d, i) => {
        if (!d.requested_action) return;
        const l = lanes[i];
        try {
          const target = new Vec3(l.x + (d.requested_action === 'LEFT' ? -1 : 1), 129, 1);
          const lever = l.bot.blockAt(target);
          if (!l.online || lever?.name !== 'lever') throw new Error('Missing physical lever');
          d.dispatch_start_ms = performance.now() - goStart;
          await l.bot.activateBlock(lever);
          d.dispatch_done_ms = performance.now() - goStart;
        } catch (err) { d.dispatch_error = String(err.message).slice(0, 200); }
      }));
      return decisions;
    }
    case 'quit':
      lanes.forEach(l => l.bot.quit('done'));
      return true;
    default: throw new Error('Unknown operation');
  }
}

await serve(rpc);
