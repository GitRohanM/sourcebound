// Standalone audit. All state is temporary until the reviewer exports a batch.
(() => {
  const pick = selector => document.querySelector(selector);
  const cards = [...document.querySelectorAll("article")];
  const staged = new Map();
  const pending = new Set();
  const notice = pick("#notice");
  const save = pick("#export");
  const next = pick("#next");
  const nav = pick("nav");
  let selected = null;
  let visible = [];
  let dirty = false;
  const state = card => staged.has(card) ? "staged" : card.dataset.state;
  const labels = { reviewed: "Recorded", ready: "Ready", locked: "Needs label", staged: "Staged" };
  function show(card, focus) {
    if (selected) selected.hidden = true;
    selected = card;
    pick("#empty").hidden = !!card;
    if (card) {
      card.hidden = false;
      if (focus) card.querySelector("h2").focus();
    }
    for (const b of nav.children) b.setAttribute("aria-current", String(b.dataset.key === card?.dataset.key));
    next.disabled = !visible.some(c => c !== card && state(c) === "ready");
  }
  function refresh() {
    const text = pick("#search").value.toLowerCase().trim();
    const status = pick("#state").value;
    const method = pick("#method").value;
    const outcome = pick("#outcome").value;
    const scroll = nav.scrollTop;
    nav.replaceChildren();
    visible = cards.filter(c => (!status || state(c) === status) && c.dataset.method.includes(method) &&
      (!outcome || c.dataset.outcome === outcome) &&
      (c.dataset.key + " " + c.querySelector("h2").textContent).toLowerCase().includes(text));
    for (const c of visible) {
      const b = document.createElement("button");
      b.dataset.key = c.dataset.key;
      b.textContent = c.dataset.key.split("-")[0] + " · " + c.dataset.method.split("").join("+");
      const tag = document.createElement("span");
      tag.textContent = labels[state(c)];
      b.appendChild(tag);
      b.onclick = () => show(c, true);
      nav.appendChild(b);
    }
    nav.scrollTop = scroll;
    save.disabled = !staged.size;
    pick("#status").textContent = visible.length + " in view · " + staged.size + " staged across all filters";
    show(visible.includes(selected) ? selected : visible.find(c => state(c) === "ready") || visible[0], false);
  }
  for (const card of cards) {
    card.hidden = true;
    const stage = card.querySelector(".stage");
    if (!stage) continue;
    function reset() {
      staged.delete(card);
      dirty = true;
      stage.textContent = "Stage review";
      stage.disabled = false;
      notice.textContent = "";
      refresh();
    }
    card.onchange = () => {
      pending.add(card);
      reset();
    };
    card.querySelector(".clear").onclick = () => {
      for (const input of card.querySelectorAll("input")) input.checked = false;
      pending.delete(card);
      reset();
    };
    stage.onclick = () => {
      const data = {key: card.dataset.key, fingerprint: card.dataset.fingerprint, supported: [], facts: [], correct_refusal: null};
      for (const question of card.querySelectorAll("fieldset")) {
        const choice = question.querySelector(":checked");
        if (!choice) {
          notice.textContent = "Choose a verdict for every item before staging.";
          question.querySelector("input").focus();
          return;
        }
        const value = choice.value === "yes";
        if (question.dataset.field === "correct_refusal") data.correct_refusal = value;
        else data[question.dataset.field].push(value);
      }
      staged.set(card, data);
      pending.delete(card);
      dirty = true;
      stage.textContent = "Staged";
      stage.disabled = true;
      notice.textContent = "Review staged locally.";
      refresh();
    };
  }
  for (const filter of document.querySelectorAll(".tools select, .tools input")) filter.oninput = refresh;
  next.onclick = () => {
    const index = visible.indexOf(selected);
    const target = [...visible.slice(index+1), ...visible.slice(0,index)].find(c => state(c) === "ready");
    if (target) show(target,true);
  };
  save.onclick = () => {
    if (!staged.size) return;
    const { run, dataset } = document.body.dataset;
    const file = {format:"sourcebound-audits-v1",run,dataset,decisions:[...staged.values()]};
    const url = URL.createObjectURL(new Blob([JSON.stringify(file)], {type:"application/json"}));
    const link = document.createElement("a");
    link.href = url;
    link.download = "sourcebound-audits.json";
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 15000);
    dirty = false;
    pick("#how").open = true;
    notice.textContent = "Import the download, then refresh this page." + (pending.size ? " Unstaged choices were excluded." : "");
  };
  window.addEventListener("beforeunload", event => {
    if (!pending.size && !(dirty && staged.size)) return;
    event.preventDefault();
    event.returnValue = true;
  });
  refresh();
})();
