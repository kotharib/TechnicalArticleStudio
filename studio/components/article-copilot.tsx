"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useRef, useState, type FormEvent } from "react";
import { ArticleMarkdown, type RenderedDiagram } from "@/components/article-markdown";
import { ImprovementTracker, request, type ImprovementProgress } from "@/components/article-tools";
import { Button } from "@/components/ui/button";
import type { VisualAsset } from "@/components/visual-assets";

type Target = {id:string;label:string};
type Targets = {revision:number;sections:Target[];paragraphs:Target[]};
type VersionNote = {kind:string;at:string;instruction?:string;scope?:string;restored_from?:number};
type VersionHeader = {revision:number;title:string;note:VersionNote};
type EditSpan = {before_line:number;after_line:number;before:string[];after:string[]};
type Version = VersionHeader & {article:string;changes?:EditSpan[]};
type VersionList = {versions:VersionHeader[];has_more:boolean;current:number};
type Proposal = {
  status:"idle"|"running"|"ready"|"failed"|"no_changes"|"rejected"; instruction?:string; target_label?:string;
  progress?:ImprovementProgress; article?:string; attempt?:string; revision?:number;
  changed_blocks?:number; rejected_blocks?:number; integrity_checked?:boolean;
  notice?:string;
  diagrams?:RenderedDiagram[];media_assets?:VisualAsset[];
  channel_copy?:{title:string;body:string};
};
const versionLabel = (revision:number)=>"Version "+(revision+1);
const quickActions = [
  ["Improve Article","Improve this article's flow, readability, and practical value."],
  ["Make More Beginner Friendly","Make this beginner friendly and explain unfamiliar terms."],
  ["Add Stories","Add an original, clearly hypothetical story with a challenge and resolution."],
  ["Add Humour","Add occasional light, professional technology humour."],
  ["Improve Visuals","Add more branded visuals to support this article."],
  ["Create Executive Summary","Add an executive summary near the top."],
  ["Generate Practical Lab","Create a beginner practical lab with downloadable project files."],
  ["Optimize for LinkedIn","Prepare a LinkedIn version of this article."],
  ["Improve Formatting","Improve formatting with bullets, selective bold, and helpful callouts."],
  ["Simplify Technical Language","Simplify the technical language and reduce jargon."],
] as const;

