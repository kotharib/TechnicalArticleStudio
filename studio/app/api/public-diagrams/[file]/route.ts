export async function GET(_:Request, {params}:{params:Promise<{file:string}>}) {
  const {file}=await params;
  if (!/^[0-9a-f-]{36}\.png$/.test(file)) return new Response(null,{status:404});
  try {
    const api=process.env.STUDIO_API_URL??"http://127.0.0.1:8000";
    const result=await fetch(`${api}/public/diagrams/${file}`,{cache:"no-store",signal:AbortSignal.timeout(10000)});
    if (!result.ok || result.headers.get("content-type")!=="image/png") return new Response(null,{status:404});
    return new Response(result.body,{headers:{"Content-Type":"image/png","X-Content-Type-Options":"nosniff","Cache-Control":"public, max-age=3600"}});
  } catch {
    return new Response(null,{status:503});
  }
}
