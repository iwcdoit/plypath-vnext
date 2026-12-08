import test from 'node:test';
import assert from 'node:assert/strict';
import { collectTools, describeTool, taskProgress } from '../plypath/web/progress.js';

const now = Date.parse('2026-11-14T10:20:00Z');
const at = (seconds) => new Date(now - seconds * 1000).toISOString();
const detail = () => ({task: {epoch:1,status:'running',created_at:at(200)},runs:[{id:'r',epoch:1,state:'running',purpose:'owner',started_at:at(180)}],events:[],deliveries:[]});
const event = (seq,kind,item,seconds=10) => ({seq,kind,run_id:'r',ts:at(seconds),payload:{native_item:item}});

test('DeepSeek result without tool name is paired with its original call', () => {
  const tools=collectTools([event(1,'agent.tool_started',{callId:'a',tool:'mcp__prod-logs__search_logs'}),event(2,'agent.tool_finished',{callId:'a',status:'completed',result:'logs'})],'r');
  assert.equal(tools.length,1);assert.equal(tools[0].state,'succeeded');
  assert.equal(describeTool(tools[0].item).title,'查询生产日志');
});
test('Codex updates preserve initial start and failures are not counted as successes', () => {
  const tools=collectTools([event(1,'agent.tool_started',{id:'a',type:'command_execution',command:'test -f a'},30),event(2,'agent.tool_started',{id:'a',type:'command_execution',command:'test -f a'},20),event(3,'agent.tool_finished',{id:'a',type:'command_execution',exit_code:1})],'r');
  assert.equal(tools.length,1);assert.equal(tools[0].startedAt,at(30));assert.equal(tools[0].state,'failed');
});
test('an outstanding tool after 10 minutes is quiet, not finished or proven dead', () => {
  const value=detail();value.runs[0].started_at=at(900);value.events=[event(1,'agent.tool_started',{callId:'a',tool:'mcp__prod-logs__search_logs'},600)];
  const progress=taskProgress(value,now);
  assert.equal(progress.title,'查询生产日志');assert.equal(progress.quiet,true);assert.equal(progress.active,true);
  assert.equal(progress.pending.length,1);assert.equal(progress.quietFor,600000);
});
test('recent events prevent a quiet warning; events from another run do not hide it', () => {
  const value=detail();value.events=[{run_id:'r',ts:at(10),kind:'agent.text_delta',payload:{text:'working'}}];
  assert.equal(taskProgress(value,now).quiet,false);
  value.events=[{...value.events[0],run_id:'other'}];assert.equal(taskProgress(value,now).quiet,true);
});
test('successful process exit alone is not called task completion', () => {
  const value=detail();value.runs[0].state='succeeded';value.runs[0].ended_at=at(60);
  const result=taskProgress(value,now);assert.match(result.title,/整理交付/);assert.equal(result.elapsed,120000);
});
test('delivered, completed, waiting for human and interrupted stay distinct', () => {
  const value=detail();value.runs[0].state='succeeded';value.task.current_deliverable_id='d';value.deliveries=[{id:'d',partial:false}];
  for(const [status,title] of [['delivered','本轮已交付，等待你验收'],['completed','任务已结束'],['waiting_human','等待你处理确认'],['interrupted','任务已中断']]) {
    value.task.status=status;assert.equal(taskProgress(value,now).title,title);
  }
});
test('old epoch results do not replace the active owner progress', () => {
  const value=detail();value.runs.unshift({id:'old',epoch:0,state:'running',purpose:'owner',started_at:at(900)});
  assert.equal(taskProgress(value,now).run.id,'r');
});
test('failed runs never claim a complete delivery', () => {
  const value=detail();value.runs[0].state='failed';value.task.status='interrupted';
  assert.equal(taskProgress(value,now).title,'任务已中断');
  value.task.status='running';assert.equal(taskProgress(value,now).title,'本轮运行失败');
});
test('an existing delivery does not hide a collaborator that is still running', () => {
  const value=detail();value.runs[0].state='succeeded';value.task.status='delivered';
  value.task.current_deliverable_id='d';value.deliveries=[{id:'d',partial:false}];
  value.runs.push({id:'worker',epoch:1,state:'running',purpose:'collaborator',started_at:at(30)});
  const result=taskProgress(value,now);assert.equal(result.active,true);assert.equal(result.run.id,'worker');
  assert.notEqual(result.tone,'green');
});
test('owner quota failure is visible while collaborators continue and after they return', () => {
  const value = detail();
  value.task.status = 'interrupted';
  value.runs[0].state = 'quota_blocked';
  const worker = {id:'worker',epoch:1,state:'running',purpose:'collaborator',started_at:at(30)};
  value.runs.push(worker);
  const working = taskProgress(value, now);
  assert.equal(working.title, '负责人受到额度或速率限制');
  assert.match(working.description, /1 个协作者仍在运行/);
  assert.equal(working.run.id, 'worker');
  worker.state = 'succeeded';
  assert.match(taskProgress(value, now).description, /额度恢复后/);
  value.task.status = 'cancelled';
  assert.equal(taskProgress(value, now).title, '任务已停止');
});
