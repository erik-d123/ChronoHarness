// Run a frozen team program with fresh private state, in live play and in offline replay.
import {readFileSync} from 'node:fs';
import {loadProgram} from './controller_runtime.mjs';

export function createActor(code){
  // the closing semicolon keeps a truncated program failing with the same parse error as in the recorded runs
  const step = loadProgram(code+'\n;', {entry:'step', arg:'input', missing:'step missing', hidden:['Date','performance'], installMs:150, callMs:80});
  return obs=>JSON.parse(step(obs));
}

export function records(name){
  return readFileSync(new URL('../results/'+name, import.meta.url),'utf8').trimEnd().split('\n').map(JSON.parse);
}
