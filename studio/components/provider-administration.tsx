"use client";

import { useState, type FormEvent } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Button } from "@/components/ui/button";

type Purpose = "auth"|"publish";
type Protocol = "oidc"|"oauth2"|"manual"|"export";
type Definition = {
  name:string;protocol:Protocol;enabled:boolean;client_id:string;redirect_url:string;scopes:string;
  authorization_endpoint:string;token_endpoint:string;userinfo_endpoint:string;issuer:string;jwks_endpoint:string;
  subject_claim:string;tenant_id:string;pkce:boolean;publish_allowed:boolean;analytics_allowed:boolean;
  publish_scopes:string;analytics_scopes:string;api_version:string;approved_site_hosts:string;
};
type Provider = Definition & {purpose:Purpose;slug:string;has_secret:boolean;managed:boolean;preset:boolean};
const diagramOptions = {automatic:"Automatic diagram generation",mermaid:"Enable Mermaid",drawio:"Enable Draw.io",require_architecture:"Require architecture diagram",validate_before_completion:"Validate before completion",brand:"Apply brand theme",editing:"Allow manual editing",block_failure:"Block publishing on diagram failure"};
type DiagramPolicy = Record<keyof typeof diagramOptions,boolean> & {preferred:string;retries:number};
type Registry = {improvement_settings:ImprovementPolicy;diagram_settings:DiagramPolicy;providers:Provider[];flags:Record<string,boolean>;auth_origin:string;publishing_origin:string};
const improvementOptions={diagrams:"Automatic diagram improvement",mermaid:"Mermaid improvement",drawio:"Draw.io improvement",images:"Image improvement",practical:"Practical examples and labs",humanization:"Humanization"};
type ImprovementPolicy=Record<keyof typeof improvementOptions,boolean>&{default_mode:string;require_changes:boolean;require_preview:boolean;max_attempts:number;minimum_quality:number;maximum_score_drop:number};
const flagNames:Record<string,string>={
  require_sso:"Require sign-in",account_connections:"Allow new account connections",direct_publishing:"Allow direct publishing",
  scheduling:"Allow scheduling",platform_analytics:"Allow analytics updates",world_class_content:"Enable World Class Content Mode",
};

async function request<T>(path:string,body?:unknown):Promise<T> {
  const response=await fetch("/api/studio/admin/"+path,body===undefined?{cache:"no-store"}:{
    method:"PUT",headers:{"Content-Type":"application/json"},body:JSON.stringify(body),
  });
  const data=await response.json();
  if (!response.ok) throw new Error(typeof data.detail==="string"?data.detail:"The provider settings could not be saved.");
  return data;
}

function newProvider(protocol:Protocol):Provider {
  return {purpose:"auth",slug:"",preset:false,has_secret:false,managed:false,name:"",protocol,enabled:false,
    client_id:"",redirect_url:"",scopes:protocol==="oidc"?"openid profile":"",
    authorization_endpoint:"",token_endpoint:"",userinfo_endpoint:"",issuer:"",jwks_endpoint:"",
    subject_claim:"sub",tenant_id:"",pkce:true,publish_allowed:true,analytics_allowed:true,
    publish_scopes:"",analytics_scopes:"",api_version:"",approved_site_hosts:""};
}

