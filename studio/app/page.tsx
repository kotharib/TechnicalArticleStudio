"use client";

import {ArchitectureStudio} from "@/components/architecture-studio";
import { QueryClient, QueryClientProvider, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Activity, BarChart3, BookOpen, Check, ChevronRight, Clipboard, Database, Download, FileText, Layers3, Lightbulb, Link2, LoaderCircle, Menu, Moon, Plus, ScanSearch, Search, Send, Settings2, Shield, Sun, Target } from "lucide-react";
import { useEffect, useRef, useState, type FormEvent, type ReactNode } from "react";
import { create } from "zustand";
import { Button } from "@/components/ui/button";
import { IdeaCenter } from "@/components/idea-center";
import { ArticleMarkdown, type RenderedDiagram } from "@/components/article-markdown";
import { VisualGallery, VisualSearch, type VisualAsset } from "@/components/visual-assets";
import { PublishingConnections, publishingRequest, type PublishingProvider } from "@/components/publishing-connections";
import { SignIn, SignOut, UserRoles, type StudioSession, type StudioUser } from "@/components/studio-auth";
import { ProviderAdministration } from "@/components/provider-administration";
import { ArticleCopilot, ArticleOutline, ArticleVersions } from "@/components/article-copilot";
import { ArticleEditor, ArticleImprovement, ArticleLibrary, ArticleReading, AuthorProfileForm, QualityCheck, ReaderExperienceReview, ReadingAnalytics, WritingFields, writingValues, type EditorialSettings, type ReaderReview } from "@/components/article-tools";

const views = [["Dashboard", Layers3], ["Idea Center", Lightbulb], ["Research Center", ScanSearch], ["Article Studio", FileText], ["Article Library", BookOpen], ["Knowledge Base", Database], ["Style Library", BookOpen], ["SEO Center", Target], ["LinkedIn Studio", Link2], ["Publishing Hub", Send], ["Analytics Center", BarChart3], ["Settings", Settings2], ["Administration", Shield]] as const;
type View = (typeof views)[number][0];
const useStudio = create<{view:View; selected:string; dark:boolean; navigate:(view:View, selected?:string)=>void; theme:()=>void}>((set) => ({view:"Dashboard", selected:"", dark:false, navigate:(view,selected)=>set(s=>({view,selected:selected ?? s.selected})),theme:()=>set(s=>({dark:!s.dark}))}));
type Profile = {id:string;name:string;structure:string};
type SavedStyle = {id:string;name:string;signature:string};
type Settings = EditorialSettings & {domains:string[];profiles:Profile[];formats:string[];model:string;queue:string;vector_search:boolean;sources:string[];publishers:Record<string,boolean>;feature_flags?:Record<string,boolean>;diagram_editing?:boolean;diagram_editor?:boolean;reference_uploads?:{extensions:string[];max_files:number;max_file_bytes:number}};
type Source = {id:string;title:string;url:string;retrieved_date:string;excerpt:string;kind?:"upload"};
type Result = {diagram_report?:{section:string;format:string;status:string;reason?:string}[];article:string;revision?:number;review_status?:string;sources:Source[];review:{scores:Record<string,number>;score?:number|null;word_count:number;target_words:number;unknown_citations:string[];unsupported_claims:string[];uncited_sections?:string[];suggestions?:string[];issues?:string[];cited_sources:string[];reader_experience?:ReaderReview;storytelling_review?:{revision:number;passed:boolean;findings:string[]};publication_review?:{scores:Record<string,number>;overall_experience:number|null;required_score:number;revision:number};quality_gate?:{enabled:boolean;passed:boolean;findings:string[]}};seo:Record<string,unknown>;diagrams:RenderedDiagram[];media_assets?:VisualAsset[];derivatives:Record<string,string>;publication_copy?:Record<string,{title:string;body:string}>;synthesis:Record<string,unknown>;series:string[];warnings?:string[]};
type GenerationProgress = {phase:string;checkpoint_phase:string;current_section:string|null;current_unit:number|null;percentage:number;eta_seconds:number|null;remaining_sections:number;milestones:string[];humanization?:{step:string;percentage:number;eta_seconds:number|null};sections:{section_name:string;generation_status:string;completion_percentage:number}[]};
type Run = {id:string;stage:string;article_status?:string;created_at:string;input:{topic:string;domain:string;length:number;profile:string};error:string|null;result?:Result;progress?:GenerationProgress;editorial_review?:{status:string;note:string;reviewed_at:string}};
type Publication = {id:string;job_id:string;platform:string;title?:string;topic?:string;account_id:string|null;feedback:Record<string,number>|null;metrics_supported?:boolean;status:string;due_at:string|null;remote_id:string|null;error:string|null};
type Observation = {topic:string;profile:string;platform:string;title:string;hook:string;published_at:string;metrics:Record<string,number>;engagement?:number};
const active = (stage:string) => !["ready","failed","resumable"].includes(stage);
const editorialStages = [
  {key:"research", label:"Research", status:"Gathering references"},
  {key:"synthesis", label:"Synthesis", status:"Synthesizing evidence"},
  {key:"writing", label:"Writing", status:"Drafting the article"},
  {key:"humanization", label:"Humanization", status:"Humanizing the draft before editorial review"},
  {key:"review", label:"Review", status:"Reviewing claims and citations"},
  {key:"packaging", label:"Packaging", status:"Preparing outputs"},
  {key:"ready", label:"Ready", status:"Ready for review"},
];

async function api<T>(path:string, method="GET", body?:unknown):Promise<T> {
  const response = await fetch(`/api/studio/${path}`, {method,
    headers:body instanceof FormData ? undefined : {"Content-Type":"application/json"},
    body:body instanceof FormData ? body : body === undefined ? undefined : JSON.stringify(body)});
  const result = await response.json();
  if (!response.ok) throw new Error(typeof result.detail === "string" ? result.detail : (result.detail?.[0]?.msg ?? "Request failed."));
  return result;
}

function download(name:string, content:string) {
  const url = URL.createObjectURL(new Blob([content],{type:"text/plain;charset=utf-8"}));
  const link = document.createElement("a"); link.href=url; link.download=name; link.click();
  setTimeout(()=>URL.revokeObjectURL(url), 1000);
}

function Badge({value,running=false}:{value:string;running?:boolean}) {return <span className={`badge ${running ? "badge-running" : value === "ready" || value === "published" ? "badge-green" : value === "failed" || value === "uncertain" ? "badge-red" : ""}`}><span aria-hidden="true"/>{value}</span>}

function EditorialPipeline({stage}:{stage?:string}) {
  const current=editorialStages.findIndex(step=>step.key===stage);
  return <ol className="pipeline" aria-label="Editorial stages">
    {editorialStages.map((step,index)=>{
      const complete=current>index || stage==="ready";
      const currentStage=current===index && !complete;
      return <li key={step.key} className={complete?"step-complete":currentStage?"step-current":""} aria-current={currentStage?"step":undefined}>
        <span className="step-icon" aria-hidden="true">{complete?<Check size={14}/>:currentStage?<LoaderCircle className="run-spin" size={15}/>:index+1}</span>
        <span>{step.label}{complete && <span className="sr-only"> complete</span>}</span>
      </li>;
    })}
  </ol>;
}