export function ArticleCopilot({id,revision,diagrams,media}:{id:string;revision:number;diagrams:RenderedDiagram[];media:VisualAsset[]}) {
  const dialog=useRef<HTMLDialogElement>(null);
  const [open,setOpen]=useState(false);
  const [scope,setScope]=useState<"article"|"section"|"paragraph">("article");
  const [selected,setSelected]=useState("");
  const [instruction,setInstruction]=useState("");
  const [copyStatus,setCopyStatus]=useState("");
  const [saved,setSaved]=useState(false);
  const [refreshError,setRefreshError]=useState("");
  const client=useQueryClient();
  const path="jobs/"+id;
  const activeKey=["article-improvement",id,revision];
  const targets=useQuery({queryKey:["copilot-targets",id,revision],queryFn:()=>request<Targets>(path+"/copilot-targets"),enabled:open});
  const history=useQuery({queryKey:["article-versions",id,revision,0],queryFn:()=>request<VersionList>(path+"/versions"),enabled:open});
  const result=useQuery({queryKey:activeKey,queryFn:()=>request<Proposal>(path+"/improve"),enabled:open,
    refetchInterval:query=>query.state.data?.status==="running"?1500:false});
  const start=useMutation({
    mutationFn:(target:string)=>request<Proposal>(path+"/improve","POST",{instruction:instruction.trim(),target,revision}),
    onSuccess:proposal=>{client.setQueryData(activeKey,proposal);client.invalidateQueries({queryKey:activeKey});},
  });
  const apply=useMutation({
    mutationFn:(attempt:string)=>request(path+"/improve","PUT",{attempt,revision}),
    onSuccess:async()=>{setSaved(true);await refreshSaved();},
  });
  async function refreshSaved() {
    setRefreshError("");
    try {
      await client.invalidateQueries({queryKey:["run",id]},{throwOnError:true});
      await Promise.all([client.invalidateQueries({queryKey:["runs"]}),client.invalidateQueries({queryKey:["publications"]}),
        client.invalidateQueries({queryKey:["article-versions",id]})]);
      dialog.current?.close();client.removeQueries({queryKey:activeKey});
    } catch {setRefreshError("Revision saved, but the article could not be refreshed. Retry loading the saved article.");}
  }
  const choices=scope==="section" ? targets.data?.sections : targets.data?.paragraphs;
  const target=scope==="article"?"article":selected;
  const current=result.data;
  const copilot=current?.instruction?current:undefined;
  const running=current?.status==="running";
  const previous=history.data?.versions.filter(version=>version.note.kind==="copilot").slice(0,3).reverse()??[];
  const error=start.error??apply.error??targets.error??result.error;
  function submit(event:FormEvent<HTMLFormElement>) {
    event.preventDefault();
    start.mutate(target);
  }
  return <>
    <Button variant="outline" aria-expanded={open} onClick={()=>{setOpen(true);dialog.current?.showModal();}}>Article Copilot</Button>
    <dialog ref={dialog} className="modal improvement-modal copilot-modal" aria-labelledby="article-copilot-title"
      onClose={()=>{setOpen(false);setCopyStatus("");start.reset();apply.reset();}}>
      <div className="modal-header">
        <h2 id="article-copilot-title">Article Copilot</h2>
        <Button variant="outline" type="button" onClick={()=>dialog.current?.close()}>Close</Button>
      </div>
      <form className="form improvement-form" onSubmit={submit}>
        <details className="copilot-history">
          <summary>Quick actions</summary>
          <div className="copilot-quick-actions">{quickActions.map(([label,prompt])=>
            <Button variant="outline" type="button" key={label} onClick={()=>{setInstruction(prompt);setCopyStatus("");
              if(label==="Create Executive Summary"||label==="Optimize for LinkedIn")setScope("article");
            }}>{label}</Button>)}</div>
        </details>
        {!!previous.length&&<details className="copilot-history">
          <summary>Recent applied requests</summary>
          <ul className="series">{previous.map(version=><li key={version.revision}>{version.note.instruction} <small>· {version.note.scope}</small></li>)}</ul>
        </details>}
        <div className="form-grid">
          <label>Edit scope<select value={scope} onChange={event=>{setScope(event.target.value as typeof scope);setSelected("");}}>
            <option value="article">Whole article</option><option value="section">Single section</option>
            <option value="paragraph">Selected paragraph</option>
          </select></label>
          {scope!=="article"&&<label>{scope==="section"?"Section":"Paragraph"}<select required value={selected}
            onChange={event=>setSelected(event.target.value)}>
            <option value="">Choose {scope==="section"?"a section":"a paragraph"}</option>
            {choices?.map(choice=><option key={choice.id} value={choice.id}>{choice.label}</option>)}
          </select></label>}
        </div>
        <label>Editing instruction<textarea value={instruction} maxLength={1500} rows={3} required
          onChange={event=>setInstruction(event.target.value)}
          placeholder="Make this easier to scan and add a short example."/></label>
        <div className="actions">
          <Button disabled={saved||!instruction.trim()||!target||running||start.isPending||apply.isPending||targets.isPending||
            result.isPending||targets.data?.revision!==revision}>Generate preview</Button>
        </div>
        {error&&<p className="error" role="alert">{error.message}</p>}
        {refreshError&&<div role="alert"><p>{refreshError}</p><Button type="button" onClick={()=>void refreshSaved()}>Reload saved article</Button></div>}
        {running&&!copilot&&<p role="status">A preset improvement is already running for this article.</p>}
        {copilot?.instruction&&<div className="copilot-request">
          <strong>{copilot.target_label}</strong><p>{copilot.instruction}</p>
        </div>}
        {copilot?.progress&&copilot.status!=="failed"&&<ImprovementTracker progress={copilot.progress}
          running={copilot.status==="running"} label="Copilot edit"/>}
        {copilot?.status==="failed"&&<p className="error" role="alert">Copilot couldn’t complete this request. Try a narrower target or a more specific instruction.</p>}
        {copilot?.status==="no_changes"&&<p role="status">NO_CHANGES: {copilot.notice||"No safe, meaningful edits were produced."}</p>}
        {copilot?.status==="ready"&&<>
          {copilot.notice&&<p role="status" className="muted">{copilot.notice}</p>}
          {copilot.rejected_blocks? <p className="muted">{copilot.rejected_blocks} proposed change{copilot.rejected_blocks===1?"":"s"} omitted after checking facts and citations.</p>:null}
          {copilot.channel_copy&&<section aria-label="LinkedIn copy">
            <h3>LinkedIn draft</h3><strong>{copilot.channel_copy.title}</strong>
            <div className="markdown improvement-preview"><ArticleMarkdown content={copilot.channel_copy.body}/></div>
            <div className="publishing-actions"><Button type="button" variant="outline" onClick={async()=>{
              try {await navigator.clipboard.writeText(copilot.channel_copy!.body);setCopyStatus("LinkedIn draft copied.");}
              catch {setCopyStatus("Clipboard unavailable. You can select the draft text to copy it.");}
            }}>Copy LinkedIn draft</Button><span role="status">{copyStatus}</span></div>
          </section>}
          {copilot.changed_blocks&&copilot.article&&copilot.integrity_checked&&copilot.attempt ? <section aria-label="Copilot proposal">
            <h3>Proposed revision</h3>
            <p className="muted">{copilot.changed_blocks} changed text {copilot.changed_blocks===1?"block":"blocks"}. Applying creates a new version and clears editorial approval.</p>
            <div className="markdown improvement-preview"><ArticleMarkdown content={copilot.article} diagrams={copilot.diagrams??diagrams} media={[...media,...(copilot.media_assets??[])]}/></div>
            <div className="actions"><Button type="button" disabled={saved||apply.isPending||copilot.revision!==revision}
              onClick={()=>apply.mutate(copilot.attempt!)}>Apply Copilot revision</Button></div>
          </section>:!copilot.channel_copy&&!copilot.notice&&<p className="muted">Copilot found no edits it could apply while preserving facts and citations.</p>}
        </>}
      </form>
    </dialog>
  </>;
}

