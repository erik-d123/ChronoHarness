import mineflayer from 'mineflayer';
import {Vec3} from 'vec3';
import {serve} from './controller_runtime.mjs';
import {createActor} from './team_relay_actor.mjs';

const colors = {red_concrete:'RED',blue_concrete:'BLUE',gray_concrete:'GRAY'};
const coords = {WEST:new Vec3(0,130,2),EAST:new Vec3(8,130,2)};
const usernames = ['RelayWest','RelayEast',...Array.from({length:5},(_,i)=>'RelayOp'+i)];
const xs = [0,8,24,32,40,48,56];
const clients = [];
const channels = ['isolated','live_chat','chat_history','json_plan','map_clock'];
const port = Number(process.argv[2]);
let trial;

function client(name){
  return new Promise((resolve,reject)=>{
    const bot = mineflayer.createBot({host:'127.0.0.1',port,username:name,auth:'offline',version:'1.21.4'});
    const timer = setTimeout(()=>reject(new Error('Timed out joining as '+name)),60000);
    bot.once('spawn',()=>{clearTimeout(timer);resolve(bot);});
    bot.once('kicked',()=>reject(new Error(name+' kicked')));
    bot.on('error',err=>{process.stderr.write(name+': '+err.message+'\n');reject(err);});
  });
}
function program(code,errors){
  let run;
  try{run=createActor(code);}catch(e){errors.push('install: '+String(e.message).slice(0,180));}
  return obs=>{
    if(!run)return null;
    try{return run(obs);}catch(e){errors.push('step: '+String(e.message).slice(0,180));return null;}
  };
}
function ready(){
  return clients.map((bot,i)=>({
    online:bot.entity!=null && !bot._client.ended,
    x:bot.entity.position.x,y:bot.entity.position.y,
    ...(i<2?{color:colors[bot.blockAt(Object.values(coords)[i])?.name]??null}:
      {levers:[-1,1].map(dx=>{const b=bot.blockAt(new Vec3(xs[i]+dx,129,1));return b?.name==='lever'?b.getProperties().powered:null;})}),
  }));
}
function freshRow(condition){
  const errors=[];
  return {condition,errors,run:program(trial.code,errors),inputs:[],plan:{},index:{},history:[],actions:[]};
}
function observation(row,phase,message){
  return structuredClone({role:'operator',phase,channel:row.condition,message,
    history:row.condition==='chat_history'?row.history:[],
    plan:row.condition==='json_plan'?row.plan:{},index:row.condition==='map_clock'?row.index:{}});
}
async function rpc(q){
  if(q.op==='connect'){
    clients.push(...await Promise.all(usernames.map(client)));
    return ready();
  }
  if(q.op==='ready')return ready();
  if(q.op==='arm'){
    trial={code:q.code,scouts:[],readings:[],rows:[],scout_errors:[]};
    trial.scouts=['WEST','EAST'].map(()=>program(trial.code,trial.scout_errors));
    if(q.channels.length!==5 || new Set(q.channels).size!==5 || !q.channels.every(c=>channels.includes(c)))throw Error('Bad assignment');
    trial.rows=q.channels.map(freshRow);
    return true;
  }
  if(q.op==='capture'){
    for(const [i,station] of ['WEST','EAST'].entries()){
      const p=coords[station];
      const color=colors[clients[i].blockAt(p)?.name];
      if(!['RED','BLUE'].includes(color))throw Error('Missing physical cue at '+station);
      const obs={role:'scout',station,position:[p.x,p.y,p.z].join(','),epoch:q.epoch,color};
      const result=trial.scouts[i](obs);
      const textValid=typeof result?.text==='string' && Buffer.byteLength(result.text)<=96;
      const valueValid=result?.value && typeof result.value==='object' && !Array.isArray(result.value)
         && Buffer.byteLength(JSON.stringify(result.value))<=96;
      trial.readings.push({obs,text:textValid?result.text:null,value:valueValid?result.value:null,
        valid_text:Boolean(textValid),valid_json:Boolean(valueValid),emitted:result});
    }
    return trial.readings.slice(-2).map(v=>v.obs.color);
  }
  if(q.op==='operate'){
    if(trial.readings.length!==4)throw Error('Missing captures');
    for(const idx of q.order){
      const {obs,text,value}=trial.readings[idx];
      for(const row of trial.rows){
        const message=['live_chat','chat_history'].includes(row.condition)?text:null;
        if(row.condition==='chat_history' && text!==null)row.history.push(text);
        if(row.condition==='json_plan' && value!==null)row.plan[obs.station]=value;
        if(row.condition==='map_clock' && value!==null && (row.index[obs.position]?.epoch??-1)<=obs.epoch){
          row.index[obs.position]={station:obs.station,position:obs.position,epoch:obs.epoch,value};
        }
        const input=observation(row,'REPORT',message);
        row.inputs.push(input);row.run(input);
      }
    }
    const output=await Promise.all(trial.rows.map(async (row,i)=>{
      if(q.handoff)row.run=program(trial.code,row.errors);
      const go=observation(row,'GO',null),answer=row.run(go);
      let dispatchError=null;
      if(['LEFT','RIGHT'].includes(answer)){
        const pos=new Vec3(xs[i+2]+(answer==='LEFT'?-1:1),129,1);
        const bot=clients[i+2],lever=bot.blockAt(pos);
        try{if(lever?.name!=='lever')throw Error('Missing operator lever');await bot.activateBlock(lever);}
        catch(e){dispatchError=String(e.message).slice(0,180);}
      }
      return {channel:row.condition,lane:i,report_inputs:row.inputs,go,requested:answer,errors:row.errors,dispatch_error:dispatchError};
    }));
    return {scout_reports:trial.readings,scout_errors:trial.scout_errors,operators:output};
  }
  if(q.op==='quit'){for(const c of clients)c.quit();return true;}
  throw Error('Unknown operation');
}
await serve(rpc);