const generationPhases:Record<string,string> = {
  draft:"Waiting in queue", researching:"Gathering references and synthesizing evidence", generating_outline:"Generating the outline",
  outline_generated:"Planning sections", generating_section:"Writing a section", section_completed:"Section saved",
  generating_examples:"Generating code samples", generating_visuals:"Creating article and social images", diagram_generation:"Rendering diagrams", collecting_references:"Collecting references",
  composing:"Assembling the article", humanizing:"Humanizing the draft", reviewing:"Reviewing sections", packaging:"Preparing outputs",
};

function RunProgress({stage,progress}:{stage:string;progress?:GenerationProgress}) {
  const running=active(stage);
  const label=editorialStages.find(step=>step.key===stage)?.status ?? (stage==="queued"?"Waiting in queue":"Starting the editorial run");
  const phase = progress && generationPhases[running ? progress.phase : progress.checkpoint_phase];
  const eta = progress?.eta_seconds == null ? null : progress.eta_seconds < 60 ? "Under a minute" : `About ${Math.ceil(progress.eta_seconds/60)} min`;
  return <div className="run-progress">
    <div className="run-progress-heading" role="status" aria-live="polite">
      {running && <LoaderCircle className="run-spin" size={18} aria-hidden="true"/>}
      <strong>{running ? progress?.humanization?.step ?? phase ?? label : "Generation paused"}</strong>
      {progress && <span className="run-percent">{progress.percentage}%</span>}
    </div>
    {progress ? <>
      <progress className="run-determinate" value={progress.percentage} max={100} aria-label="Article generation progress"/>
      <div className="run-details">
        {running&&progress.humanization&&<span>Humanization <strong>{progress.humanization.percentage}%</strong></span>}
        {!running && phase && <span>Last phase <strong>{phase}</strong></span>}
        {progress.current_section && <span>Current section <strong>{progress.current_section}</strong>{progress.current_unit ? ` · Group ${progress.current_unit}` : ""}</span>}
        {progress.sections.length>0 && <span><strong>{progress.remaining_sections}</strong> sections remaining</span>}
        {running && <span>Estimated time remaining <strong>{eta ?? "Calculating…"}</strong></span>}
      </div>
      <EditorialPipeline stage={stage}/>
      {progress.milestones.length>0 && <ul className="run-checkpoints" aria-label="Saved checkpoints">{progress.milestones.map(milestone=><li key={milestone}><Check size={14} aria-hidden="true"/>{milestone}</li>)}</ul>}
      {progress.sections.length>0 && <ol className="run-sections" aria-label="Section progress">{progress.sections.map(section=><li key={section.section_name}><span>{section.section_name}</span><span>{section.generation_status==="completed"?"Saved":section.generation_status==="pending"?"Pending":`${section.completion_percentage}%`}</span></li>)}</ol>}
    </> : <><div className="run-track" aria-hidden="true"><span/></div><EditorialPipeline stage={stage}/></>}
  </div>;
}
function Section({title,action,children}:{title:string;action?:ReactNode;children:ReactNode}) {return <section className="panel"><div className="panel-title"><h2>{title}</h2>{action}</div>{children}</section>}
function Empty({children}:{children:ReactNode}) {return <div className="empty">{children}</div>}
function ErrorText({error}:{error:unknown}) {return error ? <p className="error" role="alert">{error instanceof Error ? error.message : String(error)}</p> : null}

function NewArticleDialog({settings,onClose}:{settings:Settings;onClose:()=>void}) {
  const dialog=useRef<HTMLDialogElement>(null);
  useEffect(()=>{
    const element=dialog.current;
    element?.showModal();
    return ()=>element?.close();
  },[]);
  return <dialog ref={dialog} className="modal" aria-labelledby="create-title" onCancel={e=>{e.preventDefault();onClose();}}>
    <div className="modal-header"><h2 id="create-title">New article</h2><Button variant="ghost" onClick={onClose}>Close</Button></div>
    <RunForm settings={settings} onClose={onClose}/>
  </dialog>;
}

function KnowledgeLibrary({settings}:{settings?:Settings}) {
  const [query,setQuery]=useState({q:"",domain:""});
  const params=new URLSearchParams(query);
  const library=useQuery({queryKey:["knowledge",query],queryFn:()=>api<Source[]>(`knowledge?${params}`)});
  return <Section title="Reference library">
    <form className="knowledge-search" onSubmit={event=>{
      event.preventDefault();
      const data=new FormData(event.currentTarget);
      setQuery({q:String(data.get("q")??"").trim(),domain:String(data.get("domain")??"")});
    }}>
      <label>Search references<input maxLength={240} name="q" type="search" placeholder="Search by keyword or concept"/></label>
      <label>Domain<select name="domain"><option value="">All domains</option>{settings?.domains.map(domain=><option key={domain}>{domain}</option>)}</select></label>
      <Button variant="outline"><Search size={16}/> Search</Button>
    </form>
    <ErrorText error={library.error}/>
    {library.isPending ? <Empty>Loading references...</Empty> : <Sources sources={library.data??[]}/>}
  </Section>;
}

function Discovery({domains}:{domains:string[]}) {
  const request=useMutation({mutationFn:(search:URLSearchParams)=>api<{recent:boolean;sources:{url:string;title:string}[]}>(`discover?${search}`)});
  return <Section title="Discover references">
    <form className="knowledge-search" onSubmit={event=>{
      event.preventDefault();
      const data=new FormData(event.currentTarget);
      request.mutate(new URLSearchParams({q:String(data.get("q")??"").trim(),domain:String(data.get("domain")??"")}));
    }}>
      <label>Topic<input maxLength={160} name="q" type="search" placeholder="Search releases and research"/></label>
      <label>Domain<select name="domain">{domains.map(domain=><option key={domain}>{domain}</option>)}</select></label>
      <Button disabled={request.isPending||!domains.length} variant="outline"><Search size={16}/> {request.isPending?"Searching...":"Discover"}</Button>
    </form>
    <ErrorText error={request.error}/>
    {request.data && <div className="source-list">{request.data.sources.map(item=><div className="source" key={item.url}>
      <span className="source-icon"><Link2 size={17}/></span><div><a href={item.url} target="_blank" rel="noreferrer">{item.title}</a><p>{new URL(item.url).hostname}</p></div><span className="tag">{request.data.recent?"Recent result":"Domain reference"}</span>
    </div>)}</div>}
  </Section>;
}

function EditorialReview({review,action}:{review:Result["review"];action?:ReactNode}) {
  const groups:[string,string[]][] = [
    ["Claims to verify", review.unsupported_claims], ["Unknown citations", review.unknown_citations],
    ["Sections without citations", review.uncited_sections??[]], ["Issues", review.issues??[]], ["Suggestions", review.suggestions??[]], ["Quality findings", review.quality_gate?.findings??[]], ["Indian storytelling findings", review.storytelling_review?.findings??[]],
  ];
  return <Section title="Editorial review" action={review.score!=null && <span className="tag">Estimated score {review.score}/100</span>}>
    <div className="review"><p>{review.cited_sources.length} cited sources</p>{groups.filter(([,items])=>items.length).map(([label,items])=><details key={label} open={label==="Claims to verify"}><summary>{label} ({items.length})</summary><ul>{items.map((item,index)=><li key={index}>{item}</li>)}</ul></details>)}</div>
    {review.quality_gate&&<p>{review.quality_gate.enabled?"World Class Mode":"Editorial quality"} · {review.quality_gate.passed?"Passed":"Needs revision"}</p>}
    {review.storytelling_review&&<p>Indian storytelling ? {review.storytelling_review.passed?"Passed":"Needs revision"}</p>}
    {review.publication_review ? <><p>Publishing experience score · {review.publication_review.overall_experience===null?"Review incomplete":`${Math.floor(review.publication_review.overall_experience)} / 100`} · Minimum {review.publication_review.required_score}</p><Fields values={review.publication_review.scores}/></>:<><p className="muted">Run a quality check to assess publishing readiness. The minimum experience score is 90.</p><Fields values={review.scores}/></>}{action}
  </Section>;
}

