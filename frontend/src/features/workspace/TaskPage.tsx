import { useCallback, useRef, useState } from "react";
import { Activity, Check, ChevronDown, CircleHelp, FolderGit2, GitBranch, Layers, MessageSquare, Play, SlidersHorizontal, Square } from "lucide-react";
import { Tabs } from "radix-ui";
import { Button, Dialog, Status, Tooltip } from "../../components/ui/primitives";
import { api, describeError, taskPath } from "../../lib/api";
import { activeStates, errorLabels, hasPending, modelName, pendingActions, priorities, profileName, runName, selectedModel, taskStatus, taskTitle } from "../../lib/display";
import type { Action, Delivery, Options, Profile, Run, Task } from "../../lib/types";
import type { Notify } from "../agent/RunOptions";
import { Conversation } from "../conversation/Conversation";
import { ArtifactDialog, Deliveries, RunDialog } from "../delivery/Delivery";
import { ActivityLog, Collaboration, HumanActions, RunProgress } from "../execution/Execution";
import { ResumeDialog, TaskPolicyDialog } from "../settings/Dialogs";
import { FollowupComposer } from "./Composer";
import { GoalRecord, NotesDialog } from "./GoalRecord";
import { baseOptions, useStoredDraft } from "./drafts";
import { useTask } from "./use-task";
import { WorkspaceDetails } from "./WorkspaceDetails";

type Modal = {kind:"artifact";title:string;refPath:string} | {kind:"run";run:Run}
  | {kind:"resume"|"policy"|"notes"|"goal"|"workspaces"};

