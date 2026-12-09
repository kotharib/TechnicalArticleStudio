"use client";

import { type FormEvent, useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Button } from "@/components/ui/button";

export type PublishingAccount = {id:string;label:string;status:string;expires_at:string|null;method:"oauth"|"manual"};
export type PublishingProvider = {
  slug:string;
  platform:string;
  label?:string;
  enabled?:boolean;
  oauth:boolean;
  manual:boolean;
  export_only:boolean;
  encryption_configured:boolean;
  metrics:boolean;
  fields:{name:string;label:string;secret:boolean}[];
  oauth_fields?:{name:string;label:string;secret:boolean}[];
  accounts:PublishingAccount[];
};

export async function publishingRequest<T>(path:string, body?:unknown):Promise<T> {
  const response=await fetch("/api/studio/"+path,body===undefined?undefined:{
    method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body),
  });
  const data=await response.json();
  if (!response.ok) throw new Error(typeof data.detail==="string"?data.detail:data.detail?.[0]?.msg??"Request failed.");
  return data;
}

function ConnectionForm({provider,account,onDone}:{provider:PublishingProvider;account?:PublishingAccount;onDone:()=>void}) {
  const query=useQueryClient();
  const [method,setMethod]=useState(account?.method??(provider.oauth?"oauth":"manual"));
  const [pending,setPending]=useState(false);
  const [error,setError]=useState("");
  const oauth=method==="oauth";
  const fields=oauth?(provider.oauth_fields??provider.fields):provider.fields;
  async function submit(event:FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const values=Object.fromEntries(Array.from(new FormData(event.currentTarget),([key,value])=>[key,String(value)]));
    event.currentTarget.reset();
    setPending(true);
    setError("");
    try {
      const result=await publishingRequest<{authorization_url?:string}>(
        "connections/"+provider.slug+(oauth?"/authorize":"/connect"),{credentials:values,reauthorize:account?.id},
      );
      if (result.authorization_url) {
        window.location.assign(result.authorization_url);
      } else {
        void query.invalidateQueries({queryKey:["publishing-connections"]});
        onDone();
      }
    } catch (failure) {
      setError(failure instanceof Error?failure.message:"Connection failed.");
    } finally {
      setPending(false);
    }
  }
  return <form className="connection-form" onSubmit={submit}>
    {!account && provider.oauth && provider.manual && <label>Connection method<select disabled={pending} value={method}
      onChange={event=>setMethod(event.target.value as "oauth"|"manual")}><option value="oauth">OAuth authorization</option>
      <option value="manual">{provider.slug==="wordpress"?"Self-hosted application password":"Existing integration token"}</option></select></label>}
    {fields.map(field=><label key={field.name}>{field.label}
      <input type={field.secret?"password":"text"} name={field.name} required
        maxLength={field.secret?8192:320} autoComplete="off" spellCheck={false} disabled={pending}/>
    </label>)}
    <div className="publishing-actions">
      <Button type="submit" disabled={pending}>{pending?"Connecting…":oauth?"Continue to "+provider.platform:"Verify and connect"}</Button>
      <Button type="button" variant="outline" onClick={onDone} disabled={pending}>Cancel</Button>
    </div>
    {error && <p className="error" role="alert">{error}</p>}
  </form>;
}

export function PublishingConnections({providers,legacy}:{providers:PublishingProvider[];legacy:Record<string,boolean>}) {
  const [open,setOpen]=useState<{slug:string;account?:PublishingAccount}|null>(null);
  const query=useQueryClient();
  const disconnect=useMutation({
    mutationFn:(account:string)=>publishingRequest("connections/"+account+"/disconnect",{}),
    onSuccess:()=>query.invalidateQueries({queryKey:["publishing-connections"]}),
  });
  return <div className="connection-list">
    {providers[0] && !providers[0].encryption_configured && <p className="muted">Set STUDIO_PUBLISHING_KEY on the backend to enable account connections.</p>}
    {disconnect.error && <p className="error" role="alert">{disconnect.error.message}</p>}
    {providers.map(provider=>{
      const canConnect=provider.oauth||provider.manual;
      const legacyAvailable=legacy[provider.platform];
      const note=provider.enabled===false?"Disabled by administrator":provider.export_only?"Markdown export":
        !canConnect&&provider.encryption_configured?"App configuration required":
        !canConnect?"Connection setup required":"No connected account";
      return <article className="connection-card" key={provider.slug}>
        <div className="connection-heading">
          <h3>{provider.label??provider.platform}</h3>
          {canConnect && <Button variant="outline" onClick={()=>setOpen({slug:provider.slug})}>Connect account</Button>}
        </div>
        {!provider.accounts.length && <p className="muted">{legacyAvailable?"Configured by the workspace":note}</p>}
        {provider.slug==="medium"&&canConnect && <p className="muted">Requires an existing Medium integration token.</p>}
        {provider.accounts.map(account=><div className="connection-account" key={account.id}>
          <div><strong>{account.label}</strong><span>{account.status==="connected"?"Connected":account.status==="expired"?"Token refresh due":"Reauthorization required"}</span>
            {account.expires_at && <span>Token expiry {new Date(account.expires_at).toLocaleString()}</span>}</div>
          <div className="publishing-actions">
            {(account.method==="oauth"?provider.oauth:provider.manual) && <Button variant="outline" onClick={()=>setOpen({slug:provider.slug,account})}>Reauthorize</Button>}
            <Button variant="ghost" disabled={disconnect.isPending} onClick={()=>{
              if (window.confirm("Disconnect "+account.label+"? Pending posts tied to this connection will stop.")) disconnect.mutate(account.id);
            }}>Disconnect</Button>
          </div>
        </div>)}
        {open?.slug===provider.slug && <ConnectionForm key={open.account?.id??provider.slug} provider={provider} account={open.account} onDone={()=>setOpen(null)}/>}
      </article>;
    })}
  </div>;
}