function RunForm({settings,onClose}:{settings:Settings;onClose:()=>void}) {
  const navigate=useStudio(s=>s.navigate), client=useQueryClient();
  const [profile,setProfile]=useState("STYLE_FOWLER"), [sample,setSample]=useState(""), [styleRun,setStyleRun]=useState("");
  const [files,setFiles]=useState<File[]>([]), [fileError,setFileError]=useState("");
  const uploads=settings.reference_uploads;
  const styles=useQuery({queryKey:["saved-styles"],queryFn:()=>api<SavedStyle[]>("styles"),enabled:profile==="STYLE_CUSTOM"});
  const createRun=useMutation({mutationFn:({path,payload}:{path:string;payload:unknown})=>api<{id:string}>(path,"POST",payload),onSuccess:({id})=>{client.invalidateQueries({queryKey:["runs"]});navigate("Article Studio",id);onClose();}});
  function submit(event:FormEvent<HTMLFormElement>) {
    event.preventDefault(); const form=new FormData(event.currentTarget);
    const custom=profile==="STYLE_CUSTOM";
    if (fileError) return;
    const spec={diagram_format:form.get("diagram_format"),topic:form.get("topic"),domain:form.get("domain"),profile,length:Number(form.get("length")),source_urls:String(form.get("sources")).split(/\s+/).filter(Boolean),channels:form.getAll("channels"),engagement:form.get("engagement"),series:form.has("series"),sample:custom&&!styleRun?sample:"",style_run:custom&&styleRun?styleRun:null,
      writing:{...writingValues(form),world_class_mode:form.has("world_class_mode")}};
    const submitter=(event.nativeEvent as SubmitEvent).submitter;
    if (submitter?.getAttribute("value")==="draft") {createRun.mutate({path:"jobs/draft",payload:spec});return;}
    if (!files.length) {createRun.mutate({path:"jobs",payload:spec});return;}
    const body=new FormData();
    body.set("spec",JSON.stringify(spec));
    files.forEach(file=>body.append("files",file));
    createRun.mutate({path:"jobs/with-references",payload:body});
  }
  return <form className="form" onSubmit={submit}>
    <label>Topic<input autoFocus name="topic" minLength={3} maxLength={240} placeholder="e.g. Designing a reliable RAG evaluation pipeline" required/></label>
    <div className="form-grid"><label>Domain<select name="domain">{settings.domains.map(item=><option key={item}>{item}</option>)}</select></label><label>Length<select name="length">{[1000,2500,5000,8000,12000].map(n=><option key={n} value={n}>{n.toLocaleString()} words</option>)}</select></label></div>
    <div className="form-grid"><label>Writing profile<select value={profile} onChange={e=>setProfile(e.target.value)}>{settings.profiles.map(p=><option key={p.id} value={p.id}>{p.name}</option>)}</select></label><label>Social voice<select name="engagement">{["Technical","Educational","Leadership","Storytelling"].map(v=><option key={v}>{v}</option>)}</select></label></div>
    <label>Diagram generation<select name="diagram_format" defaultValue="auto"><option value="auto">Automatic</option><option value="mermaid">Mermaid</option><option value="drawio">Draw.io</option><option value="none">Disabled</option></select></label>
    {settings.author_profile&&<WritingFields settings={settings}/>}
    {profile === "STYLE_CUSTOM" && <>
      {!!styles.data?.length && <label>Custom profile<select value={styleRun} onChange={e=>setStyleRun(e.target.value)}><option value="">New writing sample</option>{styles.data.map(style=><option key={style.id} value={style.id}>{style.name}</option>)}</select></label>}
      {!styleRun && <><label>Writing sample<textarea value={sample} onChange={e=>setSample(e.target.value)} minLength={200} maxLength={10000} required/></label><label>Upload Markdown or text<input type="file" accept=".md,.txt,text/plain" onChange={async e=>{const file=e.target.files?.[0];if(file)setSample((await file.slice(0,40000).text()).slice(0,10000));}}/></label></>}
      <ErrorText error={styles.error}/>
    </>}
    <label>Reference URLs <span className="muted">Optional</span><textarea name="sources" placeholder="One supported HTTPS URL per line" rows={2}/></label>
    {uploads && <div className="reference-upload">
      <label>Reference files <span className="muted">Optional · Up to {uploads.max_files} files, {uploads.max_file_bytes / 1048576} MB each</span>
        <input type="file" multiple accept={uploads.extensions.join(",")} disabled={createRun.isPending} onChange={event=>{
          const selection=Array.from(event.target.files??[]);
          const invalid=selection.find(file=>file.size>uploads.max_file_bytes || !uploads.extensions.some(ext=>file.name.toLowerCase().endsWith(ext)));
          setFileError(selection.length>uploads.max_files ? `Choose up to ${uploads.max_files} reference files.` : invalid ? `${invalid.name} is too large or has an unsupported format.` : "");
          setFiles(selection);
        }}/>
      </label>
      {files.length>0 && <ul className="muted">{files.map((file,index)=><li key={index}>{file.name}</li>)}</ul>}
      <ErrorText error={fileError}/>
    </div>}
    <fieldset><legend>Formats</legend><div className="checks">{settings.formats.map(format=><label key={format}><input type="checkbox" name="channels" value={format} defaultChecked={format==="LinkedIn Post"}/>{format}</label>)}</div></fieldset>
    <label className="check"><input type="checkbox" name="series"/> Include a series outline</label>
    <ErrorText error={createRun.error}/><div className="actions"><Button type="button" variant="outline" onClick={onClose}>Cancel</Button><Button disabled={createRun.isPending||!!fileError}><Plus size={16}/> {createRun.isPending ? "Starting..." : "Start research"}</Button><Button value="draft" variant="outline" disabled={createRun.isPending||files.length>0}>Create blank draft</Button></div>
  </form>;
}

function Sources({sources}:{sources:Source[]}) {
  if (!sources.length) return <Empty>No references available.</Empty>;
  return <div className="source-list">{sources.map((source,index)=><div className="source" key={`${source.url}:${index}`}>
    <span className="source-icon">{source.kind==="upload"?<FileText size={17}/>:<Link2 size={17}/>}</span>
    <div>{source.kind==="upload" ? <><strong>{source.title}</strong><p>Uploaded {source.retrieved_date}</p><details><summary>Extracted text</summary><pre>{source.excerpt}</pre></details></> : <><a href={source.url} target="_blank" rel="noreferrer">{source.title}</a><p>{new URL(source.url).hostname} · Retrieved {source.retrieved_date}</p></>}</div>
    <span className="tag">{source.id}</span>
  </div>)}</div>;
}

