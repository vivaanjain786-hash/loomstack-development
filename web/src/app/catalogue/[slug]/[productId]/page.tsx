import type { Metadata } from "next";
import { FabricSwatchViewer } from "@/components/FabricSwatchViewer";
import { PublicProductEnquiry } from "@/components/PublicProductEnquiry";

type PageProps = { params: Promise<{ slug: string; productId: string }> };

export async function generateMetadata({ params }: PageProps): Promise<Metadata> {
  const { slug, productId } = await params;
  const baseUrl = process.env.LOOMSTACK_API_URL ?? "http://localhost:5000";
  try {
    const response = await fetch(
      `${baseUrl}/api/v1/public/catalogue/${slug}/products/${productId}`,
      { cache: "no-store" },
    );
    if (!response.ok) return { title: "Catalogue Product" };
    const product = await response.json();
    const snapshot = product.snapshot ?? {};
    return {
      title: `${snapshot.design_number ?? snapshot.design_name ?? "Fabric"} | LoomStack`,
      description: product.description ?? `${snapshot.quality_name ?? "Fabric"} catalogue product`,
      openGraph: {
        title: `${snapshot.design_number ?? snapshot.design_name ?? "Fabric"} | LoomStack`,
        description: product.description ?? "Published textile catalogue product",
      },
    };
  } catch {
    return { title: "Catalogue Product" };
  }
}

export default async function PublicProductPage({ params }: PageProps) {
  const { slug, productId } = await params;
  const baseUrl = process.env.LOOMSTACK_API_URL ?? "http://localhost:5000";
  const response = await fetch(
    `${baseUrl}/api/v1/public/catalogue/${slug}/products/${productId}`,
    { cache: "no-store" },
  );
  if (!response.ok) {
    return <main className="portal-shell"><p className="state error">Product not available.</p></main>;
  }
  const product = await response.json();
  const snapshot = product.snapshot ?? {};
  const specifications = (product.specifications ?? {}) as Record<string, unknown>;
  const specEntries = Object.entries(specifications);
  return (
    <main className="portal-shell">
      <header className="portal-header">
        <div>
          <p className="eyebrow">DIGITAL CATALOGUE</p>
          <h1>{String(snapshot.design_number ?? snapshot.design_name ?? "Fabric")}</h1>
        </div>
        <a className="button secondary" href={`/catalogue/${slug}`}>Back to catalogue</a>
      </header>
      <section className="fabric-detail-grid"><FabricSwatchViewer key={productId} slug={slug} product={product} name={String(snapshot.design_name ?? snapshot.design_number ?? "Fabric")} /><div className="panel fabric-detail-info">
        {snapshot.mill_name && <p><b>Mill:</b> {String(snapshot.mill_name)}</p>}
        {snapshot.quality_name && <p><b>Quality:</b> {String(snapshot.quality_name)}</p>}
        {snapshot.design_name && <p><b>Design name:</b> {String(snapshot.design_name)}</p>}
        {snapshot.shade_number && <p><b>Shade:</b> {String(snapshot.shade_number)}</p>}
        {snapshot.grade && <p><b>Grade:</b> {String(snapshot.grade)}</p>}
        {product.description && <p>{String(product.description)}</p>}
        {specEntries.length > 0 && (
          <div>
            <h2>Specifications</h2>
            <ul>
              {specEntries.map(([key, value]) => (
                <li key={key}><b>{key}:</b> {String(value)}</li>
              ))}
            </ul>
          </div>
        )}
        {product.availability && (
          <p>
            <b>Availability:</b> {String(product.availability.metres)} metres,{" "}
            {String(product.availability.takas)} takas, {String(product.availability.rolls)} rolls
          </p>
        )}
        {product.price && <p><b>Wholesale price:</b> ₹{String(product.price)}</p>}
      </div></section>
      <PublicProductEnquiry
        slug={slug}
        catalogueProductId={String(product.catalogue_product_id)}
        designId={String(product.design_id)}
        shadeId={product.shade_id ? String(product.shade_id) : null}
      />
    </main>
  );
}