function ChangePreview({before,after}:{before:number;after:Version}) {
  if(!after.changes?.length) return <p className="muted">These versions have identical article text.</p>;
  return <div className="form">{after.changes.map((span,index)=><div className="copilot-comparison" key={index}>
    <section aria-label={versionLabel(before)}><h3>{versionLabel(before)} · Line {span.before_line}</h3>
      <pre><del>{span.before.join("\n")||"(No text in this range)"}</del></pre></section>
    <section aria-label={versionLabel(after.revision)}><h3>{versionLabel(after.revision)} · Line {span.after_line}</h3>
      <pre><ins>{span.after.join("\n")||"(No text in this range)"}</ins></pre></section>
  </div>)}</div>;
}

export function ArticleVersions({id,revision,archived}:{id:string;revision:number;archived:boolean}) {
  const dialog=useRef<HTMLDialogElement>(null);
  const client=useQueryClient();
  const [open,setOpen]=useState(false);
  const [page,setPage]=useState(0);
  const [first,setFirst]=useState<number>();
  const [second,setSecond]=useState<number>();
  const [confirmation,setConfirmation]=useState<number>();
  const [viewed,setViewed]=useState<number>();
  const [showAudit,setShowAudit]=useState(false);
  const [auditPage,setAuditPage]=useState(0);
  const path="jobs/"+id+"/versions";
  const history=useQuery({queryKey:["article-versions",id,revision,page],
    queryFn:()=>request<VersionList>(path+"?offset="+25*page),enabled:open});
  const rows=history.data?.versions??[];
  const left=first??rows.find(version=>version.revision!==revision)?.revision??revision;
  const right=second??revision;
  const comparison=useQuery({queryKey:["article-version-comparison",id,left,right],
    queryFn:()=>request<Version>(path+"/"+right+"?compare_to="+left),enabled:open&&rows.length>0&&left!==right});
  const snapshot=useQuery({queryKey:["article-version",id,viewed],
    queryFn:()=>request<Version>(path+"/"+viewed),enabled:open&&viewed!==undefined});
  const audit=useQuery({queryKey:["article-audit",id,revision,auditPage],
    queryFn:()=>request<{events:{event:string;created_at:string}[];has_more:boolean}>("jobs/"+id+"/audit?offset="+50*auditPage),
    enabled:open&&showAudit});
  const restore=useMutation({
    mutationFn:(version:number)=>request(path+"/"+version,"PUT",{revision}),
    onSuccess:()=>{
      dialog.current?.close();
      client.invalidateQueries({queryKey:["run",id]});
      client.invalidateQueries({queryKey:["runs"]});
      client.invalidateQueries({queryKey:["publications"]});
      client.invalidateQueries({queryKey:["article-versions",id]});
    },
  });
  const historyChoices=Array.from(new Set([revision,...rows.map(row=>row.revision),left,right]));
  const since=rows.find(row=>row.revision<revision)?.revision;
  const error=history.error??comparison.error??snapshot.error??restore.error;
  return <>
    <Button variant="outline" aria-expanded={open} onClick={()=>{setOpen(true);dialog.current?.showModal();}}>Version history</Button>
    <dialog ref={dialog} className="modal improvement-modal copilot-modal" aria-labelledby="article-versions-title"
      onClose={()=>{setOpen(false);setPage(0);setFirst(undefined);setSecond(undefined);setConfirmation(undefined);setViewed(undefined);setShowAudit(false);setAuditPage(0);restore.reset();}}>
      <div className="modal-header"><h2 id="article-versions-title">Version history</h2>
        <Button type="button" variant="outline" onClick={()=>dialog.current?.close()}>Close</Button>
      </div>
      <div className="form improvement-form">
        {error&&<p className="error" role="alert">{error.message}</p>}
        <ul className="copilot-version-list">{rows.map(row=><li key={row.revision}>
          <div><strong>{versionLabel(row.revision)}{row.revision===revision?" · Current":""}</strong>
            <p className="muted">{row.note.instruction??(row.note.restored_from!==undefined?"Restored "+versionLabel(row.note.restored_from):
              row.note.kind==="manual"?"Manual edit":row.note.kind==="improvement"?"Article improvement":row.title)} · {new Date(row.note.at).toLocaleString()}</p></div>
          <div className="publishing-actions">
            <Button variant="outline" type="button" onClick={()=>setViewed(row.revision)}>View version</Button>
            {!archived&&row.revision<revision&&<Button variant="outline" type="button" onClick={()=>setConfirmation(row.revision)}>Restore version</Button>}
          </div>
        </li>)}</ul>
        {snapshot.data&&<section aria-label={versionLabel(snapshot.data.revision)+" text"}>
          <div className="publishing-actions"><h3>{versionLabel(snapshot.data.revision)}</h3>
            <Button variant="outline" onClick={()=>setViewed(undefined)}>Close version</Button>
          </div>
          <div className="markdown improvement-preview"><ArticleMarkdown content={snapshot.data.article}/></div>
        </section>}
        {(page>0||history.data?.has_more)&&<div className="publishing-actions">
          <Button variant="outline" disabled={!page} onClick={()=>setPage(page-1)}>Newer versions</Button>
          <Button variant="outline" disabled={!history.data?.has_more} onClick={()=>setPage(page+1)}>Older versions</Button>
        </div>}
        {page===0&&!archived&&since!==undefined&&
          <div className="actions"><Button variant="outline" onClick={()=>setConfirmation(since)}>Roll back last change</Button></div>}
        {confirmation!==undefined&&<div role="alert" className="copilot-request">
          <p>Restore {versionLabel(confirmation)} as a new version? The current text will stay in version history.</p>
          <div className="actions"><Button variant="outline" onClick={()=>setConfirmation(undefined)}>Cancel</Button>
            <Button disabled={restore.isPending} onClick={()=>restore.mutate(confirmation)}>Confirm restore</Button></div>
        </div>}
        {historyChoices.length>1&&<>
          <div className="form-grid">
            <label>Compare from<select value={left} onChange={event=>setFirst(Number(event.target.value))}>
              {historyChoices.map(number=><option key={number} value={number}>{versionLabel(number)}</option>)}
            </select></label>
            <label>Compare to<select value={right} onChange={event=>setSecond(Number(event.target.value))}>
              {historyChoices.map(number=><option key={number} value={number}>{versionLabel(number)}</option>)}
            </select></label>
          </div>
          {comparison.data&&<ChangePreview before={left} after={comparison.data}/>}
          {left===right&&<p className="muted">Choose two different versions to compare.</p>}
        </>}
        <details onToggle={event=>setShowAudit(event.currentTarget.open)}>
          <summary>Audit history</summary>
          {audit.error&&<p className="error" role="alert">{audit.error.message}</p>}
          {audit.data&&<ul className="copilot-version-list">{audit.data.events.map((event,index)=><li key={index}>
            <span>{event.event.replaceAll("_"," ")}</span><time dateTime={event.created_at}>{new Date(event.created_at).toLocaleString()}</time>
          </li>)}</ul>}
          {(auditPage>0||audit.data?.has_more)&&<div className="publishing-actions">
            <Button variant="outline" disabled={!auditPage} onClick={()=>setAuditPage(auditPage-1)}>Newer activity</Button>
            <Button variant="outline" disabled={!audit.data?.has_more} onClick={()=>setAuditPage(auditPage+1)}>Older activity</Button>
          </div>}
        </details>
      </div>
    </dialog>
  </>;
}

