"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { FileText, Link2, RefreshCw } from "lucide-react";
import { useState } from "react";
import { Button } from "@/components/ui/button";

const views = ["Leading Ideas", "Future Trends", "Ignored Topics", "Misconceptions", "Contrarian Insights", "Technology Radar", "Predictions", "Architecture Shifts"] as const;
type View = (typeof views)[number];
const maturity = ["Emerging", "Growing", "Established", "Declining"];
const styleNames: Record<string,string> = {STYLE_FOWLER:"Architecture & trade-offs",STYLE_KARPATHY:"First principles",STYLE_NG:"Layered learning",STYLE_CASSIE:"Decision intelligence",STYLE_KOIRALA:"Hands-on walkthrough",STYLE_HACKERNOON:"Engineering story"};
type Signal = {url:string;title:string;source:string;origin:string;date:string|null};
type Idea = {id:string;title:string;category:string;insight_type:string;framework:string;thought_leadership_score:number;innovation_score:number;future_relevance:number;business_impact_score:number;architecture_impact_score:number;content_gap_score:number;originality_score:number;recommended_style:string;executive_summary:string;rationale:string;predicted_impact:string;business_relevance:string;architecture_relevance:string;second_order_impacts:Record<string,string>;supporting_signals:Signal[];gap:{discussion_level:number|null;importance_level:number;gap_score:number|null;sample_size:number};radar:string;horizon_months:number|null;confidence_score:number|null};
type Batch = {id:string;status:"queued"|"running"|"failed"|"ready";query:string;error:string|null;result?:{cards:Idea[]}};
type Board = {batch:Batch|null;has_seeds:boolean};
const pending = (batch?:Batch|null) => batch?.status==="queued" || batch?.status==="running";

async function api<T>(path="", payload?:unknown):Promise<T> {
  const response=await fetch(`/api/studio/ideas/thought-leadership${path}`, payload===undefined?undefined:{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(payload)});
  const data=await response.json();
  if (!response.ok) throw new Error(typeof data.detail==="string" ? data.detail : data.detail?.[0]?.msg??"Thought Leadership request failed.");
  return data;
}

function IdeaCard({idea,onArticle,starting}:{idea:Idea;onArticle:()=>void;starting:boolean}) {
  const scores={Innovation:idea.innovation_score,"Future relevance":idea.future_relevance,"Business impact":idea.business_impact_score,"Architecture impact":idea.architecture_impact_score,"Content gap":idea.gap.gap_score??"Unknown",Originality:idea.originality_score};
  return <li className="thought-card">
    <div className="thought-card-head"><div><p className="idea-meta"><span>{idea.category}</span><span>{idea.insight_type}</span>{idea.horizon_months && <span>{idea.horizon_months} months</span>}</p><h3>{idea.title}</h3></div>
      <strong className="idea-score" title="Estimated Thought Leadership Score">{idea.thought_leadership_score}<span>/100</span></strong></div>
    <p>{idea.executive_summary}</p>
    <dl className="thought-impact"><div><dt>Predicted impact</dt><dd>{idea.predicted_impact}</dd></div><div><dt>Business relevance</dt><dd>{idea.business_relevance}</dd></div><div><dt>Architecture relevance</dt><dd>{idea.architecture_relevance}</dd></div></dl>
    <p className="muted">Writing style: {styleNames[idea.recommended_style]??idea.recommended_style}{idea.confidence_score!=null?` · Evidence confidence: ${idea.confidence_score}/100`:""}</p>
    <div className="thought-card-foot">
      <details><summary>Evidence and rationale ({idea.supporting_signals.length})</summary>
        <p><strong>{idea.framework}</strong> · {idea.rationale}</p>
        <dl className="idea-scores">{Object.entries(scores).map(([name,value])=><div key={name}><dt>{name}</dt><dd>{value}</dd></div>)}</dl>
        <p className="muted">Discussion: {idea.gap.discussion_level??"unknown"} · Importance: {idea.gap.importance_level} · Editorial sample: {idea.gap.sample_size}</p>
        <dl className="thought-impact">{Object.entries(idea.second_order_impacts).map(([key,value])=><div key={key}><dt>{key}</dt><dd>{value}</dd></div>)}</dl>
        {idea.supporting_signals.length>0 && <ul className="thought-sources">{idea.supporting_signals.map(signal=><li key={signal.url}><Link2 size={14} aria-hidden="true"/><div><a href={signal.url} target="_blank" rel="noreferrer">{signal.title}</a><span>{signal.source} · {signal.origin}{signal.date?` · ${signal.date.slice(0,10)}`:""}</span></div></li>)}</ul>}
      </details>
      <Button onClick={onArticle} disabled={starting}><FileText size={16}/> Generate article</Button>
    </div>
  </li>;
}

