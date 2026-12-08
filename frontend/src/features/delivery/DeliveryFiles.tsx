import { useEffect, useState } from "react";
import { Copy, Download, FileCode2, FileDiff, FileText } from "lucide-react";
import { RadioGroup } from "radix-ui";
import { Button, Dialog } from "../../components/ui/primitives";
import { api, copyText, describeError } from "../../lib/api";
import type { Delivery, DiffContents, DiffFile, DiffManifest, DiffScope } from "../../lib/types";
import { Markdown } from "../conversation/Markdown";
import { DiffDialog } from "./DiffViewer";

const fileName = (path:string) => path.split("/").at(-1) || path;

function downloadPath(deliveryId:string, file:DiffFile, scope:DiffScope) {
  return `/api/deliverables/${deliveryId}/documents/${file.id}?scope=${scope}`;
}

function readFile(deliveryId:string, file:DiffFile, scope:DiffScope) {
  return api<DiffContents>(`/deliverables/${deliveryId}/diff?scope=${scope}&file_id=${file.id}`);
}

function DocumentPreview({file, deliveryId, scope, onClose}:{
  file:DiffFile; deliveryId:string; scope:DiffScope; onClose:()=>void;
}) {
  const [text,setText]=useState<string|null>(null);
  const [feedback,setFeedback]=useState("");
  useEffect(()=>{
    let open=true;
    void readFile(deliveryId,file,scope).then(value=>{
      if(!open)return;
      setText(value.after.text);
      if(value.after.text===null)setFeedback("此格式或大小适合下载后查看。");
    }).catch(error=>{if(open)setFeedback(describeError(error));});
    return()=>{open=false;};
  },[deliveryId,file,scope]);
  return <Dialog title={fileName(file.path)} description={`${file.repository} · ${file.commit.slice(0,12)}`} onClose={onClose} className="artifact-dialog"
    footer={<><span className="muted document-feedback" role="status">{feedback}</span>
      <Button disabled={text===null} onClick={()=>void copyText(text!).then(()=>setFeedback("已复制完整原文")).catch(error=>setFeedback(describeError(error)))}><Copy size={14}/>复制原文</Button>
      <Button asChild><a href={downloadPath(deliveryId,file,scope)} download={fileName(file.path)}><Download size={14}/>下载</a></Button></>}>
    {text!==null ? /\.(md|markdown)$/i.test(file.path)?<Markdown text={text}/>:<pre className="plain-artifact">{text || "（空文件）"}</pre>
      : <p className="muted">{feedback || "正在读取交付文档…"}</p>}
  </Dialog>;
}

export function DeliveryFiles({delivery}:{delivery:Delivery}) {
  const [scope,setScope]=useState<DiffScope>("cumulative");
  const [manifest,setManifest]=useState<DiffManifest|null>(null);
  const [error,setError]=useState("");
  const [feedback,setFeedback]=useState("");
  const [preview,setPreview]=useState<DiffFile|null>(null);
  const [diff,setDiff]=useState<{path?:string}|null>(null);
  useEffect(()=>{
    const controller=new AbortController();
    setError("");setManifest(null);setFeedback("");
    void api<DiffManifest>(`/deliverables/${delivery.id}/diff?scope=${scope}`,undefined,"GET",controller.signal)
      .then(value=>{if(!controller.signal.aborted)setManifest(value);})
      .catch(failure=>{if(!controller.signal.aborted)setError(describeError(failure));});
    return()=>controller.abort();
  },[delivery.id,scope]);
  const documents=manifest?.files.filter(file=>file.document) ?? [];
  const repositories=new Map<string,DiffFile[]>();
  for(const file of manifest?.files ?? []){
    if(!repositories.has(file.repository))repositories.set(file.repository,[]);
    if(!file.document)repositories.get(file.repository)!.push(file);
  }

  async function copy(file:DiffFile) {
    try{
      const {after}=await readFile(delivery.id,file,scope);
      if(after.text===null)throw new Error("请下载此文件查看完整原文");
      await copyText(after.text);
      setFeedback(`已复制 ${fileName(file.path)} 的完整原文`);
    }catch(failure){setFeedback(describeError(failure));}
  }

  return <section className="delivery-files" aria-label="版本文件">
    <div className="delivery-file-toolbar">
      <RadioGroup.Root className="segmented change-scopes" aria-label="改动范围" value={scope} onValueChange={value=>setScope(value as DiffScope)}>
        <RadioGroup.Item value="round">本轮新增变化</RadioGroup.Item>
        <RadioGroup.Item value="cumulative">截至本轮累计变化</RadioGroup.Item>
      </RadioGroup.Root>
      <Button disabled={!manifest?.files.length} onClick={()=>setDiff({})}><FileDiff size={15}/>查看 Diff</Button>
    </div>
    {error?<p className="error-text" role="alert">{error}</p>:!manifest?<p className="muted">正在读取 Git 快照…</p>:<>
      <div className="delivery-file-count">{repositories.size} 个改动仓库 · {manifest.files.length} 个文件
        {scope==="round" && <span>对比{manifest.previous_epoch ? `第 ${manifest.previous_epoch} 轮保存的快照` : "初始基线"}</span>}
      </div>
      {!!documents.length&&<section className="delivery-documents">
        <h3>交付文档 <span className="count">{documents.length}</span></h3>
        {documents.map(file=><div className="delivery-document" key={file.id}>
          <button type="button" className="document-name" title={file.path} onClick={()=>file.status==="D"?setDiff({path:file.path}):setPreview(file)}>
            <FileText size={16}/><span><strong>{fileName(file.path)}</strong><small>{file.path}</small></span>
          </button>
          <div className="inline-actions">
            {file.status==="D"?<span className="muted">已删除</span>:<>
              <Button variant="ghost" aria-label={`复制原文 ${fileName(file.path)}`} onClick={()=>void copy(file)}><Copy size={14}/>复制原文</Button>
              <Button variant="ghost" asChild><a href={downloadPath(delivery.id,file,scope)} download={fileName(file.path)} aria-label={`下载 ${fileName(file.path)}`}><Download size={14}/>下载</a></Button>
            </>}
            <Button variant="icon" aria-label={`查看 Diff ${fileName(file.path)}`} onClick={()=>setDiff({path:file.path})}><FileDiff size={15}/></Button>
          </div>
        </div>)}
        {feedback&&<p className="muted document-feedback" role="status">{feedback}</p>}
      </section>}
      {[...repositories].filter(([,files])=>files.length>0).map(([repository,files])=><details className="compact-disclosure delivery-repository" key={repository}>
        <summary><FileCode2 size={15}/><strong>{repository}</strong><span className="muted">代码与配置</span><span className="count">{files.length}</span></summary>
        <div className="files">{files.map(file=><Button key={file.id} variant="ghost" onClick={()=>setDiff({path:file.path})}>
          <FileCode2 size={14}/><span>{file.path}</span><FileDiff size={14}/>
        </Button>)}</div>
      </details>)}
    </>}
    {preview&&<DocumentPreview file={preview} deliveryId={delivery.id} scope={scope} onClose={()=>setPreview(null)}/>}
    {diff&&<DiffDialog deliveryId={delivery.id} initialPath={diff.path} scope={scope} close={()=>setDiff(null)}/>}
  </section>;
}
