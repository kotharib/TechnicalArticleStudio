from urllib.parse import quote

from markdown_it import MarkdownIt

import publishing_accounts as accounts


def _request(client, method, url, **options):
    response = client.request(method, url, **options)
    response.raise_for_status()
    return response.json()


def _bearer(credentials):
    return {"Authorization":"Bearer "+credentials["token"]}


def _bluesky_headers(credentials):
    return {"Authorization":"Bearer "+credentials["access"]}


def publish(client, platform, title, body, credentials):
    if platform == "Ghost":
        site = accounts._site(credentials["site"],"ghost")
        html = MarkdownIt("commonmark", {"html":False}).render(body)
        payload = _request(client,"POST",site+"/ghost/api/admin/posts/",params={"source":"html"},
            headers=accounts.ghost_headers(credentials["token"]),
            json={"posts":[{"title":title,"html":html,"status":"published"}]})
        return payload["posts"][0]["url"]
    if platform == "Bluesky":
        payload = _request(client,"POST","https://bsky.social/xrpc/com.atproto.repo.createRecord",
            headers=_bluesky_headers(credentials),json={"repo":credentials["did"],"collection":"app.bsky.feed.post",
                "record":{"$type":"app.bsky.feed.post","text":body,"createdAt":accounts.store.now().isoformat()}})
        return payload["uri"]
    headers = _bearer(credentials)
    if platform == "X":
        return _request(client,"POST","https://api.x.com/2/tweets",headers=headers,json={"text":body})["data"]["id"]
    if platform == "Facebook Pages":
        graph = "https://graph.facebook.com/"+accounts.graph_version()
        page = quote(credentials["identity"],safe="")
        return _request(client,"POST",f"{graph}/{page}/feed",headers=headers,json={"message":body})["id"]
    if platform == "Threads":
        endpoint = "https://graph.threads.net"
        container = _request(client,"POST",endpoint+"/me/threads",headers=headers,
                             data={"media_type":"TEXT","text":body})["id"]
        return _request(client,"POST",endpoint+"/me/threads_publish",headers=headers,data={"creation_id":container})["id"]
    raise accounts.ConnectionError("This platform is available for export.")


def collect_metrics(client, platform, remote, credentials):
    identifier = quote(remote, safe="")
    if platform == "Dev.to":
        headers = {"api-key":credentials["token"]}
        article = None
        for page in range(1, 4):
            records = _request(client,"GET","https://dev.to/api/articles/me/published",headers=headers,params={"page":page,"per_page":100})
            article = next((record for record in records if str(record["id"]) == remote), None)
            if article or len(records) < 100:
                break
        if article is None:
            article = _request(client,"GET","https://dev.to/api/articles/"+identifier,headers=headers)
        return _counts(article, {"page_views_count":"views","positive_reactions_count":"likes","comments_count":"comments"})
    if platform == "Bluesky":
        payload = _request(client,"GET","https://public.api.bsky.app/xrpc/app.bsky.feed.getPosts",params={"uris":remote})
        posts = payload.get("posts") or []
        return _counts(posts[0],{"likeCount":"likes","replyCount":"comments","repostCount":"shares"}) if posts else {}
    if platform == "X":
        data = _request(client,"GET","https://api.x.com/2/tweets/"+identifier,headers=_bearer(credentials),
                        params={"tweet.fields":"public_metrics"})["data"].get("public_metrics",{})
        return _counts(data,{"like_count":"likes","reply_count":"comments","retweet_count":"shares","impression_count":"impressions"})
    if platform == "Threads":
        data = _request(client,"GET","https://graph.threads.net/"+identifier+"/insights",headers=_bearer(credentials),
                        params={"metric":"views,likes,replies,reposts"})["data"]
        metrics = {item["name"]:item["values"][0]["value"] for item in data if item.get("values")}
        return _counts(metrics,{"views":"views","likes":"likes","replies":"comments","reposts":"shares"})
    if platform == "Facebook Pages":
        base = "https://graph.facebook.com/"+accounts.graph_version()+"/"+identifier
        data = _request(client,"GET",base,headers=_bearer(credentials),params={
            "fields":"reactions.limit(0).summary(true),comments.limit(0).summary(true),shares"})
        metrics = {
            "likes":data.get("reactions",{}).get("summary",{}).get("total_count"),
            "comments":data.get("comments",{}).get("summary",{}).get("total_count"),
            "shares":data.get("shares",{}).get("count"),
        }
        return {key:value for key,value in metrics.items() if type(value) is int and value >= 0}
    return {}


def _counts(data, fields):
    return {target:data[source] for source,target in fields.items() if type(data.get(source)) is int and data[source] >= 0}
