"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Bookmark, FileText, RefreshCw, Search } from "lucide-react";
import { useState } from "react";
import { Button } from "@/components/ui/button";
import { ThoughtLeadership } from "@/components/thought-leadership";

const screens = ["Trending Topics", "Content Opportunities", "LinkedIn Opportunities", "Technology Radar", "Thought Leadership", "Topic Explorer", "Idea Backlog", "Saved Ideas", "Idea Analytics"] as const;
type Screen = (typeof screens)[number];
type Evidence = {source:string;title:string;url:string;date:string|null;engagement:number|null;structure?:{sections:number;code_examples:number;lists:number}};
type Card = {id:string;title:string;category:string;summary:string;audience:string;trend_score:number;business_score:number;technical_score:number;search_score:number;engagement_score:number;linkedin_score:number;overall_score:number;recommended_length:number;recommended_style:string;recommended_platforms:string[];discovered_at:string;radar:string;gap:string;evergreen:boolean;evidence:Evidence[];competitor_patterns:{sample_size:number;themes:Record<string,number>;examples:Evidence[]};saved?:boolean};
type Run = {id:string;status:"queued"|"running"|"ready"|"failed";error:string|null;result?:{cards:Card[];sources?:{available?:string[];unavailable?:string[];indexed_search?:boolean}}};
type Analytics = {selected_ids:string[];topics:{id:string;title:string;metrics:Record<string,number>}[];categories:{category:string;articles:number;published:number;views:number;likes:number;shares:number;comments:number;clickthroughs:number;platforms:Record<string,number>;formats:Record<string,number>}[]};
const stages = ["Emerging", "Growing", "Mature", "Declining"];
const inProgress = (run?:Run) => run?.status === "queued" || run?.status === "running";

async function api<T>(path:string, payload?:unknown):Promise<T> {
  const response=await fetch(`/api/studio/ideas/${path}`,payload===undefined?undefined:{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(payload)});
  const data=await response.json();
  if (!response.ok) throw new Error(typeof data.detail==="string"?data.detail:data.detail?.[0]?.msg??"Ideation request failed.");
  return data;
}

