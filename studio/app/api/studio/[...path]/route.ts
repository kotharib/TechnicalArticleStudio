import { randomBytes, timingSafeEqual } from "node:crypto";

type Context = { params: Promise<{ path: string[] }> };
const endpoints = /^(settings|author-profile|jobs(?:\/(?:with-references|draft|[0-9a-f-]{36}(?:\/(?:retry|resume|editorial-review|article|diagram-preview|lifecycle|quality-check|reading|improve|copilot-targets|lab|outline|audit|versions(?:\/\d{1,9})?))?))?|publications(?:\/(?:repurpose|[0-9a-f-]{36}\/(?:draft|publish|feedback|metrics|schedule|unschedule)))?|analytics|reading-analytics|knowledge|styles|discover)$/;
const oauthEndpoint = /^connections\/([a-z]+)\/(authorize|callback)$/;
const signInEndpoint = /^auth\/([a-z][a-z0-9-]{0,15})\/(authorize|callback)$/;
const adminEndpoint = /^admin\/(?:providers\/(?:auth|publish)\/[a-z][a-z0-9-]{0,15}|feature-flags|diagram-settings|improvement-settings)$/;
const userRoleEndpoint = /^auth\/users\/[0-9a-f-]{36}\/role$/;
const connectionAction = /^connections\/(?:[a-z]+\/connect|[0-9a-f-]{36}\/disconnect)$/;
const ideaEndpoints = /^ideas\/(?:trending|categories|recommended|radar|backlog|analytics|generate|save|article|runs\/[0-9a-f-]{36}|thought-leadership(?:\/(?:generate|article|runs\/[0-9a-f-]{36}))?)$/;
const diagramEndpoints = /^diagrams\/[0-9a-f-]{36}\/(?:svg|png|source)$/;
const visualEndpoints = /^media\/[0-9a-f-]{36}\/(?:svg|png|thumbnail)$/;
const maxUploadBytes = 21 * 1024 * 1024;

