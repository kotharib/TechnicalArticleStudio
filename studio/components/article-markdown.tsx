"use client";

import { useRef, useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import type { ElementContent, Root } from "hast";
import { Button } from "@/components/ui/button";
import { ArticleVisual, type VisualAsset } from "@/components/visual-assets";
import {CodeSnippetViewer} from "@/components/code-snippet-viewer";

export type RenderedDiagram={id:string;diagram_type:string;diagram_title:string;rendered_image_url:string;fallback_image_url:string;alt_text:string};
const pattern=/^\/api\/studio\/diagrams\/([0-9a-f-]{36})\/(svg|png)$/;

function textContent(node: ElementContent):string {
  if (node.type==="text") return node.value;
  return node.type==="element" ? node.children.map(textContent).join("") : "";
}

function articleHeadingIds() {
  return (tree:Root) => {
    const used=new Map<string,number>();
    for (const node of tree.children) {
      if (node.type!=="element" || node.tagName!=="h2") continue;
      const slug=node.children.map(textContent).join("").toLowerCase().replace(/[^\p{L}\p{N}_ -]/gu,"").replaceAll(" ","-");
      if (!slug) continue;
      const count=used.get(slug) ?? 0;
      used.set(slug,count+1);
      node.properties.id=count ? slug+"-"+count : slug;
    }
  };
}

function DiagramViewer({imageUrl,alt,diagram,editor}:{imageUrl:string;alt:string;diagram?:RenderedDiagram;editor:boolean}) {
  const figure=useRef<HTMLSpanElement>(null);
  const [zoom,setZoom]=useState(false);
  const [fallback,setFallback]=useState(false), [failed,setFailed]=useState(false), [open,setOpen]=useState(false);
  const [key,setKey]=useState(""), [source,setSource]=useState<string>(), [error,setError]=useState(""), [loading,setLoading]=useState(false);
  const id=pattern.exec(imageUrl)?.[1];
  async function showSource() {
    setLoading(true);setError("");
    try {
      const response=await fetch(`/api/studio/diagrams/${id}/source`,{headers:{"X-Studio-Editor-Key":key},cache:"no-store"});
      if (!response.ok) throw new Error(response.status===403?"Editor access required.":"Diagram source unavailable.");
      setSource(await response.text());
    } catch (err) {setError(err instanceof Error?err.message:"Diagram source unavailable.");}
    finally {setLoading(false);setKey("");}
  }
  return <span ref={figure} className={"diagram-viewer"+(zoom?" diagram-zoom":"")} role="figure" aria-label={diagram?.diagram_title??"Architecture diagram"}>
    <strong className="diagram-caption">{diagram?.diagram_title??"Architecture diagram"}</strong>
    <span className="diagram-controls">
      <button type="button" aria-pressed={zoom} onClick={()=>setZoom(!zoom)}>{zoom?"Fit diagram":"Zoom"}</button>
      <button type="button" onClick={async()=>{try{await figure.current?.requestFullscreen();}catch{setZoom(true);}}}>Fullscreen</button>
      <a href={imageUrl} download="diagram.svg">Download SVG</a>
      <a href={diagram?.fallback_image_url??`/api/studio/diagrams/${id}/png`} download="diagram.png">Download PNG</a>
    </span>
    {failed ? <span className="diagram-unavailable">Diagram temporarily unavailable</span> :
      <img src={fallback?(diagram?.fallback_image_url??`/api/studio/diagrams/${id}/png`):imageUrl} alt={diagram?.alt_text??alt} loading="lazy" onError={()=>{if(fallback||imageUrl.endsWith("/png"))setFailed(true);else setFallback(true);}}/>}
    {editor&&<span className="diagram-editor">
      <Button type="button" variant="outline" aria-expanded={open} onClick={()=>{setOpen(!open);setSource(undefined);setKey("");setError("");}}>{open?"Hide source":"View Source"}</Button>
      {open&&source===undefined&&<span className="diagram-unlock"><label>Editor key<input type="password" value={key} onChange={event=>setKey(event.target.value)} autoComplete="off" onKeyDown={event=>{if(event.key==="Enter"&&key&&!loading){event.preventDefault();void showSource();}}}/></label><Button type="button" disabled={!key||loading} onClick={showSource}>{loading?"Checking...":"Unlock source"}</Button></span>}
      {error&&<span className="error" role="alert">{error}</span>}
      {open&&source!==undefined&&<code className="diagram-source">{source}</code>}
    </span>}
  </span>;
}

export function ArticleMarkdown({content,diagrams=[],media=[],editor=false}:{content:string;diagrams?:RenderedDiagram[];media?:VisualAsset[];editor?:boolean}) {
  return <ReactMarkdown remarkPlugins={[remarkGfm]} rehypePlugins={[articleHeadingIds]} components={{pre:({node,children})=>{
    const code=node?.children.find(child=>child.type==="element"&&child.tagName==="code");
    if(!code||code.type!=="element")return <pre>{children}</pre>;
    const classes=Array.isArray(code.properties.className)?code.properties.className: [];
    const language=String(classes.find(value=>String(value).startsWith("language-"))??"").replace(/^language-/,"");
    if(/^(mermaid|plantuml|puml|excalidraw|drawio|mxgraph|diagram-json)$/i.test(language)||/<(?:mxfile|mxGraphModel)\b/i.test(textContent(code)))return <p>Diagram temporarily unavailable</p>;
    const meta=(code.data as {meta?:string}|undefined)?.meta??"";
    const filename=/filename=["']?([^"'\s]+)/.exec(meta)?.[1]??"";
    return <CodeSnippetViewer code={textContent(code).replace(/\n$/,"")} language={language} filename={filename}/>;
  },blockquote:({node,children})=>{
    const paragraph = node?.children.find(child=>child.type==="element"&&child.tagName==="p");
    const label = paragraph?.type==="element" ? paragraph.children[0] : undefined;
    const cue = label?.type==="element"&&label.tagName==="strong" ?
      /^(What|Why|Note|Warning|Summary|Example|Key insight|Key takeaways?):$/i.exec(textContent(label))?.[1].toLowerCase() : undefined;
    return cue ? <aside className="reader-callout" data-cue={cue} aria-label={cue}>{children}</aside> : <blockquote>{children}</blockquote>;
  },img:({src,alt})=>{
    if (typeof src!=="string") return null;
    const visual=media.find(asset=>asset.image_url===src);
    if (visual) return <ArticleVisual key={src} asset={visual}/>;
    if (!pattern.test(src)) return <img src={src} alt={alt??""} loading="lazy"/>;
    return <DiagramViewer key={src} imageUrl={src} alt={alt??""} diagram={diagrams.find(item=>item.rendered_image_url===src||item.fallback_image_url===src)} editor={editor}/>;
  }}}>{content}</ReactMarkdown>;
}