export function TaskPage({taskId,profiles,notify,onTask,disabled}:{taskId:string;profiles:Profile[];notify:Notify;onTask:(task:Task)=>void;disabled:boolean}) {
  const {detail,events,error,disconnected,refresh}=useTask(taskId,onTask);
  const [tab,setTab]=useState("conversation");
  const [deliveryId,setDeliveryId]=useState<string>();
  const [modal,setModal]=useState<Modal|null>(null);
  const [busy,setBusy]=useState(false);
  const [patch,setPatch,clearPatch]=useStoredDraft<Options>("plypath.intent."+taskId,{});
  const scroll=useRef<HTMLDivElement>(null);
  const focusDraft=useRef<()=>void>(()=>{});
  const openRun=useCallback((run:Run)=>setModal({kind:"run",run}),[]);
  const openArtifact=useCallback((title:string,refPath:string)=>setModal({kind:"artifact",title,refPath}),[]);
  const openDelivery=useCallback((id?:string)=>{
    setDeliveryId(id);setTab("deliverables");
    if(scroll.current)scroll.current.scrollTop=0;
  },[]);
  function switchTab(value:string){setTab(value);if(scroll.current)scroll.current.scrollTop=0;}
  function manipulate(action:()=>Promise<unknown>,success?:string) {
    if(busy||disabled)return;
    setBusy(true);
    void (async()=>{
      try{await action();await refresh();if(success)notify(success);}
      catch(failure){notify(describeError(failure));}
      finally{setBusy(false);}
    })();
  }
  if(!detail) return <div className="loading-view" role="status">
    {error?<><CircleHelp size={22}/><p>{error}</p><Button onClick={()=>void refresh()}>重新连接</Button></>:<p>正在载入任务…</p>}
  </div>;
  const {task,runs}=detail;
  const path=taskPath(task.id);
  const active=runs.some(run=>activeStates.has(run.state));
  const currentOwner=runs.filter(run=>run.epoch===task.epoch&&run.purpose==="owner").at(-1);
  const activeOwner=runs.filter(run=>run.purpose==="owner"&&(run.state==="running"||run.state==="starting")).at(-1);
  const shownOwner=activeOwner || currentOwner;
  const recovery=currentOwner?.state==="quota_blocked"?"quota":
    currentOwner?.error && ["account_changed","account_unverified","native_auth_required","connection_disabled"].includes(currentOwner.error)?"identity":undefined;
  const budgetExhausted=runs.length>=task.max_runs;
  const ownerActive=runs.some(run=>run.purpose==="owner"&&activeStates.has(run.state));
  const closed=["completed","cancelled"].includes(task.status);
  const actions=detail.human_actions.filter(action=>pendingActions.has(action.state));
  const unfinished=hasPending(detail.goal_state);
  const arranging=task.continuation?.state==="evaluating";
  const currentDelivery=detail.deliverables.find(item=>item.id===task.current_deliverable_id);
  const needsMerge=task.require_integration&&currentDelivery?.verification.integration!=="integrated";
  const status=task.status==="cancelled"&&active?"cancelling": ownerActive ? currentOwner?.state ?? "running" : taskStatus(task);
  const policyBlocked=disabled||disconnected;
  const defaultOwnerId=baseOptions(task).owner_profile_id;
  const defaultOwner=profiles.find(profile=>profile.id===defaultOwnerId);
  const close=()=>setModal(null);
  function answer(action:Action, selection:string) {
    const actionPath="/actions/"+encodeURIComponent(action.id);
    if(action.kind==="runtime_permission")manipulate(()=>api(actionPath+"/permission",{option_id:selection}));
    else if(selection==="retry")manipulate(()=>api(actionPath+"/retry",{expected_commit:action.commit}));
    else manipulate(()=>api(actionPath+"/respond",{approve:selection==="approve",expected_commit:action.commit,expected_preparation:action.preparation_id}));
  }
  function integrate(delivery:Delivery) {
    manipulate(async()=>{await api("/deliverables/"+delivery.id+"/integration-action",{});switchTab("conversation");});
  }
  return <section className="task-page" aria-labelledby="task-title">
    <Tabs.Root className="workbench-tabs" value={tab} onValueChange={switchTab}>
      <header className="task-header">
        <div className="pane-width">
          <div className="task-heading">
            <div className="task-heading-copy">
              <div className="task-kicker"><span>第 {task.epoch} 轮</span><span>·</span><span>任务默认 · {profileName(defaultOwner,defaultOwnerId)}</span></div>
              <h1 id="task-title"><button type="button" onClick={()=>setModal({kind:"goal"})} title="查看完整任务目标">{taskTitle(task.goal)}</button></h1>
              <div className="task-meta"><Status value={status}/>
                {task.repositories?.length ? <details className="repository-scope">
                  <summary>{task.repositories.length} 个仓库 <ChevronDown size={12}/></summary>
                  <div className="repository-popup">{task.repositories.map(repo=><div key={repo.path}><strong>{repo.name}</strong><code>{repo.target_branch||repo.branch}</code></div>)}</div>
                </details> : task.target_branch&&<span><GitBranch size={13}/>{task.target_branch}</span>}
                <span>{task.workspace_mode==="read_only"?"只读":"独立工作区"}</span>
                <Button variant="ghost" aria-label="工作区详情" onClick={()=>setModal({kind:"workspaces"})}><FolderGit2 size={14}/>工作区</Button>
                <button type="button" className="task-budget" onClick={()=>setModal({kind:"policy"})} aria-label={`任务调用次数 ${runs.length} / ${task.max_runs}，打开设置`}>调用 {runs.length} / {task.max_runs}</button>
              </div>
              {shownOwner && <div className="current-run-config">
                <span>{activeOwner?"正在执行":shownOwner.state==="queued"?"待执行":"本轮运行"} · {runName(shownOwner)}{shownOwner.account_snapshot?.name?` · ${shownOwner.account_snapshot.name}`:""} · {modelName(selectedModel(shownOwner),shownOwner.profile_snapshot)}{selectedModel(shownOwner)&&!shownOwner.effective_configuration?.model?"（已请求）":""} · {shownOwner.execution_options?.priority ? priorities[shownOwner.execution_options.priority] : "默认目标"} · {shownOwner.effective_configuration?.service_tier==="fast"?"Fast":shownOwner.speed_mode==="fast"?"Fast 已请求":shownOwner.speed_mode==="standard"?"普通速度":"沿用原生速度"}</span>
                <Button variant="ghost" onClick={()=>openRun(shownOwner)}>查看配置</Button>
              </div>}
            </div>
            <div className="task-controls">
              <Tooltip text="任务设置"><Button aria-label="任务设置" onClick={()=>setModal({kind:"policy"})}><SlidersHorizontal size={16}/>任务设置</Button></Tooltip>
              {active&&!closed&&<Button variant="danger" disabled={policyBlocked||busy} onClick={()=>manipulate(()=>api(path+"/cancel",{}))}><Square size={13}/>停止</Button>}
              {!ownerActive&&!closed&&<Button disabled={policyBlocked||busy} onClick={()=>setModal({kind:"resume"})}><Play size={13}/>{recovery?"选择账号并接续":"继续任务"}</Button>}
            </div>
          </div>
          <RunProgress detail={detail} events={events} disconnected={disconnected}/>
          {recovery&&<p className="warning-text" role="status">{recovery==="quota"?"本轮额度或速率受限，已有进度已保存。可检查账号状态后选择账号继续。":
            currentOwner?.message || errorLabels[currentOwner?.error || ""] || "此运行的账号连接已失效，可选择已授权连接接续。"}</p>}
          {!ownerActive&&task.continuation?.reason&&<p className="warning-text" role="status">{task.continuation.reason}</p>}
          <Tabs.List className="task-tab-list" aria-label="任务详情">
            <Tabs.Trigger value="conversation"><MessageSquare size={15}/>对话</Tabs.Trigger>
            <Tabs.Trigger value="deliverables"><Layers size={15}/>交付物{detail.deliverables.length>0&&<span className="count">{detail.deliverables.length}</span>}</Tabs.Trigger>
            <Tabs.Trigger value="activity"><Activity size={15}/>运行记录</Tabs.Trigger>
          </Tabs.List>
        </div>
      </header>
      <div className="task-scroll" ref={scroll}>
        <Tabs.Content value="conversation" forceMount>
          <div className={`pane-width task-grid ${detail.delegations.length?"has-workers":""}`}>
            <div className="conversation-column">
              <HumanActions actions={actions} busy={busy||policyBlocked} onAction={answer} onDeliver={openDelivery} refresh={refresh} openArtifact={openArtifact}/>
              <GoalRecord detail={detail} openArtifact={openArtifact} openDelivery={openDelivery} openNotes={()=>setModal({kind:"notes"})} openWorkspace={()=>setModal({kind:"workspaces"})}/>
              <Conversation detail={detail} events={events} openArtifact={openArtifact} openDelivery={openDelivery} openRun={openRun}/>
              {task.status==="delivered"&&!active&&!arranging&&<div className="completion">
                <span>{unfinished?"阶段成果已保存，整体目标尚未完成。":needsMerge?"结束条件要求本地合并。可查看交付，或在任务设置调整。":"本轮结果已保存，可继续沟通或确认结束。"}</span>
                {unfinished?<Button onClick={()=>focusDraft.current()}>继续推进未完事项</Button>:
                  needsMerge?<Button onClick={()=>openDelivery(task.current_deliverable_id)}>查看交付</Button>:
                  <Button disabled={policyBlocked||busy} onClick={()=>manipulate(()=>api(path+"/complete",{}),"任务已确认完成")}><Check size={15}/>确认任务完成</Button>}
              </div>}
            </div>
            <Collaboration detail={detail} openRun={openRun} openDelivery={openDelivery}/>
          </div>
        </Tabs.Content>
        <Tabs.Content value="deliverables"><div className="pane-width listing"><Deliveries detail={detail} selectedId={deliveryId} openArtifact={openArtifact} openDelivery={openDelivery} integrate={integrate} busy={busy||policyBlocked} refresh={refresh}/></div></Tabs.Content>
        <Tabs.Content value="activity"><div className="pane-width listing"><ActivityLog detail={detail} events={events} openRun={openRun} openArtifact={openArtifact}/></div></Tabs.Content>
      </div>
    </Tabs.Root>
    <div className="composer-dock"><div className="pane-width">
      {!closed && budgetExhausted && <div className="budget-notice" role="status">
        <span>已用 {runs.length} / {task.max_runs} 次运行。请先调整上限；输入内容会保留在草稿中，尚未发送。</span>
        <div className="inline-actions">
          <Button disabled={policyBlocked||busy} onClick={()=>setModal({kind:"policy"})}>仅调整上限</Button>
          {!ownerActive&&<Button disabled={policyBlocked||busy} onClick={()=>setModal({kind:"resume"})}>调整上限并继续</Button>}
        </div>
      </div>}
      <FollowupComposer task={task} profiles={profiles} patch={patch} changeOptions={setPatch} clearOptions={clearPatch} replacesRun={ownerActive}
        disabled={policyBlocked||busy} budgetExhausted={budgetExhausted} notify={notify} onSent={()=>{switchTab("conversation");void refresh();}}
        focusRef={focus=>{focusDraft.current=focus;}}/>
    </div></div>
    {modal?.kind==="artifact"&&<ArtifactDialog key={modal.refPath} title={modal.title} refPath={modal.refPath} onClose={close} delivery={detail.deliverables.find(d=>d.diff_ref===modal.refPath)}/>}
    {modal?.kind==="run"&&<RunDialog run={runs.find(run=>run.id===modal.run.id)||modal.run} close={close}/>}
    {modal?.kind==="goal"&&<Dialog title="完整任务目标" onClose={close}><p className="goal-full">{task.goal}</p></Dialog>}
    {modal?.kind==="workspaces"&&<WorkspaceDetails taskId={task.id} onClose={close}/>}
    {modal?.kind==="notes"&&<NotesDialog taskId={taskId} goal={detail.goal_state} close={close} onSaved={()=>{close();void refresh();notify("目标补充已保存");}}/>}
    {modal?.kind==="policy"&&<TaskPolicyDialog detail={detail} close={close} notes={()=>setModal({kind:"notes"})} saved={()=>{close();void refresh();notify("任务设置已保存");}}/>}
    {modal?.kind==="resume"&&<ResumeDialog detail={detail} options={{...baseOptions(task),...task.current_execution_options}} patch={patch} profiles={profiles} recovery={recovery}
      notify={notify} close={close} started={()=>{close();clearPatch();switchTab("conversation");void refresh();}}/>}
  </section>;
}
