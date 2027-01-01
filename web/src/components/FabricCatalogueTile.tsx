"use client";

import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { publishedSwatch } from "@/lib/fabric-theme";
import { loadImageUrl } from "./FabricSwatchViewer";

export function FabricCatalogueTile({ slug, productId, product, name }: {
  slug: string; productId: string; product: Record<string, unknown>; name: string;
}) {
  const ref = useRef<HTMLAnchorElement>(null);
  const [url, setUrl] = useState("");
  const swatch = publishedSwatch(product);

  useEffect(() => {
    const abort = new AbortController();
    async function load() {
      try {
        const detail = await fetch(`/api/loomstack/public/catalogue/${encodeURIComponent(slug)}/products/${encodeURIComponent(productId)}`, { cache: "no-store", signal: abort.signal });
        if (!detail.ok) return;
        const data = await detail.json();
        const first = Array.isArray(data.images) ? data.images[0] : undefined;
        if (typeof first?.image_id !== "string") return;
        const imageUrl = await loadImageUrl(slug, first.image_id, abort.signal);
        if (!abort.signal.aborted) setUrl(imageUrl);
      } catch { /* use the real stored swatch or an unavailable-image state */ }
    }
    if (!ref.current || typeof IntersectionObserver === "undefined") {
      void load();
      return () => abort.abort();
    }
    const observer = new IntersectionObserver(entries => {
      if (entries.some(entry => entry.isIntersecting)) { observer.disconnect(); void load(); }
    }, { rootMargin: "100px" });
    observer.observe(ref.current);
    return () => { observer.disconnect(); abort.abort(); };
  }, [slug, productId]);

  return (
    <Link ref={ref} className="fabric-tile" href={`/catalogue/${slug}/${productId}`} aria-label={`View ${name} and apply its fabric colour`}>
      {url ? (
        // eslint-disable-next-line @next/next/no-img-element
        <img src={url} alt={name} loading="lazy" onError={() => setUrl("")} />
      ) : swatch ? <span className="solid-swatch" style={{ backgroundColor: swatch }} /> :
        <span className="fabric-placeholder">View fabric</span>}
      <span className="fabric-tile-label">View fabric &amp; colour</span>
    </Link>
  );
}
