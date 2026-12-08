import { useState } from "react";
import { ChevronDown, FolderGit2, Layers3, PanelLeft, Plus, Search, Settings2, SunMoon } from "lucide-react";
import { Button, Select, Status, Tooltip } from "../../components/ui/primitives";
import { taskStatus, taskTitle } from "../../lib/display";
import type { Project, Task } from "../../lib/types";

const filters = [["all","全部"],["active","进行中"],["waiting","待确认"],["delivered","已交付"]];

export function Sidebar({projects,tasks,selected,choose,newTask,addProject,settings,appearance,connection,show}: {
  projects:Project[];tasks:Task[];selected:string|null;choose:(id:string)=>void;newTask:()=>void; addProject:()=>void;
  settings:()=>void;appearance:()=>void;connection:string;show:boolean;
}) {
  const [projectId,setProject] = useState("all");
  const [filter,setFilter] = useState("all");
  const [query,setQuery] = useState("");
  const [limits,setLimits] = useState<Record<string,number>>({});
  const [opened,setOpened] = useState<Record<string,boolean>>(() => {
    try { return JSON.parse(localStorage.getItem("plypath.projectGroups") || "{}"); } catch { return {}; }
  });
  const currentProject = tasks.find(task => task.id === selected)?.project_id;
  const text = query.trim().toLocaleLowerCase();
  const visible = tasks.filter(task => {
    if (projectId !== "all" && task.project_id !== projectId) return false;
    if (text && !(`${task.goal} ${projects.find(p => p.id === task.project_id)?.name || ""}`).toLocaleLowerCase().includes(text)) return false;
    if (filter === "active") return ["open","running","interrupted"].includes(task.status) || !!task.active_run_ids?.length || task.continuation?.state === "evaluating";
    if (filter === "waiting") return task.status === "waiting_human" || !!task.pending_action_ids?.length || ["waiting_user","budget_exhausted","stalled"].includes(task.continuation?.state || "");
    if (filter === "delivered") return ["delivered","completed"].includes(task.status);
    return true;
  });
  const groups = projects.filter(project => visible.some(task => task.project_id === project.id))
    .sort((a,b) => Number(b.id === currentProject)-Number(a.id === currentProject) || a.name.localeCompare(b.name,"zh-CN"));
  return <aside className={`sidebar ${show ? "sidebar-open" : ""}`} aria-label="工作区导航">
    <div className="brand"><span className="brand-mark">p<span>↗</span></span><strong>Plypath</strong></div>
    <div className="sidebar-controls">
      <Button className="new-task-control" variant="primary" onClick={newTask}><Plus size={17}/>新建任务<kbd>⌘ K</kbd></Button>
      <div className="nav-label"><span>项目</span><Tooltip text="添加项目"><Button variant="icon" aria-label="添加项目" onClick={addProject}><Plus size={15}/></Button></Tooltip></div>
      <Select label="筛选项目" items={[{value:"all",label:"全部项目"},...projects.map(p=>({value:p.id,label:p.name}))]} value={projectId} onChange={setProject}/>
      <label className="search-box"><Search size={15}/><input type="search" aria-label="搜索任务" placeholder="搜索任务" value={query} onChange={e=>setQuery(e.target.value)}/></label>
      <div className="task-filters" role="group" aria-label="筛选任务状态">{filters.map(([id,name]) => <button key={id} type="button" aria-pressed={filter===id} onClick={()=>setFilter(id)}>{name}</button>)}</div>
    </div>
    <div className="sidebar-list">
      {groups.map((project,index) => {
        const members = visible.filter(task=>task.project_id===project.id).sort((a,b)=>b.created_at.localeCompare(a.created_at));
        const open = !!text || (opened[project.id] ?? (project.id===currentProject || index===0));
        const shown = text ? members : members.slice(0,limits[project.id] || 8);
        const selectedTask=members.find(task=>task.id===selected);
        if (selectedTask && !shown.includes(selectedTask)) shown.unshift(selectedTask);
        return <section key={project.id} className="project-group">
          <button className="group-heading" aria-expanded={open} type="button" onClick={() => {
            const next={...opened,[project.id]:!open};
            setOpened(next);localStorage.setItem("plypath.projectGroups",JSON.stringify(next));
          }}><FolderGit2 size={14}/><strong>{project.name}</strong><span>{members.length}</span><ChevronDown size={13} className={open?"rotate":undefined}/></button>
          {open && <div className="task-group">
            {shown.map(task => <button type="button" className="task-link" data-task={task.id} key={task.id} aria-current={selected===task.id ? "page" : undefined} title={task.goal} onClick={()=>choose(task.id)}>
              <span aria-hidden="true"><Status value={taskStatus(task)} compact/></span><span className="task-link-copy"><strong>{taskTitle(task.goal)}</strong><small><Status value={taskStatus(task)}/></small></span>
            </button>)}
            {shown.length < members.length && <Button variant="ghost" className="more-project" onClick={() => setLimits({...limits,[project.id]:(limits[project.id] || 8)+16})}>显示其余 {members.length-shown.length} 个任务</Button>}
          </div>}
        </section>;
      })}
      {!groups.length && <div className="nav-empty"><Layers3 size={17}/>{tasks.length ? "没有匹配的任务" : "添加项目后开始一个任务"}</div>}
    </div>
    <footer className="sidebar-footer">
      <Button variant="ghost" onClick={settings}><Settings2 size={16}/>Runtime 与账号</Button>
      <div className="sidebar-bottom"><span className="connection-light"><i data-status={connection}/>{connection}</span><Tooltip text="界面设置">
        <Button variant="icon" aria-label="界面设置" onClick={appearance}><SunMoon size={16}/></Button>
      </Tooltip></div>
    </footer>
  </aside>;
}

export function MobileSidebar({open,onClick}:{open:boolean;onClick:()=>void}) {
  return <Button variant="icon" className="mobile-sidebar" aria-label="显示任务列表" aria-expanded={open} onClick={onClick}><PanelLeft size={17}/></Button>;
}
