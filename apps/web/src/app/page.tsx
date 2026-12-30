import { finalScore, recordedExamples } from "@/lib/examples";
import Home from "./home";

// Two questions about uploads. The docs answer the first in full and only half of the second.
const shown = { answered: "D25-B", declined: "D31-B" };

export default function Page() {
  const examples = recordedExamples();
  const { right, asked, historical } = finalScore();
  const find = (name: string) => {
    const example = examples.find(item => item.name === name);
    if (!example) throw new Error("Choose another approved recording for the home page");
    return example.turn;
  };
  return <Home turns={{ answered: find(shown.answered), declined: find(shown.declined) }}
    right={right} asked={asked} historical={historical} />;
}