async function proxy(request: Request, context: Context) {
  const pass = process.env.STUDIO_WEB_PASSWORD;
  const sso = process.env.STUDIO_MODE==="production" || process.env.STUDIO_AUTH_MODE==="sso";
  const serviceKey = process.env.STUDIO_API_KEY;
  if (!serviceKey || serviceKey.length<32) return Response.json({detail:"Studio access is not configured."}, {status:503});
  if (!sso && pass) {
    const expected = Buffer.from(`Basic ${Buffer.from(`studio:${pass}`).toString("base64")}`);
    const provided = Buffer.from(request.headers.get("authorization") ?? "");
    if (expected.length !== provided.length || !timingSafeEqual(expected, provided)) {
      return new Response("Studio sign-in required", {status:401, headers:{"WWW-Authenticate":'Basic realm="Technical Content Studio"'}});
    }
  }
  const path = (await context.params).path.join("/");
  const ideaRequest = ideaEndpoints.test(path);
  const diagramRequest = diagramEndpoints.test(path) && request.method === "GET";
  const visualRequest = visualEndpoints.test(path) && request.method === "GET";
  const oauth = oauthEndpoint.exec(path);
  const signIn = signInEndpoint.exec(path);
  const signInStart = signIn?.[2]==="authorize" && request.method==="POST";
  const signInCallback = signIn?.[2]==="callback" && request.method==="GET";
  const logout = path==="auth/logout" && request.method==="POST";
  const authRequest = signInStart || signInCallback || logout ||
    ((path==="auth/session" || path==="auth/users") && request.method==="GET") ||
    (userRoleEndpoint.test(path) && request.method==="PUT");
  const adminRequest = (path==="admin/providers"&&request.method==="GET") || (adminEndpoint.test(path)&&request.method==="PUT");
  const oauthStart = oauth?.[2] === "authorize" && request.method === "POST";
  const oauthCallback = oauth?.[2] === "callback" && request.method === "GET";
  const connectionRequest = (path === "connections" && request.method === "GET") ||
    (connectionAction.test(path) && request.method === "POST") || oauthStart || oauthCallback;
  if (!ideaRequest && !diagramRequest && !visualRequest && !connectionRequest && !authRequest && !adminRequest && !(path === "media/search" && request.method === "GET") && !endpoints.test(path)) return Response.json({detail:"Route not found."}, {status:404});
  const writing = !["GET", "HEAD"].includes(request.method);
  const origin = request.headers.get("origin");
  if (writing && (origin || connectionRequest || authRequest || adminRequest || sso || /(?:^|;\s*)studio_session=/.test(request.headers.get("cookie")??""))) {
    try {
      const expected = sso && process.env.STUDIO_SSO_ORIGIN ? new URL(process.env.STUDIO_SSO_ORIGIN).origin : undefined;
      if (!origin || (expected ? new URL(origin).origin!==expected : new URL(origin).host!==request.headers.get("host"))) throw new Error();
    } catch {
      return Response.json({detail:"Cross-origin write rejected."}, {status:403});
    }
  }
  try {
    const upstream = process.env.STUDIO_API_URL ?? "http://127.0.0.1:8000";
    const uploading = path === "jobs/with-references" && request.method === "POST";
    const contentType = request.headers.get("content-type") ?? "";
    if (uploading && !contentType.startsWith("multipart/form-data;")) {
      return Response.json({detail:"Send the reference files as form data."}, {status:415});
    }
    if (uploading && Number(request.headers.get("content-length")) > maxUploadBytes) {
      return Response.json({detail:"The reference upload is too large."}, {status:413});
    }
    const uploadBody = uploading ? await request.arrayBuffer() : undefined;
    if (uploadBody && uploadBody.byteLength > maxUploadBytes) {
      return Response.json({detail:"The reference upload is too large."}, {status:413});
    }
    const headers = new Headers({"Content-Type":uploading ? contentType : "application/json", "X-Studio-Key":serviceKey});
    const requestCookies = (request.headers.get("cookie")??"").split(";").map(item=>item.trim());
    const cookie = (name:string)=>requestCookies.find(item=>item.startsWith(name+"="))?.slice(name.length+1);
    const session = cookie("studio_session");
    if (session && /^[A-Za-z0-9_-]{43}$/.test(session)) headers.set("X-Studio-Session",session);
    if (diagramRequest && path.endsWith("/source")) headers.set("X-Studio-Editor-Key", request.headers.get("x-studio-editor-key") ?? "");
    const cookieName = signIn ? "studio_login_"+signIn[1] : oauth ? "studio_oauth_"+oauth[1] : "";
    const browser = oauthStart || signInStart ? randomBytes(32).toString("base64url") :
      oauthCallback || signInCallback ? cookie(cookieName) : undefined;
    if (browser && /^[A-Za-z0-9_-]{43}$/.test(browser)) headers.set("X-Studio-OAuth-Browser",browser);
    const options: RequestInit = {
      method:request.method, cache:"no-store", redirect:"manual",
      signal:AbortSignal.timeout(path.endsWith("/diagram-preview") ? 300000 : uploading || connectionRequest || authRequest || path.endsWith("/metrics") ? 90000 : 12000),
      headers,
      body:uploadBody ?? (writing ? await request.text() : undefined),
    };
    const response = await fetch(`${upstream}/${ideaRequest ? "api" : "v1"}/${path}${new URL(request.url).search}`, options);
    const resultHeaders = new Headers({"Content-Type":"application/json","Cache-Control":"no-store"});
    const cookieOptions = "; Path=/api/studio/"+(signIn?"auth":"connections")+"; HttpOnly; SameSite=Lax"+
      (process.env.STUDIO_MODE==="production" || new URL(request.url).protocol==="https:" ||
        process.env.STUDIO_SSO_ORIGIN?.startsWith("https:") ? "; Secure" : "");
    if ((oauthStart || signInStart) && response.ok && browser) resultHeaders.set("Set-Cookie",cookieName+"="+browser+cookieOptions+"; Max-Age=600");
    if (oauthCallback && response.status===303) {
      const outcome=response.headers.get("location");
      resultHeaders.set("Location",outcome==="/?publishing=connected" ? outcome : "/?publishing=connection-failed");
      resultHeaders.set("Set-Cookie",cookieName+"="+cookieOptions+"; Max-Age=0");
      resultHeaders.set("Referrer-Policy","no-referrer");
    }
    if (signInCallback && response.status===303) {
      resultHeaders.set("Location",response.headers.get("location")==="/" ? "/" : "/?signin=failed");
      resultHeaders.append("Set-Cookie",cookieName+"="+cookieOptions+"; Max-Age=0");
      resultHeaders.set("Referrer-Policy","no-referrer");
    }
    if (signInCallback || logout) for (const value of response.headers.getSetCookie()) {
      if (value.startsWith("studio_session=")) resultHeaders.append("Set-Cookie",value);
    }
    if (diagramRequest || visualRequest) for (const key of ["Content-Type", "Cache-Control", "Content-Security-Policy", "X-Content-Type-Options", "Content-Disposition"]) {
      const value=response.headers.get(key);
      if (value) resultHeaders.set(key,value);
    }
    return new Response(response.body, {status:response.status, headers:resultHeaders});
  } catch {
    return Response.json({detail:"Studio API is unavailable."}, {status:503});
  }
}

export { proxy as GET, proxy as POST, proxy as PUT };