function Fields({values}:{values:Record<string,unknown>}) {return <dl className="fields">{Object.entries(values).map(([key,value])=><div key={key}><dt>{key.replaceAll("_"," ")}</dt><dd>{typeof value === "string" ? value : <pre>{JSON.stringify(value,null,2)}</pre>}</dd></div>)}</dl>}

function StyleLibrary({profiles}:{profiles:Profile[]}) {
  const styles=useQuery({queryKey:["saved-styles"],queryFn:()=>api<SavedStyle[]>("styles")});
  return <><Section title="Writing profiles"><div className="profile-list">{profiles.map(p=><div key={p.id}><BookOpen size={19}/><div><h3>{p.name}</h3><p>{p.structure}</p></div></div>)}</div></Section>
  <Section title="Saved custom profiles"><ErrorText error={styles.error}/>{styles.data?.length ? <div className="profile-list">{styles.data.map(style=><div key={style.id}><BookOpen size={19}/><div><h3>{style.name}</h3><details><summary>Writing characteristics</summary><p>{style.signature}</p></details></div></div>)}</div> : <Empty>No custom profiles saved.</Empty>}</Section></>;
}

function PublicationForm({run, settings, providers, canPublish}:{run:Run;settings:Settings;providers:PublishingProvider[];canPublish:boolean}) {
  const query=useQueryClient();
  const [platform,setPlatform]=useState("LinkedIn");
  const [account,setAccount]=useState("");
  const [mode,setMode]=useState("draft");
  const [edits,setEdits]=useState<Record<string,{title:string;body:string}>>({});
  const [schedule,setSchedule]=useState(""), [approved,setApproved]=useState(false);
  const result=run.result;
  const provider=providers.find(item=>item.platform===platform);
  const available=(provider?.accounts??[]).filter(item=>item.status!=="reauthorize");
  const target=account || (available.length===1?available[0].id:"");
  const publicationReview=result?.review.publication_review;
  const passedExperience=publicationReview?.revision===(result?.revision??0) &&
    (publicationReview?.overall_experience??0)>=(publicationReview?.required_score??90);
  const storytelling=result?.review.storytelling_review;
  const passedStorytelling=!storytelling||(storytelling.revision===(result?.revision??0)&&storytelling.passed);
  const canSend=passedStorytelling&&passedExperience&&canPublish&&settings.feature_flags?.direct_publishing!==false&&provider?.enabled!==false&&!provider?.export_only && (target==="legacy"?Boolean(settings.publishers[platform]):
    Boolean(target) || (!available.length && Boolean(settings.publishers[platform])));
  const prepared=result?.publication_copy?.[platform] ?? {
    title:run.input.topic,
    body:platform==="LinkedIn" ? result?.derivatives?.["LinkedIn Post"]??"" : result?.derivatives?.[platform]??result?.article??"",
  };
  const copy=edits[platform]??prepared;
  const label=mode==="now"?"Publish now":mode==="schedule"?"Schedule publication":"Save publication draft";
  const save=useMutation({
    mutationFn:()=>api("publications","POST",{
      job_id:run.id,platform,title:copy.title,body:copy.body,account_id:target&&target!=="legacy"?target:null,
      schedule:mode==="schedule"&&schedule ? new Date(schedule).toISOString() : null,
      publish_now:mode==="now",approved,
    }),
    onSuccess:()=>query.invalidateQueries({queryKey:["publications"]}),
  });
  function edit(value:Partial<typeof copy>) {
    setEdits(current=>({...current,[platform]:{...copy,...value}}));
    save.reset();
  }
  return <form className="form" onSubmit={event=>{event.preventDefault();save.mutate();}}>
    <div className="form-grid">
      <label>Platform<select value={platform} onChange={event=>{
        setPlatform(event.target.value);setAccount("");setMode("draft");setSchedule("");setApproved(false);save.reset();
      }}>{Object.keys(settings.publishers).map(name=><option key={name}>{name}</option>)}</select></label>
      {available.length>0 && <label>Account<select value={target} onChange={event=>{
        setAccount(event.target.value);setApproved(false);save.reset();
      }}><option value="">Select an account</option>{available.map(item=><option key={item.id} value={item.id}>{item.label}</option>)}
        {settings.publishers[platform] && <option value="legacy">Workspace credentials</option>}
      </select></label>}
    </div>
    <label>Title<input value={copy.title} onChange={event=>edit({title:event.target.value})} minLength={3} maxLength={240} required/></label>
    <label>Review copy<textarea rows={8} value={copy.body} onChange={event=>edit({body:event.target.value})} minLength={10} required/></label>
    {provider?.export_only ? <p className="muted">Export the Markdown for use in the {platform} editor.</p> :
      !passedStorytelling ? <p className="muted">Resolve the Indian storytelling findings in Article Studio and run the quality check.</p> :
      !passedExperience ? <p className="muted">Run the quality check in Article Studio. Scheduling and publishing require an Overall Experience Score of at least 90 for this revision.</p> :
      !canSend && <p className="muted">Choose a connected account to schedule or publish.</p>}
    <label>Publishing mode<select value={mode} onChange={event=>{
      setMode(event.target.value);setSchedule("");setApproved(false);save.reset();
    }}><option value="draft">Draft</option><option value="schedule" disabled={!canSend||settings.feature_flags?.scheduling===false}>Schedule</option>
      <option value="now" disabled={!canSend}>Publish Now</option></select></label>
    {mode==="schedule" && <label>Schedule<input type="datetime-local" required value={schedule} onChange={event=>{
      setSchedule(event.target.value);setApproved(false);save.reset();
    }}/></label>}
    {mode!=="draft" && <label className="check"><input type="checkbox" checked={approved} onChange={event=>setApproved(event.target.checked)} required/>
      Approve delivery to {platform}</label>}
    <ErrorText error={save.error}/>
    {save.isSuccess && <p role="status">{mode==="now"?"Publication queued.":mode==="schedule"?"Publication scheduled.":"Publication draft saved."}</p>}
    <div className="actions">
      <Button type="button" variant="outline" onClick={()=>download(platform.toLowerCase()+".md",copy.body)}>Download Markdown</Button>
      <Button disabled={save.isPending || copy.body.trim().length<10 || (mode!=="draft" && (!approved || !canSend))}>{label}</Button>
    </div>
  </form>;
}

function HumanReview({run,canReview}:{run:Run;canReview:boolean}) {
  const client=useQueryClient();
  const review=run.editorial_review;
  const [note,setNote]=useState(review?.note??"");
  const save=useMutation({
    mutationFn:(status:string)=>api("jobs/"+run.id+"/editorial-review","PUT",{status,note,revision:run.result?.revision??0}),
    onSuccess:()=>client.invalidateQueries({queryKey:["run",run.id]}),
  });
  if (!review&&!canReview) return null;
  return <Section title="Editorial decision">
    <div className="form">
      {review && <p role="status">{review.status==="approved"?"Approved":"Changes requested"}</p>}
      {canReview?<><label>Review notes<textarea value={note} onChange={event=>setNote(event.target.value)} maxLength={1500}/></label>
        <div className="publishing-actions">
          <Button onClick={()=>save.mutate("approved")} disabled={save.isPending||run.result?.review.storytelling_review?.passed===false||Boolean(run.result?.review.quality_gate?.enabled&&!run.result.review.quality_gate.passed)}>Approve article</Button>
          <Button variant="outline" onClick={()=>save.mutate("changes_requested")} disabled={save.isPending}>Request changes</Button>
        </div><ErrorText error={save.error}/></> : review?.note && <p>{review.note}</p>}
    </div>
  </Section>;
}

