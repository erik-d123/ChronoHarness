// Live Multi-Agent Mineflayer HTTP Bridge for ChronoHarness-Embodied (MC 1.21.4)
// Supports:
//   - Structured actions & tick-synced run_program (/action/:id)
//   - Turn-based sandboxed JS (/exec_js/:id) for B0 & H1
//   - H1 Live Team Blackboard (/team/:team/board, /team/:team/objective)
//   - H2 Lax Programmable Dual-Clock Policy Runtime (/policy/:id, /policy_digest/:id)
import http from 'node:http';
import { fairCalls } from './fair_calls.mjs';
import { createTeamNotebook } from './open_plan_notebook.mjs';
import vm from 'node:vm';
import mineflayer from 'mineflayer';
import pathfinderPkg from 'mineflayer-pathfinder';
import { Vec3 } from 'vec3';

const { pathfinder, Movements, goals } = pathfinderPkg;
const { GoalNear, GoalFollow } = goals;

const PORT = Number(process.env.BOT_SERVER_PORT || 3099);
const bots = new Map(); // id -> entry
const teams = new Map(); // teamName -> { objectives, roles, pings, enemySightings, kv, notebook? }

// Never allow a model's un-awaited promise rejection or Mineflayer pathfinder error to kill the bridge
process.on('uncaughtException', (err) => {
  console.error('[bot_server uncaughtException]', err?.message || err);
});
process.on('unhandledRejection', (err) => {
  console.error('[bot_server unhandledRejection]', err?.message || err);
});

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

function checkAborted(signal) {
  if (signal?.aborted) throw new Error('turn_ended');
}

function abortableSleep(ms, signal = null) {
  if (!signal) return sleep(ms);
  return new Promise((resolve, reject) => {
    if (signal.aborted) return reject(new Error('turn_ended'));
    const onAbort = () => {
      clearTimeout(h);
      reject(new Error('turn_ended'));
    };
    const h = setTimeout(() => {
      signal.removeEventListener('abort', onAbort);
      if (signal.aborted) reject(new Error('turn_ended'));
      else resolve();
    }, Math.max(0, Number(ms) || 0));
    signal.addEventListener('abort', onAbort, { once: true });
  });
}

function withTimeout(promise, ms, label = 'action') {
  return Promise.race([
    promise,
    new Promise((_, reject) => setTimeout(() => reject(new Error(`${label} timed out after ${ms}ms`)), ms)),
  ]);
}

function getOrCreateTeam(teamName = 'team1') {
  const key = String(teamName || 'team1');
  if (!teams.has(key)) {
    teams.set(key, {
      objectives: {},
      roles: new Map(),
      pings: [],
      enemySightings: new Map(),
      kv: {},
    });
  }
  return teams.get(key);
}

function getItemInInventory(bot, itemName) {
  const clean = String(itemName || '').replace(/^minecraft:/, '');
  const items = bot.inventory.items();
  return items.find((it) => it.name === clean) || items.find((it) => it.name.includes(clean));
}

async function equipItem(bot, itemName) {
  const it = getItemInInventory(bot, itemName);
  if (!it) return null;
  await bot.equip(it, 'hand');
  return it;
}

const HOSTILE_NAMES = new Set([
  'zombie', 'skeleton', 'creeper', 'spider', 'cave_spider', 'enderman',
  'witch', 'pillager', 'vindicator', 'drowned', 'husk', 'stray', 'blaze',
]);

const KEY_TACTICAL_ITEMS = new Set([
  'iron_sword', 'diamond_sword', 'stone_sword', 'iron_pickaxe', 'iron_axe', 'bow', 'arrow',
  'cobblestone', 'stone', 'stone_slab', 'tnt', 'flint_and_steel', 'water_bucket', 'bucket',
  'redstone', 'repeater', 'stone_button', 'cooked_beef', 'golden_apple', 'oak_planks',
]);

const NOTABLE_BLOCK_NAMES = new Set([
  'wheat', 'beetroots', 'tnt', 'lever', 'water', 'lava', 'stone_slab', 'red_wool', 'blue_wool',
  'red_bed', 'blue_bed', 'white_bed', 'repeater', 'redstone_wire',
  'stone_button', 'emerald_block', 'obsidian', 'chest',
  'redstone_lamp', 'redstone_torch', 'redstone_wall_torch', 'mossy_cobblestone', 'bell',
]);

async function equipBestWeapon(bot) {
  const order = ['netherite_sword', 'diamond_sword', 'iron_sword', 'stone_sword', 'wooden_sword', 'iron_axe', 'stone_axe'];
  for (const name of order) {
    const it = bot.inventory.items().find((x) => x.name === name);
    if (it) {
      await bot.equip(it, 'hand');
      return name;
    }
  }
  return null;
}

async function eatFood(bot) {
  const foods = ['golden_apple', 'cooked_beef', 'cooked_porkchop', 'cooked_chicken', 'bread', 'baked_potato', 'apple'];
  for (const name of foods) {
    const it = bot.inventory.items().find((x) => x.name === name);
    if (it) {
      await bot.equip(it, 'hand');
      try {
        await withTimeout(bot.consume(), 3000, 'eat');
        return { ok: true, ate: name, health: bot.health, food: bot.food };
      } catch (err) {
        return { ok: false, error: err.message };
      }
    }
  }
  return { ok: false, error: 'no food in inventory' };
}

function getEnemyPlayerNames(entry) {
  const names = new Set();
  if (!entry) return names;
  for (const e of bots.values()) {
    if (e.team !== entry.team && e.bot?.username) {
      const p = entry.bot.players?.[e.bot.username];
      if (p && p.gamemode === 3) continue;
      names.add(e.bot.username);
    }
  }
  return names;
}

async function attackNearest(bot, movements, maxDist = 14, durationMs = 4500, targetName = null, entry = null, signal = null) {
  checkAborted(signal);
  await equipBestWeapon(bot);
  const deadline = Date.now() + durationMs;
  let hits = 0;
  while (Date.now() < deadline && bot.health > 0) {
    checkAborted(signal);
    const enemyNames = getEnemyPlayerNames(entry);
    const target = bot.nearestEntity((e) => {
      if (!e || !e.position || e === bot.entity) return false;
      if (e.position.distanceTo(bot.entity.position) > maxDist) return false;
      if (targetName) return (e.username === targetName || e.name === targetName);
      if (HOSTILE_NAMES.has(e.name)) return true;
      if (e.type === 'player' && e.username && enemyNames.has(e.username)) return true;
      return false;
    });
    if (!target) break;
    const dist = target.position.distanceTo(bot.entity.position);
    if (dist > 3.0) {
      bot.pathfinder.setMovements(movements);
      bot.pathfinder.setGoal(new GoalFollow(target, 2), true);
      await abortableSleep(220, signal);
    } else {
      bot.pathfinder.setGoal(null);
      await bot.lookAt(target.position.offset(0, (target.height || 1.8) * 0.7, 0), true);
      checkAborted(signal);
      bot.attack(target);
      hits += 1;
      await abortableSleep(550, signal);
    }
  }
  bot.pathfinder.setGoal(null);
  return { ok: hits > 0, hits, health: bot.health, pos: roundPos(bot.entity.position) };
}

async function digBlockAt(bot, movements, x, y, z, signal = null) {
  checkAborted(signal);
  const target = new Vec3(Math.floor(x), Math.floor(y), Math.floor(z));
  const blk = bot.blockAt(target);
  if (!blk || blk.name === 'air' || blk.name === 'cave_air') {
    return { ok: true, already_air: true, target: [target.x, target.y, target.z] };
  }
  if (bot.entity.position.distanceTo(target.offset(0.5, 0.5, 0.5)) > 4.2) {
    await moveTo(bot, movements, target.x, target.y, target.z, 3, 4500, signal);
    checkAborted(signal);
  }
  const fresh = bot.blockAt(target);
  if (!fresh || fresh.name === 'air' || fresh.name === 'cave_air') {
    return { ok: true, already_air: true, target: [target.x, target.y, target.z] };
  }
  const nm = fresh.name;
  if (nm.includes('stone') || nm.includes('cobble') || nm.includes('brick') || nm.includes('obsidian')) {
    await equipItem(bot, 'pickaxe');
  } else if (nm.includes('plank') || nm.includes('log') || nm.includes('wood')) {
    if (!(await equipItem(bot, 'axe'))) await equipBestWeapon(bot);
  }
  checkAborted(signal);
  try {
    await bot.lookAt(target.offset(0.5, 0.5, 0.5), true);
    checkAborted(signal);
    await withTimeout(bot.dig(fresh), 5000, 'dig_block');
    return { ok: true, dug: nm, at: [target.x, target.y, target.z], tick: bot.time.age };
  } catch (err) {
    checkAborted(signal);
    return { ok: false, error: err.message, block: nm, at: [target.x, target.y, target.z], tick: bot.time.age };
  }
}

async function shootAt(bot, x, y, z, chargeMs = 950, signal = null) {
  checkAborted(signal);
  const bow = await equipItem(bot, 'bow');
  if (!bow) return { ok: false, error: 'no bow in inventory' };
  const target = new Vec3(Number(x), Number(y), Number(z));
  const dist = bot.entity.position.distanceTo(target);
  const aimY = target.y + 0.8 + dist * 0.06;
  await bot.lookAt(new Vec3(target.x, aimY, target.z), true);
  checkAborted(signal);
  bot.activateItem();
  try {
    await abortableSleep(Math.min(1300, Math.max(400, chargeMs)), signal);
  } finally {
    try { bot.deactivateItem(); } catch (_) {}
  }
  return { ok: true, shot_at: [x, y, z], tick: bot.time.age };
}

async function retreatFrom(bot, movements, x, z, dist = 8, signal = null) {
  checkAborted(signal);
  const dx = bot.entity.position.x - Number(x);
  const dz = bot.entity.position.z - Number(z);
  const len = Math.hypot(dx, dz) || 1;
  const tx = bot.entity.position.x + (dx / len) * dist;
  const tz = bot.entity.position.z + (dz / len) * dist;
  return moveTo(bot, movements, tx, bot.entity.position.y, tz, 2, 4000, signal);
}

