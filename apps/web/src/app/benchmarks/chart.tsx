"use client";

import { BarChart, Bar, CartesianGrid, XAxis, YAxis, ResponsiveContainer } from "recharts";

export type Row = { name: string; first: number | null; second: number | null };

export default function Chart({ rows, labels, percent }: {
  rows: Row[]; labels: [string, string]; percent?: boolean;
}) {
  return <div aria-hidden="true" className="chart">
    <div className="flex justify-center gap-5 text-sm">
      {labels.map(label => <span key={label}>{label}</span>)}
    </div>
    <ResponsiveContainer height={215} width="100%" initialDimension={{ width: 400, height: 215 }}>
      <BarChart data={rows} accessibilityLayer={false} margin={{ top: 16, left: -12 }}>
        <CartesianGrid vertical={false} stroke="var(--rule)" />
        <XAxis dataKey="name" tickLine={false} fontSize={13} />
        <YAxis unit={percent ? "%" : " ms"} tickLine={false} axisLine={false} fontSize={12} />
        <Bar dataKey="first" fill="var(--brand)" maxBarSize={48} isAnimationActive={false} />
        <Bar dataKey="second" fill="var(--orange)" maxBarSize={48} isAnimationActive={false} />
      </BarChart>
    </ResponsiveContainer>
  </div>;
}
