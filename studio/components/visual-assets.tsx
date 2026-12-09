"use client";

import { useState, type FormEvent } from "react";
import { Download } from "lucide-react";
import { Button } from "@/components/ui/button";

export type VisualAsset = {
  asset_id:string;
  article_id:string;
  asset_type:string;
  platform:string|null;
  title:string;
  image_url:string;
  png_url:string;
  thumbnail_url:string;
  alt_text:string;
  caption:string;
  description:string;
  slide?:number|null;
};

export function ArticleVisual({asset}: {asset:VisualAsset}) {
  const [fallback,setFallback]=useState(false);
  const [unavailable,setUnavailable]=useState(false);
  return <span className="article-visual" role="figure" aria-label={asset.title}>
    {unavailable ? <span>Image temporarily unavailable</span> :
      <img src={fallback?asset.png_url:asset.image_url} alt={asset.alt_text} loading={asset.asset_type==="hero"?"eager":"lazy"}
        onError={()=>fallback?setUnavailable(true):setFallback(true)}/>}
    <span className="visual-caption">{asset.caption}</span>
  </span>;
}

export function VisualGallery({assets}:{assets:VisualAsset[]}) {
  return <ul className="visual-gallery">{assets.map(asset=><li key={asset.asset_id}>
    <a href={asset.image_url} target="_blank" rel="noreferrer" aria-label={"Open "+asset.title}>
      <img src={asset.thumbnail_url} alt={asset.alt_text} loading="lazy"/>
    </a>
    <div className="visual-card-copy">
      <span className="visual-kind">{asset.slide ? "Slide "+asset.slide : asset.platform ?? asset.asset_type.replaceAll("_"," ")}</span>
      <strong>{asset.title}</strong>
      <small>{asset.caption}</small>
      <div className="visual-downloads">
        <a href={asset.png_url+"?download=true"} aria-label={asset.title+" PNG"}><Download size={13} aria-hidden="true"/>PNG</a>
        <a href={asset.image_url+"?download=true"} aria-label={asset.title+" SVG"}><Download size={13} aria-hidden="true"/>SVG</a>
      </div>
    </div>
  </li>)}</ul>;
}

export function VisualSearch() {
  const [query,setQuery]=useState("");
  const [matches,setMatches]=useState<VisualAsset[]|null>(null);
  const [error,setError]=useState("");
  const [pending,setPending]=useState(false);
  async function search(event:FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError("");
    setPending(true);
    try {
      const response=await fetch("/api/studio/media/search?"+new URLSearchParams({q:query.trim()}));
      const result=await response.json();
      if (!response.ok) throw new Error(result.detail ?? "Visual search is unavailable.");
      setMatches(result);
    } catch (failure) {
      setMatches(null);
      setError(failure instanceof Error?failure.message:"Visual search is unavailable.");
    } finally {
      setPending(false);
    }
  }
  return <>
    <form className="visual-search" onSubmit={search}>
      <label>Search workspace images<input value={query} onChange={event=>setQuery(event.target.value)} maxLength={240}/></label>
      <Button type="submit" disabled={pending||query.trim().length<2}>{pending?"Searching…":"Search images"}</Button>
    </form>
    {error && <p className="error" role="alert">{error}</p>}
    {matches && (matches.length ? <VisualGallery assets={matches}/> : <p className="muted">No matching images.</p>)}
  </>;
}