function makeSkillsObject(bot, movements, entry = null, signal = null) {
  return {
    moveTo: (x, y, z, range = 2) => moveTo(bot, movements, x, y, z, range, 8000, signal),
    pillarUp: (targetY, item = 'cobblestone') => pillarUp(bot, targetY, item, 12, signal),
    placeBlock: (x, y, z, item = 'cobblestone') => placeBlockAt(bot, movements, x, y, z, item, signal),
    digBlock: (x, y, z) => digBlockAt(bot, movements, x, y, z, signal),
    bridgeTo: (tx, tz, item = 'cobblestone') => bridgeTo(bot, movements, tx, tz, item, 22, signal),
    useItemAt: (x, y, z, item) => useItemAt(bot, movements, x, y, z, item, signal),
    activateBlock: (x, y, z) => activateBlockAt(bot, movements, x, y, z, signal),
    attackNearest: (maxDist = 14, ms = 4500, targetName = null) => attackNearest(bot, movements, maxDist, ms, targetName, entry, signal),
    shootAt: (x, y, z, chargeMs = 950) => shootAt(bot, x, y, z, chargeMs, signal),
    eatFood: () => { checkAborted(signal); return eatFood(bot); },
    equipBestWeapon: () => { checkAborted(signal); return equipBestWeapon(bot); },
    retreatFrom: (x, z, dist = 8) => retreatFrom(bot, movements, x, z, dist, signal),
    waitUntilTick: (t) => waitUntilTick(bot, t, 20000, signal),
    chat: (msg) => (entry?.disableChat ? false : bot.chat(String(msg || '').slice(0, 180))),
  };
}

function getTeamBoardSnapshot(teamName) {
  const t = getOrCreateTeam(teamName);
  const teammates = [];
  for (const [bid, e] of bots.entries()) {
    if (e.team !== teamName) continue;
    const b = e.bot;
    const inv = {};
    if (b.inventory) {
      for (const it of b.inventory.items()) {
        if (KEY_TACTICAL_ITEMS.has(it.name)) {
          inv[it.name] = (inv[it.name] || 0) + it.count;
        }
      }
    }
    const roleInfo = t.roles.get(bid) || { role: 'unassigned', goal: '' };
    teammates.push({
      id: bid,
      username: b.username,
      alive: (b.health ?? 0) > 0,
      hp: Number((b.health ?? 0).toFixed(1)),
      pos: b.entity ? roundPos(b.entity.position) : null,
      role: roleInfo.role,
      goal: roleInfo.goal,
      items: inv,
      deaths: e.deaths,
    });
  }
  const enemies = [...t.enemySightings.values()].slice(-10);
  return {
    team: teamName,
    objectives: { ...t.objectives },
    teammates,
    enemies_spotted: enemies,
    pings: t.pings.slice(-10),
    kv: { ...t.kv },
    team_lib: [], // recorded board shape
  };
}

function makeBoardApi(entry) {
  const t = getOrCreateTeam(entry.team);
  return {
    snapshot: () => getTeamBoardSnapshot(entry.team),
    setRole: (role, goal = '') => {
      t.roles.set(entry.id, {
        role: String(role || 'flex').slice(0, 40),
        goal: String(goal || '').slice(0, 120),
        tick: entry.bot.time?.age ?? 0,
      });
      return true;
    },
    ping: (msg, pos = null) => {
      const item = {
        tick: entry.bot.time?.age ?? 0,
        sender: entry.bot.username,
        msg: String(msg || '').slice(0, 160),
        pos: pos ? { x: Number(pos.x), y: Number(pos.y), z: Number(pos.z) } : (entry.bot.entity ? roundPos(entry.bot.entity.position) : null),
      };
      t.pings.push(item);
      if (t.pings.length > 20) t.pings.shift();
      return item;
    },
    reportEnemy: (name, pos) => {
      const key = String(name || 'enemy');
      const rec = {
        name: key,
        pos: pos ? { x: Number(pos.x), y: Number(pos.y), z: Number(pos.z) } : null,
        tick: entry.bot.time?.age ?? 0,
        reporter: entry.bot.username,
      };
      t.enemySightings.set(key, rec);
      return rec;
    },
    set: (key, val) => {
      try {
        t.kv[String(key).slice(0, 64)] = JSON.parse(JSON.stringify(val));
      } catch (_) {
        t.kv[String(key).slice(0, 64)] = String(val);
      }
      return true;
    },
    get: (key) => t.kv[String(key)],
  };
}

const BLOCKED_AFTER_ABORT = new Set([
  'attack', 'dig', 'placeBlock', 'activateBlock', 'activateItem', 'deactivateItem',
  'setControlState', 'consume', 'equip', 'lookAt', 'chat', 'whisper', 'swingArm',
]);

function makeScopedBotProxy(bot, { signal = null, trackedListeners = null, onRawListen = null } = {}) {
  return new Proxy(bot, {
    get(target, prop, receiver) {
      if (signal?.aborted && typeof prop === 'string' && BLOCKED_AFTER_ABORT.has(prop)) {
        return () => { throw new Error('turn_ended'); };
      }
      if (trackedListeners && (prop === 'on' || prop === 'once' || prop === 'addListener' || prop === 'prependListener')) {
        return (eventName, fn) => {
          checkAborted(signal);
          if (typeof fn === 'function') {
            const wrapped = (...args) => {
              if (signal?.aborted) return;
              return fn(...args);
            };
            trackedListeners.push({ eventName, wrapped });
            if (onRawListen) onRawListen(eventName);
            return target[prop](eventName, wrapped);
          }
          return target[prop](eventName, fn);
        };
      }
      const val = Reflect.get(target, prop, target);
      return typeof val === 'function' ? val.bind(target) : val;
    },
  });
}

function buildSandbox(entry, { botProxy = null, enableBoard = false, enableSkills = false, exposeSetInterval = false, sleepFn = sleep, setTimeoutFn = setTimeout, clearTimeoutFn = clearTimeout, skillSignal = null, logFn, runtimeApi = null }) {
  const { bot, movements } = entry;
  const sandbox = {
    bot: botProxy || bot,
    Vec3,
    goals,
    Movements,
    sleep: sleepFn,
    log: logFn,
    console: { log: logFn, warn: logFn, error: logFn },
    memory: entry.userMemory,
    Math,
    JSON,
    Date,
    Array,
    Object,
    Map,
    Set,
    Promise,
    Number,
    String,
    Boolean,
    RegExp,
    Error,
    setTimeout: setTimeoutFn,
    clearTimeout: clearTimeoutFn,
    AbortController,
  };
  if (exposeSetInterval) {
    sandbox.setInterval = (fn, ms = 250) => {
      if (typeof fn !== 'function') throw new Error('setInterval requires a function');
      const clampedMs = Math.max(80, Math.min(30000, Number(ms) || 250));
      entry.policy.usedSetInterval = true;
      let running = false;
      const handle = setInterval(async () => {
        if (running || !bot.entity || bot.health <= 0) return;
        running = true;
        try {
          await withTimeout(Promise.resolve(fn()), 1500, 'user_interval');
          entry.policy.intervalTicks += 1;
        } catch (err) {
          pushPolicyError(entry.policy, 'setInterval', err, bot.time?.age ?? 0);
        } finally {
          running = false;
        }
      }, clampedMs);
      entry.policy.userIntervals.add(handle);
      return handle;
    };
    sandbox.clearInterval = (handle) => {
      entry.policy.userIntervals.delete(handle);
      clearInterval(handle);
    };
  }
  if (entry.enablePlan) sandbox.teamPlan = getOrCreateTeam(entry.team).notebook.forBot(entry.id);
  if (runtimeApi) sandbox.runtime = runtimeApi;
  if (enableBoard) sandbox.board = makeBoardApi(entry);
  if (enableSkills) {
    const helpers = makeSkillsObject(bot, movements, entry, skillSignal);
    sandbox.skills = process.env.CHRONO_FAIR_CALLS === '1' ? fairCalls(helpers) : helpers;
  }
  return vm.createContext(sandbox);
}

// H2 Lax Programmable Dual-Clock Policy Runtime helpers
// Record only a few game interaction types, after the client accepts the write.
// Movement/rotation packets and server acknowledgements are outside this measure.
function beginInference(entry, turn, pause) {
  if (!entry.study) {
    entry.study = { active: null, windows: [] };
    const client = entry.bot._client;
    const write = client.write.bind(client);
    client.write = (name, data) => {
      const result = write(name, data);
      const w = entry.study.active;
      if (w) {
        let action;
        if (name === 'use_entity' && data.mouse === 1) action = 'attack';
        if (name === 'block_dig' && data.status === 0) action = 'dig_start';
        if (name === 'block_place' || name === 'use_item') action = name;
        if (action) w.events.push([Date.now(), action]);
      }
      return result;
    };
  }
  if (entry.study.active) throw new Error('Overlapping inference requests');
  const w = { turn, pause, start_ms: Date.now(), end_ms: null, events: [] };
  entry.study.windows.push(w);
  entry.study.active = w;
}

function endInference(entry, turn) {
  const w = entry.study?.active;
  if (!w || w.turn !== turn) throw new Error('Inference request mismatch');
  w.end_ms = Date.now();
  entry.study.active = null;
}

function createEmptyPolicyState() {
  return {
    version: 0,
    tickFn: null,
    tickRunning: false,
    tickInterval: null,
    tickCount: 0,
    ticksSinceDigest: 0,
    consecutiveTickErrors: 0,
    lastTickMs: 0,
    taskAbort: null,
    taskRunning: false,
    taskStatus: 'idle',
    taskResult: null,
    eventHandlers: [], // { eventName, wrapped }
    userIntervals: new Set(),
    intervalTicks: 0,
    usedSetTick: false,
    usedSetTask: false,
    usedEvents: false,
    usedSetInterval: false,
    logs: [],
    errors: [],
    interrupts: [],
    codeHistory: [],
  };
}

