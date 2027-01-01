"use client";

import { useEffect, useRef, useState } from "react";
import { Button } from "@astryxdesign/core/Button";
import { useFabricTheme } from "./FabricThemeProvider";
import { dominantFabricColor, publishedSwatch, DEFAULT_FABRIC_COLOR } from "@/lib/fabric-theme";

type FabricImage = { image_id: string; cover?: boolean };

export async function loadImageUrl(slug: string, id: string, signal: AbortSignal): Promise<string> {
  const res = await fetch(`/api/loomstack/public/catalogue/${encodeURIComponent(slug)}/images/${encodeURIComponent(id)}`, { signal, cache: "no-store" });
  if (!res.ok) throw new Error("Image unavailable");
  const data = await res.json();
  const url = new URL(data.url);
  if (url.protocol !== "https:" && url.protocol !== "http:") throw new Error("Invalid image URL");
  return url.href;
}

function sampleImage(url: string, signal: AbortSignal): Promise<string | null> {
  return new Promise(resolve => {
    const image = new Image();
    let finished = false;
    const finish = (value: string | null) => {
      if (finished) return;
      finished = true;
      clearTimeout(timer);
      signal.removeEventListener("abort", abort);
      image.onload = null;
      image.onerror = null;
      resolve(value);
    };
    const abort = () => finish(null);
    const timer = setTimeout(() => finish(null), 7000);
    signal.addEventListener("abort", abort, { once: true });
    if (signal.aborted) { finish(null); return; }
    image.crossOrigin = "anonymous";
    image.onload = () => {
      try {
        const canvas = document.createElement("canvas");
        canvas.width = canvas.height = 48;
        const ctx = canvas.getContext("2d", { willReadFrequently: true });
        if (!ctx) { finish(null); return; }
        ctx.drawImage(image, 0, 0, 48, 48);
        finish(dominantFabricColor(ctx.getImageData(0, 0, 48, 48).data));
      } catch { finish(null); }
    };
    image.onerror = () => finish(null);
    image.src = url;
  });
}

export function FabricSwatchViewer({ slug, product, name }: { slug: string; product: Record<string, unknown>; name: string }) {
  const images = Array.isArray(product.images) ? product.images.filter((image): image is FabricImage => typeof image?.image_id === "string") : [];
  const [selected, setSelected] = useState(images[0]?.image_id ?? "");
  const [url, setUrl] = useState("");
  const [status, setStatus] = useState("");
  const [loading, setLoading] = useState(false);
  const [imageFailed, setImageFailed] = useState(false);
  const { setColor, reset } = useFabricTheme();
  const controller = useRef<AbortController | null>(null);
  const swatch = publishedSwatch(product);

  async function selectFabric(id: string) {
    controller.current?.abort();
    const request = new AbortController();
    controller.current = request;
    setSelected(id);
    setUrl("");
    setImageFailed(false);
    setLoading(true);
    setStatus("");
    if (swatch) setColor(swatch);
    else setColor(DEFAULT_FABRIC_COLOR);
    try {
      if (!id) {
        setStatus(swatch ? "Published fabric colour applied." : "No fabric colour or image is available. Default theme retained.");
        return;
      }
      const imageUrl = await loadImageUrl(slug, id, request.signal);
      if (request.signal.aborted) return;
      setUrl(imageUrl);
      const sampled = swatch ?? await sampleImage(imageUrl, request.signal);
      if (request.signal.aborted) return;
      if (sampled) {
        setColor(sampled);
        setStatus(swatch ? "Published fabric colour applied." : "Theme sampled from this fabric photograph.");
      } else {
        setStatus("Image colour could not be sampled. Default theme retained.");
      }
    } catch {
      if (!request.signal.aborted) {
        setStatus(swatch ? "Published colour applied; image unavailable." : "Fabric image unavailable. Default theme retained.");
      }
    } finally {
      if (!request.signal.aborted) setLoading(false);
    }
  }

  // Opening a fabric from its catalogue selects the first (cover) image.
  // Further selections and reset are explicit, with stale samples cancelled.
  useEffect(() => {
    void selectFabric(images[0]?.image_id ?? "");
    return () => controller.current?.abort();
    // The viewer is keyed by catalogue product ID; image selection handles later changes.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  return (
    <div className="fabric-viewer">
      <div className="fabric-preview">
        {url && !imageFailed ? (
          <button type="button" className="fabric-photo-button" onClick={() => void selectFabric(selected)} aria-label={`Use ${name} as website theme`}>
            {/* Existing signed image URLs are dynamic; do not send them to the Next image optimiser. */}
            {/* eslint-disable-next-line @next/next/no-img-element */}
            <img src={url} alt={name} onError={() => setImageFailed(true)} />
          </button>
        ) : swatch ? (
          <button type="button" className="fabric-photo-button solid-swatch" style={{ backgroundColor: swatch }} onClick={() => void selectFabric(selected)} aria-label={`Use ${name} as website theme`} />
        ) : (
          <div className="fabric-placeholder">{loading ? "Loading fabric…" : "Fabric image unavailable"}</div>
        )}
      </div>
      <div className="fabric-viewer-controls">
        {images.length > 1 && images.map((image, i) => (
          <Button key={image.image_id} label={`View ${i + 1}`} variant={selected === image.image_id ? "primary" : "secondary"} aria-pressed={selected === image.image_id} onClick={() => void selectFabric(image.image_id)} />
        ))}
        <Button label="Use fabric colour" variant="primary" isLoading={loading} onClick={() => void selectFabric(selected)} />
        <Button label="Reset theme" variant="secondary" onClick={() => { controller.current?.abort(); setLoading(false); reset(); setStatus("Default theme restored."); }} />
      </div>
      <p className="muted" role="status">{loading ? "Preparing fabric theme…" : status}</p>
    </div>
  );
}
