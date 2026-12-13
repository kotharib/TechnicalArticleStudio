"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState, type FormEvent, type ReactNode } from "react";
import { Button } from "@/components/ui/button";
import { ArticleMarkdown, type RenderedDiagram } from "@/components/article-markdown";
import type { VisualAsset } from "@/components/visual-assets";

export type AuthorProfile = {
  tone:string; writing_mode:string; audience:string; storytelling_level:string; humour_level:string;
  technical_depth:string; analogy_density:string; learning_mode:boolean;
};
export type EditorialSettings = {
  writing_modes:string[]; audiences:string[]; author_profile:AuthorProfile; feature_flags?:Record<string,boolean>;
};
type ArticleItem = {id:string;stage:string;article_status?:string;input:{topic:string}};
type ArticleAction = "archive"|"trash"|"restore"|"purge"|"clone";
const levels = ["Low","Medium","High"];

export async function request<T>(path:string, method="GET", data?:unknown):Promise<T> {
  const response = await fetch("/api/studio/"+path, {method,headers:{"Content-Type":"application/json"},
    body:data===undefined?undefined:JSON.stringify(data)});
  const result = await response.json();
  if (!response.ok) throw new Error(typeof result.detail==="string"?result.detail:result.detail?.[0]?.msg??"Request failed.");
  return result;
}

function SelectField({name,label,options,value}:{name:string;label:string;options:string[];value:string}) {
  return <label>{label}<select name={name} defaultValue={value}>{options.map(option=><option key={option}>{option}</option>)}</select></label>;
}

export function WritingFields({settings,profile=false}:{settings:EditorialSettings;profile?:boolean}) {
  const defaults=settings.author_profile;
  const enforced=settings.feature_flags?.world_class_content;
  return <fieldset>
    <legend>{profile?"Author profile":"Article settings"}</legend>
    {profile&&<label>Tone<input name="tone" maxLength={120} defaultValue={defaults.tone}/></label>}
    <div className="form-grid">
      <SelectField name="writing_mode" label="Writing style" options={settings.writing_modes} value={defaults.writing_mode}/>
      <SelectField name="audience" label="Audience" options={settings.audiences} value={defaults.audience}/>
      <SelectField name="storytelling_level" label="Storytelling level" options={levels} value={defaults.storytelling_level}/>
      <SelectField name="humour_level" label="Humour level" options={["Off","Light"]} value={defaults.humour_level}/>
      <SelectField name="technical_depth" label="Technical depth" options={levels} value={defaults.technical_depth}/>
      <SelectField name="analogy_density" label="Analogy density" options={levels} value={defaults.analogy_density}/>
    </div>
    <div className="checks">
      <label><input type="checkbox" name="learning_mode" defaultChecked={defaults.learning_mode}/>Learning Mode</label>
      {!profile&&<label><input type="checkbox" name="world_class_mode" defaultChecked={enforced} disabled={enforced}/>World Class Mode</label>}
    </div>
    {!profile&&enforced&&<p className="muted">World Class Mode is enabled in Administration.</p>}
  </fieldset>;
}

export function writingValues(form:FormData) {
  return {
    writing_mode:form.get("writing_mode"), audience:form.get("audience"),
    storytelling_level:form.get("storytelling_level"), humour_level:form.get("humour_level"),
    technical_depth:form.get("technical_depth"), analogy_density:form.get("analogy_density"),
    learning_mode:form.has("learning_mode"),
  };
}

export function AuthorProfileForm({settings}:{settings:EditorialSettings}) {
  const client=useQueryClient();
  const save=useMutation({mutationFn:(data:unknown)=>request("author-profile","PUT",data),
    onSuccess:()=>client.invalidateQueries({queryKey:["settings"]})});
  return <form className="form" onSubmit={event=>{
    event.preventDefault();
    const form=new FormData(event.currentTarget);
    save.mutate({tone:form.get("tone"),...writingValues(form)});
  }}>
    <WritingFields settings={settings} profile/>
    {save.error&&<p role="alert" className="error">{save.error.message}</p>}
    {save.isSuccess&&<p role="status">Author profile saved.</p>}
    <div className="actions"><Button disabled={save.isPending}>Save author profile</Button></div>
  </form>;
}

