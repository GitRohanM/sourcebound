import type { Metadata } from "next";
import Link from "next/link";
import type { ReactNode } from "react";
import "@fontsource-variable/dm-sans";
import "@fontsource-variable/source-serif-4";
import "@fontsource-variable/source-serif-4/wght-italic.css";
import "./style.css";
import { Header } from "@/components/header";
import { Providers } from "@/components/live";
import { revision } from "@/split";

export const metadata: Metadata = {
  title: { default: "Sourcebound · FastAPI documentation assistant", template: "%s · Sourcebound" },
  description: "Select FastAPI pages, inspect cited answers and see what happens when evidence is missing.",
};

export default function Layout({ children }: { children: ReactNode }) {
  return <html lang="en"><body>
    <a className="skip" href="#content">Skip to content</a>
    <Providers>
      <Header />
      <main id="content" tabIndex={-1}>{children}</main>
      <footer className="frame flex flex-wrap items-center justify-between gap-3">
        <span>Sourcebound · English FastAPI documentation</span>
        <Link className="link" href="/sources/">Snapshot <code>{revision}</code></Link>
      </footer>
    </Providers>
  </body></html>;
}
