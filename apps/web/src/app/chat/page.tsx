import { recordedExamples } from "@/lib/examples";
import Chat from "./chat";

export const metadata = { title: "Demo" };
export default function Page() {
  return <div className="frame work"><Chat examples={recordedExamples()} /></div>;
}
