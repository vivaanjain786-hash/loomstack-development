"use client";

import { useCallback, useEffect, useState } from "react";
import { apiFetch } from "@/lib/api";

type Row = Record<string, unknown>;

export function CatalogueAdminWorkflow() {
  const [settings, setSettings] = useState<Row | null>(null);
  const [products, setProducts] = useState<Row[]>([]);
  const [enquiries, setEnquiries] = useState<Row[]>([]);
  const [designs, setDesigns] = useState<Row[]>([]);
  const [categories, setCategories] = useState<Row[]>([]);
  const [selectedProductId, setSelectedProductId] = useState("");
  const [images, setImages] = useState<Row[]>([]);
  const [bulkDesignIds, setBulkDesignIds] = useState<string[]>([]);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);

  const loadImages = useCallback(async (productId: string) => {
    if (!productId) {
      setImages([]);
      return;
    }
    const rows = await apiFetch<Row[]>(`catalogue/products/${productId}/images`);
    setImages(rows);
  }, []);

  const refresh = useCallback(async () => {
    const [setting, productRows, enquiryRows, designRows, categoryRows] = await Promise.all([
      apiFetch<Row>("catalogue/settings"),
      apiFetch<Row[]>("catalogue/products"),
      apiFetch<Row[]>("catalogue/enquiries"),
      apiFetch<Row[]>("catalogue/designs"),
      apiFetch<Row[]>("catalogue/categories"),
    ]);
    setSettings(setting);
    setProducts(productRows);
    setEnquiries(enquiryRows);
    setDesigns(designRows);
    setCategories(categoryRows);
    if (selectedProductId) {
      await loadImages(selectedProductId);
    }
  }, [loadImages, selectedProductId]);

  useEffect(() => {
    refresh().catch((cause: Error) => setError(cause.message));
  }, [refresh]);

  async function saveSettings(form: FormData) {
    setBusy(true); setError(""); setMessage("");
    try {
      await apiFetch("catalogue/settings", {
        method: "PATCH",
        body: JSON.stringify({
          slug: String(form.get("slug")),
          business_name: String(form.get("business_name")),
          contact_phone: String(form.get("contact_phone")),
          contact_email: String(form.get("contact_email")),
          display_prices: form.has("display_prices"),
          display_stock: form.has("display_stock"),
          display_availability: form.has("display_availability"),
          allow_enquiries: form.has("allow_enquiries"),
          allow_customer_accounts: form.has("allow_customer_accounts"),
        }),
      });
      setMessage("Catalogue settings saved.");
      await refresh();
    } catch (cause) { setError(cause instanceof Error ? cause.message : "Could not save settings."); }
    finally { setBusy(false); }
  }

  async function createCategory(form: FormData) {
    setBusy(true); setError(""); setMessage("");
    try {
      await apiFetch("catalogue/categories", {
        method: "POST",
        body: JSON.stringify({
          name: String(form.get("name")),
          sort_order: Number(form.get("sort_order") || 0),
        }),
      });
      setMessage("Category saved.");
      await refresh();
    } catch (cause) { setError(cause instanceof Error ? cause.message : "Could not save category."); }
    finally { setBusy(false); }
  }

  async function publish(form: FormData) {
    setBusy(true); setError(""); setMessage("");
    try {
      await apiFetch("catalogue/products/publish", {
        method: "POST",
        body: JSON.stringify({
          design_id: String(form.get("design_id")),
          category_id: String(form.get("category_id") || "") || null,
          description: String(form.get("description")),
          search_tags: String(form.get("search_tags"))
            .split(",")
            .map((value) => value.trim())
            .filter(Boolean),
          featured: form.has("featured"),
          display_price: form.has("display_price"),
          display_stock: form.has("display_stock"),
          wholesale_price: form.get("wholesale_price") ? Number(form.get("wholesale_price")) : null,
        }),
      });
      setMessage("Product published.");
      await refresh();
    } catch (cause) { setError(cause instanceof Error ? cause.message : "Could not publish product."); }
    finally { setBusy(false); }
  }

  function toggleBulkDesign(designId: string) {
    setBulkDesignIds((prev) =>
      prev.includes(designId) ? prev.filter((id) => id !== designId) : [...prev, designId],
    );
  }

  async function bulkPublish() {
    if (bulkDesignIds.length === 0) return;
    setBusy(true); setError(""); setMessage("");
    try {
      const result = await apiFetch<Row>("catalogue/products/bulk-publish", {
        method: "POST",
        body: JSON.stringify({ design_ids: bulkDesignIds }),
      });
      setMessage(`Published ${String(result.published ?? 0)} design(s).`);
      setBulkDesignIds([]);
      await refresh();
    } catch (cause) { setError(cause instanceof Error ? cause.message : "Could not bulk publish."); }
    finally { setBusy(false); }
  }

  async function bulkUnpublish() {
    const selected = window.prompt("Catalogue product UUID(s), comma-separated");
    if (!selected) return;
    setBusy(true); setError(""); setMessage("");
    try {
      await apiFetch("catalogue/products/bulk-unpublish", {
        method: "POST",
        body: JSON.stringify({
          catalogue_product_ids: selected.split(",").map((value) => value.trim()).filter(Boolean),
        }),
      });
      setMessage("Selected products unpublished.");
      await refresh();
    } catch (cause) { setError(cause instanceof Error ? cause.message : "Could not unpublish products."); }
    finally { setBusy(false); }
  }

  async function updateEnquiry(enquiryId: string, status: string) {
    setBusy(true); setError(""); setMessage("");
    try {
      await apiFetch(`catalogue/enquiries/${enquiryId}`, {
        method: "PATCH",
        body: JSON.stringify({ status }),
      });
      setMessage("Enquiry updated.");
      await refresh();
    } catch (cause) { setError(cause instanceof Error ? cause.message : "Could not update enquiry."); }
    finally { setBusy(false); }
  }

  async function addNote(enquiryId: string) {
    const note = window.prompt("Internal enquiry note");
    if (!note?.trim()) return;
    setBusy(true); setError(""); setMessage("");
    try {
      await apiFetch(`catalogue/enquiries/${enquiryId}/notes`, {
        method: "POST",
        body: JSON.stringify({ note: note.trim() }),
      });
      setMessage("Internal note added.");
      await refresh();
    } catch (cause) { setError(cause instanceof Error ? cause.message : "Could not add note."); }
    finally { setBusy(false); }
  }

  async function createQuotation(enquiryId: string) {
    setBusy(true); setError(""); setMessage("");
    try {
      await apiFetch(`catalogue/enquiries/${enquiryId}/quotation`, {
        method: "POST",
        body: JSON.stringify({}),
      });
      setMessage("Quotation created.");
      await refresh();
    } catch (cause) { setError(cause instanceof Error ? cause.message : "Could not create quotation."); }
    finally { setBusy(false); }
  }

  async function convert(enquiryId: string) {
    const rate = window.prompt("Confirmed rate per metre", "0");
    if (rate === null) return;
    setBusy(true); setError(""); setMessage("");
    try {
      const result = await apiFetch<Row>(`catalogue/enquiries/${enquiryId}/convert`, {
        method: "POST",
        body: JSON.stringify({ rate: Number(rate), rate_unit: "PER_METRE" }),
      });
      setMessage(`Draft sales order ${String(result.sales_order_id)} created.`);
      await refresh();
    } catch (cause) { setError(cause instanceof Error ? cause.message : "Could not convert enquiry."); }
    finally { setBusy(false); }
  }

  async function uploadImage(form: FormData) {
    setBusy(true); setError(""); setMessage("");
    try {
      const file = form.get("image") as File | null;
      const productId = selectedProductId || String(form.get("product_id") || "");
      if (!file || !productId) throw new Error("Product and image are required.");
      if (file.size > 25 * 1024 * 1024) throw new Error("Image exceeds 25 MiB.");
      const bytes = await file.arrayBuffer();
      const digest = await crypto.subtle.digest("SHA-256", bytes);
      const checksum = Array.from(new Uint8Array(digest))
        .map((value) => value.toString(16).padStart(2, "0"))
        .join("");
      const mimeType = file.type;
      if (!["image/jpeg", "image/png", "image/webp"].includes(mimeType)) {
        throw new Error("Only JPEG, PNG and WebP images are supported.");
      }
      const grant = await apiFetch<Row>("documents/upload-url", {
        method: "POST",
        body: JSON.stringify({
          mime_type: mimeType,
          checksum_sha256: checksum,
          byte_size: file.size,
          original_filename: file.name,
        }),
        headers: { "Idempotency-Key": crypto.randomUUID() },
      });
      const uploadResponse = await fetch(String(grant.upload_url), {
        method: "PUT",
        headers: grant.headers as HeadersInit,
        body: file,
      });
      if (!uploadResponse.ok) throw new Error("Image upload failed.");
      const confirmed = await apiFetch<Row>("documents/confirm-upload", {
        method: "POST",
        body: JSON.stringify({
          storage_key: grant.storage_key,
          checksum_sha256: checksum,
          mime_type: mimeType,
          original_filename: file.name,
        }),
        headers: { "Idempotency-Key": crypto.randomUUID() },
      });
      await apiFetch(`catalogue/products/${productId}/images`, {
        method: "POST",
        body: JSON.stringify({
          document_id: confirmed.document_id,
          sort_order: Number(form.get("sort_order") || 0),
          cover: form.has("cover"),
        }),
      });
      setMessage("Product image uploaded and attached.");
      await loadImages(productId);
    } catch (cause) { setError(cause instanceof Error ? cause.message : "Could not upload image."); }
    finally { setBusy(false); }
  }

  async function updateImage(imageId: string, body: Row) {
    if (!selectedProductId) return;
    setBusy(true); setError(""); setMessage("");
    try {
      await apiFetch(`catalogue/products/${selectedProductId}/images/${imageId}`, {
        method: "PATCH",
        body: JSON.stringify(body),
      });
      setMessage("Image updated.");
      await loadImages(selectedProductId);
    } catch (cause) { setError(cause instanceof Error ? cause.message : "Could not update image."); }
    finally { setBusy(false); }
  }

  async function deleteImage(imageId: string) {
    if (!selectedProductId) return;
    setBusy(true); setError(""); setMessage("");
    try {
      await apiFetch(`catalogue/products/${selectedProductId}/images/${imageId}`, {
        method: "DELETE",
      });
      setMessage("Image removed.");
      await loadImages(selectedProductId);
    } catch (cause) { setError(cause instanceof Error ? cause.message : "Could not remove image."); }
    finally { setBusy(false); }
  }

  return (
    <div className="workflow-grid">
      <section className="panel">
        <h2>Catalogue settings</h2>
        <form className="create-form" action={saveSettings}>
          <label>Catalogue slug<input name="slug" defaultValue={String(settings?.slug ?? "")} required /></label>
          <label>Business name<input name="business_name" defaultValue={String(settings?.business_name ?? "")} required /></label>
          <label>Phone<input name="contact_phone" defaultValue={String(settings?.contact_phone ?? "")} /></label>
          <label>Email<input name="contact_email" type="email" defaultValue={String(settings?.contact_email ?? "")} /></label>
          <label><input type="checkbox" name="display_prices" defaultChecked={Boolean(settings?.display_prices)} /> Display prices</label>
          <label><input type="checkbox" name="display_stock" defaultChecked={settings?.display_stock !== false} /> Display stock</label>
          <label><input type="checkbox" name="display_availability" defaultChecked={settings?.display_availability !== false} /> Display availability</label>
          <label><input type="checkbox" name="allow_enquiries" defaultChecked={settings?.allow_enquiries !== false} /> Allow enquiries</label>
          <label><input type="checkbox" name="allow_customer_accounts" defaultChecked={settings?.allow_customer_accounts !== false} /> Allow customer accounts</label>
          <button className="button" disabled={busy}>Save settings</button>
        </form>
      </section>

      <section className="panel">
        <h2>Categories</h2>
        <form className="create-form" action={createCategory}>
          <label>Category name<input name="name" required /></label>
          <label>Sort order<input name="sort_order" type="number" min="0" defaultValue="0" /></label>
          <button className="button" disabled={busy}>Add category</button>
        </form>
        <ul>
          {categories.map((row) => (
            <li key={String(row.category_id)}>
              <b>{String(row.name)}</b> · order {String(row.sort_order ?? 0)}
            </li>
          ))}
        </ul>
      </section>

      <section className="panel">
        <h2>Publish canonical fabric</h2>
        <form className="create-form" action={publish}>
          <label>Fabric<select name="design_id" required defaultValue=""><option value="">Select fabric</option>{designs.map((row) => <option key={String(row.design_id)} value={String(row.design_id)}>{String(row.mill_name)} · {String(row.design_number)} · {String(row.quality_name)}</option>)}</select></label>
          <label>Category<select name="category_id" defaultValue=""><option value="">Uncategorized</option>{categories.map((row) => <option key={String(row.category_id)} value={String(row.category_id)}>{String(row.name)}</option>)}</select></label>
          <label>Description<textarea name="description" /></label>
          <label>Search tags<input name="search_tags" placeholder="cotton, shirting" /></label>
          <label>Wholesale price<input name="wholesale_price" type="number" min="0" step="0.01" /></label>
          <label><input type="checkbox" name="featured" /> Featured</label>
          <label><input type="checkbox" name="display_price" /> Display this price</label>
          <label><input type="checkbox" name="display_stock" defaultChecked /> Display stock</label>
          <button className="button" disabled={busy}>Publish product</button>
        </form>
        <div style={{ marginTop: 12 }}>
          <h3>Bulk publish designs</h3>
          <ul>
            {designs.map((row) => {
              const id = String(row.design_id);
              return (
                <li key={id}>
                  <label>
                    <input
                      type="checkbox"
                      checked={bulkDesignIds.includes(id)}
                      onChange={() => toggleBulkDesign(id)}
                    />{" "}
                    {String(row.mill_name)} · {String(row.design_number)}
                  </label>
                </li>
              );
            })}
          </ul>
          <button className="button" type="button" disabled={busy || bulkDesignIds.length === 0} onClick={bulkPublish}>
            Bulk publish ({bulkDesignIds.length})
          </button>{" "}
          <button className="button secondary" type="button" disabled={busy} onClick={bulkUnpublish}>
            Bulk unpublish
          </button>
        </div>
      </section>

      <section className="panel">
        <h2>Published catalogue products</h2>
        <ul>{products.map((row) => {
          const snapshot = row.published_snapshot as Row | undefined;
          return (
            <li key={String(row.catalogue_product_id)}>
              <b>{String(snapshot?.design_number ?? row.design_id)}</b> · {String(row.status)}
              {row.status === "PUBLISHED" && (
                <button className="button secondary" disabled={busy} onClick={async () => {
                  setBusy(true); setError(""); setMessage("");
                  try {
                    await apiFetch("catalogue/products/bulk-unpublish", {
                      method: "POST",
                      body: JSON.stringify({ catalogue_product_ids: [String(row.catalogue_product_id)] }),
                    });
                    setMessage("Product unpublished.");
                    await refresh();
                  } catch (cause) { setError(cause instanceof Error ? cause.message : "Could not unpublish."); }
                  finally { setBusy(false); }
                }}>Unpublish</button>
              )}
            </li>
          );
        })}</ul>
      </section>

      <section className="panel">
        <h2>Product photographs</h2>
        <label>
          Product
          <select
            value={selectedProductId}
            onChange={(event) => {
              const nextId = event.target.value;
              setSelectedProductId(nextId);
              loadImages(nextId).catch((cause: Error) => setError(cause.message));
            }}
          >
            <option value="">Select catalogue product</option>
            {products.map((row) => {
              const snapshot = row.published_snapshot as Row | undefined;
              return (
                <option key={String(row.catalogue_product_id)} value={String(row.catalogue_product_id)}>
                  {String(snapshot?.design_number ?? row.design_id)} · {String(row.status)}
                </option>
              );
            })}
          </select>
        </label>
        <form className="create-form" action={uploadImage}>
          <label>Image<input name="image" type="file" accept="image/jpeg,image/png,image/webp" required /></label>
          <label>Sort order<input name="sort_order" type="number" min="0" defaultValue="0" /></label>
          <label><input type="checkbox" name="cover" /> Cover photograph</label>
          <button className="button" disabled={busy || !selectedProductId}>Upload photograph</button>
        </form>
        {selectedProductId && (
          <ul>
            {images.map((image, idx) => {
              const imageId = String(image.image_id);
              const sortOrder = Number(image.sort_order ?? idx);
              return (
                <li key={imageId}>
                  <span>{String(image.document_id).slice(0, 8)} · order {sortOrder}{image.cover ? " · COVER" : ""}</span>{" "}
                  {!image.cover && (
                    <button className="button secondary" type="button" disabled={busy} onClick={() => updateImage(imageId, { cover: true })}>
                      Set cover
                    </button>
                  )}{" "}
                  <button className="button secondary" type="button" disabled={busy || sortOrder <= 0} onClick={() => updateImage(imageId, { sort_order: Math.max(0, sortOrder - 1) })}>
                    Up
                  </button>{" "}
                  <button className="button secondary" type="button" disabled={busy} onClick={() => updateImage(imageId, { sort_order: sortOrder + 1 })}>
                    Down
                  </button>{" "}
                  <button className="button secondary" type="button" disabled={busy} onClick={() => deleteImage(imageId)}>
                    Delete
                  </button>
                </li>
              );
            })}
            {images.length === 0 && <li>No active photographs for this product.</li>}
          </ul>
        )}
      </section>

      <section className="panel">
        <h2>Enquiry inbox</h2>
        <ul>{enquiries.map((row) => (
          <li key={String(row.catalogue_enquiry_id)}>
            <b>{String(row.business_name)}</b> · {String(row.status)} · {String(row.quantity)} {String(row.quantity_unit)}
            <div>
              <button className="button secondary" disabled={busy} onClick={() => updateEnquiry(String(row.catalogue_enquiry_id), "CONTACTED")}>Contacted</button>
              <button className="button secondary" disabled={busy} onClick={() => updateEnquiry(String(row.catalogue_enquiry_id), "QUOTATION_PENDING")}>Quote pending</button>
              <button className="button secondary" disabled={busy} onClick={() => addNote(String(row.catalogue_enquiry_id))}>Add note</button>
              <button className="button secondary" disabled={busy} onClick={() => createQuotation(String(row.catalogue_enquiry_id))}>Create quotation</button>
              <button className="button secondary" disabled={busy} onClick={() => updateEnquiry(String(row.catalogue_enquiry_id), "REJECTED")}>Reject</button>
              {row.status !== "CONVERTED" && <button className="button" disabled={busy} onClick={() => convert(String(row.catalogue_enquiry_id))}>Convert to draft sales order</button>}
            </div>
          </li>
        ))}</ul>
      </section>
      {(error || message) && <p className={error ? "state error" : "state"}>{error || message}</p>}
    </div>
  );
}