const metricLabels:Record<string,string>={views:"Views",likes:"Likes",shares:"Shares",comments:"Comments",clickthroughs:"Click-throughs",impressions:"Impressions",ctr:"CTR"};

function RepurposeArticle({run}:{run:Run}) {
  const query=useQueryClient();
  const [selected,setSelected]=useState<string[]>([]);
  const platforms=Object.keys(run.result?.publication_copy??{});
  const drafts=useMutation({
    mutationFn:()=>api<{created:string[];existing:string[]}>("publications/repurpose","POST",{job_id:run.id,platforms:selected}),
    onSuccess:()=>query.invalidateQueries({queryKey:["publications"]}),
  });
  if (!platforms.length) return null;
  return <Section title="Repurpose for multiple platforms">
    <form className="form" onSubmit={event=>{event.preventDefault();drafts.mutate();}}>
      <div className="form-grid">{platforms.map(platform=><label className="check" key={platform}>
        <input type="checkbox" checked={selected.includes(platform)} onChange={event=>{
          setSelected(current=>event.target.checked?[...current,platform]:current.filter(item=>item!==platform));
          drafts.reset();
        }}/>{platform}
      </label>)}</div>
      <Button disabled={!selected.length||drafts.isPending}>Create platform drafts</Button>
      <ErrorText error={drafts.error}/>
      {drafts.data && <p role="status">{drafts.data.created.length} drafts created. {drafts.data.existing.length} already existed.</p>}
    </form>
  </Section>;
}

function FeedbackForm({publication}:{publication:Publication}) {
  const client=useQueryClient();
  const refresh=()=>{void client.invalidateQueries({queryKey:["analytics"]});void client.invalidateQueries({queryKey:["publications"]});};
  const entry=useMutation({mutationFn:(payload:Record<string,number>)=>api(`publications/${publication.id}/feedback`,"PUT",payload),onSuccess:refresh});
  const sync=useMutation({mutationFn:()=>api(`publications/${publication.id}/metrics`,"POST"),onSuccess:refresh});
  return <>
    <form className="feedback" onSubmit={event=>{
      event.preventDefault();
      const fields=Array.from(new FormData(event.currentTarget).entries()).filter(([,value])=>value!=="");
      entry.mutate(Object.fromEntries(fields.map(([key,value])=>[key,Number(value)])));
    }}>
      {Object.entries(metricLabels).map(([key,label])=><label key={key}>{label}<input type="number" min={0}
        max={key==="ctr"?100:undefined} step={key==="ctr"?0.01:1} defaultValue={publication.feedback?.[key]} name={key}/></label>)}
      <Button variant="outline" disabled={entry.isPending}>{entry.isSuccess?"Recorded":"Record metrics"}</Button>
      {publication.metrics_supported && <Button type="button" variant="outline" disabled={sync.isPending} onClick={()=>sync.mutate()}>{sync.isPending?"Syncing…":"Sync platform metrics"}</Button>}
    </form>
    <ErrorText error={entry.error??sync.error}/>
    {sync.isSuccess && <p role="status">Platform metrics synced.</p>}
  </>;
}

function EditPublicationDraft({item,onClose}:{item:Publication;onClose:()=>void}) {
  const client=useQueryClient();
  const path="publications/"+item.id+"/draft";
  const draft=useQuery({queryKey:["publication-draft",item.id],queryFn:()=>api<{title:string;body:string}>(path)});
  const save=useMutation({
    mutationFn:(copy:{title:string;body:string})=>api(path,"PUT",copy),
    onSuccess:()=>{
      void client.invalidateQueries({queryKey:["publication-draft",item.id]});
      void client.invalidateQueries({queryKey:["publications"]});
      onClose();
    },
  });
  return <div className="publication-review"><ErrorText error={draft.error??save.error}/>
    {draft.data && <form className="form" onSubmit={event=>{
      event.preventDefault();
      const values=new FormData(event.currentTarget);
      save.mutate({title:String(values.get("title")),body:String(values.get("body"))});
    }}><label>Draft title<input name="title" defaultValue={draft.data.title} minLength={3} maxLength={240} required/></label>
      <label>Draft copy<textarea name="body" defaultValue={draft.data.body} rows={7} minLength={10} maxLength={150000} required/></label>
      <div className="publishing-actions"><Button disabled={save.isPending}>Save changes</Button>
        <Button type="button" variant="outline" onClick={onClose}>Close draft</Button></div>
    </form>}
  </div>;
}

function PublicationRow({item,providers,settings,canWrite,canPublish}:{item:Publication;providers:PublishingProvider[];settings?:Settings;canWrite:boolean;canPublish:boolean}) {
  const client=useQueryClient();
  const candidates=providers.find(p=>p.platform===item.platform)?.accounts.filter(a=>a.status!=="reauthorize")??[];
  const [destination,setDestination]=useState("");
  const [editing,setEditing]=useState(false);
  const [scheduling,setScheduling]=useState(false);
  const account=item.account_id || destination || (candidates.length===1?candidates[0].id:"");
  const existingAccount=Boolean(account&&candidates.some(a=>a.id===account));
  const canSend=canPublish && settings?.feature_flags?.direct_publishing!==false && (existingAccount || (!account && Boolean(settings?.publishers[item.platform])));
  const readyToSend=["draft","failed"].includes(item.status);
  const editable=readyToSend||item.status==="stale";
  const action=useMutation({mutationFn:(operation:"publish"|"unschedule")=>api(
    `publications/${item.id}/${operation}`,"POST",operation==="publish"&&account?{account_id:account}:undefined,
  ),onSuccess:()=>client.invalidateQueries({queryKey:["publications"]})});
  const schedule=useMutation({
    mutationFn:(local:string)=>api(`publications/${item.id}/schedule`,"POST",{
      account_id:account||null,schedule:new Date(local).toISOString(),approved:true,
    }),
    onSuccess:()=>{setScheduling(false);void client.invalidateQueries({queryKey:["publications"]});},
  });
  return <><div className="source">
    <span className="source-icon"><Send size={16}/></span>
    <div><strong>{item.title??item.topic??item.platform}</strong><p>{item.platform}{item.due_at?" · "+new Date(item.due_at).toLocaleString():""}</p>
      {item.status==="published" && item.remote_id && (/^https:\/\//.test(item.remote_id) ?
        <a href={item.remote_id} target="_blank" rel="noreferrer">Open published post</a> : <p>{item.remote_id}</p>)}
      {item.error && <p>{item.error}</p>}<ErrorText error={action.error??schedule.error}/></div>
    <Badge value={item.status}/>
    {canWrite && editable && !editing && !scheduling && <Button variant="ghost" onClick={()=>setEditing(true)}>Review draft</Button>}
    {canPublish && item.status==="scheduled" && <Button variant="outline" disabled={action.isPending} onClick={()=>action.mutate("unschedule")}>Cancel schedule</Button>}
    {canPublish && readyToSend && !item.account_id && candidates.length>1 && <select aria-label="Publishing account" value={destination} onChange={event=>setDestination(event.target.value)}>
      <option value="">Select account</option>{candidates.map(a=><option key={a.id} value={a.id}>{a.label}</option>)}
    </select>}
    {readyToSend && canSend && settings?.feature_flags?.scheduling!==false && !editing && !scheduling && <Button variant="outline" onClick={()=>setScheduling(true)}>Schedule</Button>}
    {readyToSend && canSend && !editing && !scheduling && <Button variant="outline" disabled={action.isPending} onClick={()=>{
      if(window.confirm(`Publish this draft to ${item.platform}?`))action.mutate("publish");
    }}>{item.status==="failed"?"Retry delivery":"Publish now"}</Button>}
  </div>{editing&&editable&&<EditPublicationDraft item={item} onClose={()=>setEditing(false)}/>}
    {scheduling&&readyToSend&&canSend&&<form className="form" onSubmit={event=>{
      event.preventDefault();
      schedule.mutate(String(new FormData(event.currentTarget).get("when")));
    }}><label>Schedule<input type="datetime-local" name="when" required/></label>
      <label className="check"><input type="checkbox" required/> Approve delivery to {item.platform}</label>
      <div className="publishing-actions"><Button disabled={schedule.isPending}>Confirm schedule</Button>
        <Button type="button" variant="outline" onClick={()=>{setScheduling(false);schedule.reset();}}>Cancel</Button></div>
    </form>}
  </>;
}

