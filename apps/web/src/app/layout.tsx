import type { Metadata } from "next";
import Link from "next/link";
import type { ReactNode } from "react";
import "@fontsource-variable/dm-sans";
import "@fontsource-variable/source-serif-4";
import "@fontsource-variable/source-serif-4/wght-italic.css";
import "./style.css";
import { Header } from "@/components/header";
import { Providers } from "@/components/live";
import { NewTab } from "@/components/new-tab";
import { author, repository, site } from "@/lib/site";
import { revision } from "@/split";

export const metadata: Metadata = {
  title: { default: "Sourcebound · FastAPI documentation assistant", template: "%s · Sourcebound" },
  description: "Ask about the FastAPI docs, open the exact passage behind each claim, and see what happens when the evidence is missing.",
  metadataBase: new URL(site),
  openGraph: { type: "website", siteName: "Sourcebound" },
  twitter: { card: "summary_large_image" },
};

export default function Layout({ children }: { children: ReactNode }) {
  return <html lang="en"><body>
    <a className="skip" href="#content">Skip to content</a>
    <Providers>
      <Header />
      <main id="content" tabIndex={-1}>{children}</main>
      <footer className="frame flex flex-wrap items-center justify-between gap-3">
        <span>Built by <a className="link" href={author.url} target="_blank" rel="noreferrer">{author.name}<NewTab /></a></span>
        <span className="flex flex-wrap gap-x-6 gap-y-2">
          <a className="link" href={repository} target="_blank" rel="noreferrer">Source code<NewTab /></a>
          <Link className="link" href="/sources/">FastAPI docs snapshot <code>{revision}</code></Link>
        </span>
      </footer>
    </Providers>
  </body></html>;
}
