import { lazy, Suspense, useEffect, useRef, useState, type ClipboardEvent, type DragEvent } from "react";
import { File, LoaderCircle, Paperclip, Video, X } from "lucide-react";
import { Button } from "../../components/ui/primitives";
import { api, desktop, describeError } from "../../lib/api";
import type { Attachment } from "../../lib/types";
const AttachmentPreview=lazy(()=>import("./AttachmentPreview"));

const content=(file:Attachment)=>`/api/attachments/${encodeURIComponent(file.id)}/content`;
const size=(bytes:number)=>bytes<1024*1024?`${Math.max(1,Math.ceil(bytes/1024))} KB`:`${(bytes/1024/1024).toFixed(1)} MB`;
const filePaths=(text:string)=>{
  const paths=text.split(/\r?\n/).map(p=>p.trim()).filter(Boolean);
  return paths.length&&paths.every(p=>/^(?:\/|file:\/\/).+\.(?:png|jpg|jpeg|webp|gif|heic|tiff?|bmp|pdf|docx?|xlsx?|pptx?|txt|md|log|csv|json|ya?ml|xml|zip|mp4|mov|webm|m4v|mp3|wav|m4a)$/i.test(p))?paths.map(p=>p.startsWith("file://")?decodeURIComponent(new URL(p).pathname):p):[];
};
export function useAttachments(key:string){
  const [files,setFiles]=useState<Attachment[]>([]),[busy,setBusy]=useState(false),[error,setError]=useState("");
  const input=useRef<HTMLInputElement>(null),active=useRef(true),inFlight=useRef(false);
  useEffect(()=>{active.current=true;void api<Attachment[]>("/attachments/draft?draft_key="+encodeURIComponent(key)).then(value=>{if(active.current)setFiles(value);}).catch(failure=>{if(active.current)setError(describeError(failure));});return()=>{active.current=false;};},[key]);
  const append=(value:Attachment)=>{if(active.current)setFiles(current=>[...current.filter(f=>f.id!==value.id),value]);};
  async function upload(values:File[]){
    if(inFlight.current)return;inFlight.current=true;setBusy(true);setError("");
    try{for(const file of values){
      if(file.size>200*1024*1024)throw new Error(`${file.name} 超过 200 MB，未添加。`);
      const response=await fetch(`/api/attachments/upload?filename=${encodeURIComponent(file.name)}&draft_key=${encodeURIComponent(key)}`,{method:"POST",headers:{"X-Plypath-Request":"1","Content-Type":"application/octet-stream"},body:file});
      const data=await response.json();if(!response.ok)throw new Error(data.message??"附件上传失败");append(data);
    }}catch(failure){if(active.current)setError(describeError(failure));}finally{inFlight.current=false;if(active.current)setBusy(false);}
  }
  async function importPaths(paths:string[]){
    if(inFlight.current)return;inFlight.current=true;setBusy(true);setError("");
    try{const value=await api<{attachments:Attachment[];errors:{filename:string;message:string}[]}>("/attachments/import",{paths,draft_key:key});value.attachments.forEach(append);if(value.errors.length)setError(value.errors.map(e=>`${e.filename}：${e.message}`).join("；"));}
    catch(failure){if(active.current)setError(describeError(failure));}finally{inFlight.current=false;if(active.current)setBusy(false);}
  }
  useEffect(()=>{const listener=(event:Event)=>{const paths=(event as CustomEvent<{paths:string[]}>).detail?.paths;if(paths?.length)void importPaths(paths);};window.addEventListener("plypath:files-selected",listener);return()=>window.removeEventListener("plypath:files-selected",listener);},[key]);
  function paste(event:ClipboardEvent){
    const blobs=Array.from(event.clipboardData.files);
    if(blobs.length){event.preventDefault();void upload(blobs);return;}
    const paths=filePaths(event.clipboardData.getData("text/plain"));
    if(paths.length){event.preventDefault();void importPaths(paths);}
  }
  function drop(event:DragEvent){if(event.dataTransfer.files.length){event.preventDefault();void upload(Array.from(event.dataTransfer.files));}}
  async function remove(file:Attachment){try{await api(`/attachments/${file.id}/discard`,{});if(active.current)setFiles(current=>current.filter(row=>row.id!==file.id));}catch(failure){setError(describeError(failure));}}
  return {files,busy,error,paste,drop,drag:(event:DragEvent)=>{if(event.dataTransfer.types.includes("Files"))event.preventDefault();},remove,
    sent:()=>setFiles([]),
    picker:<><input ref={input} className="sr-only" type="file" multiple aria-label="选择附件文件" tabIndex={-1} onChange={e=>{void upload(Array.from(e.target.files??[]));e.target.value="";}}/>
      <Button variant="icon" aria-label="添加附件" title="添加文件，也可粘贴或拖入图片和文件" disabled={busy} onClick={()=>{const native=desktop();if(native)native.postMessage({action:"chooseAttachments"});else input.current?.click();}}>{busy?<LoaderCircle size={16} className="spinner"/>:<Paperclip size={16}/>}</Button></>,
  };
}

export function AttachmentStrip({files,remove,disabled=false}:{files:Attachment[];remove?:(file:Attachment)=>void;disabled?:boolean}){
  const [preview,setPreview]=useState<Attachment|null>(null);
  if(!files.length)return null;
  return <><div className="attachment-strip" aria-label={remove?"待发送附件":"消息附件"}>{files.map(file=><div className={"attachment-chip"+(file.mime_type.startsWith("image/")&&file.available!==false?" image-attachment":"")} key={file.id}>
    <button type="button" className="attachment-preview-button" onClick={()=>setPreview(file)} aria-label={`预览 ${file.filename}`} disabled={file.available===false}>
      {file.mime_type.startsWith("image/")&&file.available!==false?<img src={["image/png","image/jpeg","image/webp","image/gif"].includes(file.mime_type)?content(file):`/api/attachments/${file.id}/preview`} alt="" loading="lazy"/>:file.mime_type.startsWith("video/")?<Video size={21}/>:<File size={21}/>}
      {(!file.mime_type.startsWith("image/")||file.available===false)&&<span><strong>{file.filename}</strong><small>{file.available===false?"附件原文件暂不可读":size(file.size)}</small></span>}
    </button>
    {remove&&<Button variant="icon" aria-label={`移除 ${file.filename}`} disabled={disabled} onClick={()=>remove(file)}><X size={13}/></Button>}
  </div>)}</div>{preview&&<Suspense fallback={<span role="status">正在读取附件…</span>}><AttachmentPreview file={preview} close={()=>setPreview(null)}/></Suspense>}</>;
}
