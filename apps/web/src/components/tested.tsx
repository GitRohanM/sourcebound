import { GitCommitHorizontal } from "lucide-react";
import { repository } from "@/lib/site";
import { NewTab } from "./new-tab";

// Which version of the app a score belongs to.
export function Tested({ commit, historical }: { commit: string; historical: boolean }) {
  return <p className="tested"><GitCommitHorizontal size={16} aria-hidden />
    <span><strong>{historical ? "Historical" : "Current version"}</strong> · evaluated at <a className="link"
      href={repository + "/commit/" + commit} target="_blank" rel="noreferrer"><code>{commit.slice(0, 7)}</code><NewTab /></a>
    </span></p>;
}