function CardRow({card,saved,onSave,onWrite,busy,scoreKind}:{card:Card;saved:boolean;onSave:()=>void;onWrite:()=>void;busy:boolean;scoreKind:"Overall"|"Trend"|"LinkedIn"}) {
  const score=scoreKind==="Trend"?card.trend_score:scoreKind==="LinkedIn"?card.linkedin_score:card.overall_score;
  return <li className="idea-card">
    <div className="idea-card-main">
      <div className="idea-meta"><span>{card.category}</span><span>{card.evergreen?"Evergreen":card.radar}</span><span>{card.evidence.length} signals</span></div>
      <h3>{card.title}</h3><p>{card.summary}</p>
      <details>
        <summary>Evidence and score breakdown</summary>
        <p>{card.gap}</p>
        <dl className="idea-scores">{Object.entries({Trend:card.trend_score,Business:card.business_score,Technical:card.technical_score,Search:card.search_score,Engagement:card.engagement_score,LinkedIn:card.linkedin_score}).map(([label,value])=><div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}</dl>
        <p>{card.audience} · {card.recommended_length.toLocaleString()} words · {card.recommended_platforms.join(", ")}</p>
        {!!card.evidence.length && <ul>{card.evidence.map(item=><li key={item.url}><a href={item.url} target="_blank" rel="noreferrer">{item.title}</a> <span className="muted">{item.source}</span></li>)}</ul>}
        {!!card.competitor_patterns.examples.length && <div className="idea-patterns"><p>Editorial sample · {card.competitor_patterns.sample_size} items</p><ul>{card.competitor_patterns.examples.map(item=><li key={item.url}><a href={item.url} target="_blank" rel="noreferrer">{item.title}</a> <span className="muted">{item.source}{item.engagement!=null?` · ${item.engagement} recorded interactions`:""}{item.structure?` · ${item.structure.sections} sections · ${item.structure.code_examples} code blocks`:""}</span></li>)}</ul></div>}
      </details>
    </div>
    <div className="idea-card-actions">
      <strong className="idea-score" title={"Estimated "+scoreKind.toLowerCase()+" score"}>{score}<span>/100 {scoreKind}</span></strong>
      <Button variant="outline" disabled={busy} aria-pressed={saved} onClick={onSave}><Bookmark size={15} fill={saved?"currentColor":"none"}/> {saved?"Saved":"Save"}</Button>
      <Button disabled={busy} onClick={onWrite}><FileText size={15}/> Start article</Button>
    </div>
  </li>;
}

function AnalyticsTable({data}:{data:Analytics|undefined}) {
  if (!data?.categories.length) return <p className="idea-empty">No articles have been started from an idea yet.</p>;
  return <>
    <div className="table-wrap"><table><thead><tr>{["Category","Runs","Published","Views","Likes","Shares","Comments","Clicks","Platforms","Formats"].map(label=><th key={label}>{label}</th>)}</tr></thead>
    <tbody>{data.categories.map(row=><tr key={row.category}><td>{row.category}</td>{[row.articles,row.published,row.views,row.likes,row.shares,row.comments,row.clickthroughs].map((value,index)=><td key={index}>{value}</td>)}<td>{Object.entries(row.platforms).map(([label,n])=>`${label} (${n})`).join(", ")||"None"}</td><td>{Object.entries(row.formats).map(([label,n])=>`${label} (${n})`).join(", ")||"None"}</td></tr>)}</tbody></table></div>
    {!!data.topics.length && <div className="idea-topics"><h3>Topic performance</h3>{data.topics.map(topic=><p key={topic.id}><strong>{topic.title}</strong> · {Object.entries(topic.metrics).map(([name,value])=>`${value} ${name}`).join(" · ")}</p>)}</div>}
  </>;
}

export function IdeaCenter({onNewArticle,onArticleStarted}:{onNewArticle:()=>void;onArticleStarted:(id:string)=>void}) {
  const client=useQueryClient();
  const [screen,setScreen]=useState<Screen>("Trending Topics"), [mode,setMode]=useState<"ai"|"hybrid">("ai");
  const [query,setQuery]=useState(""), [category,setCategory]=useState(""), [group,setGroup]=useState("All categories");
  const [runId,setRunId]=useState("");
  const daily=useQuery({queryKey:["idea","recommended"],queryFn:()=>api<{run:Run;groups:Record<string,Card[]>}>("recommended"),refetchInterval:q=>inProgress(q.state.data?.run)?2500:900000});
  const run=useQuery({queryKey:["idea-run",runId],queryFn:()=>api<Run>(`runs/${runId}`),enabled:!!runId,refetchInterval:q=>inProgress(q.state.data)||!q.state.data?1800:false});
  const categories=useQuery({queryKey:["idea-categories"],queryFn:()=>api<string[]>("categories"),staleTime:300000});
  const dailyStamp=daily.data?.run.status;
  const backlog=useQuery({queryKey:["idea","backlog",dailyStamp,run.data?.status],queryFn:()=>api<Card[]>("backlog")});
  const trending=useQuery({queryKey:["idea","trending",dailyStamp],queryFn:()=>api<Card[]>("trending"),enabled:screen==="Trending Topics"});
  const radar=useQuery({queryKey:["idea","radar",dailyStamp],queryFn:()=>api<Record<string,Card[]>>("radar"),enabled:screen==="Technology Radar"});
  const analytics=useQuery({queryKey:["idea","analytics"],queryFn:()=>api<Analytics>("analytics"),enabled:screen==="Idea Analytics"||screen==="Idea Backlog"});
  const discovery=useMutation({mutationFn:()=>api<{id:string}>("generate",{mode,query}),onSuccess:({id})=>{setRunId(id);setScreen("Topic Explorer");}});
  const save=useMutation({mutationFn:({id,saved}:{id:string;saved:boolean})=>api("save",{idea_id:id,saved}),onSuccess:()=>client.invalidateQueries({queryKey:["idea","backlog"]})});
  const article=useMutation({mutationFn:(id:string)=>api<{id:string}>("article",{idea_id:id}),onSuccess:({id})=>{client.invalidateQueries({queryKey:["runs"]});client.invalidateQueries({queryKey:["idea","analytics"]});onArticleStarted(id);}});
  const cards=backlog.data??[];
  const saved=new Set(cards.filter(card=>card.saved).map(card=>card.id));
  const ranked=screen==="Trending Topics" ? (group==="All categories"?trending.data??[]:daily.data?.groups[group]??[]) :
    screen==="Content Opportunities" ? [...cards].sort((a,b)=>b.search_score-a.search_score) :
    screen==="LinkedIn Opportunities" ? [...cards].filter(c=>c.evidence.length).sort((a,b)=>b.linkedin_score-a.linkedin_score) :
    screen==="Saved Ideas" ? cards.filter(card=>card.saved) :
    screen==="Idea Backlog" ? cards.filter(card=>!analytics.data?.selected_ids.includes(card.id)) :
    run.data?.result?.cards??cards;
  const filtered=ranked.filter(card=>!category||card.category===category).slice(0,screen==="LinkedIn Opportunities"?10:40);
  const busy=discovery.isPending||inProgress(run.data);
  const error=discovery.error??save.error??article.error??daily.error??run.error??backlog.error??trending.error??radar.error??analytics.error;
  const sources=(run.data?.result??daily.data?.run.result)?.sources;
  const scoreKind=screen==="LinkedIn Opportunities" || screen==="Trending Topics" && group==="LinkedIn" ? "LinkedIn" : screen==="Trending Topics" && group==="All categories" ? "Trend" : "Overall";
  const renderCard=(card:Card)=><CardRow key={card.id} card={card} scoreKind={scoreKind} saved={saved.has(card.id)} busy={save.isPending||article.isPending} onSave={()=>save.mutate({id:card.id,saved:!saved.has(card.id)})} onWrite={()=>article.mutate(card.id)}/>;
  return <div className="idea-center">
    <section className="panel">
      <div className="panel-title"><h2>Discover article ideas</h2><Button variant="outline" onClick={onNewArticle}><FileText size={16}/> Use my own topic</Button></div>
      <form className="idea-form" onSubmit={event=>{event.preventDefault();discovery.mutate();}}>
        <label>Discovery mode<select value={mode} onChange={e=>setMode(e.target.value==="hybrid"?"hybrid":"ai")}><option value="ai">AI suggested topics</option><option value="hybrid">Hybrid discovery</option></select></label>
        {mode==="hybrid" && <label>Topic<input value={query} onChange={e=>setQuery(e.target.value)} maxLength={240} minLength={3} required placeholder="e.g. Azure AI Foundry security"/></label>}
        <Button disabled={busy}>{mode==="hybrid"?<Search size={16}/>:<RefreshCw size={16}/>} {busy?"Discovering...":"Discover ideas"}</Button>
      </form>
      {(busy||inProgress(daily.data?.run)) && <p className="idea-notice" role="status">Collecting and ranking source signals...</p>}
      {(run.data?.error||daily.data?.run.error||error) && <p className="error" role="alert">{run.data?.error||daily.data?.run.error||error?.message}</p>}
      {sources && <details className="idea-notice"><summary>{sources.available?.length??0} sources responded</summary><p>{sources.available?.join(", ")||"No live signals were available."}</p>{!!sources.unavailable?.length && <p>Unavailable: {sources.unavailable.join(", ")}</p>}{!sources.indexed_search && <p>Public feeds and APIs only. Indexed source search is unconfigured.</p>}</details>}
    </section>
    <section className="panel">
      <nav className="idea-nav" aria-label="Idea Center views">{screens.map(item=><Button key={item} variant={screen===item?"outline":"ghost"} aria-current={screen===item?"page":undefined} onClick={()=>{setScreen(item);setCategory("");}}>{item}</Button>)}</nav>
      {screen==="Thought Leadership" ? <ThoughtLeadership onArticleStarted={onArticleStarted}/> : <><div className="panel-title"><h2>{screen}</h2>
        <div className="idea-filters">{screen==="Trending Topics" && <select aria-label="Recommendation list" value={group} onChange={e=>setGroup(e.target.value)}>{["All categories","AI","Azure",".NET","React","Agentic AI","LinkedIn","Evergreen","Emerging"].map(label=><option key={label}>{label}</option>)}</select>}
        {!["Idea Analytics","Technology Radar"].includes(screen) && <select aria-label="Filter ideas by category" value={category} onChange={e=>setCategory(e.target.value)}><option value="">All categories</option>{categories.data?.map(label=><option key={label}>{label}</option>)}</select>}</div>
      </div>
      {screen==="Technology Radar" ? <div className="idea-radar">{stages.map(label=><section className="idea-radar-band" key={label}><h3>{label} <span>{radar.data?.[label]?.length??0}</span></h3>{radar.data?.[label]?.length?<ul>{radar.data[label].map(renderCard)}</ul>:<p className="idea-empty">No signals classified here.</p>}</section>)}</div> :
        screen==="Idea Analytics" ? <AnalyticsTable data={analytics.data}/> :
        filtered.length ? <ul className="idea-cards">{filtered.map(renderCard)}</ul> : <p className="idea-empty">{busy||inProgress(daily.data?.run)?"Discovery in progress.":"No ideas in this view yet."}</p>}</>}
    </section>
  </div>;
}
