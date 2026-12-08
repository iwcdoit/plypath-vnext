import { createRoot } from "react-dom/client";
import { setNonce } from "get-nonce";
import { lazy, Suspense, useCallback, useEffect, useRef, useState } from "react";
import { ChevronRight, FolderGit2, PanelTop } from "lucide-react";
import { Button, TooltipProvider } from "./components/ui/primitives";
import { api, desktop, describeError } from "./lib/api";
import { activeStates } from "./lib/display";
import type { Health, NewTaskPreferences, Preferences, Profile, Project, Task } from "./lib/types";
import { Sidebar, MobileSidebar } from "./features/workspace/Sidebar";
import { NewTask } from "./features/workspace/Composer";
import { AppearanceDialog, ProjectDialog } from "./features/settings/Dialogs";
import "./styles/workbench.css";

const protocol=7;
const TaskPage = lazy(() => import("./features/workspace/TaskPage").then(module => ({default:module.TaskPage})));
const RuntimeSettings = lazy(() => import("./features/settings/RuntimeSettings").then(module => ({default:module.RuntimeSettings})));
const appearances=["system","light","dark"];
const system=matchMedia("(prefers-color-scheme: dark)");
const styleNonce=document.querySelector<HTMLMetaElement>('meta[name="plypath-style-nonce"]')?.content;
if(styleNonce)setNonce(styleNonce);
function initialTheme() {
  const preference=window.plypathDesktopTheme||localStorage.getItem("plypath.theme")||"system";
  return appearances.includes(preference)?preference:"system";
}
function applyTheme(theme:string) {
  document.documentElement.dataset.theme=theme==="system"?(system.matches?"dark":"light"):theme;
}

applyTheme(initialTheme());