function ProviderEditor({provider,origin,onClose}:{provider:Provider;origin:string;onClose:()=>void}) {
  const query=useQueryClient();
  const [slug,setSlug]=useState(provider.slug);
  const [saved,setSaved]=useState(false);
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState("");
  const [clear,setClear]=useState(false);
  const isOAuth=["oauth2","oidc"].includes(provider.protocol);
  const isPub=provider.purpose==="publish";
  const redirect=origin+"/api/studio/"+(isPub?"connections":"auth")+"/"+(slug||"your-provider")+"/callback";
  async function submit(event:FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const fields=new FormData(event.currentTarget);
    const {purpose,slug:original,preset,has_secret,managed,...config}=provider;
    const data={...config,enabled:fields.has("enabled")};
    for (const key of Object.keys(config)) {
      const value=fields.get(key);
      if (typeof value==="string") Object.assign(data,{[key]:value.trim()});
    }
    if (isPub) {
      data.publish_allowed=fields.has("publish_allowed");
      data.analytics_allowed=fields.has("analytics_allowed");
    }
    const secret=String(fields.get("client_secret")??"");
    const secretInput=event.currentTarget.elements.namedItem("client_secret");
    if (secretInput instanceof HTMLInputElement) secretInput.value="";
    setBusy(true);setError("");setSaved(false);
    try {
      await request("providers/"+purpose+"/"+(original||slug),{config:data,client_secret:secret,clear_secret:clear});
      await Promise.all([
        query.invalidateQueries({queryKey:["provider-registry"]}),
        query.invalidateQueries({queryKey:["settings"]}),
        query.invalidateQueries({queryKey:["publishing-connections"]}),
      ]);
      setClear(false);
      setSaved(true);
      if (!original) onClose();
    } catch (failure) {
      setError(failure instanceof Error?failure.message:"The provider settings could not be saved.");
    } finally {
      setBusy(false);
    }
  }
  return <form className="form provider-editor" onSubmit={submit}>
    <div className="form-grid">
      <label>Provider name<input name="name" defaultValue={provider.name} maxLength={80} required/></label>
      {!provider.slug && <label>Provider slug<input value={slug} onChange={event=>setSlug(event.target.value)}
        pattern="[a-z][a-z0-9-]{0,15}" maxLength={16} required/></label>}
      <label className="check"><input name="enabled" type="checkbox" defaultChecked={provider.enabled}/> Enabled</label>
    </div>
    {isOAuth && <>
      <div className="form-grid">
        <label>Client ID<input name="client_id" defaultValue={provider.client_id} maxLength={250}/></label>
        <label>Client secret<input name="client_secret" type="password" autoComplete="new-password" disabled={clear}
          placeholder={provider.has_secret?"Stored. Enter a replacement to change it.":"Enter the provider secret"}/></label>
      </div>
      {provider.has_secret && <label className="check"><input type="checkbox" checked={clear}
        onChange={event=>setClear(event.target.checked)}/> Clear stored client secret</label>}
      <label>Redirect URL<input name="redirect_url" placeholder={redirect} defaultValue={provider.redirect_url}/></label>
      <p className="muted">Register this callback with the provider. <code>{redirect}</code></p>
      <label>Scopes<input name="scopes" defaultValue={provider.scopes}/></label>
      <label>Authorization endpoint<input name="authorization_endpoint" defaultValue={provider.authorization_endpoint}/></label>
      <label>Token endpoint<input name="token_endpoint" defaultValue={provider.token_endpoint}/></label>
      <label>User info endpoint<input name="userinfo_endpoint" defaultValue={provider.userinfo_endpoint}/></label>
      {provider.protocol==="oidc" && <>
        <label>Issuer<input name="issuer" defaultValue={provider.issuer}/></label>
        <label>JWKS endpoint<input name="jwks_endpoint" defaultValue={provider.jwks_endpoint}/></label>
      </>}
      {!isPub && <label>Stable subject claim<input name="subject_claim" defaultValue={provider.subject_claim} maxLength={80} required/></label>}
      {provider.slug==="entra" && <label>Entra tenant ID<input name="tenant_id" defaultValue={provider.tenant_id}/></label>}
      {["linkedin","facebook"].includes(provider.slug) && <label>API version<input name="api_version" defaultValue={provider.api_version}/></label>}
    </>}
    {isPub && <>
      <label className="check"><input name="publish_allowed" type="checkbox" defaultChecked={provider.publish_allowed}/> Allow publishing</label>
      <label className="check"><input name="analytics_allowed" type="checkbox" defaultChecked={provider.analytics_allowed}/> Allow analytics</label>
      {isOAuth && <div className="form-grid">
        <label>Publishing scopes<input name="publish_scopes" defaultValue={provider.publish_scopes}/></label>
        <label>Analytics scopes<input name="analytics_scopes" defaultValue={provider.analytics_scopes}/></label>
      </div>}
      {["wordpress","ghost"].includes(provider.slug) && <label>Approved site hostnames<input name="approved_site_hosts"
        defaultValue={provider.approved_site_hosts} placeholder="example.com, blog.example.org"/></label>}
    </>}
    {error && <p className="error" role="alert">{error}</p>}
    {saved && <p role="status">Provider saved.</p>}
    <div className="publishing-actions"><Button disabled={busy}>Save provider</Button>
      <Button type="button" variant="outline" onClick={onClose}>Close</Button></div>
  </form>;
}