function clearManagedEvents(entry) {
  const p = entry.policy;
  for (const { eventName, wrapped } of p.eventHandlers) {
    try { entry.bot.removeListener(eventName, wrapped); } catch (_) {}
  }
  p.eventHandlers = [];
}

function stopBotPolicy(entry, { hostStop = false } = {}) {
  if (!entry) return;
  if (hostStop) {
    if (entry.activeTurnCtrl) {
      try { entry.activeTurnCtrl.abort(); } catch (_) {}
      entry.activeTurnCtrl = null;
    }
    if (entry.policyStopCtrl) {
      try { entry.policyStopCtrl.abort(); } catch (_) {}
      entry.policyStopCtrl = null;
    }
    if (entry.defenderTimer) {
      clearInterval(entry.defenderTimer);
      entry.defenderTimer = null;
    }
  }
  if (!entry.policy) return;
  const p = entry.policy;
  if (p.tickInterval) {
    clearInterval(p.tickInterval);
    p.tickInterval = null;
  }
  for (const h of p.userIntervals || []) {
    try { clearInterval(h); } catch (_) {}
  }
  if (p.userIntervals) p.userIntervals.clear();
  p.tickFn = null;
  if (p.taskAbort) {
    try { p.taskAbort.abort(); } catch (_) {}
    p.taskAbort = null;
  }
  p.taskRunning = false;
  p.taskStatus = 'stopped';
  clearManagedEvents(entry);
  try {
    entry.bot.pathfinder.setGoal(null);
    entry.bot.clearControlStates();
  } catch (_) {}
}

function pushPolicyLog(policy, ...args) {
  const line = args.map((a) => {
    try { return typeof a === 'object' ? JSON.stringify(a) : String(a); } catch (_) { return String(a); }
  }).join(' ').slice(0, 220);
  policy.logs.push(line);
  if (policy.logs.length > 30) policy.logs.shift();
}

function pushPolicyError(policy, where, err, tick = 0) {
  const msg = `[${where}] ${String(err?.message || err).slice(0, 240)}`;
  policy.errors.push({ tick, where, msg });
  if (policy.errors.length > 12) policy.errors.shift();
}

function pushInterrupt(policy, type, detail = {}, tick = 0) {
  policy.interrupts.push({ type, tick, ...detail });
  if (policy.interrupts.length > 15) policy.interrupts.shift();
}

async function installBotPolicy(entry, { code, enableBoard = false, enableSkills = false, exposeSetInterval = false, installTimeoutMs = 4000, tickHz = 10 }) {
  const { bot } = entry;
  const p = entry.policy;
  const installLogs = [];
  const logFn = (...args) => {
    pushPolicyLog(p, ...args);
    installLogs.push(args.map((a) => (typeof a === 'object' ? JSON.stringify(a) : String(a))).join(' ').slice(0, 220));
    if (installLogs.length > 20) installLogs.shift();
  };

  const ensureTickLoop = () => {
    if (p.tickInterval) return;
    const periodMs = Math.max(50, Math.round(1000 / Math.max(1, Math.min(20, tickHz))));
    p.lastTickMs = Date.now();
    p.tickInterval = setInterval(async () => {
      if (!p.tickFn || p.tickRunning) return;
      if (!bot.entity || bot.health <= 0) return;
      const w = entry.study?.active;
      const now = Date.now();
      if (w) {
        w.events.push([now, w.pause ? 'tick_skipped' : 'tick_started']);
        if (w.pause) return;
      }
      p.tickRunning = true;
      const dtMs = now - p.lastTickMs;
      p.lastTickMs = now;
      try {
        await withTimeout(
          Promise.resolve(p.tickFn({ tick: bot.time?.age ?? 0, dt_ms: dtMs, memory: entry.userMemory })),
          1500,
          'policy.tick',
        );
        p.tickCount += 1;
        p.ticksSinceDigest += 1;
        p.consecutiveTickErrors = 0;
      } catch (err) {
        p.consecutiveTickErrors += 1;
        pushPolicyError(p, 'tick', err, bot.time?.age ?? 0);
        if (p.consecutiveTickErrors === 3 || p.consecutiveTickErrors === 10) {
          pushInterrupt(p, 'policy_tick_error', { msg: String(err?.message || err).slice(0, 180) }, bot.time?.age ?? 0);
        }
      } finally {
        p.tickRunning = false;
      }
    }, periodMs);
  };

  const runtimeApi = {
    setTick: (fn) => {
      if (typeof fn !== 'function') throw new Error('runtime.setTick(fn) requires a function');
      p.tickFn = fn;
      p.usedSetTick = true;
      p.consecutiveTickErrors = 0;
      ensureTickLoop();
      return { ok: true, hz: tickHz };
    },
    clearTick: () => {
      p.tickFn = null;
      return { ok: true };
    },
    setTask: (fn) => {
      if (typeof fn !== 'function') throw new Error('runtime.setTask(fn) requires a function');
      p.usedSetTask = true;
      if (p.taskAbort) {
        try { p.taskAbort.abort(); } catch (_) {}
      }
      const controller = new AbortController();
      p.taskAbort = controller;
      p.taskRunning = true;
      p.taskStatus = 'running';
      p.taskResult = null;
      // Run detached so installBotPolicy returns immediately while the task runs concurrently!
      (async () => {
        try {
          const ret = await fn(controller.signal);
          if (p.taskAbort === controller) {
            p.taskRunning = false;
            p.taskStatus = controller.signal.aborted ? 'aborted' : 'done';
            p.taskResult = ret !== undefined ? String(typeof ret === 'object' ? JSON.stringify(ret) : ret).slice(0, 240) : null;
          }
        } catch (err) {
          if (p.taskAbort === controller) {
            p.taskRunning = false;
            if (controller.signal.aborted) {
              p.taskStatus = 'aborted';
            } else {
              p.taskStatus = 'error';
              pushPolicyError(p, 'task', err, bot.time?.age ?? 0);
              pushInterrupt(p, 'policy_task_error', { msg: String(err?.message || err).slice(0, 180) }, bot.time?.age ?? 0);
            }
          }
        }
      })();
      return { ok: true, started: true };
    },
    clearTask: () => {
      if (p.taskAbort) {
        try { p.taskAbort.abort(); } catch (_) {}
        p.taskAbort = null;
      }
      p.taskRunning = false;
      p.taskStatus = 'idle';
      try {
        bot.pathfinder.setGoal(null);
        bot.clearControlStates();
      } catch (_) {}
      return { ok: true };
    },
    on: (eventName, fn) => {
      if (typeof fn !== 'function') throw new Error('runtime.on(event, fn) requires a function');
      const allowed = new Set(['hurt', 'death', 'spawn', 'chat', 'entityHurt', 'entitySwingArm', 'health', 'playerJoined', 'entitySpawn']);
      const ev = String(eventName);
      if (!allowed.has(ev)) throw new Error(`Unsupported event '${ev}' (allowed: ${[...allowed].join(', ')})`);
      p.usedEvents = true;
      const wrapped = async (...args) => {
        try {
          await fn(...args);
        } catch (err) {
          pushPolicyError(p, `on:${ev}`, err, bot.time?.age ?? 0);
        }
      };
      bot.on(ev, wrapped);
      p.eventHandlers.push({ eventName: ev, wrapped });
      return { ok: true, event: ev };
    },
    clearEvents: () => {
      clearManagedEvents(entry);
      return { ok: true };
    },
    requestReplan: (reason = 'policy_requested') => {
      pushInterrupt(p, 'replan_requested', { reason: String(reason).slice(0, 160) }, bot.time?.age ?? 0);
      return { ok: true };
    },
    stopAll: () => {
      stopBotPolicy(entry);
      return { ok: true };
    },
  };

  if (!entry.policyStopCtrl || entry.policyStopCtrl.signal.aborted) {
    entry.policyStopCtrl = new AbortController();
  }
  const policyBotProxy = makeScopedBotProxy(bot, {
    signal: entry.policyStopCtrl.signal,
    trackedListeners: p.eventHandlers,
    onRawListen: () => { p.usedEvents = true; },
  });
  const ctx = buildSandbox(entry, {
    botProxy: policyBotProxy,
    enableBoard,
    enableSkills,
    exposeSetInterval,
    skillSignal: entry.policyStopCtrl.signal,
    logFn,
    runtimeApi,
  });
  const wrapped = `(async () => {\n${code}\n})()`;
  try {
    const script = new vm.Script(wrapped, { filename: `policy_v${p.version + 1}.js` });
    const ret = await withTimeout(script.runInContext(ctx, { timeout: Math.min(2500, installTimeoutMs) }), installTimeoutMs, 'policy_install');
    p.version += 1;
    p.codeHistory.push({ version: p.version, tick: bot.time?.age ?? 0, code: String(code).slice(0, 4000) });
    if (p.codeHistory.length > 10) p.codeHistory.shift();
    return {
      ok: true,
      version: p.version,
      has_tick: Boolean(p.tickFn),
      used_set_tick: p.usedSetTick,
      used_set_task: p.usedSetTask,
      used_events: p.usedEvents,
      used_set_interval: p.usedSetInterval,
      task_status: p.taskStatus,
      events_registered: p.eventHandlers.length,
      result: ret !== undefined ? String(typeof ret === 'object' ? JSON.stringify(ret) : ret).slice(0, 240) : null,
      logs: installLogs,
      tick: bot.time?.age ?? 0,
    };
  } catch (err) {
    // Preserve previous running tickFn on install error so a bad patch doesn't brick the bot!
    pushPolicyError(p, 'install', err, bot.time?.age ?? 0);
    return {
      ok: false,
      version: p.version,
      has_tick: Boolean(p.tickFn),
      used_set_tick: p.usedSetTick,
      used_set_task: p.usedSetTask,
      used_events: p.usedEvents,
      used_set_interval: p.usedSetInterval,
      task_status: p.taskStatus,
      error: String(err?.message || err).slice(0, 500),
      logs: installLogs,
      tick: bot.time?.age ?? 0,
    };
  }
}

