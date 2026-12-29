import { existsSync, readdirSync, readFileSync } from "node:fs";
import { releasedTurn, type Example } from "@/lib/replay";
import Chat from "./chat";

export const metadata = { title: "Demo" };
export default function Page() {
  const folder = "public/replays";
  const examples: Example[] = existsSync(folder) ? readdirSync(folder)
    .filter(name => name.endsWith(".json")).sort().map(name => ({
      name: name.slice(0, -5),
      turn: releasedTurn(JSON.parse(readFileSync(folder + "/" + name, "utf8")), name),
    })) : [];
  return <div className="frame work"><Chat examples={examples} /></div>;
}