export function ArticleLibrary({canWrite,onOpen}:{canWrite:boolean;onOpen:(id:string)=>void}) {
  const [view,setView]=useState<"active"|"archived"|"deleted">("active");
  const [page,setPage]=useState(0);
  const [confirmation,setConfirmation]=useState<ArticleItem|null>(null);
  const client=useQueryClient();
  const articles=useQuery({queryKey:["runs","library",view,page],
    queryFn:()=>request<ArticleItem[]>(`jobs?view=${view}&offset=${page*25}&limit=26`)});
  const action=useMutation({
    mutationFn:({id,operation,confirmed}:{id:string;operation:ArticleAction;confirmed?:boolean})=>
      request<{id:string}>(`jobs/${id}/lifecycle`,"POST",{action:operation,confirmed}),
    onSuccess:({id},{operation})=>{
      setConfirmation(null);
      client.invalidateQueries({queryKey:["runs"]});
      client.invalidateQueries({queryKey:["run"]});
      client.invalidateQueries({queryKey:["publications"]});
      if (operation==="clone") onOpen(id);
    },
  });
  const labels={active:"Active articles",archived:"Archive",deleted:"Recycle Bin"};
  return <section className="panel">
    <div className="publishing-actions" aria-label="Article collections">
      {(Object.keys(labels) as (keyof typeof labels)[]).map(key=>
        <Button key={key} variant={key===view?"default":"outline"} onClick={()=>{setView(key);setPage(0);setConfirmation(null);action.reset();}}>{labels[key]}</Button>)}
    </div>
    {articles.error&&<p className="error" role="alert">{articles.error.message}</p>}
    {action.error&&<p className="error" role="alert">{action.error.message}</p>}
    {articles.isPending?<p className="muted">Loading articles…</p>:articles.data?.length?
      <div className="source-list">{articles.data.slice(0,25).map(item=><div className="source" key={item.id}>
        <div><strong>{item.input.topic}</strong><p className="muted">{item.article_status??"draft"}</p></div>
        <div className="publishing-actions">
          {view!=="deleted"&&<Button variant="outline" onClick={()=>onOpen(item.id)}>Open</Button>}
          {canWrite&&["ready","failed","resumable"].includes(item.stage)&&<>
            {view==="active"&&<Button variant="outline" disabled={action.isPending} onClick={()=>action.mutate({id:item.id,operation:"archive"})}>Archive</Button>}
            {view!=="active"&&<Button variant="outline" disabled={action.isPending} onClick={()=>action.mutate({id:item.id,operation:"restore"})}>Restore</Button>}
            {view!=="deleted"&&item.stage==="ready"&&<Button variant="outline" disabled={action.isPending} onClick={()=>action.mutate({id:item.id,operation:"clone"})}>Clone</Button>}
            {view==="deleted"?
              <Button variant="outline" disabled={action.isPending} onClick={()=>setConfirmation(item)}>Delete permanently</Button>:
              <Button variant="outline" disabled={action.isPending} onClick={()=>action.mutate({id:item.id,operation:"trash"})}>Move to Recycle Bin</Button>}
          </>}
        </div>
      </div>)}</div>:(!articles.error&&<p className="muted">No articles in {labels[view].toLowerCase()}.</p>)}
    {confirmation&&<div role="alertdialog" aria-modal="false" aria-labelledby="purge-title" className="form">
      <h2 id="purge-title">Permanently delete “{confirmation.input.topic}”?</h2>
      <p>This removes the Studio article and its local publication records. External posts and images already released to them remain available.</p>
      <div className="actions">
        <Button autoFocus variant="outline" onClick={()=>setConfirmation(null)}>Cancel</Button>
        <Button disabled={action.isPending} onClick={()=>action.mutate({id:confirmation.id,operation:"purge",confirmed:true})}>Confirm permanent deletion</Button>
      </div>
    </div>}
    {(page>0||(articles.data?.length??0)>25)&&<div className="publishing-actions">
      <Button variant="outline" disabled={page===0||action.isPending} onClick={()=>{setConfirmation(null);setPage(page-1);}}>Previous page</Button>
      <Button variant="outline" disabled={(articles.data?.length??0)<=25||action.isPending} onClick={()=>{setConfirmation(null);setPage(page+1);}}>Next page</Button>
    </div>}
  </section>;
}

