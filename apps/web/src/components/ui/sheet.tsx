"use client";

import * as Dialog from "@radix-ui/react-dialog";
import { X } from "lucide-react";
import type { ReactNode } from "react";
import { Button } from "./button";

export function Sheet({ trigger, title, description, children }: {
  trigger: ReactNode; title: string; description: string; children: ReactNode;
}) {
  return <Dialog.Root>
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
