import { useEffect, useMemo, useRef, useState } from "react";
import { diffChars, diffLines } from "diff";
import { ArrowDown, ArrowUp, FileDiff, Search, WrapText } from "lucide-react";
import { Button, Dialog } from "../../components/ui/primitives";
import { api, describeError } from "../../lib/api";
import type { DiffContents, DiffFile, DiffManifest, DiffScope } from "../../lib/types";
import { Markdown } from "../conversation/Markdown";

type Row={left?:string;right?:string;old?:number;next?:number;changed:boolean};
const statusNames:Record<string,string>={A:"新增",D:"删除",M:"修改",R:"重命名",T:"类型变更",C:"复制"};

// Immutable delivery IDs isolate cached versions. Bounded LRU avoids retaining long histories.
const cache=new Map<string,unknown>();
async function immutable<T>(key:string):Promise<T>{
  if(cache.has(key)){const value=cache.get(key);cache.delete(key);cache.set(key,value);return value as T;}
  const value=await api<T>(key);cache.set(key,value);
  while(cache.size>16)cache.delete(cache.keys().next().value!);
  return value;
}
function lines(text:string){return text.match(/[^\n]*\n|[^\n]+$/g)?.map(line=>line.replace(/\n$/, ""))??[];}
export function compare(before:string,after:string):Row[]{
  const parts=diffLines(before,after,{timeout:120,maxEditLength:20000})??[{value:before,removed:true},{value:after,added:true}];
  const rows:Row[]=[];let old=1,next=1;
  for(let i=0;i<parts.length;i++){
    const part=parts[i];
    if(!part.added&&!part.removed){for(const value of lines(part.value))rows.push({left:value,right:value,old:old++,next:next++,changed:false});continue;}
    const removed=part.removed?lines(part.value):[];
    const added=part.added?lines(part.value):parts[i+1]?.added?lines(parts[++i].value):[];
    for(let j=0;j<Math.max(removed.length,added.length);j++)rows.push({left:removed[j],right:added[j],old:j<removed.length?old++:undefined,next:j<added.length?next++:undefined,changed:true});
  }
  return rows;
}
function Highlight({text,other,side}:{text:string;other?:string;side:"left"|"right"}){
  if(other===undefined||text.length+other.length>3000)return <>{text||" "}</>;
  const parts=diffChars(side==="left"?text:other,side==="right"?text:other,{timeout:8,maxEditLength:1000});
  return <>{parts?parts.filter(p=>side==="left"?!p.added:!p.removed).map((p,i)=><span key={i} className={p.added||p.removed?"diff-word":undefined}>{p.value}</span>):text||" "}</>;
}
function Split({value,wrap}:{value:DiffContents;wrap:boolean}){
  const rows=useMemo(()=>compare(value.before.text??"",value.after.text??""),[value]);
  const [limit,setLimit]=useState(400);
  const [expanded,setExpanded]=useState(false);
  const area=useRef<HTMLDivElement>(null);
  const changes=useMemo(()=>rows.flatMap((row,i)=>row.changed&&(!i||!rows[i-1].changed)?[i]:[]),[rows]);
  const [at,setAt]=useState(-1);
  function jump(direction:number){const position=(at+direction+changes.length)%changes.length;setAt(position);setLimit(current=>Math.max(current,changes[position]+100));requestAnimationFrame(()=>area.current?.querySelector(`[data-row="${changes[position]}"] .diff-cell`)?.scrollIntoView({block:"center"}));}
  const shown=useMemo(()=>{
    const indices:number[]=[];
    rows.slice(0,limit).forEach((row,i)=>{if(expanded||row.changed||rows.slice(Math.max(0,i-3),i+4).some(r=>r.changed)||i<3||i>=rows.length-3)indices.push(i);});
    return indices;
  },[rows,limit,expanded]);
  return <><div className="diff-subtoolbar"><span>{changes.length} 处变更</span><Button variant="ghost" onClick={()=>setExpanded(!expanded)}>{expanded?"收起未改动内容":"展开未改动内容"}</Button>
    <Button variant="icon" aria-label="上一处变更" disabled={!changes.length} onClick={()=>jump(-1)}><ArrowUp size={14}/></Button><Button variant="icon" aria-label="下一处变更" disabled={!changes.length} onClick={()=>jump(1)}><ArrowDown size={14}/></Button></div>
    <div className="diff-columns"><strong>改动前 · {value.before.exists?value.base.slice(0,8):"文件不存在"}</strong><strong>改动后 · {value.after.exists?value.commit.slice(0,8):"文件已删除"}</strong></div>
    <div className={"split-diff"+(wrap?" wrap":"")} aria-label="Git Diff" tabIndex={0} ref={area}>
      {shown.map((i,j)=><div key={i}>
        {i>(shown[j-1]??-1)+1&&<button type="button" className="diff-fold" onClick={()=>setExpanded(true)}>展开 {i-(shown[j-1]??-1)-1} 行未改动内容</button>}
        <div className="diff-row" data-row={i} data-changed={rows[i].changed}>
          {(["left","right"] as const).map(side=><div key={side} className="diff-cell" data-side={side} data-empty={rows[i][side]===undefined}>
            <span className="line-number">{side==="left"?rows[i].old:rows[i].next}</span><code>{rows[i][side]===undefined?" ":rows[i].changed?<Highlight text={rows[i][side]!} other={rows[i][side==="left"?"right":"left"]} side={side}/>:rows[i][side]||" "}</code>
          </div>)}
        </div>
      </div>)}
      {rows.length>limit&&<Button className="diff-load" onClick={()=>setLimit(limit+400)}>继续显示 · 还有 {rows.length-limit} 行</Button>}
      {!rows.length&&<p className="empty-state">内容相同，文件名或属性发生变化。</p>}
    </div></>;
}

