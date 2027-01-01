"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { Button } from "@astryxdesign/core/Button";
import { FabricThemeControl } from "./FabricThemeControl";

const navigation = [
  { href: "/dashboard", label: "Dashboard" },
  { href: "/procurement", label: "Procurement" },
  { href: "/inventory", label: "Inventory" },
  { href: "/sales", label: "Sales" },
  { href: "/billing", label: "Billing" },
  { href: "/accounting", label: "Accounting" },
  { href: "/dispatch", label: "Dispatch" },
  { href: "/ocr", label: "OCR and documents" },
  { href: "/customers", label: "Customers" },
  { href: "/suppliers", label: "Suppliers" },
  { href: "/catalogue", label: "Catalogue" },
  { href: "/portal", label: "Customer Portal" },
];

export function AppShell({
  children,
  title,
}: {
  children: React.ReactNode;
  title: string;
}) {
  const pathname = usePathname();
  return (
    <div className="app-shell">
      <aside className="sidebar">
        <Link className="brand" href="/dashboard">LoomStack</Link>
        <nav aria-label="Workspace navigation">
          {navigation.map((item) => (
            <Link
              key={item.href}
              className={pathname.startsWith(item.href) ? "nav-link active" : "nav-link"}
              href={item.href}
              aria-current={pathname.startsWith(item.href) ? "page" : undefined}
            >
              {item.label}
            </Link>
          ))}
        </nav>
      </aside>
      <main className="workspace">
        <header className="topbar">
          <h1>{title}</h1>
          <div className="topbar-actions"><FabricThemeControl /><Button label="Switch workspace" variant="secondary" href="/login" as={Link} /></div>
        </header>
        <div className="content">{children}</div>
      </main>
    </div>
  );
}