type OutlineSection = {id:string;title:string;summary:string};

export function ArticleOutline({id,revision,archived}:{id:string;revision:number;archived:boolean}) {
  const dialog=useRef<HTMLDialogElement>(null);
  const [open,setOpen]=useState(false);
  const [draft,setDraft]=useState<OutlineSection[]>();
  const [dragged,setDragged]=useState<string>();
  const [expanded,setExpanded]=useState(false);
  const [detailCycle,setDetailCycle]=useState(0);
  const client=useQueryClient();
  const path="jobs/"+id+"/outline";
  const query=useQuery({queryKey:["article-outline",id,revision],queryFn:()=>request<{revision:number;sections:OutlineSection[]}>(path),enabled:open});
  const sections=draft??query.data?.sections??[];
  const save=useMutation({
    mutationFn:()=>request(path,"PUT",{revision,order:sections.map(section=>section.id)}),
    onSuccess:()=>{
      dialog.current?.close();
      client.invalidateQueries({queryKey:["run",id]});
      client.invalidateQueries({queryKey:["runs"]});
      client.invalidateQueries({queryKey:["publications"]});
      client.invalidateQueries({queryKey:["article-versions",id]});
    },
  });
  const editable=!archived&&!save.isPending&&query.data?.revision===revision;
  const changed=sections.some((section,index)=>section.id!==query.data?.sections[index]?.id);
  function move(from:number,to:number) {
    if (!editable||from===to||from<0||to<0||to>=sections.length) return;
    const next=[...sections];
    const [section]=next.splice(from,1);
    next.splice(to,0,section);
    setDraft(next);
  }
  return <>
    <Button variant="outline" aria-expanded={open} onClick={()=>{setOpen(true);dialog.current?.showModal();}}>Article outline</Button>
    <dialog ref={dialog} className="modal improvement-modal copilot-modal" aria-labelledby="article-outline-title"
      onClose={()=>{setOpen(false);setDraft(undefined);setDragged(undefined);setExpanded(false);save.reset();}}>
      <div className="modal-header"><h2 id="article-outline-title">Article outline</h2>
        <Button variant="outline" onClick={()=>dialog.current?.close()}>Close</Button>
      </div>
      <div className="form improvement-form">
        {query.error&&<p className="error" role="alert">{query.error.message}</p>}
        {save.error&&<p className="error" role="alert">{save.error.message}</p>}
        {!!sections.length&&<div className="publishing-actions">
          <Button variant="outline" onClick={()=>{setExpanded(true);setDetailCycle(detailCycle+1);}}>Expand all</Button>
          <Button variant="outline" onClick={()=>{setExpanded(false);setDetailCycle(detailCycle+1);}}>Collapse all</Button>
        </div>}
        <ol className="copilot-version-list">{sections.map((section,index)=><li key={section.id}
          draggable={editable} onDragStart={event=>{setDragged(section.id);event.dataTransfer.setData("text/plain",section.id);}}
          onDragEnd={()=>setDragged(undefined)} onDragOver={event=>{if (editable&&dragged) event.preventDefault();}}
          onDrop={event=>{if (!editable||!dragged) return;event.preventDefault();move(sections.findIndex(item=>item.id===dragged),index);setDragged(undefined);}}>
          <details key={detailCycle} open={expanded}>
            <summary>{index+1}. {section.title}</summary>
            <p className="muted">{section.summary||"No section text."}</p>
          </details>
          {!archived&&<div className="publishing-actions">
            <Button variant="outline" aria-label={"Move up "+section.title} disabled={!editable||index===0} onClick={()=>move(index,index-1)}>Move up</Button>
            <Button variant="outline" aria-label={"Move down "+section.title} disabled={!editable||index===sections.length-1} onClick={()=>move(index,index+1)}>Move down</Button>
          </div>}
        </li>)}</ol>
        {!query.isLoading&&!query.error&&!sections.length&&<p className="muted">Add section headings to use the outline.</p>}
        {!archived&&<div className="actions"><Button disabled={!editable||!changed} onClick={()=>save.mutate()}>Save order</Button></div>}
      </div>
    </dialog>
  </>;
}
