import { useEffect, useState } from "react";
import { RefreshCw, Trash2 } from "lucide-react";
import { Tabs } from "radix-ui";
import { Button, Dialog, Select } from "../../components/ui/primitives";
import { api, describeError, taskPath } from "../../lib/api";

type Checkout = {path:string;available:boolean;head?:string;branch?:string;dirty?:boolean|null;detached?:boolean};
type Fact = {
  name:string;root_path:string;target_branch:string;target_head?:string;cached_remote_ref:string;cached_remote_head?:string;
  original:Checkout;workspace?:Checkout;delivery_commit?:string;workspace_matches_delivery?:boolean|null;
};
type Facts = {sampled_at:string;repositories:Fact[];history_version_changed:boolean;target_changed_from_baseline:boolean};
type WorkspaceRow = {
  branch?:string;head:string;path?:string;detached:boolean;task_id?:string;worktree_id?:string;
  category:"this_task"|"other_task"|"historical";occupied:boolean;dirty:boolean|null;task_closed:boolean;
  task_goal?:string;
};
type Inventory = {sampled_at:string;repository:string;repositories:string[];counts:Record<string,number>;entries:WorkspaceRow[]};
type Preview = {worktree_id:string;task_id:string;task_goal:string;eligible:boolean;reasons:string[];fingerprint:string;
  repositories:(Checkout & {name:string;target_branch:string;target_head?:string;remove_branch:boolean})[]};
const date = (value?:string) => value?new Date(value).toLocaleString("zh-CN",{hour12:false}):"尚未采样";
const sha = (value?:string) => value?.slice(0,12) || "尚无";
const state = (value:Checkout) => !value.available?"目录不可用":
  `${value.detached?"Detached HEAD":value.branch} · ${value.dirty===null?"待核对":value.dirty?"有未提交改动":"工作区干净"}`;
const categories = {this_task:"本任务",other_task:"其他任务",historical:"历史记录或来源待核对"};