function PublishingHub({run,settings,rows,analytics,error,notice,canWrite,canPublish}:{run?:Run;settings?:Settings;rows:Publication[];analytics:Observation[];error:unknown;notice:string;canWrite:boolean;canPublish:boolean}) {
  const connections=useQuery({queryKey:["publishing-connections"],queryFn:()=>publishingRequest<PublishingProvider[]>("connections"),refetchInterval:10000,enabled:canPublish});
  const providers=connections.data??[];
  const [tab,setTab]=useState(notice&&canPublish?"Connected platforms":canWrite?"Prepare":"Publishing history");
  const [scope,setScope]=useState("all");
  const tabs=["Prepare","Connected platforms","Publishing queue","Scheduled posts","Publishing history","Failed posts","Analytics"].filter(name=>(name!=="Connected platforms"||canPublish)&&(name!=="Prepare"||canWrite));
  const status:Record<string,string[]>={"Publishing queue":["draft","stale","queued","sending"],"Scheduled posts":["scheduled"],"Publishing history":["published"],"Failed posts":["failed","uncertain"]};
  const visible=rows.filter(item=>(scope==="all" || item.job_id===run?.id) && (status[tab]?.includes(item.status)??false));
  return <>
    <nav className="publishing-tabs" aria-label="Publishing Hub sections">{tabs.map(name=><Button key={name} variant={tab===name?"default":"outline"}
      aria-pressed={tab===name} onClick={()=>setTab(name)}>{name}</Button>)}</nav>
    {notice && <p role="status">{notice}</p>}
    <ErrorText error={error??connections.error}/>
    {canWrite && tab==="Prepare" && <Section title="Prepare publication">{run?.result && settings ?
      <PublicationForm key={run.id} run={run} settings={settings} providers={providers} canPublish={canPublish}/> : <Empty>Choose a completed editorial run.</Empty>}</Section>}
    {canWrite && tab==="Prepare" && run?.result && <RepurposeArticle key={run.id} run={run}/>}
    {canPublish && tab==="Connected platforms" && <Section title={tab}><PublishingConnections providers={providers} legacy={settings?.publishers??{}}/></Section>}
    {status[tab] && <Section title={tab} action={<select aria-label="Filter publications by article" value={scope} onChange={event=>setScope(event.target.value)}>
      <option value="all">All articles</option><option value="selected" disabled={!run}>Selected article</option>
    </select>}>{visible.length?<div className="source-list">{visible.map(item=><PublicationRow key={item.id} item={item} providers={providers} settings={settings} canWrite={canWrite} canPublish={canPublish}/>)}</div>:<Empty>No matching publications.</Empty>}</Section>}
    {tab==="Analytics" && <>
      <Section title="Engagement signals">{analytics.length?<div className="source-list">{analytics.map((item,i)=><div className="source" key={i}><BarChart3 size={20}/>
        <div><strong>{item.title}</strong><p>{item.platform} · {Object.entries({...item.metrics,Engagement:item.engagement??0}).map(([key,value])=>`${metricLabels[key]??key} ${value}${key==="ctr"?"%":""}`).join(" · ")}</p></div>
      </div>)}</div>:<Empty>No engagement measurements recorded.</Empty>}</Section>
      {canPublish && settings?.feature_flags?.platform_analytics!==false && rows.filter(item=>item.status==="published").map(item=><Section key={item.id} title={(item.title??item.platform)+" metrics"}><FeedbackForm publication={item}/></Section>)}
    </>}
  </>;
}

