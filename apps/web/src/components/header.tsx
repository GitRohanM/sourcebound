"use client";

import { CodeXml, Menu, X } from "lucide-react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useRef, useState } from "react";
import { NewTab } from "./new-tab";
import { Button } from "./ui/button";
import { repository } from "@/lib/site";

const pages = [["Home", "/"], ["Demo", "/chat/"], ["Sources", "/sources/"], ["Benchmarks", "/benchmarks/"],
  ["Architecture", "/architecture/"], ["About", "/about/"]] as const;

export function Mark() {
  return <svg width="32" height="32" viewBox="0 0 32 32" aria-hidden="true">
    <path d="M10 4H4v24h6M22 4h6v24h-6" stroke="currentColor" strokeWidth="3.2" fill="none" />
    <circle cx="16" cy="16" r="5" fill="var(--orange)" />
  </svg>;
}

export function Header() {
  const path = usePathname();
  const [open, setOpen] = useState(false);
  const toggle = useRef<HTMLButtonElement>(null);
  const close = () => setOpen(false);
  return <header className="mast" onKeyDown={event => {
    if (open && event.key === "Escape") { close(); toggle.current?.focus(); }
  }} onBlur={event => { if (!event.currentTarget.contains(event.relatedTarget)) close(); }}>
    <div className="frame flex items-center justify-between gap-4">
      <Link className="logo" href="/" onClick={close}><Mark />Sourcebound</Link>
      <Button ref={toggle} className="menu ml-auto" variant="ghost" size="icon"
        aria-controls="site-nav" aria-expanded={open} aria-label="Menu" onClick={() => setOpen(!open)}>
        {open ? <X /> : <Menu />}
      </Button>
      <nav id="site-nav" aria-label="Primary" data-open={open}>
        {pages.map(([name, href]) => <Link key={href} href={href} onClick={close}
          aria-current={path.replace(/\/$/, "") === href.slice(0,-1) ? "page" : undefined}>{name}</Link>)}
        <a className="menu-code" href={repository} target="_blank" rel="noreferrer">View code on GitHub<NewTab /></a>
      </nav>
      <Button className="header-action" asChild size="sm" variant="outline">
        <a href={repository} target="_blank" rel="noreferrer"><CodeXml /> View code<NewTab /></a>
      </Button>
    </div>
  </header>;
}