export function WorkspaceDetails({taskId,onClose}:{taskId:string;onClose:()=>void}) {
  const [facts,setFacts]=useState<Facts|null>(null);
  const [listing,setListing]=useState<Inventory|null>(null);
  const [repository,setRepository]=useState("");
  const [tab,setTab]=useState("facts");
  const [loading,setLoading]=useState(false);
  const [error,setError]=useState("");
  const [preview,setPreview]=useState<Preview|null>(null);
  const [confirmed,setConfirmed]=useState(false);
  const [feedback,setFeedback]=useState("");
  const [showAll,setShowAll]=useState(false);
  const root=taskPath(taskId);

  useEffect(()=>{void refresh();},[root]);
  useEffect(()=>{if(tab==="inventory")void readInventory();},[tab,repository]);

  async function refresh() {
    setLoading(true);setError("");
    try{
      setFacts(await api<Facts>(root+"/git-facts"));
      if(tab==="inventory")await readInventory();
    }catch(failure){setError(describeError(failure));}
    finally{setLoading(false);}
  }
  async function readInventory() {
    setLoading(true);setError("");setPreview(null);setConfirmed(false);
    try{setListing(await api<Inventory>(root+"/workspaces"+(repository?"?repository="+encodeURIComponent(repository):"")));}
    catch(failure){setError(describeError(failure));}
    finally{setLoading(false);}
  }
  async function inspect(id:string) {
    setLoading(true);setError("");setConfirmed(false);setFeedback("");
    try{setPreview(await api<Preview>(root+"/workspaces/"+id+"/cleanup-preview",{}));}
    catch(failure){setError(describeError(failure));}
    finally{setLoading(false);}
  }
  async function clean() {
    if(!preview?.eligible||!confirmed||loading)return;
    setLoading(true);setError("");
    try{
      const result=await api<{state:string;removed:string[];message?:string}>(root+"/workspaces/"+preview.worktree_id+"/cleanup",{fingerprint:preview.fingerprint});
      setFeedback(result.message || `已整理所选工作区的 ${result.removed.length} 个仓库目录`);
      setPreview(null);setConfirmed(false);
      await readInventory();
    }catch(failure){setError(describeError(failure));}
    finally{setLoading(false);}
  }
  return <Dialog title="工作区详情" description="查看本机当前状态、交付版本与工作区归属。" onClose={onClose} className="workspace-dialog">
    <Tabs.Root value={tab} onValueChange={setTab}>
      <div className="workspace-tools">
        <Tabs.List className="segmented" aria-label="工作区视图">
          <Tabs.Trigger value="facts">当前 Git</Tabs.Trigger>
          <Tabs.Trigger value="inventory">工作区与分支</Tabs.Trigger>
        </Tabs.List>
        <Button variant="ghost" disabled={loading} onClick={()=>void refresh()}><RefreshCw size={14}/>{loading?"正在核对…":"刷新本机状态"}</Button>
      </div>
      {error&&<p className="inline-error" role="alert">{error}</p>}
      <Tabs.Content value="facts">
        <p className="git-sampling">本机采样 · {date(facts?.sampled_at)}。远端引用来自本地缓存，远端最新状态需联网核对。</p>
        {facts?.history_version_changed&&<p className="warning-text">目标记录对应的代码版本已变化，请结合当前 Git 重新核对历史判断。</p>}
        {facts?.target_changed_from_baseline&&<p className="warning-text">目标分支已不同于任务建立时的版本，历史分支判断需要重新核对。</p>}
        <div className="git-fact-list">{facts?.repositories.map(row=><section className="git-fact" key={row.name}>
          <h3>{row.name}</h3>
          <dl className="fact-list">
            <div><dt>交付目标</dt><dd><code>{row.target_branch}</code> · {sha(row.target_head)}</dd></div>
            <div><dt>缓存远端</dt><dd><code>{row.cached_remote_ref}</code> · {sha(row.cached_remote_head)}
              {row.target_head&&row.cached_remote_head&&<span className={row.target_head===row.cached_remote_head?"muted":"warning-text"}> · {row.target_head===row.cached_remote_head?"与本地目标一致":"与本地目标不同"}</span>}</dd></div>
            <div><dt>原始目录</dt><dd>{state(row.original)} · <code>{sha(row.original.head)}</code></dd></div>
            {row.workspace&&<div><dt>任务工作区</dt><dd>{state(row.workspace)} · <code>{sha(row.workspace.head)}</code>
              <small className="git-path">{row.workspace.path}</small>
              {row.workspace_matches_delivery!==null&&row.workspace_matches_delivery!==undefined&&<span className={row.workspace_matches_delivery?"muted":"warning-text"}>{row.workspace_matches_delivery?"与最近交付相符":"当前工作区已偏离最近交付"}</span>}</dd></div>}
            {row.delivery_commit&&<div><dt>最近交付</dt><dd><code>{sha(row.delivery_commit)}</code></dd></div>}
          </dl>
        </section>)}</div>
        <p className="muted">本地合并、远端推送及环境部署分别保留各自的执行依据。</p>
      </Tabs.Content>
      <Tabs.Content value="inventory">
        {listing&&<>
          <div className="workspace-inventory-head">
            <Select label="工作区所属仓库" value={listing.repository} onChange={setRepository}
              items={listing.repositories.map(name=>({value:name,label:name}))}/>
            <small className="muted">{date(listing.sampled_at)}</small>
          </div>
          <p className="git-sampling">本任务 {listing.counts.this_task} 项 · 其他任务 {listing.counts.other_task} 项 · 历史或待核对 {listing.counts.historical} 项</p>
          <label className="check-row"><input type="checkbox" checked={showAll} onChange={event=>setShowAll(event.target.checked)}/>显示其他任务与历史记录</label>
        </>}
        {preview&&<section className="workspace-cleanup-preview" aria-label="清理预览">
          <h3>所选工作区 · {preview.worktree_id}</h3><p className="workspace-goal-summary" title={preview.task_goal}>{preview.task_goal}</p>
          {!preview.eligible&&<div className="warning-text" role="alert"><strong>当前不能清理</strong><ul>{preview.reasons.map(reason=><li key={reason}>{reason}</li>)}</ul></div>}
          <details className="compact-disclosure" open={preview.eligible}>
            <summary>核对涉及的 {preview.repositories.length} 个仓库</summary>
            <ul>{preview.repositories.map(row=><li key={row.name}><strong>{row.name}</strong> · {sha(row.head)} → {row.target_branch} · {state(row)}
              {row.branch&&<span> · {row.remove_branch?"拟移除本任务临时分支":"保留该分支"}</span>}</li>)}</ul>
          </details>
          {preview.eligible?<>
            <p className="muted">这将删除以上 {preview.repositories.length} 个已结束任务的工作区目录，以及明确标记移除的临时分支。交付提交和历史记录会继续保留。</p>
            <label className="check-row"><input type="checkbox" checked={confirmed} onChange={event=>setConfirmed(event.target.checked)}/>确认清理以上所选工作区</label>
            <Button variant="danger" disabled={!confirmed||loading} onClick={()=>void clean()}><Trash2 size={14}/>清理所选工作区</Button>
          </>:null}
        </section>}
        {listing&&<>
          <div className="workspace-inventory">
            {listing.entries.filter(row=>showAll||row.category==="this_task").map((row,index)=><div className="workspace-entry" key={row.path || row.branch || index}>
              <div className="workspace-entry-copy">
                <strong>{row.task_goal || row.branch || "历史工作区"}</strong>
                <small>{row.branch || "Detached HEAD"} · <code>{sha(row.head)}</code></small>
                <small>{categories[row.category]}{row.task_id?` · ${row.task_id}`:""} · {row.occupied?"运行占用":row.path?"已检出":"未检出"}
                  {row.dirty!==null?` · ${row.dirty?"有未提交改动":"干净"}`:""}</small>
                {row.path&&<span className="git-path">{row.path}</span>}
              </div>
              {row.worktree_id&&<Button variant="ghost" disabled={loading} onClick={()=>void inspect(row.worktree_id!)}>清理预览</Button>}
            </div>)}
            {!listing.entries.some(row=>showAll||row.category==="this_task")&&<p className="muted">当前范围暂无工作区记录。</p>}
          </div>
          <p className="muted">新任务以 Detached HEAD 隔离各仓库。历史分支和来源未核实的记录保留在清单中。</p>
        </>}
        {feedback&&<p className="muted" role="status">{feedback}</p>}
      </Tabs.Content>
    </Tabs.Root>
  </Dialog>;
}