function Workspace({user,bootstrap}:{user:StudioUser;bootstrap:boolean}) {
  const canWrite=user.permissions.includes("write"), canPublish=user.permissions.includes("publish");
  const canReview=user.permissions.includes("review"), canAdmin=user.permissions.includes("admin");
  const navigation=views.filter(([view])=>(canWrite||view!=="Idea Center")&&(canAdmin||view!=="Administration"));
  const {view,selected,navigate,dark,theme}=useStudio(); const client=useQueryClient();
  const [publishingNotice,setPublishingNotice]=useState("");
  const [editingId,setEditingId]=useState("");
  useEffect(()=>{
    const params=new URLSearchParams(window.location.search);
    const article=params.get("article");
    if (article && /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i.test(article)) navigate("Article Studio",article);
    const outcome=params.get("publishing");
    if (outcome==="connected" || outcome==="connection-failed") {
      setPublishingNotice(outcome==="connected"?"Account connected.":"Authorization did not complete. Try connecting again.");
      navigate("Publishing Hub");
      window.history.replaceState(null,"",window.location.pathname);
    }
  },[navigate]);
  const [creating,setCreating]=useState(false), [menu,setMenu]=useState(false), [channel,setChannel]=useState("LinkedIn Post"), [filter,setFilter]=useState(""), [copied,setCopied]=useState(false);
  const settings=useQuery({queryKey:["settings"],queryFn:()=>api<Settings>("settings")});
  const runs=useQuery({queryKey:["runs"],queryFn:()=>api<Run[]>("jobs"),refetchInterval:query=>query.state.data?.some(r=>active(r.stage))?2500:10000});
  const list=runs.data??[];
  const runId=(["Article Studio","Research Center","SEO Center","LinkedIn Studio"].includes(view)?selected:list.find(r=>r.id===selected)?.id) || list.find(r=>r.stage==="ready")?.id || list[0]?.id || "";
  const detail=useQuery({queryKey:["run",runId],queryFn:()=>api<Run>(`jobs/${runId}`),enabled:!!runId,refetchInterval:query=>query.state.data && (active(query.state.data.stage)||query.state.data.result?.review_status==="running")?1800:false});
  const publications=useQuery({queryKey:["publications"],queryFn:()=>api<Publication[]>("publications"),enabled:["Publishing Hub","Analytics Center"].includes(view),refetchInterval:4000});
  const analytics=useQuery({queryKey:["analytics"],queryFn:()=>api<Observation[]>("analytics"),enabled:["Publishing Hub","Analytics Center"].includes(view)});
  const retry=useMutation({mutationFn:(id:string)=>api(`jobs/${id}/resume`,"POST"),onSuccess:(_,id)=>{client.invalidateQueries({queryKey:["runs"]});client.invalidateQueries({queryKey:["run",id]});}});
  const run=detail.data, result=run?.result, configuration=settings.data;
  const selectableRuns=run&&!list.some(item=>item.id===run.id)?[run,...list]:list;
  const media=result?.media_assets??[];
  const title = view === "Dashboard" ? "Editorial dashboard" : view;
  const matching=list.filter(r=>`${r.input.topic} ${r.input.domain}`.toLowerCase().includes(filter.toLowerCase()));
  const showSelector = ["Research Center","Article Studio","SEO Center","LinkedIn Studio","Publishing Hub"].includes(view);
  return <div className={`shell ${dark?"dark":""}`}>
    <aside className={`sidebar ${menu?"sidebar-open":""}`} aria-label="Studio navigation"><div className="brand"><span className="brand-icon"><Layers3 size={21}/></span><div>Technical Content<span>STUDIO</span></div></div><div className="nav-label">WORKSPACE</div><nav>{navigation.map(([label,Icon])=><button key={label} className={view===label?"selected":""} aria-current={view===label?"page":undefined} onClick={()=>{navigate(label);setMenu(false);}}><Icon size={17}/>{label}</button>)}</nav><div className="sidebar-foot"><span className={configuration?"online":"offline"}/>{configuration?"API connected":"API unavailable"}<button className="icon-button" aria-label={dark?"Light mode":"Dark mode"} title={dark?"Light mode":"Dark mode"} onClick={theme}>{dark?<Sun size={17}/>:<Moon size={17}/>}</button></div></aside>
    <div className="main"><header className="topbar"><button className="icon-button menu-toggle" aria-label="Toggle navigation" onClick={()=>setMenu(!menu)}><Menu size={20}/></button><span>Workspace</span><ChevronRight size={15}/><strong>{view}</strong><div className="topbar-spacer"/><Button onClick={()=>setCreating(true)} disabled={!configuration||!canWrite}><Plus size={16}/> New article</Button></header>
    <main className="content"><div className="page-heading"><h1>{title}</h1>{showSelector && selectableRuns.length>0 && <label className="run-picker">Editorial run<select value={runId} onChange={e=>navigate(view,e.target.value)}>{selectableRuns.map(item=><option key={item.id} value={item.id}>{item.input.topic}</option>)}</select></label>}</div>
    <ErrorText error={settings.error ?? runs.error ?? (showSelector?detail.error:null)}/>
    {canWrite && view==="Idea Center" && <IdeaCenter onNewArticle={()=>setCreating(true)} onArticleStarted={id=>navigate("Article Studio",id)}/>}
    {showSelector && result?.warnings?.map(warning=><ErrorText key={warning} error={warning}/>)}
    {view==="Dashboard" && <><div className="stats">{[["Editorial runs",list.length,FileText],["In progress",list.filter(r=>active(r.stage)).length,Activity],["Ready for review",list.filter(r=>r.stage==="ready").length,Check],["Writing profiles",configuration?.profiles.length??0,BookOpen]].map(([label,value,Icon])=>{const Symbol=Icon as typeof FileText; return <div className="stat" key={String(label)}><span className="stat-icon"><Symbol size={17}/></span><div><p>{String(label)}</p><strong>{String(value)}</strong></div></div>;})}</div><Section title="Editorial runs" action={<div className="search"><Search size={16}/><input aria-label="Filter editorial runs" value={filter} onChange={e=>setFilter(e.target.value)} placeholder="Filter runs"/></div>}><div className="table-wrap"><table><thead><tr><th>Article</th><th>Domain</th><th>Target</th><th>Status</th><th>Created</th></tr></thead><tbody>{matching.map(item=><tr key={item.id}><td><button className="text-button" onClick={()=>navigate("Article Studio",item.id)}>{item.input.topic}</button></td><td>{item.input.domain}</td><td>{item.input.length.toLocaleString()} words</td><td><Badge value={item.stage} running={active(item.stage)}/></td><td>{new Date(item.created_at).toLocaleDateString()}</td></tr>)}</tbody></table></div>{!matching.length && <Empty><FileText size={23}/><strong>{filter?"No matching runs":"No editorial runs yet"}</strong>{!filter && <Button variant="outline" disabled={!configuration} onClick={()=>setCreating(true)}><Plus size={16}/> New article</Button>}</Empty>}</Section><Section title="Editorial workflow"><EditorialPipeline stage={list.find(item=>active(item.stage))?.stage}/></Section></>}
    {view==="Article Library" && <ArticleLibrary canWrite={canWrite} onOpen={id=>navigate("Article Studio",id)}/>}
    {view==="Article Studio" && <><Section title={run?.input.topic??"Article draft"} action={run && <Badge value={run.stage==="ready"?run.article_status??run.stage:run.stage} running={active(run.stage)}/>}>{result ? <><div className="article-actions">{configuration?.diagram_editing!==false&&canReview&&canWrite&&run&&run.article_status!=="archived"&&<ArchitectureStudio key={run.id+":"+(result.revision??0)} id={run.id} title={run.input.topic} revision={result.revision??0} diagrams={result.diagrams} sourceEnabled={Boolean(configuration?.diagram_editor)}/>}<Button variant="outline" onClick={()=>download("article.md",result.article)}><Download size={16}/> Markdown</Button>{canWrite&&run&&run.article_status!=="archived"&&<Button variant="outline" onClick={()=>setEditingId(run.id)}>Edit article</Button>}{canWrite&&run&&run.article_status!=="archived"&&editingId!==run.id&&<ArticleImprovement key={run.id+":"+(result.revision??0)} id={run.id} revision={result.revision??0} diagrams={result.diagrams} media={media}/>} {canWrite&&run&&editingId!==run.id&&<>{run.article_status!=="archived"&&<ArticleCopilot key={run.id+":"+(result.revision??0)} id={run.id} revision={result.revision??0} diagrams={result.diagrams} media={media}/>}<ArticleVersions key={"versions:"+run.id+":"+(result.revision??0)} id={run.id} revision={result.revision??0} archived={run.article_status==="archived"}/><ArticleOutline key={"outline:"+run.id+":"+(result.revision??0)} id={run.id} revision={result.revision??0} archived={run.article_status==="archived"}/></>}{run&&/filename=/.test(result.article)&&<a href={`/api/studio/jobs/${run.id}/lab`}>Download Complete Lab</a>}<span className="muted">{result.review.word_count.toLocaleString()} / {result.review.target_words.toLocaleString()} words</span></div>{run&&editingId===run.id?<ArticleEditor key={run.id} id={run.id} title={run.input.topic} article={result.article} revision={result.revision??0} close={()=>setEditingId("")}/>:run&&<ArticleReading key={run.id} id={run.id} revision={result.revision??0}><ArticleMarkdown content={result.article} diagrams={result.diagrams} media={media} editor={canReview && configuration?.diagram_editor}/></ArticleReading>}</> : run ? <>{(active(run.stage) || run.progress) && <RunProgress stage={run.stage} progress={run.progress}/>} {!active(run.stage) && <Empty>{run.error || "This run paused before completion."}{canWrite && run.article_status!=="archived" && <Button onClick={()=>retry.mutate(run.id)} disabled={retry.isPending}>{run.stage==="resumable"?"Resume generation":"Retry run"}</Button>}<ErrorText error={retry.error}/></Empty>}</> : <Empty>Select or start an editorial run.</Empty>}</Section>{Boolean(result?.diagram_report?.length)&&<Section title="Section diagrams"><ul>{result?.diagram_report?.map(item=><li key={item.section}><strong>{item.section}</strong> / {item.format==="drawio"?"Draw.io":"Mermaid"} / {item.status}{item.reason&&" - "+item.reason}</li>)}</ul></Section>}{media.length>0 && <Section title="Visual assets"><VisualGallery assets={media}/></Section>}{configuration?.vector_search && <Section title="Visual library"><VisualSearch/></Section>}{result && <>{result.review.reader_experience&&<ReaderExperienceReview report={result.review.reader_experience}/>}<EditorialReview review={result.review} action={run&&canWrite&&run.article_status!=="archived"&&<QualityCheck id={run.id} status={result.review_status}/>}/>{run && <HumanReview key={run.id} run={run} canReview={canReview&&run.article_status!=="archived"}/>}{result.series.length>0 && <Section title="Series outline"><ol className="series">{result.series.map((heading,i)=><li key={i}>{heading}</li>)}</ol></Section>}</>}</>}
    {view==="Research Center" && <><Discovery domains={configuration?.domains??[]}/><Section title="Source map"><Sources sources={result?.sources??[]}/></Section>{result && <Section title="Knowledge synthesis"><Fields values={result.synthesis}/></Section>}</>}
    {view==="Knowledge Base" && <KnowledgeLibrary settings={configuration}/>}
    {view==="Style Library" && <StyleLibrary profiles={configuration?.profiles??[]}/>}
    {view==="SEO Center" && <Section title="Search optimization">{result?<Fields values={result.seo}/>:<Empty>Choose a completed editorial run.</Empty>}</Section>}
    {view==="LinkedIn Studio" && <><Section title="Channel copy" action={result && Object.keys(result.derivatives).length>0 && <select aria-label="Channel" value={channel in result.derivatives?channel:Object.keys(result.derivatives)[0]} onChange={e=>{setChannel(e.target.value);setCopied(false);}}>{Object.keys(result.derivatives).map(value=><option key={value}>{value}</option>)}</select>}>{result && Object.keys(result.derivatives).length>0 ? (()=>{const copy=result.derivatives[channel]??Object.values(result.derivatives)[0];return <><div className="article-actions"><Button variant="outline" onClick={async()=>{await navigator.clipboard.writeText(copy);setCopied(true);}}><Clipboard size={16}/>{copied?"Copied":"Copy"}</Button><span>{copy.length.toLocaleString()} characters</span></div><div className="markdown"><ArticleMarkdown content={copy} diagrams={result.diagrams} media={media} editor={canReview && configuration?.diagram_editor}/></div></>})() : <Empty>No channel copy has been generated for this run.</Empty>}</Section>{media.some(asset=>asset.asset_type==="linkedin_post") && <Section title="LinkedIn images"><VisualGallery assets={media.filter(asset=>asset.asset_type==="linkedin_post")}/></Section>}{media.some(asset=>asset.asset_type==="carousel") && <Section title="LinkedIn carousel"><VisualGallery assets={media.filter(asset=>asset.asset_type==="carousel")}/></Section>}</>}
    {view==="Publishing Hub" && <PublishingHub run={run} settings={configuration} rows={publications.data??[]} analytics={analytics.data??[]} error={publications.error??analytics.error} notice={publishingNotice} canWrite={canWrite} canPublish={canPublish}/> }
    {view==="Analytics Center" && <><ReadingAnalytics/><Section title="Engagement signals"><ErrorText error={analytics.error}/>{analytics.data?.length ? <div className="source-list">{analytics.data.map((item,i)=><div className="source" key={i}><BarChart3 size={20}/><div><strong>{item.topic}</strong><p>{item.platform} · {Object.entries({...item.metrics,Engagement:item.engagement??0}).map(([key,value])=>`${value} ${key}`).join(" · ")}</p></div></div>)}</div>:<Empty>No engagement measurements recorded.</Empty>}</Section>{canPublish && publications.data?.filter(row=>row.status==="published").map(item=><Section key={item.id} title={`${item.platform} metrics`}><FeedbackForm publication={item}/></Section>)}</>}
    {view==="Settings" && <>{canWrite&&configuration?.author_profile&&<Section title="Author preferences"><AuthorProfileForm settings={configuration}/></Section>}{user.provider==="local"&&<Section title="Sign-in preview"><div className="form"><Button variant="outline" onClick={()=>window.location.assign("/?sso=1")}>Sign in with SSO</Button></div></Section>}{user.provider!=="local" && <Section title="Your account"><div className="form"><strong>{user.name} · {user.role}</strong><p>Workspace ID {user.id}</p><SignOut/></div></Section>}{canAdmin && (user.provider!=="local"||bootstrap) && <Section title="User roles"><UserRoles bootstrap={bootstrap}/></Section>}<Section title="Runtime">{configuration ? <Fields values={{model:configuration.model,job_queue:configuration.queue,vector_search:configuration.vector_search?"Qdrant":"Local evidence only"}}/>:<Empty>API unavailable.</Empty>}</Section><Section title="Publishing connections">{configuration && <Fields values={Object.fromEntries(Object.entries(configuration.publishers).map(([key,enabled])=>[key,enabled?"Configured":"Not configured"]))}/>}</Section><Section title="Supported research domains">{configuration && <ul className="source-domains">{configuration.sources.map(source=><li key={source}>{source}</li>)}</ul>}</Section></>}
    {view==="Administration" && canAdmin && <ProviderAdministration/>}
    </main></div>
    {canWrite && creating && configuration && <NewArticleDialog settings={configuration} onClose={()=>setCreating(false)}/>}
  </div>;
}

function SignedInWorkspace({user,bootstrap}:{user:StudioUser;bootstrap:boolean}) {
  const [client]=useState(()=>new QueryClient({defaultOptions:{queries:{retry:1,staleTime:1500}}}));
  return <QueryClientProvider client={client}><Workspace user={user} bootstrap={bootstrap}/></QueryClientProvider>;
}

function StudioEntry() {
  const session=useQuery({queryKey:["studio-session"],queryFn:()=>api<StudioSession>("auth/session"),refetchInterval:30000});
  if (session.isPending) return <main className="studio-login"><p role="status">Opening your workspace…</p></main>;
  const signInQuery=typeof window!=="undefined" && new URLSearchParams(window.location.search);
  if (!session.data?.user || (session.data.user.provider==="local" && signInQuery && (signInQuery.has("sso")||signInQuery.has("signin")))) return <SignIn session={session.data} error={session.error}/>;
  return <SignedInWorkspace key={session.data.user.id} user={session.data.user} bootstrap={Boolean(session.data.bootstrap_roles)}/>;
}

export default function Page() {
  const [client]=useState(()=>new QueryClient());
  return <QueryClientProvider client={client}><StudioEntry/></QueryClientProvider>;
}