export function ArticleEditor({id,title,article,revision,close}:{id:string;title:string;article:string;revision:number;close:()=>void}) {
  const client=useQueryClient();
  const save=useMutation({
    mutationFn:({title,body}:{title:string;body:string})=>request(`jobs/${id}/article`,"PUT",{title,body,revision}),
    onSuccess:()=>{
      client.invalidateQueries({queryKey:["run",id]});
      client.invalidateQueries({queryKey:["runs"]});
      client.invalidateQueries({queryKey:["publications"]});
      close();
    },
  });
  function submit(event:FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form=new FormData(event.currentTarget);
    save.mutate({title:String(form.get("title")).trim(),body:String(form.get("body"))});
  }
  return <form className="form" onSubmit={submit}>
    <label>Article title<input name="title" defaultValue={title} required minLength={3} maxLength={240} autoFocus/></label>
    <label>Article Markdown<textarea name="body" rows={20} maxLength={170000} defaultValue={article.replace(/^# [^\n]*\n*/, "")}/></label>
    {save.error&&<p className="error" role="alert">{save.error.message}</p>}
    <div className="actions"><Button type="button" variant="outline" onClick={close}>Cancel</Button><Button disabled={save.isPending}>Save article</Button></div>
  </form>;
}

export function QualityCheck({id,status}:{id:string;status?:string}) {
  const client=useQueryClient();
  const review=useMutation({mutationFn:()=>request(`jobs/${id}/quality-check`,"POST"),
    onSuccess:()=>client.invalidateQueries({queryKey:["run",id]})});
  return <div className="publishing-actions">
    <Button variant="outline" onClick={()=>review.mutate()} disabled={review.isPending||status==="running"}>
      {status==="running"?"Checking quality…":"Run quality check"}
    </Button>
    {status==="failed"&&<p className="error" role="alert">Quality check failed. Run it again when the model is available.</p>}
    {review.error&&<p className="error" role="alert">{review.error.message}</p>}
  </div>;
}

const improvements = [
  ["simplify","Simplify language"], ["stories","Improve storytelling"], ["examples","Add examples"],
  ["analogies","Add analogies"], ["engagement","Increase engagement"], ["readability","Improve readability"],
  ["humanize","Humanize content"], ["visuals","Improve diagrams and images"], ["jargon","Reduce jargon"],
  ["humor","Add humor"], ["structure","Improve structure"], ["visual_flow","Improve visual flow"],
] as const;
const qualityLabels:Record<string,string> = {
  readability:"Readability", storytelling:"Storytelling", engagement:"Engagement", beginner_friendliness:"Beginner friendliness",
  humanization:"Humanization", overall_experience:"Overall experience",
};
export type ImprovementProgress = {step:string; percentage:number; eta_seconds:number|null; elapsed_seconds?:number; steps?:string[];completed_steps?:string[]};
type Improvement = {
  status:"idle"|"running"|"ready"|"failed"|"no_changes"|"rejected"; revision?:number; attempt?:string;
  article?:string; changed_blocks?:number; visual_suggestions?:string[];
  progress?:ImprovementProgress; quality_report?:Record<string,number>; previous_quality_report?:Record<string,number>;
  instruction?:string;
  default_mode?:string;mode?:string;notice?:string;outcome?:string;original_article?:string;
  changes?:{id:string;section:string;before:string;after:string;summary:Record<string,number>;diff:{kind:string;before:string;after:string}[]}[];
  findings?:{section:string;issues:string[]}[];failures?:{target:string;action:string;reason:string}[];
  plan?:{section:string;action:string;reason:string;expected_change:string;required_tools:string[];validation:string[]}[];
  diagrams?:RenderedDiagram[];media_assets?:VisualAsset[];
};

export function ImprovementTracker({progress,running,label="Article improvement"}:{progress:ImprovementProgress;running:boolean;label?:string}) {
  const index=progress.steps?.indexOf(progress.step)??-1;
  const eta=progress.eta_seconds;
  return <div className="run-progress" aria-label={label+" progress"}>
    <div className="run-progress-heading" role="status">
      <strong>{progress.step}</strong><span className="run-percent">{progress.percentage}%</span>
    </div>
    <progress max={100} value={progress.percentage} aria-label={label+" completion"}/>
    {progress.elapsed_seconds!==undefined&&<p className="muted">Elapsed: {Math.floor(progress.elapsed_seconds/60)}m {progress.elapsed_seconds%60}s</p>}
    {running&&<p className="muted">{eta===null?"Estimating time remaining…":eta<60?"Estimated time remaining under a minute":`Estimated time remaining about ${Math.ceil(eta/60)} min`}</p>}
    {!!progress.steps?.length&&<ol className="series">{progress.steps.map((step,position)=>
      <li key={step} aria-current={position===index?"step":undefined}>
        {step}{(progress.completed_steps?progress.completed_steps.includes(step):position<index)&&<span> — complete</span>}
      </li>)}</ol>}
  </div>;
}

function ImprovementScores({scores,previous}:{scores:Record<string,number>;previous?:Record<string,number>}) {
  return <section aria-label="Improvement quality report">
    <h3>Improvement quality report</h3>
    <dl className="fields">{Object.entries(qualityLabels).map(([key,label])=><div key={key}>
      <dt>{label}</dt>
      <dd>{scores[key]===undefined?"Unavailable":`${scores[key]} / 100`}
        {scores[key]!==undefined&&previous?.[key]!==undefined&&<small> · Previous review {previous[key]} / 100</small>}
      </dd>
    </div>)}</dl>
  </section>;
}

export function ArticleImprovement({id,revision,diagrams,media}:{id:string;revision:number;diagrams:RenderedDiagram[];media:VisualAsset[]}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [open,setOpen] = useState(false);
  const client = useQueryClient();
  const path = `jobs/${id}/improve`;
  const [saved,setSaved] = useState(false);
  const [refreshError,setRefreshError] = useState("");
  const queryKey = ["article-improvement",id,revision];
  const proposal = useQuery({queryKey, queryFn:()=>request<Improvement>(path),
    refetchInterval:query=>query.state.data?.status==="running"?2000:false});
  const generate = useMutation({
    mutationFn:(extra:Record<string,unknown>)=>request<Improvement>(path,"POST",{revision,mode:mode||proposal.data?.mode||proposal.data?.default_mode||"complete",...extra}),
    onSuccess:data=>{setSelected(null);client.setQueryData(queryKey,data);void client.invalidateQueries({queryKey});},
  });
  const apply = useMutation({
    mutationFn:(selection:string[]|null)=>request(path,"PUT",{revision,attempt:proposal.data?.attempt,selected:selection}),
    onSuccess:async()=>{setSaved(true);await refreshSaved();},
  });
  async function refreshSaved() {
    setRefreshError("");
    try {
      await client.invalidateQueries({queryKey:["run",id]},{throwOnError:true});
      await Promise.all([client.invalidateQueries({queryKey:["runs"]}),client.invalidateQueries({queryKey:["publications"]}),
        client.invalidateQueries({queryKey:["article-versions",id]})]);
      dialog.current?.close();client.removeQueries({queryKey});
    } catch {setRefreshError("Revision saved, but the article could not be refreshed. Retry loading the saved article.");}
  }
  const [options,setOptions] = useState<string[]>([]);
  const [mode,setMode] = useState("");
  const [selected,setSelected] = useState<string[]|null>(null);
  const reject = useMutation({mutationFn:()=>request(path,"PUT",{revision,attempt:proposal.data?.attempt,reject:true}),
    onSuccess:()=>client.invalidateQueries({queryKey})});
  const current = proposal.data;
  const error = generate.error??apply.error??reject.error??proposal.error;
  return <>
    <Button variant="outline" onClick={()=>{setOpen(true);dialog.current?.showModal();}} aria-expanded={open}>Improve Article{current?.status==="running"?" · "+(current.progress?.percentage??0)+"%":""}</Button>
    <dialog ref={dialog} className="modal improvement-modal" aria-labelledby="improve-article-heading"
      onClose={()=>{setOpen(false);generate.reset();apply.reset();}}>
      <div className="modal-header">
        <h2 id="improve-article-heading">Improve Article</h2>
        <Button type="button" variant="outline" onClick={()=>dialog.current?.close()}>Close</Button>
      </div>
      <form className="form improvement-form" onSubmit={event=>{event.preventDefault();generate.mutate({options});}}>
        <label>Improvement mode<select value={mode||current?.mode||current?.default_mode||"complete"} onChange={e=>setMode(e.target.value)}>
          <option value="complete">Complete improve</option><option value="quick">Quick improve</option><option value="deep">Deep improve</option>
          <option value="visual">Visual improve</option><option value="practical">Practical improve</option></select></label>
        <fieldset>
          <legend>What would you like to improve?</legend>
          <div className="form-grid">
            {improvements.map(([key,label])=><label className="check" key={key}>
              <input type="checkbox" checked={options.includes(key)} onChange={event=>setOptions(
                event.target.checked?[...options,key]:options.filter(item=>item!==key),
              )}/>{label}
            </label>)}
          </div>
        </fieldset>
        {error&&<p className="error" role="alert">{error.message}</p>}
        {refreshError&&<div role="alert"><p>{refreshError}</p><Button type="button" onClick={()=>void refreshSaved()}>Reload saved article</Button></div>}
        {current?.notice&&<p role="status">{current.outcome}: {current.notice}</p>}
        {current?.status==="no_changes"&&<p>No meaningful changes were found. The original article is unchanged.</p>}
        {!!current?.failures?.length&&<ul>{current.failures.map((f,i)=><li key={i}>{f.action}: {f.reason}</li>)}</ul>}
        {!!current?.findings?.length&&<details><summary>Analysis and findings</summary><ul>{current.findings.map((f,i)=><li key={i}>{f.section}: {f.issues.join(", ")||"No weaknesses detected"}</li>)}</ul></details>}
        {!!current?.plan?.length&&<details><summary>Planned changes</summary><ul>{current.plan.map((p,i)=><li key={i}>
          <strong>{p.section}: {p.action}</strong> — {p.reason.replaceAll("_"," ")}. {p.expected_change}
          <p className="muted">Checks: {p.validation.join(", ")}</p>
        </li>)}</ul></details>}
        {(current?.status==="running"||current?.status==="ready")&&current.progress&&
          <ImprovementTracker progress={current.progress} running={current.status==="running"}/>}
        {current?.status==="running"&&<p className="muted">You can close this window and return to the preview later.</p>}
        {current?.status==="ready"&&current.instruction&&<p className="muted">Open Article Copilot to review its latest proposal.</p>}
        {current?.status==="ready"&&!current.instruction&&<>
          {current.quality_report&&<ImprovementScores scores={current.quality_report} previous={current.previous_quality_report}/>}
          {current.visual_suggestions?.length ? <section aria-label="Visual suggestions">
            <h3>Visual suggestions</h3><ul className="series">{current.visual_suggestions.map((note,index)=><li key={index}>{note}</li>)}</ul>
          </section>:null}
          {current.changed_blocks&&current.article?<section aria-label="Proposed revision">
            <h3>Proposed revision</h3>
            <p className="muted">{current.changed_blocks} changed sections. Applying creates a version and clears editorial approval.</p>
            {current.changes?.map(change=><section key={change.id} className="improvement-change">
              <label className="check"><input type="checkbox" checked={selected===null||selected.includes(change.id)} onChange={event=>{
                const ids=selected??current.changes!.map(c=>c.id);setSelected(event.target.checked?[...ids,change.id]:ids.filter(x=>x!==change.id));
              }}/>{change.section}</label>
              <p>{Object.entries(change.summary).filter(([,v])=>v!==0).map(([k,v])=>`${k.replaceAll("_"," ")}: ${v>0?"+":""}${v}`).join(" · ")}</p>
              <div className="copilot-comparison"><section><h4>Original</h4><ArticleMarkdown content={change.before} diagrams={diagrams} media={media}/></section>
                <section><h4>Improved</h4><ArticleMarkdown content={change.after} diagrams={current.diagrams??diagrams} media={[...media,...current.media_assets??[]]}/></section></div>
              <details><summary>Added, removed, and formatting changes</summary>{change.diff.map((d,i)=><div key={i}><pre><del>{d.before}</del></pre><pre><ins>{d.after}</ins></pre></div>)}</details>
              <Button type="button" variant="outline" disabled={saved||generate.isPending} onClick={()=>generate.mutate({resume:current.attempt,regenerate:[change.id]})}>Regenerate this change</Button>
            </section>)}
          </section>:<p className="muted">The preview contains no prose changes.</p>}
        </>}
        <div className="actions">
          <Button variant="outline" disabled={saved||generate.isPending||apply.isPending||current?.status==="running"||proposal.isPending}>
            Generate preview
          </Button>
          {current?.status==="ready"&&!current.instruction&&Boolean(current.changed_blocks)&&current.attempt&&
            <><Button type="button" disabled={saved||apply.isPending} onClick={()=>apply.mutate(null)}>Accept all changes</Button>
              <Button type="button" disabled={saved||apply.isPending||selected?.length===0} onClick={()=>apply.mutate(selected)}>Accept selected changes</Button></>}
          {current?.attempt&&["failed","ready","no_changes"].includes(current.status)&&<>
            <Button type="button" variant="outline" disabled={saved||reject.isPending} onClick={()=>reject.mutate()}>Reject changes</Button>
            {(current.status==="failed"||!!current.failures?.length)&&<Button type="button" variant="outline" disabled={saved||generate.isPending} onClick={()=>generate.mutate({resume:current.attempt})}>Resume unfinished work</Button>}
          </>}
        </div>
      </form>
    </dialog>
  </>;
}

export type ReaderReview = {
  scores:Record<string,number>; findings:string[]; missing_section_elements:{section:string;missing:string[]}[];
  visuals:Record<string,boolean>; long_paragraphs:number;
};

export function ReaderExperienceReview({report}:{report:ReaderReview}) {
  const labels:Record<string,string> = {...qualityLabels,
    flow:"Flow", retention_potential:"Retention potential", scannability:"Scannability", visual_quality:"Visual quality"};
  return <section className="panel">
    <div className="panel-title"><h2>Reader experience review</h2></div>
    <dl className="fields">{Object.entries(labels).map(([key,label])=><div key={key}>
      <dt>{label}</dt><dd>{report.scores[key]===undefined?"Awaiting editorial review":`${report.scores[key]} / 100`}</dd>
    </div>)}</dl>
    {!!report.findings.length&&<ul className="series">{report.findings.map(finding=><li key={finding}>{finding}</li>)}</ul>}
    {!!report.missing_section_elements.length&&<details>
      <summary>Section elements to add</summary>
      <ul className="series">{report.missing_section_elements.map((item,index)=><li key={index}>{item.section} — {item.missing.join(", ")}</li>)}</ul>
    </details>}
  </section>;
}

type Reading = {viewer:string;seconds:number;depth:number;clicks:number;shares:number;liked:boolean;bookmarked:boolean};
type ReadingStats = {id:string;topic:string;reading_sessions:number;average_reading_seconds:number;
  average_scroll_depth:number;completion_rate:number;click_through_rate:number;likes:number;bookmarks:number;shares:number};

export function ArticleReading({id,revision,children}:{id:string;revision:number;children:ReactNode}) {
  const body=useRef<HTMLElement>(null), sample=useRef<Reading|null>(null);
  const [liked,setLiked]=useState(false), [bookmarked,setBookmarked]=useState(false), [announcement,setAnnouncement]=useState("");
  const path=`/api/studio/jobs/${id}/reading`, key=`studio-reading:${id}:${revision}`;
  function flush(reading:Reading) {
    try { sessionStorage.setItem(key,JSON.stringify(reading)); } catch {}
    void fetch(path,{method:"PUT",headers:{"Content-Type":"application/json"},keepalive:true,
      body:JSON.stringify({...reading,revision})}).catch(()=>undefined);
  }
  useEffect(()=>{
    // The browser-local session tracks only interactions with the article in this workspace.
    let reading:Reading={viewer:crypto.randomUUID(),seconds:0,depth:0,clicks:0,shares:0,liked:false,bookmarked:false};
    try { reading=JSON.parse(sessionStorage.getItem(key)??"null")??reading; } catch {}
    sample.current=reading;
    const updateControls=window.setTimeout(()=>{setLiked(reading.liked);setBookmarked(reading.bookmarked);},0);
    let dirty=false;
    const tick=window.setInterval(()=>{
      const location=body.current?.getBoundingClientRect();
      if (!location?.height || document.hidden || !document.hasFocus() || location.bottom<=0 || location.top>=window.innerHeight) return;
      reading.seconds=Math.min(36000,reading.seconds+1);
      const depth=Math.min(100,Math.max(0,Math.floor((window.innerHeight-location.top)/location.height*100)));
      reading.depth=Math.max(reading.depth,depth);
      dirty=true;
    },1000);
    const save=()=>{
      if (!dirty) return;
      dirty=false;
      try { sessionStorage.setItem(key,JSON.stringify(reading)); } catch {}
      void fetch(path,{method:"PUT",headers:{"Content-Type":"application/json"},keepalive:true,
        body:JSON.stringify({...reading,revision})}).catch(()=>undefined);
    };
    const upload=window.setInterval(save,15000);
    window.addEventListener("pagehide",save);
    document.addEventListener("visibilitychange",save);
    return ()=>{
      window.clearTimeout(updateControls);
      window.clearInterval(tick);window.clearInterval(upload);
      window.removeEventListener("pagehide",save);document.removeEventListener("visibilitychange",save);
      save();
    };
  },[key,path,revision]);
  return <>
    <article ref={body} className="markdown" onClick={event=>{
      const link=event.target instanceof Element?event.target.closest("a[href]"):null;
      if (sample.current&&link&&!link.getAttribute("href")?.startsWith("#")) {
        sample.current.clicks=Math.min(500,sample.current.clicks+1);flush(sample.current);
      }
    }}>{children}</article>
    <div className="article-actions">
      <Button variant="outline" aria-pressed={liked} onClick={()=>{
        if (!sample.current) return;
        sample.current.liked=!sample.current.liked;setLiked(sample.current.liked);flush(sample.current);
      }}>{liked?"Liked":"Like"}</Button>
      <Button variant="outline" aria-pressed={bookmarked} onClick={()=>{
        if (!sample.current) return;
        sample.current.bookmarked=!sample.current.bookmarked;setBookmarked(sample.current.bookmarked);flush(sample.current);
      }}>{bookmarked?"Bookmarked":"Bookmark"}</Button>
      <Button variant="outline" onClick={async()=>{
        if (!sample.current||!body.current) return;
        try {
          await navigator.clipboard.writeText(body.current.innerText);
          sample.current.shares=Math.min(500,sample.current.shares+1);
          flush(sample.current);setAnnouncement("Article text copied for sharing.");
        } catch {setAnnouncement("Unable to copy article text.");}
      }}>Copy article to share</Button>
      <span role="status">{announcement}</span>
    </div>
  </>;
}

export function ReadingAnalytics() {
  const analytics=useQuery({queryKey:["reading-analytics"],queryFn:()=>request<ReadingStats[]>("reading-analytics")});
  return <section className="panel">
    <div className="panel-title"><h2>Studio reading activity</h2></div>
    {analytics.error&&<p className="error" role="alert">{analytics.error.message}</p>}
    {analytics.data?.length?<div className="source-list">{analytics.data.map(row=><div className="source" key={row.id}><div>
      <strong>{row.topic}</strong>
      <p>{row.reading_sessions} sessions · {row.average_reading_seconds}s average reading time · {row.average_scroll_depth}% average scroll depth</p>
      <p>{row.completion_rate}% completion · {row.click_through_rate}% click-through · {row.likes} likes · {row.bookmarks} bookmarks · {row.shares} copies to share</p>
    </div></div>)}</div>:(!analytics.isPending&&!analytics.error&&<p className="muted">No Studio reading activity recorded.</p>)}
  </section>;
}
