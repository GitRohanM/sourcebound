"use client";

import { ArrowUpRight, Menu, X } from "lucide-react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useRef, useState } from "react";
import { Button } from "./ui/button";
import { useMode } from "./live";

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
  const { select } = useMode();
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
        {["Home", "Chat", "Sources", "Benchmarks", "Architecture", "About"].map(name => {
          const href = name === "Home" ? "/" : "/" + name.toLowerCase() + "/";
          return <Link key={href} href={href} onClick={close}
            aria-current={path.replace(/\/$/, "") === href.slice(0,-1) ? "page" : undefined}>{name}</Link>;
        })}
      </nav>
      <Button className="header-action" asChild size="sm" variant="outline">
        <Link href="/chat/" onClick={() => { close(); select(false); }}>Try replay <ArrowUpRight /></Link>
      </Button>
    </div>
  </header>;
}
