// Re-execute the saved team programs on their archived observations without a game or model.
import assert from 'node:assert/strict';
import {createActor, records} from './team_relay_actor.mjs';

const programs = new Map([...records('exp14_team_programs.jsonl'), ...records('exp14_variable_programs.jsonl')].map(p=>[p.team,p.code]));
for(const name of ['exp14_team_relay.jsonl','exp14_team_transfer.jsonl']){
  let messages=0, decisions=0;
  for(const scene of records(name)){
    const code=programs.get(scene.team);
    const scouts=[createActor(code),createActor(code)];
    for(const [i,report] of scene.scout_reports.entries()){
      assert.deepEqual(scouts[i%2](report.obs),report.emitted);
      messages++;
    }
    for(const result of scene.operators){
      let run=createActor(code);
      for(const obs of result.report_inputs)run(obs);
      if(scene.handoff)run=createActor(code);
      assert.deepEqual(run(result.go),result.requested);
      assert.equal(result.actual,result.requested);
      decisions++;
    }
  }
  console.log(name, messages, 'scout reports and', decisions, 'requested and physically recorded actions match');
}