export function ThoughtLeadership({onArticleStarted}:{onArticleStarted:(id:string)=>void}) {
  const client=useQueryClient();
  const [view,setView]=useState<View>("Leading Ideas"), [query,setQuery]=useState(""), [runId,setRunId]=useState(""), [horizon,setHorizon]=useState("");
  const board=useQuery({queryKey:["thought-board"],queryFn:()=>api<Board>(),refetchInterval:q=>!q.state.data?.has_seeds||pending(q.state.data?.batch)?2200:60000});
  const run=useQuery({queryKey:["thought-run",runId],queryFn:()=>api<Batch>(`/runs/${runId}`),enabled:!!runId,refetchInterval:q=>pending(q.state.data)?1800:false});
  const generate=useMutation({mutationFn:()=>api<{id:string}>("/generate",{query}),onSuccess:({id})=>setRunId(id)});
  const article=useMutation({mutationFn:(id:string)=>api<{id:string}>("/article",{idea_id:id}),onSuccess:({id})=>{client.invalidateQueries({queryKey:["runs"]});onArticleStarted(id);}});
  const batch=runId?run.data:board.data?.batch;
  const busy=generate.isPending||pending(batch)||!!runId&&run.isPending;
  const cards=batch?.result?.cards??[];
  const filtered=(view==="Leading Ideas"?cards:cards.filter(card=>card.insight_type===view)).filter(card=>view!=="Predictions"||!horizon||card.horizon_months===Number(horizon)).slice(0,view==="Leading Ideas"?8:40);
  const error=generate.error??article.error??run.error??board.error;
  const renderCard=(idea:Idea)=><IdeaCard key={idea.id} idea={idea} onArticle={()=>article.mutate(idea.id)} starting={article.isPending}/>;
  return <section className="thought-leadership" aria-labelledby="thought-title">
    <div className="panel-title"><h2 id="thought-title">Thought Leadership</h2></div>
    <form className="idea-form" onSubmit={event=>{event.preventDefault();generate.mutate();}}>
      <label>Focus topic <span className="muted">Optional</span><input value={query} onChange={event=>setQuery(event.target.value)} maxLength={240} placeholder="e.g. Agent governance"/></label>
      <Button disabled={busy||!board.data?.has_seeds}><RefreshCw size={16}/> {busy?"Analyzing...":"Analyze ideas"}</Button>
    </form>
    {busy && <p className="idea-notice" role="status">Analyzing strategic implications and evidence...</p>}
    {!board.isPending&&!board.data?.has_seeds && <p className="idea-notice">Waiting for ideas from Topic Discovery.</p>}
    {(error||batch?.error) && <p className="error" role="alert">{error?.message??batch?.error}</p>}
    <nav className="idea-nav thought-nav" aria-label="Thought Leadership views">{views.map(item=><Button key={item} variant={item===view?"outline":"ghost"} aria-current={item===view?"page":undefined} onClick={()=>setView(item)}>{item}</Button>)}</nav>
    <div className="panel-title"><h3>{view}</h3>{view==="Predictions"&&<select aria-label="Prediction horizon" value={horizon} onChange={event=>setHorizon(event.target.value)}><option value="">All horizons</option>{[3,6,12,24].map(months=><option key={months} value={months}>{months} months</option>)}</select>}</div>
    {view==="Predictions"&&<p className="idea-notice">These scenarios are conditional. Confidence scores estimate evidence strength.</p>}
    {view==="Technology Radar" ? <div className="idea-radar">{maturity.map(label=>{
      const cluster=filtered.filter(card=>card.radar===label);
      return <section key={label} className="idea-radar-band"><h3>{label}<span>{cluster.length}</span></h3>{cluster.length?<ul>{cluster.map(renderCard)}</ul>:<p className="idea-empty">No qualifying signals.</p>}</section>;
    })}</div> : filtered.length ? <ul className="thought-cards">{filtered.map(renderCard)}</ul> : !busy&&<p className="idea-empty">No opportunities in this view for the current analysis.</p>}
  </section>;
}
