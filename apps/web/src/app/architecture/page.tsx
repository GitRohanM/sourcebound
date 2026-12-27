import Walkthrough from "./walkthrough";

export const metadata = { title: "Architecture" };
export default function Page() {
  return <div className="frame work">
    <h1>Architecture</h1>
    <p className="intro">Follow one recorded request through search, grading and citation checks. Remove the error handling page to see when a second search runs.</p>
    <Walkthrough />
  </div>;
}