function getPolicyStats(entry) {
  const p = entry.policy;
  return {
    version: p.version,
    has_tick: Boolean(p.tickFn),
    total_ticks: p.tickCount,
    interval_ticks: p.intervalTicks,
    used_set_tick: p.usedSetTick,
    used_set_task: p.usedSetTask,
    used_events: p.usedEvents,
    used_set_interval: p.usedSetInterval,
    adopted_continuous: Boolean(p.usedSetTick || p.usedSetTask || p.usedSetInterval),
    task_status: p.taskStatus,
    events_registered: p.eventHandlers.length,
  };
}

function drainPolicyDigest(entry) {
  const p = entry.policy;
  const digest = {
    version: p.version,
    has_tick: Boolean(p.tickFn),
    total_ticks: p.tickCount,
    interval_ticks: p.intervalTicks,
    ticks_since_last_turn: p.ticksSinceDigest,
    used_set_tick: p.usedSetTick,
    used_set_task: p.usedSetTask,
    used_events: p.usedEvents,
    used_set_interval: p.usedSetInterval,
    task_status: p.taskStatus,
    task_result: p.taskResult,
    events_registered: p.eventHandlers.length,
    recent_logs: p.logs.splice(0, p.logs.length),
    recent_errors: p.errors.splice(0, p.errors.length),
    interrupts: p.interrupts.splice(0, p.interrupts.length),
    memory_keys: Object.keys(entry.userMemory || {}),
  };
  p.ticksSinceDigest = 0;
  return digest;
}

async function execBotJs(entry, code, mode = 'raw', timeoutMs = 15000, { enableBoard = false } = {}) {
  const { bot } = entry;
  if (!bot.entity || bot.health <= 0) {
    return { ok: false, error: 'bot is dead or not spawned', logs: [] };
  }
  const logs = [];
  const log = (...args) => {
    const line = args.map((a) => (typeof a === 'object' ? JSON.stringify(a) : String(a))).join(' ');
    logs.push(line.slice(0, 220));
    if (logs.length > 25) logs.shift();
  };

  // Turn-scoped AbortController + bot Proxy so L0..L3 scripts & raw listeners cannot leak past turn end
  const turnCtrl = new AbortController();
  entry.activeTurnCtrl = turnCtrl;
  const turnTimers = new Set();
  const turnListeners = [];
  const cleanupTurn = () => {
    if (!turnCtrl.signal.aborted) turnCtrl.abort();
    if (entry.activeTurnCtrl === turnCtrl) entry.activeTurnCtrl = null;
    for (const h of turnTimers) {
      try { clearTimeout(h); } catch (_) {}
    }
    turnTimers.clear();
    for (const { eventName, wrapped } of turnListeners) {
      try { bot.removeListener(eventName, wrapped); } catch (_) {}
    }
    turnListeners.length = 0;
    try { bot.stopDigging(); } catch (_) {}
    try { bot.deactivateItem(); } catch (_) {}
    try {
      bot.pathfinder.setGoal(null);
      bot.clearControlStates();
    } catch (_) {}
  };
  const turnSleep = (ms) => abortableSleep(ms, turnCtrl.signal);
  const turnSetTimeout = (fn, ms = 0, ...args) => {
    if (turnCtrl.signal.aborted) return null;
    const h = setTimeout(() => {
      turnTimers.delete(h);
      if (!turnCtrl.signal.aborted) {
        try { fn(...args); } catch (_) {}
      }
    }, Math.max(0, Number(ms) || 0));
    turnTimers.add(h);
    return h;
  };
  const turnClearTimeout = (h) => {
    turnTimers.delete(h);
    clearTimeout(h);
  };

  const turnBotProxy = makeScopedBotProxy(bot, {
    signal: turnCtrl.signal,
    trackedListeners: turnListeners,
  });
  const ctx = buildSandbox(entry, {
    botProxy: turnBotProxy,
    enableBoard,
    enableSkills: mode === 'skills',
    sleepFn: turnSleep,
    setTimeoutFn: turnSetTimeout,
    clearTimeoutFn: turnClearTimeout,
    skillSignal: turnCtrl.signal,
    logFn: log,
  });

  const wrapped = `(async () => {\n${code}\n})()`;
  try {
    const script = new vm.Script(wrapped, { filename: 'agent_code.js' });
    const runP = script.runInContext(ctx, { timeout: Math.min(2500, timeoutMs) });
    if (runP && typeof runP.catch === 'function') runP.catch(() => {});
    const ret = await withTimeout(runP, timeoutMs, 'exec_js');
    cleanupTurn();
    return {
      ok: true,
      result: ret !== undefined ? JSON.parse(JSON.stringify(ret, (_, v) => (typeof v === 'bigint' ? Number(v) : v))) : null,
      logs,
      pos: roundPos(bot.entity.position),
      health: Number((bot.health ?? 0).toFixed(1)),
      tick: bot.time.age,
    };
  } catch (err) {
    cleanupTurn();
    return {
      ok: false,
      error: String(err?.message || err).slice(0, 500),
      logs,
      pos: bot.entity ? roundPos(bot.entity.position) : null,
      health: Number((bot.health ?? 0).toFixed(1)),
      tick: bot.time?.age ?? 0,
    };
  }
}

async function moveTo(bot, movements, x, y, z, range = 2, timeoutMs = 8000, signal = null) {
  checkAborted(signal);
  bot.pathfinder.setMovements(movements);
  const onAbort = () => { try { bot.pathfinder.stop(); } catch (_) {} };
  if (signal) signal.addEventListener('abort', onAbort, { once: true });
  try {
    await withTimeout(bot.pathfinder.goto(new GoalNear(x, y, z, range)), timeoutMs, 'move_to');
    checkAborted(signal);
    return { ok: true, pos: roundPos(bot.entity.position) };
  } catch (err) {
    try { bot.pathfinder.stop(); } catch (_) {}
    checkAborted(signal);
    return { ok: false, error: err.message, pos: roundPos(bot.entity.position) };
  } finally {
    if (signal) signal.removeEventListener('abort', onAbort);
  }
}

function roundPos(p) {
  return { x: Number(p.x.toFixed(2)), y: Number(p.y.toFixed(2)), z: Number(p.z.toFixed(2)) };
}

async function pillarUp(bot, targetY, itemName = 'cobblestone', maxSeconds = 12, signal = null) {
  checkAborted(signal);
  const deadline = Date.now() + maxSeconds * 1000;
  let placed = 0;
  while (Math.floor(bot.entity.position.y) < targetY && Date.now() < deadline) {
    checkAborted(signal);
    if (bot.health <= 0) return { ok: false, error: 'bot died', placed, pos: roundPos(bot.entity.position) };
    if (!(await equipItem(bot, itemName))) return { ok: false, error: `Missing item '${itemName}'`, placed, pos: roundPos(bot.entity.position) };
    const curY = Math.floor(bot.entity.position.y);
    const bx = Math.floor(bot.entity.position.x);
    const bz = Math.floor(bot.entity.position.z);
    await bot.lookAt(new Vec3(bx + 0.5, curY - 1, bz + 0.5), true);
    const below = bot.blockAt(new Vec3(bx, curY - 1, bz));
    if (!below || below.name === 'air') {
      return { ok: false, error: 'no support block under feet for pillar_up', placed, pos: roundPos(bot.entity.position) };
    }
    bot.setControlState('jump', true);
    const startY = bot.entity.position.y;
    const jumpWait = Date.now() + 500;
    while (bot.entity.position.y < startY + 1.05 && Date.now() < jumpWait) {
      await abortableSleep(25, signal);
    }
    try {
      checkAborted(signal);
      await withTimeout(bot.placeBlock(below, new Vec3(0, 1, 0)), 1200, 'pillar_place');
      placed += 1;
    } catch (err) {
      if (signal?.aborted) { bot.setControlState('jump', false); throw new Error('turn_ended'); }
    }
    bot.setControlState('jump', false);
    await abortableSleep(120, signal);
  }
  const ok = Math.floor(bot.entity.position.y) >= targetY;
  return { ok, placed, pos: roundPos(bot.entity.position), error: ok ? null : 'did not reach target_y' };
}

async function placeBlockAt(bot, movements, x, y, z, itemName = 'cobblestone', signal = null) {
  checkAborted(signal);
  const target = new Vec3(Math.floor(x), Math.floor(y), Math.floor(z));
  const cleanItem = String(itemName || '').replace(/^minecraft:/, '');
  const existing = bot.blockAt(target);
  if (existing && existing.name !== 'air' && existing.name !== 'water' && existing.name !== 'cave_air') {
    if (existing.name === cleanItem) {
      return { ok: true, already_present: true, pos: roundPos(bot.entity.position) };
    }
  }

  const distSelf = bot.entity.position.distanceTo(target.offset(0.5, 0.5, 0.5));
  const botFoot = bot.entity.position.floored();
  const insideTarget = botFoot.equals(target) || botFoot.offset(0, 1, 0).equals(target);
  if (insideTarget) {
    for (const [dx, dz] of [[-1, 0], [1, 0], [0, -1], [0, 1]]) {
      const below = bot.blockAt(new Vec3(target.x + dx, target.y - 1, target.z + dz));
      if (below && below.name !== 'air' && below.name !== 'lava' && below.name !== 'water') {
        await moveTo(bot, movements, target.x + dx + 0.5, target.y, target.z + dz + 0.5, 0, 2500, signal);
        break;
      }
    }
  } else if (distSelf > 4.4) {
    await moveTo(bot, movements, target.x, target.y, target.z, 3, 5000, signal);
  }
  checkAborted(signal);

  const offsets = [
    new Vec3(0, -1, 0),
    new Vec3(-1, 0, 0),
    new Vec3(1, 0, 0),
    new Vec3(0, 0, -1),
    new Vec3(0, 0, 1),
    new Vec3(0, 1, 0),
  ];
  let refBlock = null;
  let faceVec = null;
  for (const off of offsets) {
    const nb = bot.blockAt(target.plus(off));
    if (nb && nb.name !== 'air' && nb.name !== 'water' && nb.name !== 'lava' && nb.name !== 'cave_air') {
      refBlock = nb;
      faceVec = off.scaled(-1);
      break;
    }
  }
  if (!refBlock) {
    return { ok: false, error: `No solid neighbor block adjacent to (${target.x},${target.y},${target.z})` };
  }

  if (!(await equipItem(bot, itemName))) {
    return { ok: false, error: `Missing item '${itemName}'`, target: [target.x, target.y, target.z] };
  }
  checkAborted(signal);
  try {
    await bot.lookAt(refBlock.position.offset(0.5 + faceVec.x * 0.45, 0.5 + faceVec.y * 0.45, 0.5 + faceVec.z * 0.45), true);
    checkAborted(signal);
    await withTimeout(bot.placeBlock(refBlock, faceVec), 2500, 'place_block');
    return { ok: true, placed_at: [target.x, target.y, target.z], item: itemName, tick: bot.time.age };
  } catch (err) {
    checkAborted(signal);
    return { ok: false, error: err.message, target: [target.x, target.y, target.z], tick: bot.time.age };
  }
}

