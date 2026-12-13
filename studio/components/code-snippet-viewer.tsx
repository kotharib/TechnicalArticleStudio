"use client";

import {useMemo, useState} from "react";
import hljs from "highlight.js";

export function CodeSnippetViewer({code, language="", filename=""}:{code:string;language?:string;filename?:string}) {
  const [expanded,setExpanded]=useState(true);
  const [numbers,setNumbers]=useState(false);
  const [status,setStatus]=useState("");
  const highlighted=useMemo(()=>language&&hljs.getLanguage(language)
    ? hljs.highlight(code,{language,ignoreIllegals:true}).value : null,[code,language]);
  async function copy() {
    try {await navigator.clipboard.writeText(code);setStatus("Copied!");}
    catch {setStatus("Clipboard unavailable. Select the code and copy it manually.");}
  }
  function download() {
    const url=URL.createObjectURL(new Blob([code],{type:"text/plain;charset=utf-8"}));
    const link=document.createElement("a");
    link.href=url;
    link.download=filename.replace(/[^\w.-]/g,"_")||"snippet.txt";
    link.click();
    setTimeout(()=>URL.revokeObjectURL(url),1000);
  }
  return <section className="code-snippet" aria-label={filename||"Code example"}>
    <div className="code-toolbar"><strong>{filename||language||"Code"}</strong>
      {filename&&<span>{language}</span>}
      <button type="button" onClick={copy}>Copy</button>
      <button type="button" onClick={download}>Download code</button>
      <button type="button" aria-pressed={numbers} onClick={()=>setNumbers(!numbers)}>Line numbers</button>
      <button type="button" aria-expanded={expanded} onClick={()=>setExpanded(!expanded)}>{expanded?"Collapse":"Expand"}</button>
    </div>
    <span role="status">{status}</span>
    {expanded&&<div className="code-body">{numbers&&<pre className="code-lines" aria-hidden="true">{code.split("\n").map((_,index)=>index+1).join("\n")}</pre>}
      <pre tabIndex={0}>{highlighted===null?<code>{code}</code>:<code dangerouslySetInnerHTML={{__html:highlighted}}/>}</pre></div>}
  </section>;
}
