"use client";

import * as Dialog from "@radix-ui/react-dialog";
import { X } from "lucide-react";
import { useEffect, useRef, useState, type ReactNode } from "react";
import { Button } from "./button";

let opened = 0;

export function Sheet({ trigger, title, description, children }: {
  trigger: ReactNode; title: string; description: string; children: ReactNode;
}) {
  const [open, setOpen] = useState(false);
  // Names this panel in the browser's history. It lasts as long as the panel is on the page, and
  // the page's start time tells it apart from panels of an earlier visit. It holds no content.
  const id = useRef("");
  const leaving = useRef(false);
  // Opening adds a step to the history, so Back closes the panel instead of leaving the page, and
  // Forward opens it again. Closing it any other way goes back over the same step, once.
  function change(next: boolean) {
    if (next) {
      id.current ||= performance.timeOrigin + "-" + ++opened;
      if (window.history.state?.sheet !== id.current) {
        window.history.pushState({ ...window.history.state, sheet: id.current }, "");
      }
      setOpen(true);
    } else if (window.history.state?.sheet !== id.current) setOpen(false);
    else if (!leaving.current) {
      leaving.current = true;
      window.history.back();
    }
  }
  // Every panel on the page listens, so the one that the current step names opens and the others
  // close. If that panel is gone, all of them stay closed. This only reads the history.
  useEffect(() => {
    const follow = () => {
      leaving.current = false;
      setOpen(!!id.current && window.history.state?.sheet === id.current);
    };
    window.addEventListener("popstate", follow);
    return () => window.removeEventListener("popstate", follow);
  }, []);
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