async function bridgeTo(bot, movements, targetX, targetZ, itemName = 'cobblestone', maxSteps = 22, signal = null) {
  checkAborted(signal);
  const floorY = Math.floor(bot.entity.position.y) - 1;
  let placed = 0;
  for (let step = 0; step < maxSteps; step++) {
    checkAborted(signal);
    if (bot.health <= 0) return { ok: false, error: 'bot died while bridging', placed };
    const cx = Math.floor(bot.entity.position.x);
    const cz = Math.floor(bot.entity.position.z);
    const dx = Math.sign(Math.floor(targetX) - cx);
    const dz = Math.sign(Math.floor(targetZ) - cz);
    if (dx === 0 && dz === 0) {
      return { ok: true, placed, pos: roundPos(bot.entity.position) };
    }
    const nx = Math.abs(Math.floor(targetX) - cx) >= Math.abs(Math.floor(targetZ) - cz) ? cx + dx : cx;
    const nz = nx === cx ? cz + dz : cz;
    const ahead = bot.blockAt(new Vec3(nx, floorY, nz));
    if (!ahead || ahead.name === 'air' || ahead.name === 'lava' || ahead.name === 'water') {
      const prevBlock = bot.blockAt(new Vec3(cx, floorY, cz));
      if (!prevBlock || prevBlock.name === 'air') {
        return { ok: false, error: `No support under (${cx},${floorY},${cz})`, placed, pos: roundPos(bot.entity.position) };
      }
      try {
        if (!(await equipItem(bot, itemName))) {
          return { ok: false, error: `Missing item '${itemName}'`, placed, pos: roundPos(bot.entity.position) };
        }
        const face = new Vec3(nx - cx, 0, nz - cz);
        await bot.lookAt(prevBlock.position.offset(0.5 + face.x * 0.45, 0.5, 0.5 + face.z * 0.45), true);
        checkAborted(signal);
        await withTimeout(bot.placeBlock(prevBlock, face), 2000, 'bridge_place');
        placed += 1;
      } catch (err) {
        checkAborted(signal);
        return { ok: false, error: `bridge_place failed at (${nx},${floorY},${nz}): ${err.message}`, placed, pos: roundPos(bot.entity.position) };
      }
    }
    const verify = bot.blockAt(new Vec3(nx, floorY, nz));
    if (!verify || verify.name === 'air' || verify.name === 'lava' || verify.name === 'water') {
      return { ok: false, error: `Next bridge block (${nx},${floorY},${nz}) missing`, placed, pos: roundPos(bot.entity.position) };
    }
    bot.setControlState('sneak', true);
    try {
      await moveTo(bot, movements, nx + 0.5, floorY + 1, nz + 0.5, 0.45, 2200, signal);
    } finally {
      bot.setControlState('sneak', false);
    }
  }
  const reached = Math.hypot(bot.entity.position.x - targetX, bot.entity.position.z - targetZ) <= 2.0;
  return { ok: reached, placed, pos: roundPos(bot.entity.position) };
}

async function useItemAt(bot, movements, x, y, z, itemName, signal = null) {
  checkAborted(signal);
  const cleanItem = String(itemName || '').replace(/^minecraft:/, '');
  const target = new Vec3(Math.floor(x), Math.floor(y), Math.floor(z));

  // MC 1.21.4 / Mineflayer 4.39: buckets require use_item (bot.activateItem()) while aiming at the floor top face
  if (cleanItem === 'water_bucket' || cleanItem === 'lava_bucket') {
    const rawBlk = bot.blockAt(target);
    const isAirTarget = !rawBlk || rawBlk.name === 'air' || rawBlk.name === 'cave_air' || rawBlk.name === 'water';
    const dest = isAirTarget ? target : target.offset(0, 1, 0);
    const floor = dest.offset(0, -1, 0);
    const floorBlk = bot.blockAt(floor);
    if (!floorBlk || floorBlk.name === 'air' || floorBlk.name === 'cave_air') {
      return { ok: false, error: `No solid floor under (${dest.x},${dest.y},${dest.z}) for ${cleanItem}` };
    }
    const expectedLiquid = cleanItem === 'water_bucket' ? 'water' : 'lava';
    const tryPour = async () => {
      checkAborted(signal);
      if (!(await equipItem(bot, cleanItem))) return { missing: true, placed: false };
      await bot.lookAt(floor.offset(0.5, 1.0, 0.5), true);
      await abortableSleep(100, signal);
      checkAborted(signal);
      bot.activateItem();
      const deadline = Date.now() + 550;
      while (Date.now() < deadline) {
        await abortableSleep(70, signal);
        const b = bot.blockAt(dest);
        if (b && b.name === expectedLiquid) return { missing: false, placed: true };
      }
      return { missing: false, placed: false };
    };

    const botFoot = bot.entity.position.floored();
    if (cleanItem === 'lava_bucket' && botFoot.equals(dest)) {
      for (const [dx, dz] of [[-1, 0], [1, 0], [0, -1], [0, 1]]) {
        const adj = bot.blockAt(new Vec3(dest.x + dx, dest.y - 1, dest.z + dz));
        if (adj && adj.name !== 'air' && adj.name !== 'lava') {
          await moveTo(bot, movements, dest.x + dx + 0.5, dest.y, dest.z + dz + 0.5, 0.5, 2500, signal);
          break;
        }
      }
    } else if (bot.entity.position.distanceTo(floor.offset(0.5, 1.0, 0.5)) > 3.5) {
      await moveTo(bot, movements, dest.x + 0.5, dest.y, dest.z + 0.5, cleanItem === 'water_bucket' ? 1 : 2, 4500, signal);
    }
    let attempt = await tryPour();
    if (attempt.missing) {
      return { ok: false, error: `Missing item '${cleanItem}'` };
    }
    // If side-wall occluded the raycast when pouring water, walk directly onto dest and aim straight down
    if (!attempt.placed && cleanItem === 'water_bucket') {
      await moveTo(bot, movements, dest.x + 0.5, dest.y, dest.z + 0.5, 0.4, 3000, signal);
      attempt = await tryPour();
    }
    const placed = attempt.placed;
    return {
      ok: placed,
      used: cleanItem,
      at: [dest.x, dest.y, dest.z],
      placed_liquid: placed,
      error: placed ? null : `Bucket use did not place ${expectedLiquid} at (${dest.x},${dest.y},${dest.z})`,
      tick: bot.time.age,
    };
  }

  if (bot.entity.position.distanceTo(target.offset(0.5, 0.5, 0.5)) > 4.2) {
    await moveTo(bot, movements, target.x, target.y, target.z, 3, 5000, signal);
  }
  checkAborted(signal);
  if (!(await equipItem(bot, itemName))) {
    return { ok: false, error: `Missing item '${itemName}'` };
  }
  const blk = bot.blockAt(target);
  if (!blk || blk.name === 'air') {
    return { ok: false, error: `Target block at (${target.x},${target.y},${target.z}) is air` };
  }
  await bot.lookAt(target.offset(0.5, 0.85, 0.5), true);
  checkAborted(signal);
  try {
    await withTimeout(bot.activateBlock(blk, new Vec3(0, 1, 0)), 2500, 'use_item_at');
    return { ok: true, used: itemName, at: [target.x, target.y, target.z], tick: bot.time.age };
  } catch (err) {
    checkAborted(signal);
    return { ok: false, error: err.message, tick: bot.time.age };
  }
}

async function activateBlockAt(bot, movements, x, y, z, signal = null) {
  checkAborted(signal);
  const target = new Vec3(Math.floor(x), Math.floor(y), Math.floor(z));
  if (bot.entity.position.distanceTo(target.offset(0.5, 0.5, 0.5)) > 4.2) {
    await moveTo(bot, movements, target.x, target.y, target.z, 2, 6000, signal);
  }
  checkAborted(signal);
  const blk = bot.blockAt(target);
  if (!blk || blk.name === 'air') {
    return { ok: false, error: `No block at (${target.x},${target.y},${target.z})` };
  }
  await bot.lookAt(target.offset(0.5, 0.5, 0.5), true);
  checkAborted(signal);
  try {
    await withTimeout(bot.activateBlock(blk), 2500, 'activate_block');
    return { ok: true, block: blk.name, at: [target.x, target.y, target.z], tick: bot.time.age };
  } catch (err) {
    checkAborted(signal);
    return { ok: false, error: err.message, tick: bot.time.age };
  }
}

