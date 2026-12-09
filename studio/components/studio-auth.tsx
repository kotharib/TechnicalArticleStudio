"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Layers3 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { publishingRequest } from "@/components/publishing-connections";

export type StudioUser = {id:string;name:string;role:string;provider:string;permissions:string[]};
export type StudioSession = {mode:"local"|"sso";user:StudioUser|null;providers:{id:string;label:string}[];bootstrap_roles?:boolean};
type Member = {id:string;display_name:string;role:string;provider:string};
const roles=["Admin","Editor","Author","Publisher","Reader"];

export function SignIn({session,error}:{session?:StudioSession;error?:Error|null}) {
  const start=useMutation({
    mutationFn:(id:string)=>publishingRequest<{authorization_url:string}>("auth/"+id+"/authorize",{}),
    onSuccess:result=>window.location.assign(result.authorization_url),
  });
  const failed=typeof window!=="undefined" && new URLSearchParams(window.location.search).has("signin");
  return <main className="studio-login">
    <section className="login-card" aria-labelledby="sign-in-title">
      <span className="brand-icon"><Layers3 size={22}/></span>
      <h1 id="sign-in-title">Technical Content Studio</h1>
      <p className="muted">Sign in to your private workspace.</p>
      {session?.providers.map(provider=><Button key={provider.id} variant="outline" disabled={start.isPending}
        onClick={()=>start.mutate(provider.id)}>Continue with {provider.label}</Button>)}
      {session && !session.providers.length && <p className="muted">A workspace administrator needs to configure a sign-in provider.</p>}
      {session?.mode==="local" && <Button variant="ghost" onClick={async()=>{
        await publishingRequest("auth/logout",{});
        window.location.assign("/");
      }}>Return to local workspace</Button>}
      {error || start.error || failed ? <p className="error" role="alert">{error?.message??start.error?.message??"Sign-in did not complete. Try again."}</p>:null}
    </section>
  </main>;
}

export function SignOut() {
  const query=useQueryClient();
  const logout=useMutation({
    mutationFn:()=>publishingRequest("auth/logout",{}),
    onSuccess:()=>{query.clear();window.location.assign("/");},
  });
  return <>
    <Button variant="outline" onClick={()=>logout.mutate()} disabled={logout.isPending}>Sign out</Button>
    {logout.error && <p className="error" role="alert">{logout.error.message}</p>}
  </>;
}

export function UserRoles({bootstrap=false}:{bootstrap?:boolean}) {
  const client=useQueryClient();
  const users=useQuery({queryKey:["studio-users"],queryFn:()=>publishingRequest<Member[]>("auth/users")});
  const update=useMutation({
    mutationFn:async ({id,role}:{id:string;role:string})=>{
      const response=await fetch("/api/studio/auth/users/"+id+"/role",{
        method:"PUT",headers:{"Content-Type":"application/json"},body:JSON.stringify({role}),
      });
      if (!response.ok) throw new Error((await response.json()).detail??"Role update failed.");
    },
    onSuccess:()=>{
      if (!bootstrap) void client.invalidateQueries({queryKey:["studio-users"]});
      void client.invalidateQueries({queryKey:["studio-session"]});
    },
  });
  return <div className="source-list">
    {(users.error||update.error) && <p className="error" role="alert">{(users.error??update.error)?.message}</p>}
    {bootstrap && update.isSuccess && <p role="status">First administrator appointed. Sign in with SSO to continue.</p>}
    {users.data?.map(user=><div className="source" key={user.id}>
      <div><strong>{user.display_name}</strong><p>{user.provider} · {user.id}</p></div>
      <select aria-label={"Role for "+user.display_name}
        value={bootstrap&&update.isSuccess&&update.variables?.id===user.id?"Admin":user.role}
        disabled={update.isPending||(bootstrap&&update.isSuccess)}
        onChange={event=>update.mutate({id:user.id,role:event.target.value})}>
        {roles.map(role=><option key={role} disabled={bootstrap&&role!=="Admin"&&role!==user.role}>{role}</option>)}
      </select>
    </div>)}
  </div>;
}