function DiagramSettingsForm({policy}:{policy:DiagramPolicy}) {
  const query=useQueryClient();
  const [notice,setNotice]=useState("");
  const [busy,setBusy]=useState(false);
  async function save(event:FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const data=new FormData(event.currentTarget);
    setBusy(true);setNotice("");
    try {
      await request("diagram-settings",{...Object.fromEntries(Object.keys(diagramOptions).map(k=>[k,data.has(k)])),preferred:data.get("preferred"),retries:Number(data.get("retries"))});
      await Promise.all(["provider-registry","settings"].map(name=>query.invalidateQueries({queryKey:[name]})));
      setNotice("Diagram settings saved.");
    } catch (e) {setNotice(e instanceof Error?e.message:"Save failed.");}
    finally {setBusy(false);}
  }
  return <section className="panel"><div className="panel-title"><h2>Article Generation</h2></div>
    <form onSubmit={save} className="form"><h3>Diagram Settings</h3>
      <label>Preferred format<select name="preferred" defaultValue={policy.preferred}>
        <option value="auto">Automatic</option><option value="mermaid">Mermaid</option><option value="drawio">Draw.io</option><option value="none">Disabled</option></select></label>
      {Object.entries(diagramOptions).map(([k,label])=><label className="check" key={k}><input type="checkbox" name={k} defaultChecked={policy[k as keyof typeof diagramOptions]}/>{label}</label>)}
      <label>Retries per diagram<input name="retries" type="number" min="0" max="3" required defaultValue={policy.retries}/></label>
      <Button disabled={busy}>Save diagram settings</Button>{notice&&<p role="status">{notice}</p>}
    </form></section>;
}

export function ProviderAdministration() {
  const query=useQueryClient();
  const settings=useQuery({queryKey:["provider-registry"],queryFn:()=>request<Registry>("providers")});
  const [purpose,setPurpose]=useState<Purpose>("auth");
  const [selected,setSelected]=useState<string|null>(null);
  const [newType,setNewType]=useState<Protocol|null>(null);
  const [flagNotice,setFlagNotice]=useState("");
  const [flagBusy,setFlagBusy]=useState(false);
  const rows=settings.data?.providers.filter(item=>item.purpose===purpose)??[];
  const selectedProvider=newType?newProvider(newType):rows.find(item=>item.slug===selected);
  async function saveFlags(event:FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const data=new FormData(event.currentTarget);
    setFlagBusy(true);setFlagNotice("");
    try {
      await request("feature-flags",Object.fromEntries(Object.keys(flagNames).map(name=>[name,data.has(name)])));
      await Promise.all(["provider-registry","settings","publishing-connections"].map(name=>query.invalidateQueries({queryKey:[name]})));
      setFlagNotice("Feature flags saved.");
    } catch (failure) {
      setFlagNotice(failure instanceof Error?failure.message:"The feature flags could not be saved.");
    } finally {
      setFlagBusy(false);
    }
  }
  return <>
    <section className="panel">
      <div className="panel-title"><h2>Authentication &amp; Providers</h2></div>
      <div className="provider-toolbar publishing-actions">
        <Button variant={purpose==="auth"?"default":"outline"} onClick={()=>{setPurpose("auth");setSelected(null);setNewType(null);}}>Sign-in providers</Button>
        <Button variant={purpose==="publish"?"default":"outline"} onClick={()=>{setPurpose("publish");setSelected(null);setNewType(null);}}>Publishing providers</Button>
        {purpose==="auth" && <><Button variant="outline" onClick={()=>{setSelected(null);setNewType("oauth2");}}>Add OAuth2</Button>
          <Button variant="outline" onClick={()=>{setSelected(null);setNewType("oidc");}}>Add OIDC</Button></>}
      </div>
      {settings.error && <p className="error" role="alert">{settings.error.message}</p>}
      <div className="source-list">{rows.map(provider=><div className="source" key={provider.slug}>
        <div><strong>{provider.name}</strong><p>{provider.enabled?"Enabled":"Disabled"} · {provider.protocol.toUpperCase()}{provider.has_secret?" · Secret stored":""}</p></div>
        <Button variant="outline" aria-label={"Configure "+provider.name} onClick={()=>{setNewType(null);setSelected(provider.slug);}}>Configure</Button>
      </div>)}</div>
      {selectedProvider && settings.data && <ProviderEditor key={purpose+(selectedProvider.slug||newType)} provider={selectedProvider}
        origin={purpose==="auth"?settings.data.auth_origin:settings.data.publishing_origin}
        onClose={()=>{setSelected(null);setNewType(null);}}/>}
    </section>
    {settings.data?.diagram_settings && <DiagramSettingsForm policy={settings.data.diagram_settings}/>}
    {settings.data?.improvement_settings&&<ImprovementSettingsForm policy={settings.data.improvement_settings}/>}
    {settings.data && <section className="panel">
      <div className="panel-title"><h2>Feature flags</h2></div>
      <form className="form" onSubmit={saveFlags}>
        {Object.entries(flagNames).map(([name,label])=><label className="check" key={name}>
          <input type="checkbox" name={name} defaultChecked={settings.data?.flags[name]}/>{label}</label>)}
        <Button disabled={flagBusy}>Save feature flags</Button>
        {flagNotice && <p role="status">{flagNotice}</p>}
      </form>
    </section>}
  </>;
}