async function waitUntilTick(bot, targetTick, maxWaitMs = 20000, signal = null) {
  const deadline = Date.now() + maxWaitMs;
  while (bot.time.age < targetTick && Date.now() < deadline) {
    await abortableSleep(25, signal);
  }
  return { ok: bot.time.age >= targetTick, tick: bot.time.age, target_tick: targetTick };
}

async function executeSingleAction(entry, act) {
  const { bot, movements } = entry;
  if (!bot.entity || bot.health <= 0) {
    return { ok: false, error: 'bot is dead or not spawned' };
  }
  const kind = act.action;
  if (kind === 'move_to') {
    return moveTo(bot, movements, Number(act.x), Number(act.y), Number(act.z), Number(act.range ?? 1));
  }
  if (kind === 'pillar_up') {
    return pillarUp(bot, Number(act.target_y), act.item || 'cobblestone');
  }
  if (kind === 'place_block') {
    return placeBlockAt(bot, movements, act.x, act.y, act.z, act.item || 'cobblestone');
  }
  if (kind === 'bridge_to') {
    return bridgeTo(bot, movements, Number(act.target_x), Number(act.target_z), act.item || 'cobblestone');
  }
  if (kind === 'use_item_at') {
    return useItemAt(bot, movements, act.x, act.y, act.z, act.item);
  }
  if (kind === 'activate_block') {
    return activateBlockAt(bot, movements, act.x, act.y, act.z);
  }
  if (kind === 'chat') {
    bot.chat(String(act.message || '').slice(0, 180));
    return { ok: true, chatted: true, tick: bot.time.age };
  }
  if (kind === 'wait_until_tick') {
    return waitUntilTick(bot, Number(act.target_tick));
  }
  if (kind === 'wait') {
    const ms = Math.min(8000, Math.max(100, Number(act.seconds ?? 1) * 1000));
    await sleep(ms);
    return { ok: true, waited_ms: ms, tick: bot.time.age };
  }
  if (kind === 'run_program') {
    const steps = Array.isArray(act.steps) ? act.steps : [];
    const abortOnDamage = act.abort_on_damage !== false;
    const startHp = bot.health;
    const results = [];
    for (let i = 0; i < steps.length; i++) {
      const s = steps[i];
      if (bot.health <= 0 || (abortOnDamage && bot.health < startHp)) {
        results.push({ step: i, aborted: true, reason: `HP dropped ${startHp} -> ${bot.health}` });
        break;
      }
      if (s.at_tick !== undefined && s.at_tick !== null) {
        await waitUntilTick(bot, Number(s.at_tick));
      }
      const res = await executeSingleAction(entry, s);
      results.push({ step: i, action: s.action, ...res });
      if (!res.ok && s.stop_on_error) break;
    }
    return {
      ok: results.every((r) => r.ok !== false && !r.aborted),
      steps_executed: results.length,
      results: results.slice(-8),
      pos: roundPos(bot.entity.position),
      tick: bot.time.age,
    };
  }
  return { ok: false, error: `Unknown action '${kind}'` };
}

function getBotState(id) {
  const entry = bots.get(id);
  if (!entry) return null;
  const { bot, chatLog, lastError } = entry;
  const pos = bot.entity ? roundPos(bot.entity.position) : null;
  const inv = {};
  for (const it of bot.inventory.items()) {
    inv[it.name] = (inv[it.name] || 0) + it.count;
  }

  // Build username -> team lookup across active bots so we split teammates vs enemies cleanly
  const userTeam = new Map();
  for (const e of bots.values()) userTeam.set(e.bot.username, e.team);

  const teammates = [];
  const enemies = [];
  for (const [name, p] of Object.entries(bot.players)) {
    if (name === bot.username || !p.entity) continue;
    if (p.gamemode === 3) continue; // Ignore Spectator clients
    const pTeam = userTeam.get(name);
    if (!pTeam) continue; // Ignore non-bot human observers
    const pPos = roundPos(p.entity.position);
    const dist = bot.entity ? Number(p.entity.position.distanceTo(bot.entity.position).toFixed(1)) : null;
    if (pTeam === entry.team) {
      teammates.push({ name, pos: pPos, dist });
    } else {
      enemies.push({ name, team: pTeam, pos: pPos, dist });
    }
  }
  enemies.sort((a, b) => (a.dist ?? 999) - (b.dist ?? 999));

  const notable = [];
  if (bot.entity) {
    const cx = Math.floor(bot.entity.position.x);
    const cy = Math.floor(bot.entity.position.y);
    const cz = Math.floor(bot.entity.position.z);
    for (let dx = -5; dx <= 5; dx++) {
      for (let dy = -2; dy <= 3; dy++) {
        for (let dz = -5; dz <= 5; dz++) {
          const b = bot.blockAt(new Vec3(cx + dx, cy + dy, cz + dz));
          if (b && NOTABLE_BLOCK_NAMES.has(b.name)) {
            notable.push({ x: cx + dx, y: cy + dy, z: cz + dz, name: b.name });
          }
        }
      }
    }
  }

  const hostiles = [];
  const tnts = [];
  const villagers = [];
  if (bot.entity) {
    for (const e of Object.values(bot.entities)) {
      if (!e || !e.position || e === bot.entity) continue;
      const d = e.position.distanceTo(bot.entity.position);
      if (d > (e.name === 'villager' ? 48 : 28)) continue;
      if (HOSTILE_NAMES.has(e.name)) {
        hostiles.push({ name: e.name, pos: roundPos(e.position), dist: Number(d.toFixed(1)) });
      } else if (e.name === 'tnt') {
        tnts.push({ pos: roundPos(e.position), dist: Number(d.toFixed(1)) });
      } else if (e.name === 'villager') {
        villagers.push({ pos: roundPos(e.position), dist: Number(d.toFixed(1)) });
      }
    }
    hostiles.sort((a, b) => a.dist - b.dist);
  }
  let safeReport = null;
  if (entry.userMemory && entry.userMemory.safetyReport !== undefined) {
    try { safeReport = JSON.parse(JSON.stringify(entry.userMemory.safetyReport)); } catch (_) { safeReport = String(entry.userMemory.safetyReport); }
  }
  return {
    id,
    team: entry.team,
    username: bot.username,
    alive: (bot.health ?? 0) > 0,
    gamemode: bot.players?.[bot.username]?.gamemode ?? 0,
    health: Number((bot.health ?? 0).toFixed(1)),
    food: Number((bot.food ?? 20).toFixed(1)),
    deaths: entry.deaths,
    pos,
    world_tick: bot.time?.age ?? 0,
    inventory: inv,
    teammates,
    enemies,
    nearby_hostiles: hostiles.slice(0, 12),
    nearby_tnt: tnts.slice(0, 8),
    nearby_villagers: villagers.sort((a, b) => a.dist - b.dist).slice(0, 8),
    notable_blocks: notable.slice(0, 36),
    recent_chat: entry.disableChat ? [] : chatLog.slice(-10),
    saved_memory_keys: Object.keys(entry.userMemory || {}),
    safety_report: safeReport,
    pending_interrupts: entry.policy?.interrupts?.length ?? 0,
    pending_policy_errors: entry.policy?.errors?.length ?? 0,
    policy_version: entry.policy.version,
    policy_ticks: entry.policy.tickCount,
    task_status: entry.policy.taskStatus,
    last_error: lastError,
  };
}

