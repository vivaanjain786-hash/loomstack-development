"use client";

import React from "react";

export function AstryxMetric({
  label,
  value,
  caption,
}: {
  label: string;
  value: string;
  caption?: string;
}) {
  return (
    <article className="astryx-metric">
      <span className="astryx-metric-label">{label}</span>
      <strong className="astryx-metric-value">{value}</strong>
      {caption && <span className="astryx-metric-caption">{caption}</span>}
    </article>
  );
}

export function AstryxStatusBadge({
  label,
  tone = "neutral",
}: {
  label: string;
  tone?: "neutral" | "success" | "warning" | "error";
}) {
  return <span className={`astryx-pill astryx-pill-${tone}`}>{label}</span>;
}

export function AstryxSectionHeader({
  eyebrow,
  title,
  action,
}: {
  eyebrow?: string;
  title: string;
  action?: React.ReactNode;
}) {
  return (
    <div className="astryx-section-head">
      <div>
        {eyebrow && <p className="eyebrow">{eyebrow}</p>}
        <h2 className="astryx-editorial-h2">{title}</h2>
      </div>
      {action}
    </div>
  );
}

export function AstryxWeavePlaceholder({
  title,
  mill,
}: {
  title: string;
  mill?: string;
}) {
  return (
    <div className="astryx-weave-card" aria-label={title}>
      {mill && <span className="astryx-weave-mill">{mill}</span>}
      <strong className="astryx-weave-title">{title}</strong>
    </div>
  );
}
