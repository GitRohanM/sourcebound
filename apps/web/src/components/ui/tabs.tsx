"use client";

import * as Tabs from "@radix-ui/react-tabs";
import type { ReactNode } from "react";

export function Switcher<T extends string>({ label, options, value, onChange, heading, bar = "heading", children }: {
  label: string;
  heading?: ReactNode;
  bar?: string;
  children: ReactNode;
  options: readonly (readonly [T, string])[];
  value: T;
  onChange: (value: T) => void;
}) {
  // A single choice needs no control. The public build has no live mode to switch to.
  if (options.length === 1) return <>{heading && <div className={bar}>{heading}</div>}{children}</>;
  return <Tabs.Root value={value} activationMode="manual" onValueChange={key => onChange(key as T)}>
    <div className={bar}>
      {heading}
      <Tabs.List aria-label={label} className="switcher">
        {options.map(([id, name]) => <Tabs.Trigger key={id} value={id}>{name}</Tabs.Trigger>)}
      </Tabs.List>
    </div>
    {options.map(([id]) => <Tabs.Content key={id} value={id}>{value === id && children}</Tabs.Content>)}
  </Tabs.Root>;
}
