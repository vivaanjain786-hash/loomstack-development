import type { Metadata } from "next";
import { PublicCatalogue } from "@/components/PublicCatalogue";

type PageProps = { params: Promise<{ slug: string }> };

export async function generateMetadata({ params }: PageProps): Promise<Metadata> {
  const { slug } = await params;
  const baseUrl = process.env.LOOMSTACK_API_URL ?? "http://localhost:5000";
  try {
    const response = await fetch(`${baseUrl}/api/v1/public/catalogue/${slug}`, { cache: "no-store" });
    if (!response.ok) return { title: "LoomStack Catalogue" };
    const data = await response.json();
    return {
      title: `${data.business?.name ?? "LoomStack"} Digital Catalogue`,
      description: `Browse fabrics and submit enquiries to ${data.business?.name ?? "LoomStack"}.`,
      openGraph: {
        title: `${data.business?.name ?? "LoomStack"} Digital Catalogue`,
        description: "Browse published textile products and submit an enquiry.",
      },
    };
  } catch {
    return { title: "LoomStack Catalogue" };
  }
}

export default async function PublicCataloguePage({ params }: PageProps) {
  const { slug } = await params;
  return <PublicCatalogue slug={slug} />;
}
