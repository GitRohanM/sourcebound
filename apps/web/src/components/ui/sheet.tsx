"use client";

import * as Dialog from "@radix-ui/react-dialog";
import { X } from "lucide-react";
import { useEffect, useState, type ReactNode } from "react";
import { Button } from "./button";

export function Sheet({ trigger, title, description, children }: {
  trigger: ReactNode; title: string; description: string; children: ReactNode;
}) {
  const [open, setOpen] = useState(false);
  // Opening adds a step to the browser's history, so Back closes the panel instead of leaving the
  // page. Closing it any other way takes that step out again.
  function change(next: boolean) {
    if (next) window.history.pushState({ ...window.history.state, sheet: true }, "");
    else if (window.history.state?.sheet) window.history.back();
    setOpen(next);
  }
  useEffect(() => {
    if (!open) return;
    const close = () => setOpen(false);
    window.addEventListener("popstate", close);
    return () => window.removeEventListener("popstate", close);
  }, [open]);
  return <Dialog.Root open={open} onOpenChange={change}>
    <Dialog.Trigger asChild>{trigger}</Dialog.Trigger>
    <Dialog.Portal>
      <Dialog.Overlay className="fixed inset-0 z-40 bg-ink/35" />
      <Dialog.Content className="sheet">
        <div className="flex items-start justify-between gap-3 border-b border-rule p-5 sm:p-7">
          <div>
            <Dialog.Title>{title}</Dialog.Title>
            <Dialog.Description className="mt-1 text-sm">{description}</Dialog.Description>
          </div>
          <Dialog.Close asChild>
            <Button variant="outline" size="icon" className="shrink-0" aria-label="Close panel"><X /></Button>
          </Dialog.Close>
        </div>
        <div className="min-h-0 overflow-y-auto overscroll-contain p-5 sm:p-7">{children}</div>
      </Dialog.Content>
    </Dialog.Portal>
  </Dialog.Root>;
}
