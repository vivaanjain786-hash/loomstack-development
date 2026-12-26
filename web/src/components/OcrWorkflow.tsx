"use client";

import { useEffect, useState } from "react";
import { apiFetch } from "@/lib/api";

type Row = Record<string, unknown>;

export function OcrWorkflow() {
  const [jobs, setJobs] = useState<Row[]>([]);
  const [selected, setSelected] = useState<Row | null>(null);
  const [mill, setMill] = useState("Valiant");
  const [storageKey, setStorageKey] = useState("");
  const [checksum, setChecksum] = useState("");
  const [mimeType, setMimeType] = useState("image/jpeg");
  const [rawText, setRawText] = useState("");
  const [correction, setCorrection] = useState("{}");
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);

  async function refresh() {
    setJobs(await apiFetch<Row[]>("ocr/jobs"));
  }

  useEffect(() => { refresh().catch((cause: Error) => setError(cause.message)); }, []);

  async function createJob(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true); setError(""); setMessage("");
    try {
      const job = await apiFetch<Row>("ocr/jobs", {
        method: "POST",
        body: JSON.stringify({
          mill_name: mill,
          storage_key: storageKey,
          checksum_sha256: checksum,
          mime_type: mimeType,
        }),
      });
      setMessage("OCR job created. Processing is handled by the configured OCR provider.");
      await refresh();
      await openJob(String(job.ocr_job_id));
    } catch (cause) { setError(cause instanceof Error ? cause.message : "Could not create OCR job"); }
    finally { setBusy(false); }
  }

  async function openJob(jobId: string) {
    setError(""); setMessage("");
    try {
      setSelected(await apiFetch<Row>(`ocr/jobs/${jobId}`));
    } catch (cause) { setError(cause instanceof Error ? cause.message : "Could not load OCR job"); }
  }

  async function extract(jobId: string) {
    setBusy(true); setError(""); setMessage("");
    try {
      const body = rawText.trim()
        ? { mill_name: mill, raw_text: rawText.trim() }
        : { mill_name: mill };
      await apiFetch<Row>(`ocr/jobs/${jobId}/extract`, {
        method: "POST",
        body: JSON.stringify(body),
      });
      await openJob(jobId);
      setMessage("Extraction requires human review; no transaction was posted.");
      await refresh();
    } catch (cause) { setError(cause instanceof Error ? cause.message : "OCR extraction failed"); }
    finally { setBusy(false); }
  }

  async function review(jobId: string, decision: "APPROVE" | "REJECT") {
    setBusy(true); setError(""); setMessage("");
    try {
      let correctedPayload: Record<string, unknown> | undefined;
      if (decision === "APPROVE" && correction.trim() !== "{}") {
        correctedPayload = JSON.parse(correction);
      }
      await apiFetch(`ocr/jobs/${jobId}/review`, {
        method: "POST",
        body: JSON.stringify({
          decision,
          corrected_payload: correctedPayload,
          reason: decision === "APPROVE" ? "Human OCR verification" : "OCR extraction rejected",
        }),
      });
      setMessage(`OCR extraction ${decision === "APPROVE" ? "approved" : "rejected"}.`);
      await openJob(jobId);
      await refresh();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Could not record OCR review");
    } finally { setBusy(false); }
  }
  const extraction = selected?.extraction as Row | undefined;
  return <div className="workflow-grid">
    <section className="panel">
      <h2>Create OCR job</h2>
      <form className="create-form" onSubmit={createJob}>
        <label>Mill<select value={mill} onChange={(event) => setMill(event.target.value)}>
          {["Valiant", "Cadini", "Jtex", "Raymond", "Grado"].map((value) =>
            <option key={value} value={value}>{value}</option>)}
        </select></label>
        <label>Storage key<input required value={storageKey} onChange={(event) => setStorageKey(event.target.value)} /></label>
        <label>SHA-256<input required pattern="[0-9a-fA-F]{64}" value={checksum} onChange={(event) => setChecksum(event.target.value)} /></label>
        <label>MIME type<select value={mimeType} onChange={(event) => setMimeType(event.target.value)}>
          <option value="image/jpeg">JPEG</option>
          <option value="image/png">PNG</option>
          <option value="image/webp">WebP</option>
          <option value="application/pdf">PDF</option>
        </select></label>
        <button className="button" disabled={busy}>Create job</button>
      </form>
    </section>
    <section className="panel">
      <h2>OCR jobs</h2>
      <ul>{jobs.map((job) => <li key={String(job.ocr_job_id)}>
        <button className="button secondary" onClick={() => openJob(String(job.ocr_job_id))}>
          {String(job.original_filename || "Document")} · {String(job.status)}
        </button>
      </li>)}</ul>
    </section>
    {selected && <section className="panel">
      <h2>Review extraction</h2>
      <p>OCR engine: {String(selected.engine || "configured adapter")} · Status: {String(selected.status)}</p>
      <label>On-device/raw text fallback<textarea value={rawText} onChange={(event) => setRawText(event.target.value)} /></label>
      {selected.status === "PENDING_PROCESSING" && <button className="button" disabled={busy}
        onClick={() => extract(String(selected.ocr_job_id))}>Process OCR</button>}
      {extraction && <>
        <h3>Extracted fields</h3>
        <pre>{JSON.stringify(extraction.raw_payload, null, 2)}</pre>
        <h3>Confidence</h3>
        <pre>{JSON.stringify(extraction.field_confidence, null, 2)}</pre>
        <label>Human corrections JSON<textarea value={correction} onChange={(event) => setCorrection(event.target.value)} /></label>
        {selected.status === "PENDING_HUMAN_REVIEW" && <>
          <button className="button" disabled={busy}
            onClick={() => review(String(selected.ocr_job_id), "APPROVE")}>Approve extraction</button>
          <button className="button secondary" disabled={busy}
            onClick={() => review(String(selected.ocr_job_id), "REJECT")}>Reject extraction</button>
        </>}
      </>}
    </section>}
    {(error || message) && <p className={error ? "state error" : "state"}>{error || message}</p>}
  </div>;
}
