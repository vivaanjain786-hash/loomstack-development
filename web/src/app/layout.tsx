import type { Metadata } from "next";
import "@astryxdesign/core/reset.css";
import "@astryxdesign/core/astryx.css";
import "@astryxdesign/theme-neutral/theme.css";
import "@astryxdesign/theme-neutral/fonts.css";
import "./globals.css";
import { FabricThemeProvider } from "@/components/FabricThemeProvider";

export const metadata: Metadata = {
  title: "LoomStack",
  description: "Textile business management workspace",
};

export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return (
    <html lang="en" data-theme="light" data-astryx-theme="neutral">
      <body><FabricThemeProvider>{children}</FabricThemeProvider></body>
    </html>
  );
}
