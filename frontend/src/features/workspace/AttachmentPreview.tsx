import { useEffect, useState } from "react";
import { File } from "lucide-react";
import { Button, Dialog } from "../../components/ui/primitives";
import { api, describeError } from "../../lib/api";
import type { Attachment } from "../../lib/types";
import { Markdown } from "../conversation/Markdown";
const content=(file:Attachment)=>`/api/attachments/${encodeURIComponent(file.id)}/content`;
const size=(bytes:number)=>bytes<1024*1024?`${Math.max(1,Math.ceil(bytes/1024))} KB`:`${(bytes/1024/1024).toFixed(1)} MB`;
export default function AttachmentPreview({file,close}:{file:Attachment;close:()=>void}){
  const [text,setText]=useState<string|null>(null),[error,setError]=useState("");
  const media=file.mime_type,visual=media.startsWith("image/"),video=media.startsWith("video/"),audio=media.startsWith("audio/"),pdf=media==="application/pdf";
  useEffect(()=>{if(visual||video||audio||pdf)return;const abort=new AbortController();void api<{text:string}>(`/attachments/${file.id}/text`,undefined,"GET",abort.signal).then(value=>setText(value.text)).catch(failure=>{if(!abort.signal.aborted)setError(describeError(failure));});return()=>abort.abort();},[file.id,visual,video,audio,pdf]);
  return <Dialog title={file.filename} description={`${size(file.size)} · 原文件保留在任务附件中`} onClose={close} className="attachment-dialog"
    footer={<Button asChild><a href={content(file)+"?download=true"} download={file.filename}>下载原文件</a></Button>}>
    {visual?<img className="attachment-image" src={["image/png","image/jpeg","image/webp","image/gif"].includes(media)?content(file):`/api/attachments/${file.id}/preview`} alt={file.filename}/>:video?<video className="attachment-video" src={content(file)} controls preload="metadata" onError={()=>setError("当前系统不能播放此视频编码，可下载原文件或交给 Agent 使用媒体工具分析。")}/>:audio?<audio src={content(file)} controls preload="metadata" onError={()=>setError("当前系统不能播放此音频编码，可下载原文件或交给 Agent 处理。")}/>:pdf?<iframe title="PDF 附件预览" src={content(file)} className="attachment-pdf"/>:text!==null?file.filename.endsWith(".md")?<Markdown text={text}/>:<pre className="plain-artifact">{text}</pre>:error?<div className="empty-state"><File size={24}/><p>{error}</p><p>原文件可交给当前 Agent 的文件与文档工具处理。</p></div>:<p className="muted">正在读取…</p>}
    {(video||audio)&&error&&<p role="status" className="muted">{error}</p>}
  </Dialog>;
}
