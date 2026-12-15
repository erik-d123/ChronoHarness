// Shared by the study controllers: the sandbox for generated programs and the JSON-lines loop that Python drives.
import readline from 'node:readline';
import vm from 'node:vm';

// Only JSON and language builtins cross the program boundary, and every program gets its own context and state.
// arg names the global that carries the observation text. Programs can see it, so each study keeps its own name.
// Returns the result as JSON text, or the raw value when json is false.
export function loadProgram(code, {entry, arg, missing, hidden, installMs, callMs, json = true}) {
  const context = vm.createContext(Object.create(null), {
    codeGeneration: {strings: false, wasm: false}, microtaskMode: 'afterEvaluate',
  });
  const removed = [...hidden.map(name => 'globalThis.' + name), 'Math.random'].map(name => name + '=undefined;').join('');
  new vm.Script(`"use strict";${removed}const state={};\n${code}\nif(typeof ${entry}!=="function")throw new Error(${JSON.stringify(missing)})`)
    .runInContext(context, {timeout: installMs});
  const call = `${entry}(JSON.parse(${arg}),state)`;
  const dispatch = new vm.Script(json ? `JSON.stringify(${call} ?? null)` : call);
  return obs => {
    context[arg] = JSON.stringify(obs);
    return dispatch.runInContext(context, {timeout: callMs});
  };
}

// One request per stdin line, one {ok, result} or {ok, error} reply per stdout line, until the quit op.
export async function serve(rpc) {
  for await (const line of readline.createInterface({input: process.stdin, crlfDelay: Infinity})) {
    try {
      const msg = JSON.parse(line);
      const result = await rpc(msg);
      process.stdout.write(JSON.stringify({ok: true, result}) + '\n');
      if (msg.op === 'quit') break;
    } catch (err) {
      process.stdout.write(JSON.stringify({ok: false, error: String(err.stack)}) + '\n');
    }
  }
  process.exit(0);
}
