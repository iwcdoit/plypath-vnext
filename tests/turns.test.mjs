import test from 'node:test';
import assert from 'node:assert/strict';
import {groupTurns,visibleReply} from '../plypath/web/ui/turns.js';

const message=(text,id)=>({run_id:'run',kind:'agent.text_delta',payload:{text,item_id:id}});
test('late progress does not replace a saved result',()=>{
  const events=[message('I will investigate.','progress'),message('Evidence-backed result.','final'),message('Late progress.','late')];
  const reply=visibleReply({id:'run'},events,{summary:'I will investigate.\n\nEvidence-backed result.'});
  assert.equal(reply.text,'Evidence-backed result.');
  assert.deepEqual(reply.progress.map(e=>e.payload.text),['I will investigate.','Late progress.']);
});
test('unknown text chunks retain full output, without guessing a final fragment',()=>{
  const events=[{run_id:'run',kind:'agent.text_delta',payload:{text:'First part.'}},
    {run_id:'run',kind:'agent.text_delta',payload:{text:'Second part.'}}];
  assert.equal(visibleReply({id:'run'},events,null).text,'First part.\n\nSecond part.');
});
test('explicit native final preserves earlier progress for inspection',()=>{
  const events=[message('Progress.','one'),{run_id:'run',kind:'agent.text_final',payload:{text:'Full final output.'}}];
  const result=visibleReply({id:'run'},events,{summary:'Full final output.'});
  assert.equal(result.text,'Full final output.');assert.equal(result.progress.length,1);
});
test('epochs become user turns, while automatic continuation stays in one turn',()=>{
  const turns=groupTurns({task:{epoch:2,status:'running'},messages:[{epoch:1,role:'user'},{epoch:2,role:'user'}],
    runs:[{id:'one',epoch:1,purpose:'owner',state:'succeeded'},
      {id:'two',epoch:2,purpose:'owner',state:'succeeded'},
      {id:'three',epoch:2,purpose:'owner',state:'running'}],
    deliveries:[{id:'delivery-1',run_id:'one',partial:false}],actions:[],delegations:[]});
  assert.equal(turns.length,2);assert.equal(turns[0].current,false);
  assert.equal(turns[0].state,'delivered');assert.equal(turns[1].state,'running');
  assert.equal(turns[1].owners.length,2);
});
test('partial output and human confirmation remain distinct from completion',()=>{
  const detail={task:{epoch:1,status:'interrupted'},messages:[{epoch:1,role:'user'}],
    runs:[{id:'owner',epoch:1,purpose:'owner',state:'failed'}],deliveries:[{id:'d',run_id:'owner',partial:true}],actions:[]};
  assert.equal(groupTurns(detail)[0].state,'partial');
  detail.actions=[{epoch:1,state:'pending'}];
  assert.equal(groupTurns(detail)[0].state,'waiting_human');
});
test('an outcome with required work remaining is shown as a stage, not a completed turn',()=>{
  const detail={task:{epoch:1,status:'delivered'},messages:[{epoch:1,role:'user'}],
    runs:[{id:'owner',epoch:1,purpose:'owner',state:'succeeded'}],
    deliveries:[{id:'d',run_id:'owner',partial:false,outstanding_work:[{required:true,state:'open'}]}],actions:[]};
  assert.equal(groupTurns(detail)[0].state,'stage_saved');
});
test('a cancellation request remains stopping until native executions have ended',()=>{
  const detail={task:{epoch:1,status:'cancelled'},messages:[{epoch:1,role:'user'}],
    runs:[{id:'owner',epoch:1,purpose:'owner',state:'running',cancel_requested:true}],deliveries:[],actions:[]};
  assert.equal(groupTurns(detail)[0].state,'cancelling');
  detail.runs[0].state='cancelled';
  assert.equal(groupTurns(detail)[0].state,'cancelled');
});

test('saved DeepSeek delivery is authoritative even when stream contains only progress',()=>{
 const events=[{run_id:'run',kind:'agent.text_delta',payload:{text:'I will begin investigating.'}}];
 const delivery={summary:'## Final result\nBoth independent checks completed; one issue remains.'};
 const result=visibleReply({id:'run'},events,delivery);
 assert.equal(result.text,delivery.summary);assert.equal(result.progress.length,1);
});
test('three historical rounds retain all outcomes without requiring text events',()=>{
 const detail={task:{epoch:3,status:'delivered'},messages:[1,2,3].map(epoch=>({epoch,role:'user'})),
 runs:[1,2,3].map(epoch=>({id:'r'+epoch,epoch,purpose:'owner',state:epoch===1?'failed':'succeeded'})),
 deliveries:[1,2,3].map(epoch=>({id:'d'+epoch,run_id:'r'+epoch,epoch,partial:epoch===1,summary:'result '+epoch})),actions:[]};
 const turns=groupTurns(detail);assert.equal(turns.length,3);
 for(const turn of turns)assert.equal(visibleReply(turn.owners[0],[],turn.output).text,'result '+turn.epoch);
});
