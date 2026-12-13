"use client";

import {useEffect, useRef, useState} from "react";
import {useQueryClient} from "@tanstack/react-query";
import {Button} from "@/components/ui/button";
import {ArticleMarkdown, type RenderedDiagram} from "@/components/article-markdown";
import {request} from "@/components/article-tools";

type Preview = {asset:RenderedDiagram;article:string;format:"drawio"|"mermaid"};
const diagramTypes = ["System architecture","Azure architecture","Agentic AI architecture","Multi-agent workflow","RAG pipeline","MCP architecture","React component architecture",".NET microservices architecture","Cloud deployment architecture","Data flow","Sequence diagram","Authentication flow","Database architecture","API integration"];
const embedOrigin = "https://embed.diagrams.net";

export function ArchitectureStudio({id,title,revision,diagrams,sourceEnabled}:{id:string;title:string;revision:number;diagrams:RenderedDiagram[];sourceEnabled:boolean}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const frame = useRef<HTMLIFrameElement>(null);
  const client = useQueryClient();
  const [target,setTarget] = useState(diagrams[0]?.id ?? "");
  const [format,setFormat] = useState("auto");
  const [diagramType,setDiagramType] = useState("");
  const [instruction,setInstruction] = useState("");
  const [preview,setPreview] = useState<Preview>();
  const [source,setSource] = useState<string>();
  const [savedSource,setSavedSource] = useState<string>();
  const [editorKey,setEditorKey] = useState("");
  const [embedded,setEmbedded] = useState(false);
  const [error,setError] = useState("");
  const [busy,setBusy] = useState(false);
  const path = "jobs/"+id;

  useEffect(()=>{
    if(!embedded || source===undefined) return;
    function receive(event:MessageEvent) {
      if(event.origin!==embedOrigin || !frame.current || event.source!==frame.current.contentWindow || typeof event.data!=="string") return;
      let msg;
      try {msg=JSON.parse(event.data);} catch {return;}
      if(msg?.event==="init") frame.current.contentWindow?.postMessage(JSON.stringify({action:"load",xml:source}),embedOrigin);
      if(msg?.event==="save" && typeof msg.xml==="string") {setSource(msg.xml);setEmbedded(false);}
      if(msg?.event==="exit") setEmbedded(false);
    }
    window.addEventListener("message",receive);
    return ()=>window.removeEventListener("message",receive);
  },[embedded,source]);

  function reset() {setPreview(undefined);setSource(undefined);setEmbedded(false);setError("");}
  async function perform(task:()=>Promise<void>) {
    setError("");setBusy(true);
    try {await task();} catch(e) {setError(e instanceof Error?e.message:"Diagram operation failed.");}
    finally {setBusy(false);}
  }
  function generate(action:string) {
    void perform(async()=>{
      const result = await request<Preview>(path+"/diagram-preview","POST",{
        revision,target:target||null,base:preview?.asset.id,format:action==="edit"?preview?.format:format,
        action,instruction:[diagramType && "Diagram type: "+diagramType,instruction].filter(Boolean).join(". "),source:action==="edit"?source:undefined,
      });
      setPreview(result);setSource(undefined);setEmbedded(false);
    });
  }
  function unlock() {
    void perform(async()=>{
      const response=await fetch("/api/studio/diagrams/"+preview?.asset.id+"/source",{headers:{"X-Studio-Editor-Key":editorKey},cache:"no-store"});
      if(!response.ok) throw new Error("Source access requires a valid editor key.");
      const editable = await response.text();
      setSource(editable);setSavedSource(editable);
    });
  }
  function downloadSource() {
    if(source===undefined || !preview) return;
    const url=URL.createObjectURL(new Blob([source],{type:"text/plain"}));
    const link=document.createElement("a");link.href=url;link.download="architecture."+(preview.format==="drawio"?"drawio":"mmd");link.click();
    setTimeout(()=>URL.revokeObjectURL(url),1000);
  }
  function apply() {
    if(!preview) return;
    void perform(async()=>{
      await request(path+"/article","PUT",{title,body:preview.article,revision});
      dialog.current?.close();
      await Promise.all([["run",id],["runs"],["article-versions",id],["publications"]].map(queryKey=>client.invalidateQueries({queryKey})));
    });
  }
  return <><Button variant="outline" onClick={()=>dialog.current?.showModal()}>Architecture Diagram Studio</Button>
    <dialog ref={dialog} className="modal improvement-modal" onClose={()=>{reset();setEditorKey("");}}>
      <div className="modal-header"><h2>Architecture Diagram Studio</h2><Button variant="outline" disabled={busy} onClick={()=>dialog.current?.close()}>Close</Button></div>
      <fieldset disabled={busy}><label>Diagram<select value={target} onChange={e=>{setTarget(e.target.value);reset();}}>
        <option value="">Insert new diagram</option>{diagrams.map(d=><option key={d.id} value={d.id}>{d.diagram_title}</option>)}</select></label>
      <label>Format<select value={format} onChange={e=>{setFormat(e.target.value);reset();}}><option value="auto">Auto select</option><option value="mermaid">Mermaid</option><option value="drawio">Draw.io</option></select></label>
      <label>Diagram type<select value={diagramType} onChange={e=>setDiagramType(e.target.value)}><option value="">Infer from article</option>
        {diagramTypes.map(type=><option key={type}>{type}</option>)}</select></label>
      <label>Diagram instructions<textarea value={instruction} maxLength={2000} onChange={e=>setInstruction(e.target.value)}/></label>
      <div className="article-actions"><Button onClick={()=>generate("generate")}>{preview?"Regenerate":"Generate diagram"}</Button>
      {target&&<Button variant="outline" onClick={()=>generate("convert")}>Preview existing diagram</Button>}
      {(target||preview)&&<Button variant="outline" onClick={()=>generate("layout")}>Improve layout</Button>}</div>
      {preview&&<><ArticleMarkdown content={'!['+preview.asset.alt_text+']('+preview.asset.rendered_image_url+')'} diagrams={[preview.asset]}/>
      {sourceEnabled&&<details><summary>Edit or download source</summary>
      {source===undefined?<><label>Editor key<input type="password" autoComplete="off" value={editorKey} onChange={e=>setEditorKey(e.target.value)}/></label><Button onClick={unlock}>Unlock source</Button></>:
      <><label>{preview.format==="drawio"?"Draw.io XML":"Mermaid flowchart"}<textarea value={source} rows={7} onChange={e=>setSource(e.target.value)}/></label>
      {preview.format==="drawio"&&<Button variant="outline" disabled={source!==savedSource} onClick={()=>setEmbedded(true)}>Open Draw.io editor</Button>}
      {embedded&&<iframe title="Draw.io visual editor" ref={frame} style={{width:"100%",height:"65vh"}} src={embedOrigin+"/?embed=1&proto=json&spin=1&libraries=0"} sandbox="allow-scripts allow-same-origin allow-forms"/>}
      <Button onClick={()=>generate("edit")}>Preview source edits</Button> <Button variant="outline" onClick={downloadSource}>Download source</Button></>}</details>}
      <Button disabled={source!==savedSource && source!==undefined} onClick={apply}>{target?"Replace existing diagram":"Insert into article"}</Button></>}
      </fieldset>{busy&&<p role="status">Processing diagram…</p>}{error&&<p role="alert">{error}</p>}
    </dialog></>;
}
