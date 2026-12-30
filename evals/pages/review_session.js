// Included by hash in the offline development packet. No network or persistent storage.
(() => {
  const cards = [...document.querySelectorAll("details")];
  const download = document.querySelector("#export");
  const search = document.querySelector("#search");
  const kind = document.querySelector("#kind");
  const filters = document.querySelector("#filters");
  const status = document.querySelector("#status");
  let dirty = false;

  function decisions() {
    return cards.filter(card => card.dataset.choice).map(card => ({
      id: card.dataset.case, fingerprint: card.dataset.fingerprint, decision: card.dataset.choice
    }));
  }

  function visible(card) {
    return !card.hidden && card.matches(".pending") && !card.dataset.choice;
  }

  function refresh() {
    const phrase = search.value.trim().toLowerCase();
    const recorded = filters.querySelector(":checked").id;
    for (const card of cards) {
      card.hidden = Boolean((kind.value && card.dataset.kind !== kind.value) ||
        (recorded && !card.classList.contains(recorded)) ||
        !card.querySelector("summary").textContent.toLowerCase().includes(phrase));
    }
    const count = decisions().length;
    const remaining = cards.filter(visible);
    for (const next of document.querySelectorAll(".next")) {
      next.disabled = !remaining.some(card => card !== next.closest("details"));
    }
    download.disabled = !count;
    status.textContent = cards.filter(card => !card.hidden).length + " shown · " +
      remaining.length + " undecided in view · " + count + " staged across all filters";
  }

  search.addEventListener("input", refresh);
  filters.addEventListener("change", refresh);
  kind.addEventListener("change", refresh);
  for (const card of cards) {
    card.addEventListener("change", event => {
      const choice = event.target.value;
      if (choice) card.dataset.choice = choice;
      else delete card.dataset.choice;
      card.querySelector("em").textContent = choice ? "Staged · " + choice : "Pending";
      dirty = true;
      refresh();
    });
    card.querySelector(".next")?.addEventListener("click", () => {
      const i = cards.indexOf(card);
      const target = [...cards.slice(i + 1), ...cards.slice(0, i)].find(visible);
      if (!target) return;
      card.open = false;
      target.open = true;
      const heading = target.querySelector("summary");
      heading.focus();
      heading.scrollIntoView({ block: "start" });
    });
  }

  download.addEventListener("click", () => {
    const data = {
      format: "sourcebound-development-v1",
      dataset: document.querySelector("main").dataset.dataset,
      decisions: decisions()
    };
    if (!data.decisions.length) return;
    const url = URL.createObjectURL(new Blob([JSON.stringify(data)], { type: "application/json" }));
    const link = document.createElement("a");
    link.href = url;
    link.download = "sourcebound-decisions.json";
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 15000);
    dirty = false;
    status.textContent = "Export requested for " + data.decisions.length +
      " decisions. Import the saved file, then refresh this page.";
  });
  window.addEventListener("beforeunload", event => {
    if (!dirty || !decisions().length) return;
    event.preventDefault();
    event.returnValue = true;
  });
  refresh();
  if (/^#case-D\d{2}$/.test(location.hash)) {
    const target = document.getElementById(location.hash.slice(1));
    if (target) {
      target.open = true;
      target.scrollIntoView({ block: "start" });
    }
  }
})();