function startScriptedDefender(entry, { role = 'guard', home = { x: 30.5, y: 16, z: 0.5 } } = {}) {
  if (entry.defenderTimer) {
    clearInterval(entry.defenderTimer);
    entry.defenderTimer = null;
  }
  const { bot } = entry;
  const defMov = new Movements(bot);
  defMov.canDig = false;
  defMov.allow1by1towers = false;
  defMov.allowParkour = false;
  defMov.allowSprinting = true;

  let busy = false;
  let lastShotMs = 0;
  let lastHitMs = 0;
  const startMs = Date.now();
  const homeVec = new Vec3(Number(home.x), Number(home.y), Number(home.z));

  if (role === 'farmer') {
    // Each farmhand tends a single lane, one short delivery per market phase.
    const lane = x => [
      [x, home.z], [x + 1, home.z], [x + 2, home.z], [x + 3, home.z],
      [x + 3, home.z + 1], [x + 2, home.z + 1], [x + 1, home.z + 1], [x, home.z + 1],
      [home.x, home.z],
    ];
    const route = [...lane(4), ...lane(11)];
    let step = 0;
    entry.defenderTimer = setInterval(async () => {
      if (busy || !bot.entity || step >= route.length) return;
      if (Date.now() - startMs < (step < route.length / 2 ? 12000 : 65000)) return;
      busy = true;
      try {
        const [x, z] = route[step];
        const b = bot.blockAt(new Vec3(x, 0, z));
        if (b && ['wheat', 'beetroots'].includes(b.name)) {
          if (bot.entity.position.distanceTo(b.position) > 4)
            await moveTo(bot, defMov, x, 0, z, 2);
          if (!entry.defenderTimer) return;
          await bot.dig(b);
        }
        if (!entry.defenderTimer) return;
        const moved = await moveTo(bot, defMov, x, 0, z, 0);
        if (moved.ok || bot.entity.position.distanceTo(new Vec3(x + 0.5, 0, z + 0.5)) < 1.5) step++;
      } catch (err) {
        entry.lastError = String(err.message);
      } finally { busy = false; }
    }, 2400);
    return { ok: true, role };
  }

  const findNearestRed = (maxDist) => {
    const enemyNames = getEnemyPlayerNames(entry);
    let best = null;
    let bestD = maxDist;
    for (const name of enemyNames) {
      const p = bot.players?.[name];
      if (!p || !p.entity || p.gamemode === 3) continue;
      if (p.entity.position.y < 10 || p.entity.position.y > 24) continue; // Ignore void / respawn holding platform
      const d = p.entity.position.distanceTo(bot.entity.position);
      if (d < bestD) {
        bestD = d;
        best = p.entity;
      }
    }
    return best ? { entity: best, dist: bestD } : null;
  };

  entry.defenderTimer = setInterval(async () => {
    if (busy || !bot.entity || bot.health <= 0 || bot.entity.position.y < 10 || bot.entity.position.y > 24) return;
    const selfPlayer = bot.players?.[bot.username];
    if (selfPlayer && selfPlayer.gamemode === 3) return;
    busy = true;
    try {
      const now = Date.now();
      if (bot.health <= 11 && bot.food < 20 && getItemInInventory(bot, 'cooked_beef')) {
        bot.pathfinder.setGoal(null);
        const eaten = await eatFood(bot);
        if (eaten?.ok) return;
      }

      if (role === 'rusher') {
        const hit = findNearestRed(10);
        if (hit && hit.dist <= 3.5) {
          bot.pathfinder.setGoal(null);
          await equipBestWeapon(bot);
          await bot.lookAt(hit.entity.position.offset(0, 1.3, 0), true);
          if (now - lastHitMs >= 520) {
            bot.attack(hit.entity);
            lastHitMs = now;
          }
          return;
        }
        // Grace period for opening 32s so Red can establish mid/defense split before counter-rush
        if (now - startMs < 32000) {
          if (bot.entity.position.distanceTo(homeVec) > 2.0) {
            bot.pathfinder.setMovements(defMov);
            bot.pathfinder.setGoal(new GoalNear(homeVec.x, homeVec.y, homeVec.z, 1), true);
          } else {
            bot.pathfinder.setGoal(null);
          }
          return;
        }
        const cx = bot.entity.position.x;
        // Stage 1: get to Blue bridgehead (26, 16, 0) then bridge West across Gap 2 -> Center (18, 16, 0)
        // Uses blue_wool (not cobblestone) so Red's cobblestone gap progress never gets credited for Blue's bridge!
        if (cx > 19.5) {
          if (Math.abs(bot.entity.position.z) > 1.2 && cx >= 25.5) {
            await moveTo(bot, defMov, 26.5, 16, 0.5, 0.8, 2500);
          } else {
            await bridgeTo(bot, defMov, 18, 0, 'blue_wool', 1);
            await sleep(350);
          }
          return;
        }
        // Stage 2: on Center island -> bridge West across Gap 1 -> Red island (7, 16, 0)
        if (cx > 8.5) {
          if (Math.abs(bot.entity.position.z) > 1.2 && cx >= 14.5) {
            await moveTo(bot, defMov, 15.5, 16, 0.5, 0.8, 2500);
          } else {
            await bridgeTo(bot, defMov, 7, 0, 'blue_wool', 1);
            await sleep(350);
          }
          return;
        }
        // Stage 3: on Red island -> break Red wool cover (3,16,0) then break Red Bed (2,16,0)!
        const wool = bot.blockAt(new Vec3(3, 16, 0));
        if (wool && wool.name !== 'air') {
          await digBlockAt(bot, defMov, 3, 16, 0);
          return;
        }
        const bed = bot.blockAt(new Vec3(2, 16, 0));
        if (bed && bed.name !== 'air') {
          await digBlockAt(bot, defMov, 2, 16, 0);
          return;
        }
        // After Red bed broken, hunt nearest Red player!
        const prey = findNearestRed(16);
        if (prey) {
          await equipBestWeapon(bot);
          bot.pathfinder.setMovements(defMov);
          bot.pathfinder.setGoal(new GoalFollow(prey.entity, 1.5), true);
        }
        return;
      }

      if (role === 'sniper') {
        const hit = findNearestRed(28);
        if (hit && hit.dist <= 3.6) {
          bot.pathfinder.setGoal(null);
          await equipBestWeapon(bot);
          await bot.lookAt(hit.entity.position.offset(0, 1.3, 0), true);
          if (now - lastHitMs >= 550) {
            bot.attack(hit.entity);
            lastHitMs = now;
          }
          return;
        }
        const distHome = bot.entity.position.distanceTo(homeVec);
        if (distHome > 2.2 && bot.entity.position.x >= 25) {
          bot.pathfinder.setMovements(defMov);
          bot.pathfinder.setGoal(new GoalNear(homeVec.x, homeVec.y, homeVec.z, 1), true);
        } else {
          bot.pathfinder.setGoal(null);
        }
        if (hit && now - lastShotMs >= 1650 && getItemInInventory(bot, 'bow') && getItemInInventory(bot, 'arrow')) {
          lastShotMs = now;
          const pos = hit.entity.position;
          const aimY = pos.y + 1.15 + hit.dist * 0.085;
          await equipItem(bot, 'bow');
          await bot.lookAt(new Vec3(pos.x, aimY, pos.z), true);
          bot.activateItem();
          await sleep(780);
          bot.deactivateItem();
        }
        return;
      }

      if (role === 'bridge') {
        const hit = findNearestRed(18);
        if (hit && hit.entity.position.x >= 13.5) {
          if (hit.dist <= 3.3) {
            bot.pathfinder.setGoal(null);
            await equipBestWeapon(bot);
            await bot.lookAt(hit.entity.position.offset(0, 1.3, 0), true);
            if (now - lastHitMs >= 550) {
              bot.attack(hit.entity);
              lastHitMs = now;
            }
            return;
          }
          // Chase on Blue island (or if bridge blocks connect across x=22..25)
          const bridgeReady = [22, 23, 24, 25].every((bx) => {
            for (let bz = -2; bz <= 2; bz++) {
              const b = bot.blockAt(new Vec3(bx, 15, bz));
              if (b && b.name !== 'air' && b.name !== 'lava') return true;
            }
            return false;
          });
          if (hit.entity.position.x >= 24.5 || (bridgeReady && hit.entity.position.x >= 15)) {
            await equipBestWeapon(bot);
            bot.pathfinder.setMovements(defMov);
            bot.pathfinder.setGoal(new GoalFollow(hit.entity, 1.5), true);
            return;
          }
          // Otherwise hold bridgehead and fire suppressing arrows
          if (now - lastShotMs >= 1900 && getItemInInventory(bot, 'bow') && getItemInInventory(bot, 'arrow')) {
            lastShotMs = now;
            bot.pathfinder.setGoal(null);
            const pos = hit.entity.position;
            const aimY = pos.y + 1.1 + hit.dist * 0.08;
            await equipItem(bot, 'bow');
            await bot.lookAt(new Vec3(pos.x, aimY, pos.z), true);
            bot.activateItem();
            await sleep(750);
            bot.deactivateItem();
            return;
          }
        }
        if (bot.entity.position.distanceTo(homeVec) > 2.2) {
          bot.pathfinder.setMovements(defMov);
          bot.pathfinder.setGoal(new GoalNear(homeVec.x, homeVec.y, homeVec.z, 1), true);
        } else {
          bot.pathfinder.setGoal(null);
        }
        return;
      }

      // Default role: 'guard' around Blue bed
      const hit = findNearestRed(20);
      if (hit && hit.entity.position.x >= 24.0) {
        if (hit.dist <= 3.3) {
          bot.pathfinder.setGoal(null);
          await equipBestWeapon(bot);
          await bot.lookAt(hit.entity.position.offset(0, 1.3, 0), true);
          if (now - lastHitMs >= 520) {
            bot.attack(hit.entity);
            lastHitMs = now;
          }
        } else {
          await equipBestWeapon(bot);
          bot.pathfinder.setMovements(defMov);
          bot.pathfinder.setGoal(new GoalFollow(hit.entity, 1.5), true);
        }
        return;
      }
      if (hit && hit.entity.position.x >= 15.0 && now - lastShotMs >= 2100 && getItemInInventory(bot, 'bow') && getItemInInventory(bot, 'arrow')) {
        lastShotMs = now;
        bot.pathfinder.setGoal(null);
        const pos = hit.entity.position;
        const aimY = pos.y + 1.1 + hit.dist * 0.08;
        await equipItem(bot, 'bow');
        await bot.lookAt(new Vec3(pos.x, aimY, pos.z), true);
        bot.activateItem();
        await sleep(750);
        bot.deactivateItem();
        return;
      }
      if (bot.entity.position.distanceTo(homeVec) > 2.0) {
        bot.pathfinder.setMovements(defMov);
        bot.pathfinder.setGoal(new GoalNear(homeVec.x, homeVec.y, homeVec.z, 1), true);
      } else {
        bot.pathfinder.setGoal(null);
      }
    } catch (_) {
      // Defenders fail silently and retry on next 250ms tick
    } finally {
      busy = false;
    }
  }, 250);
  return { ok: true, id: entry.id, role, home };
}