function ImprovementSettingsForm({policy}:{policy:ImprovementPolicy}) {
  const query=useQueryClient();const [notice,setNotice]=useState("");const [busy,setBusy]=useState(false);
  async function save(event:FormEvent<HTMLFormElement>) {
    event.preventDefault();const data=new FormData(event.currentTarget);setBusy(true);setNotice("");
    try {
      await request("improvement-settings",{...Object.fromEntries(Object.keys(improvementOptions).map(k=>[k,data.has(k)])),
        default_mode:data.get("default_mode"),require_changes:true,require_preview:true,max_attempts:Number(data.get("max_attempts")),
        minimum_quality:Number(data.get("minimum_quality")),maximum_score_drop:Number(data.get("maximum_score_drop"))});
      await query.invalidateQueries({queryKey:["provider-registry"]});setNotice("Improvement settings saved.");
    } catch(e) {setNotice(e instanceof Error?e.message:"Save failed.");} finally {setBusy(false);}
  }
  return <section className="panel"><div className="panel-title"><h2>Article Improvement</h2></div><form className="form" onSubmit={save}>
    <label>Default improvement mode<select name="default_mode" defaultValue={policy.default_mode}>{["complete","quick","deep","visual","practical"].map(m=><option key={m} value={m}>{m} improve</option>)}</select></label>
    {Object.entries(improvementOptions).map(([k,label])=><label className="check" key={k}><input type="checkbox" name={k} defaultChecked={policy[k as keyof typeof improvementOptions]}/>{label}</label>)}
    <label className="check"><input type="checkbox" checked disabled/>Require actual change verification</label>
    <label className="check"><input type="checkbox" checked disabled/>Require preview before apply</label>
    <label>Maximum attempts per action<input name="max_attempts" type="number" min="1" max="4" defaultValue={policy.max_attempts} required/></label>
    <label>Minimum evaluated quality (0 disables threshold)<input name="minimum_quality" type="number" min="0" max="100" defaultValue={policy.minimum_quality} required/></label>
    <label>Maximum evaluated score drop<input name="maximum_score_drop" type="number" min="0" max="100" defaultValue={policy.maximum_score_drop} required/></label>
    <Button disabled={busy}>Save improvement settings</Button>{notice&&<p role="status">{notice}</p>}
  </form></section>;
}