function App() {
  const [health,setHealth]=useState<Health|null>(null);
  const [online,setOnline]=useState(false);
  const [loadError,setLoadError]=useState("");
  const [projects,setProjects]=useState<Project[]>([]);
  const [tasks,setTasks]=useState<Task[]>([]);
  const [profiles,setProfiles]=useState<Profile[]>([]);
  const [preferences,setPreferences]=useState<Preferences>({});
  const [initialized,setInitialized]=useState(false);
  const preferenceWrites=useRef(Promise.resolve());
  const [selected,setSelected]=useState<string|null>(null);
  const [newProject,setNewProject]=useState("");
  const [mobile,showMobile]=useState(false);
  const [modal,showModal]=useState<"project"|"appearance"|"runtime"|null>(null);
  const [theme,setTheme]=useState(initialTheme);
  const [density,setDensity]=useState<"regular"|"compact">(localStorage.getItem("plypath.density")==="compact"?"compact":"regular");
  const [toast,setToast]=useState("");
  const toastTimer=useRef<number|undefined>(undefined);
  const bus=useRef(0);
  const notify=useCallback((text:string)=>{
    setToast(text);window.clearTimeout(toastTimer.current);
    toastTimer.current=window.setTimeout(()=>setToast(""),5000);
  },[]);
  const updateTask=useCallback((task:Task)=>setTasks(current=>{
    const previous=current.find(item=>item.id===task.id);
    if(previous?.revision===task.revision||previous&&previous.revision>task.revision)return current;
    return [task,...current.filter(item=>item.id!==task.id)];
  }),[]);
  const refreshProfiles=useCallback(async()=>{
    const [agents,prefs]=await Promise.all([api<Profile[]>("/agents"),api<Preferences>("/workspace/preferences")]);
    setProfiles(agents);setPreferences(prefs);
  },[]);
  async function initialize() {
    const attempt=++bus.current;
    setLoadError("");
    try{
      const service=await api<Health>("/health");
      if(attempt!==bus.current)return;
      setHealth(service);setOnline(true);
      if(service.interface_protocol!==protocol)return;
      const [projectRows,taskRows,agentRows,prefs]=await Promise.all([api<Project[]>("/projects"),api<Task[]>("/tasks"),api<Profile[]>("/agents"),api<Preferences>("/workspace/preferences")]);
      if(attempt!==bus.current)return;
      setProjects(projectRows);setTasks(taskRows);setProfiles(agentRows);setPreferences(prefs);
      setNewProject(value=>value||(projectRows.some(p=>p.id===prefs.new_task?.project_id)?prefs.new_task!.project_id!:projectRows[0]?.id)||"");
      setInitialized(true);
      const saved=localStorage.getItem("plypath.selected")||prefs.last_task_id;
      if(saved&&taskRows.some(task=>task.id===saved))setSelected(saved);
      if(prefs.density)setDensity(prefs.density);
    }catch(failure){
      if(attempt===bus.current){setLoadError(describeError(failure));setOnline(false);}
    }
  }
  useEffect(()=>{
    void initialize();
    const timer=window.setInterval(()=>void api<Health>("/health").then(value=>{setOnline(true);setHealth(value);}).catch(()=>setOnline(false)),8000);
    return()=>{bus.current+=1;window.clearInterval(timer);window.clearTimeout(toastTimer.current);};
  },[]);
  const backgroundTaskActive=tasks.some(task=>task.id!==selected&&activeStates.has(task.status));
  useEffect(()=>{
    if(!online||!backgroundTaskActive)return;
    const controller=new AbortController();
    const timer=window.setInterval(async()=>{
      try{
        const rows=await api<Task[]>("/tasks",undefined,"GET",controller.signal);
        if(controller.signal.aborted)return;
        rows.forEach(task=>{if(task.id!==selected)updateTask(task);});
      }catch{/* The selected task has its own event connection. */}
    },8000);
    return()=>{controller.abort();window.clearInterval(timer);};
  },[backgroundTaskActive,online,selected,updateTask]);
  useEffect(()=>{
    applyTheme(theme);
    const update=()=>applyTheme(theme);
    system.addEventListener("change",update);
    return()=>system.removeEventListener("change",update);
  },[theme]);
  useEffect(()=>{document.documentElement.dataset.density=density;},[density]);
  function choose(id:string|null) {
    setSelected(id);showMobile(false);setToast("");
    if(id)localStorage.setItem("plypath.selected",id);else localStorage.removeItem("plypath.selected");
    void api("/workspace/preferences",{last_task_id:id},"PUT").catch(()=>{});
  }
  function rememberNewTask(value:NewTaskPreferences) {
    setPreferences(current=>({...current,new_task:value}));
    // Serialize writes so rapid model/checkbox changes cannot restore older values.
    preferenceWrites.current=preferenceWrites.current.then(async()=>{
      await api("/workspace/preferences",{new_task:value},"PUT");
    }).catch(error=>notify("上次选择未保存，请重试。"+describeError(error)));
  }
  useEffect(()=>{
    const listener=(event:KeyboardEvent)=>{
      if(event.key==="Escape")showMobile(false);
      if((event.metaKey||event.ctrlKey)&&event.key.toLowerCase()==="k"&&!document.querySelector('[role="dialog"][data-state="open"]')){
        event.preventDefault();choose(null);
      }
    };
    window.addEventListener("keydown",listener);
    return()=>window.removeEventListener("keydown",listener);
  },[]);
  const project=projects.find(item=>item.id===tasks.find(task=>task.id===selected)?.project_id);
  const compatible=health?.interface_protocol===protocol;
  const connection=online?(health?.native_runs_enabled?"本地服务已连接":"仅查看 · 模型已关闭"):"正在连接本地服务";
  return <TooltipProvider delayDuration={600}>
    <div className="app-shell">
      <Sidebar projects={projects} tasks={tasks} selected={selected} choose={choose} newTask={()=>choose(null)}
        addProject={()=>showModal("project")} settings={()=>showModal("runtime")} appearance={()=>showModal("appearance")} connection={connection} show={mobile}/>
      {mobile&&<button type="button" className="mobile-backdrop" aria-label="关闭任务列表" onClick={()=>showMobile(false)}/>}
      <main className="main-pane">
        <header className="title-bar"><MobileSidebar open={mobile} onClick={()=>showMobile(!mobile)}/>
          <div className="breadcrumbs"><FolderGit2 size={16}/><span>{project?.name||"工作区"}</span><ChevronRight size={13}/><strong>{selected?"任务":"新建任务"}</strong></div>
          <span className="title-version"><PanelTop size={14}/>Plypath {health?.version||""}</span>
        </header>
        {!compatible&&health&&<div className="service-banner" role="alert">请完全退出 Plypath 后重新打开，以加载新版服务。</div>}
        {loadError&&<div className="service-banner" role="alert">{loadError} <Button onClick={()=>void initialize()}>重新连接</Button></div>}
        {selected&&compatible ? <Suspense fallback={<div className="loading-view" role="status">正在载入任务…</div>}><TaskPage key={selected} taskId={selected} profiles={profiles} notify={notify} onTask={updateTask} disabled={!online}/></Suspense>
          : initialized ? <NewTask key="new" profiles={profiles} projects={projects} projectId={newProject} setProject={setNewProject} defaultOwner={preferences.default_owner_profile_id}
            remembered={preferences.new_task} remember={rememberNewTask}
            disabled={!compatible||!online} addProject={()=>showModal("project")} onCreated={task=>{updateTask(task);choose(task.id);}} notify={notify}/>
          : <div className="loading-view" role="status">正在载入工作区…</div>}
      </main>
    </div>
    {modal==="project"&&<ProjectDialog close={()=>showModal(null)} added={value=>{setProjects(previous=>[...previous.filter(item=>item.id!==value.id),value]);setNewProject(value.id);showModal(null);notify("项目已添加");}}/>}
    {modal==="runtime"&&<Suspense fallback={<div className="toast" role="status">正在载入 Runtime…</div>}><RuntimeSettings profiles={profiles} refreshProfiles={refreshProfiles} notify={notify} close={()=>showModal(null)}/></Suspense>}
    {modal==="appearance"&&<AppearanceDialog theme={theme} density={density} close={()=>showModal(null)} selectTheme={value=>{
      setTheme(value);localStorage.setItem("plypath.theme",value);desktop()?.postMessage({action:"setAppearance",theme:value});
    }} setDensity={value=>{
      setDensity(value);localStorage.setItem("plypath.density",value);void api("/workspace/preferences",{density:value},"PUT").catch(error=>notify(describeError(error)));
    }}/>}
    {toast&&<div className="toast" role="status">{toast}</div>}
  </TooltipProvider>;
}
createRoot(document.getElementById("root")!).render(<App/>);