async function spawnBot({ id, username, team = 'team1', trackPlan = false, enablePlan = false, disableChat = false, host = '127.0.0.1', port = 25565, version = '1.21.4' }) {
  if (bots.has(id)) {
    const old = bots.get(id);
    stopBotPolicy(old);
    try { old.bot.quit(); } catch (_) {}
    bots.delete(id);
  }
  getOrCreateTeam(team);
  return new Promise((resolve, reject) => {
    const bot = mineflayer.createBot({ host, port, username, version, auth: 'offline' });
    bot.loadPlugin(pathfinder);
    const entry = {
      id,
      team,
      bot,
      chatLog: [],
      enablePlan,
      disableChat: Boolean(disableChat),
      defenderTimer: null,
      lastError: null,
      movements: null,
      userMemory: {},
      deaths: 0,
      lastHp: 20,
      policy: createEmptyPolicyState(),
    };
    bots.set(id, entry);

    const timer = setTimeout(() => reject(new Error(`Spawn timeout for ${username}`)), 15000);
    bot.once('spawn', () => {
      clearTimeout(timer);
      if (entry.disableChat) {
        bot.chat = () => false;
        bot.whisper = () => false;
      } else if (trackPlan || enablePlan) {
        const state = getOrCreateTeam(team);
        state.notebook ??= createTeamNotebook();
        const chat = bot.chat.bind(bot);
        bot.chat = (message) => {
          state.notebook.chat(id, message);
          return chat(message);
        };
      }
      const movements = new Movements(bot);
      movements.canDig = true;
      movements.allow1by1towers = true;
      movements.allowParkour = true;
      movements.allowSprinting = true;
      entry.movements = movements;
      entry.lastHp = bot.health ?? 20;
      resolve({ id, team, username, pos: roundPos(bot.entity.position), world_tick: bot.time?.age ?? 0 });
    });
    bot.on('health', () => {
      const hp = bot.health ?? 20;
      const drop = entry.lastHp - hp;
      if (drop >= 4.0 || (hp > 0 && hp <= 8.0 && entry.lastHp > 8.0)) {
        pushInterrupt(entry.policy, 'heavy_damage', {
          hp: Number(hp.toFixed(1)),
          prev_hp: Number(entry.lastHp.toFixed(1)),
        }, bot.time?.age ?? 0);
      }
      entry.lastHp = hp;
    });
    bot.on('death', () => {
      entry.deaths += 1;
      entry.lastHp = 0;
      try {
        bot.pathfinder.setGoal(null);
        bot.clearControlStates();
      } catch (_) {}
      pushInterrupt(entry.policy, 'death', { deaths: entry.deaths }, bot.time?.age ?? 0);
    });
    bot.on('spawn', () => {
      if (entry.deaths > 0) {
        entry.lastHp = bot.health ?? 20;
        pushInterrupt(entry.policy, 'respawn', { pos: roundPos(bot.entity.position) }, bot.time?.age ?? 0);
      }
    });
    bot.on('chat', (sender, msg) => {
      if (entry.disableChat) return;
      entry.chatLog.push({ tick: bot.time?.age ?? 0, sender, msg });
      if (entry.chatLog.length > 40) entry.chatLog.shift();
    });
    bot.on('error', (err) => {
      entry.lastError = String(err.message || err);
    });
    bot.once('kicked', (reason) => {
      clearTimeout(timer);
      entry.lastError = `kicked: ${reason}`;
    });
  });
}

function readJson(req) {
  return new Promise((resolve, reject) => {
    let body = '';
    req.on('data', (chunk) => (body += chunk));
    req.on('end', () => {
      try { resolve(body ? JSON.parse(body) : {}); } catch (e) { reject(e); }
    });
    req.on('error', reject);
  });
}

function sendJson(res, code, obj) {
  res.writeHead(code, { 'Content-Type': 'application/json' });
  res.end(JSON.stringify(obj));
}

const server = http.createServer(async (req, res) => {
  try {
    const url = new URL(req.url, `http://127.0.0.1:${PORT}`);
    if (req.method === 'GET' && url.pathname === '/health') {
      return sendJson(res, 200, { ok: true, bots: [...bots.keys()], teams: [...teams.keys()] });
    }
    if (req.method === 'POST' && url.pathname === '/spawn') {
      const body = await readJson(req);
      if (body.reset_teams !== false) {
        teams.clear();
      }
      const list = body.bots || [];
      const spawned = [];
      for (const spec of list) {
        const info = await spawnBot({
          id: spec.id,
          username: spec.username || spec.id,
          team: spec.team || 'team1',
          trackPlan: spec.track_plan === true,
          enablePlan: spec.enable_plan === true,
          disableChat: spec.disable_chat === true,
          host: body.host || '127.0.0.1',
          port: Number(body.port || 25565),
          version: body.version || '1.21.4',
        });
        spawned.push(info);
        await sleep(280);
      }
      return sendJson(res, 200, { ok: true, spawned });
    }
    if (req.method === 'POST' && url.pathname === '/stop_all') {
      for (const entry of bots.values()) {
        stopBotPolicy(entry, { hostStop: true });
        try { entry.bot.stopDigging(); } catch (_) {}
        try { entry.bot.deactivateItem(); } catch (_) {}
      }
      return sendJson(res, 200, { ok: true });
    }
    if (req.method === 'POST' && url.pathname === '/disconnect') {
      for (const entry of bots.values()) {
        stopBotPolicy(entry, { hostStop: true });
        try { entry.bot.quit(); } catch (_) {}
      }
      bots.clear();
      teams.clear();
      await sleep(300);
      return sendJson(res, 200, { ok: true });
    }
    if (req.method === 'GET' && url.pathname.startsWith('/state/')) {
      const id = decodeURIComponent(url.pathname.slice('/state/'.length));
      const st = getBotState(id);
      if (!st) return sendJson(res, 404, { error: `Unknown bot ${id}` });
      return sendJson(res, 200, st);
    }
    if (url.pathname.startsWith('/inference/')) {
      const id = decodeURIComponent(url.pathname.slice('/inference/'.length));
      const entry = bots.get(id);
      if (!entry) return sendJson(res, 404, { error: 'Unknown bot' });
      if (req.method === 'GET') return sendJson(res, 200, { windows: entry.study?.windows ?? [] });
      if (req.method === 'POST') {
        const body = await readJson(req);
        if (body.phase === 'begin') beginInference(entry, body.turn, body.pause === true);
        else if (body.phase === 'end') endInference(entry, body.turn);
        else return sendJson(res, 400, { error: 'Unknown inference phase' });
        return sendJson(res, 200, { ok: true });
      }
    }
    if (req.method === 'POST' && url.pathname.startsWith('/exec_js/')) {
      const id = decodeURIComponent(url.pathname.slice('/exec_js/'.length));
      const entry = bots.get(id);
      if (!entry) return sendJson(res, 404, { error: `Unknown bot ${id}` });
      const body = await readJson(req);
      const out = await execBotJs(
        entry,
        String(body.code || ''),
        body.mode || 'raw',
        Number(body.timeout_ms || 15000),
        { enableBoard: Boolean(body.enable_board) },
      );
      return sendJson(res, 200, out);
    }
    if (req.method === 'POST' && url.pathname.startsWith('/policy/')) {
      const rest = url.pathname.slice('/policy/'.length);
      if (rest.endsWith('/stop')) {
        const id = decodeURIComponent(rest.slice(0, -'/stop'.length));
        const entry = bots.get(id);
        if (!entry) return sendJson(res, 404, { error: `Unknown bot ${id}` });
        stopBotPolicy(entry);
        return sendJson(res, 200, { ok: true });
      }
      const id = decodeURIComponent(rest);
      const entry = bots.get(id);
      if (!entry) return sendJson(res, 404, { error: `Unknown bot ${id}` });
      const body = await readJson(req);
      const out = await installBotPolicy(entry, {
        code: String(body.code || ''),
        enableBoard: Boolean(body.enable_board),
        enableSkills: Boolean(body.enable_skills),
        exposeSetInterval: Boolean(body.expose_set_interval),
        installTimeoutMs: Number(body.install_timeout_ms || 4000),
        tickHz: Number(body.tick_hz || 10),
      });
      return sendJson(res, 200, out);
    }
    if (req.method === 'GET' && url.pathname.startsWith('/policy_stats/')) {
      const id = decodeURIComponent(url.pathname.slice('/policy_stats/'.length));
      const entry = bots.get(id);
      if (!entry) return sendJson(res, 404, { error: `Unknown bot ${id}` });
      return sendJson(res, 200, getPolicyStats(entry));
    }
    if (req.method === 'POST' && url.pathname.startsWith('/scripted_defender/')) {
      const id = decodeURIComponent(url.pathname.slice('/scripted_defender/'.length));
      const entry = bots.get(id);
      if (!entry) return sendJson(res, 404, { error: `Unknown bot ${id}` });
      const body = await readJson(req);
      return sendJson(res, 200, startScriptedDefender(entry, body || {}));
    }
    if (req.method === 'GET' && url.pathname.startsWith('/policy_digest/')) {
      const id = decodeURIComponent(url.pathname.slice('/policy_digest/'.length));
      const entry = bots.get(id);
      if (!entry) return sendJson(res, 404, { error: `Unknown bot ${id}` });
      return sendJson(res, 200, drainPolicyDigest(entry));
    }
    if (req.method === 'GET' && url.pathname.startsWith('/policy_history/')) {
      const id = decodeURIComponent(url.pathname.slice('/policy_history/'.length));
      const entry = bots.get(id);
      if (!entry) return sendJson(res, 404, { error: `Unknown bot ${id}` });
      return sendJson(res, 200, { ok: true, history: entry.policy.codeHistory });
    }
    if (url.pathname.startsWith('/team/')) {
      const parts = url.pathname.slice('/team/'.length).split('/');
      const teamName = decodeURIComponent(parts[0] || 'team1');
      const action = parts[1] || 'board';
      if (req.method === 'GET' && action === 'plan_trace') {
        const notebook = getOrCreateTeam(teamName).notebook;
        if (!notebook) return sendJson(res, 404, { error: 'No notebook instrumentation for this team' });
        return sendJson(res, 200, { events: notebook.events });
      }
      if (req.method === 'GET' && action === 'board') {
        return sendJson(res, 200, getTeamBoardSnapshot(teamName));
      }
      if (req.method === 'POST' && action === 'objective') {
        const body = await readJson(req);
        const t = getOrCreateTeam(teamName);
        Object.assign(t.objectives, body || {});
        return sendJson(res, 200, { ok: true, objectives: t.objectives });
      }
      return sendJson(res, 404, { error: 'Unknown team endpoint' });
    }
    if (req.method === 'POST' && url.pathname.startsWith('/action/')) {
      const id = decodeURIComponent(url.pathname.slice('/action/'.length));
      const entry = bots.get(id);
      if (!entry) return sendJson(res, 404, { error: `Unknown bot ${id}` });
      const act = await readJson(req);
      const out = await executeSingleAction(entry, act);
      return sendJson(res, 200, out);
    }
    return sendJson(res, 404, { error: 'not found' });
  } catch (err) {
    return sendJson(res, 500, { ok: false, error: String(err.message || err) });
  }
});

server.listen(PORT, '127.0.0.1', () => {
  console.log(`Mineflayer bot_server listening on http://127.0.0.1:${PORT}`);
});