export function DiffDialog({deliveryId,initialPath,close,source,scope}:{deliveryId?:string;initialPath?:string;close:()=>void;source?:string;scope?:DiffScope}){
  const endpoint=source??`/deliverables/${deliveryId}`;
  const query=scope?`scope=${scope}`:"";
  const [files,setFiles]=useState<DiffFile[]>([]),[selected,setSelected]=useState<number|null>(null);
  const [value,setValue]=useState<DiffContents|null>(null),[error,setError]=useState(""),[search,setSearch]=useState("");
  const [preview,setPreview]=useState(false),[wrap,setWrap]=useState(true);
  useEffect(()=>{let current=true;void immutable<DiffManifest>(`${endpoint}/diff${query?"?"+query:""}`).then(result=>{
    if(!current)return;setFiles(result.files);const file=result.files.find(f=>f.path===initialPath)??result.files[0];setSelected(file?.id??null);setPreview(!!file?.path.endsWith(".md"));
  }).catch(failure=>{if(current)setError(describeError(failure));});return()=>{current=false;};},[endpoint,initialPath,query]);
  useEffect(()=>{if(selected===null)return;let current=true;setValue(null);setError("");void immutable<DiffContents>(`${endpoint}/diff?file_id=${selected}${query?"&"+query:""}`).then(result=>{if(current)setValue(result);}).catch(failure=>{if(current)setError(describeError(failure));});return()=>{current=false;};},[endpoint,selected,query]);
  const markdown=value?.path.endsWith(".md");
  const unavailable=value&&[value.before,value.after].some(side=>side.text===null);
  return <Dialog title="版本改动" description={scope==="round"?"本轮新增变化":scope==="cumulative"?"截至本轮累计变化":"交付快照与基线的对照"} onClose={close} className="diff-dialog">
    <div className="diff-workbench"><aside className="diff-files" aria-label="改动文件">
      <label className="diff-search"><Search size={14}/><input aria-label="搜索改动文件" placeholder="筛选文件…" value={search} onChange={e=>setSearch(e.target.value)}/></label>
      <small>{files.length} 个改动文件</small>
      {files.filter(f=>f.path.toLowerCase().includes(search.toLowerCase())).map(file=><button key={file.id} type="button" aria-pressed={file.id===selected} className="diff-file" onClick={()=>{setSelected(file.id);setPreview(file.path.endsWith(".md"));}} title={file.path}>
        <FileDiff size={15}/><span><strong>{file.path.split("/").at(-1)}</strong><small>{file.path.includes("/")?file.path.slice(0,file.path.lastIndexOf("/")):statusNames[file.status]}</small></span><em>{statusNames[file.status]??file.status}</em>
      </button>)}
    </aside><section className="diff-editor"><header className="diff-toolbar"><span title={value?.path}>{value?.path??"正在载入…"}</span><div className="inline-actions">
      {markdown&&<><Button variant={preview?"default":"ghost"} aria-pressed={preview} onClick={()=>setPreview(true)}>文档预览</Button><Button variant={!preview?"default":"ghost"} aria-pressed={!preview} onClick={()=>setPreview(false)}>源码对照</Button></>}
      {!preview&&<Button variant="icon" aria-label="自动换行" aria-pressed={wrap} onClick={()=>setWrap(!wrap)}><WrapText size={15}/></Button>}
    </div></header>
      {error?<p role="alert" className="inline-error">{error}</p>:!value?<p className="empty-state">{files.length?"正在读取文件…":"此版本没有文件改动"}</p>:unavailable?<div className="empty-state"><FileDiff size={24}/><h3>{[value.before,value.after].some(s=>s.reason==="large")?"文件超过 1 MB，请在本地编辑器中查看":"二进制文件，无法按文本对照"}</h3><p>改动前 {value.before.size.toLocaleString()} 字节 · 改动后 {value.after.size.toLocaleString()} 字节</p></div>:
        preview&&markdown?<><div className="diff-columns"><strong>改动前{!value.before.exists&&" · 文件不存在"}</strong><strong>改动后{!value.after.exists&&" · 文件已删除"}</strong></div><div className="diff-documents"><div>{value.before.text?<Markdown text={value.before.text}/>:<p className="muted">无内容</p>}</div><div>{value.after.text?<Markdown text={value.after.text}/>:<p className="muted">无内容</p>}</div></div></>:<Split key={selected} value={value} wrap={wrap}/>
      }
    </section></div>
  </Dialog>;
}
