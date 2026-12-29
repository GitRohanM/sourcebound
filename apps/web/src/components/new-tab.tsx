// Screen reader users can't see that a link leaves the page.
export function NewTab() {
  return <span className="sr-only"> (opens in a new tab)</span>;
}
