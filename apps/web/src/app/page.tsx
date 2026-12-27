import { benchmark as b, revision } from "../split";

export default function Page() {
  return (
    <main>
      <header>
        <strong><span className="mark" aria-hidden="true">[<i>•</i>]</span> Sourcebound</strong>
        <span>FastAPI docs</span>
      </header>
      <section>
        <p className="label">Evaluation set</p>
        <h1>Retrieval benchmark</h1>
        <p>We use {b.development} questions to compare search methods and reserve {b.heldout} for a
          separate test once the settings are fixed.</p>
      </section>
      <table>
        <caption>Breakdown of {b.total} questions</caption>
        <thead><tr><th scope="col">Question type</th><th scope="col">Development</th>
          <th scope="col">Held out</th><th scope="col">Total</th></tr></thead>
        <tbody>{b.rows.map((r) => (
          <tr key={r.label}><th scope="row">{r.label}</th><td>{r.development}</td>
            <td>{r.heldout}</td><td>{r.total}</td></tr>
        ))}</tbody>
        <tfoot><tr><th scope="row">All questions</th><td>{b.development}</td>
          <td>{b.heldout}</td><td>{b.total}</td></tr></tfoot>
      </table>
      <aside><strong>Label review pending</strong>
        <p>Each expected answer and evidence passage needs human review before it contributes to a score.</p>
      </aside>
      <footer>Corpus revision <code>{revision}</code></footer>
    </main>
  );
}
