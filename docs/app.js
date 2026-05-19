// CriterAlign project page — examples viewer.
// Loads docs/examples.json and wires up the case + verdict tabs.

const VOTE_LABEL = {
  vote_model_A: "A",
  vote_model_B: "B",
  vote_tie: "Tie",
  vote_both_bad: "Both-bad",
};

function voteToLetter(v) {
  return VOTE_LABEL[v] || v || "?";
}

function statusBadge(predicted, human) {
  if (!predicted || !human) return "";
  return predicted === human
    ? '<span class="ok">✓ matches human</span>'
    : '<span class="ko">✗ disagrees with human</span>';
}

function el(id) { return document.getElementById(id); }

async function loadManifest() {
  const res = await fetch("examples.json", { cache: "no-cache" });
  if (!res.ok) throw new Error(`Failed to load examples.json: ${res.status}`);
  return res.json();
}

async function fetchText(path) {
  try {
    const r = await fetch(path, { cache: "no-cache" });
    if (!r.ok) return null;
    return await r.text();
  } catch (e) {
    return null;
  }
}

function renderCaseTabs(cases, onSelect) {
  const host = el("case-tabs");
  host.innerHTML = "";
  cases.forEach((c, i) => {
    const b = document.createElement("button");
    b.textContent = String(i + 1);
    b.setAttribute("role", "tab");
    b.dataset.idx = i;
    b.addEventListener("click", () => onSelect(i));
    host.appendChild(b);
  });
  setActiveTab(0);
}

function setActiveTab(i) {
  document.querySelectorAll("#case-tabs button")
    .forEach((b, j) => b.classList.toggle("active", j === i));
}

function renderMeta(c) {
  const human = voteToLetter(c.human_vote);
  const mono = voteToLetter(c.monolithic_vote);
  const crit = voteToLetter(c.criteralign_vote);
  const monoStatus = c.monolithic_vote === c.human_vote
    ? '<span class="ok">✓</span>' : '<span class="ko">✗</span>';
  const critStatus = c.criteralign_vote === c.human_vote
    ? '<span class="ok">✓</span>' : '<span class="ko">✗</span>';
  el("meta").innerHTML = `
    <span><strong>Category:</strong> ${c.category || "—"}</span>
    <span><strong>Models:</strong> A = <code>${c.model_A || "?"}</code> · B = <code>${c.model_B || "?"}</code></span>
    <span><strong>Human:</strong> ${human}</span>
    <span><strong>Monolithic:</strong> ${mono} ${monoStatus}</span>
    <span><strong>CriterAlign:</strong> ${crit} ${critStatus}</span>
  `;
}

async function renderVisualOrExec(side, c) {
  const target = el(`visual-${side.toLowerCase()}`);
  target.innerHTML = "";
  const hasShot = side === "A" ? c.has_screenshot_A : c.has_screenshot_B;
  if (hasShot) {
    const img = document.createElement("img");
    img.loading = "lazy";
    img.alt = `Solution ${side} rendered screenshot`;
    img.src = `${c.folder}/screenshot_${side}.png`;
    target.appendChild(img);
    return;
  }
  // Fallback: execution output
  const execPath = side === "A"
    ? (c.exec_A_path || "exec_A.txt")
    : (c.exec_B_path || "exec_B.txt");
  const txt = await fetchText(`${c.folder}/${execPath}`);
  const pre = document.createElement("pre");
  pre.textContent = txt || "(no rendered output)";
  target.appendChild(pre);
}

async function renderCode(side, c) {
  const path = side === "A" ? c.code_A_path : c.code_B_path;
  const lang = side === "A" ? c.code_A_lang : c.code_B_lang;
  const code = await fetchText(`${c.folder}/${path}`);
  const node = el(`code-${side.toLowerCase()}`);
  node.textContent = code || "(missing)";
  node.className = `language-${lang || "plaintext"}`;
  if (window.hljs && window.hljs.highlightElement) {
    window.hljs.highlightElement(node);
  }
}

async function renderInstruction(c) {
  const path = `${c.folder}/instruction.md`;
  const txt = await fetchText(path);
  el("instruction").textContent = txt || c.instruction || "";
}

function renderVerdictPanels(c) {
  el("mono-vote").textContent = voteToLetter(c.monolithic_vote);
  el("mono-status").innerHTML = statusBadge(c.monolithic_vote, c.human_vote);
  el("mono-rationale").textContent = c.mono_rationale || "(no rationale captured)";

  el("crit-vote").textContent = voteToLetter(c.criteralign_vote);
  el("crit-status").innerHTML = statusBadge(c.criteralign_vote, c.human_vote);
  el("crit-rationale").textContent = c.criteralign_rationale || "(no rationale captured)";

  const meta = c.psf_metadata || {};
  const n_init = meta.n_initial_criteria || (c.criteria_final?.length || 0);
  const n_final = meta.n_final_criteria || (c.criteria_final?.length || 0);
  const n_psf = meta.n_position_swap_filtered || 0;
  el("psf-summary").textContent =
    `SCF retained ${n_final} of ${n_init} criteria (${n_psf} dropped as order-sensitive). ` +
    `Remaining criterion-level verdicts are fed to the final judge with HPAG.`;

  const tbody = el("criteria-rows");
  tbody.innerHTML = "";
  const judgments = c.criterion_judgments_final || [];
  const criteria = c.criteria_final || [];
  // Index criterion text by id where possible.
  const critById = {};
  criteria.forEach((cr) => { if (cr.id) critById[cr.id] = cr; });

  judgments.forEach((j, idx) => {
    const text = (j.criterion || critById[j.criterion_id]?.criterion || "—").trim();
    const v = (j.judgment || "").toUpperCase();
    const cls = v === "A" ? "verdict-A" : v === "B" ? "verdict-B" : "verdict-tie";
    const conf = j.confidence || "—";
    const tr = document.createElement("tr");
    tr.innerHTML = `
      <td>${idx + 1}</td>
      <td>${escapeHtml(text)}</td>
      <td class="${cls}">${v || "—"}</td>
      <td>${conf}</td>
    `;
    tbody.appendChild(tr);
  });
}

function escapeHtml(s) {
  return String(s)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;");
}

function renderNarrative(c) {
  el("narrative").innerHTML = `<strong>What changes:</strong> ${escapeHtml(c.narrative || "")}`;
}

function bindVerdictTabs() {
  const without = el("tab-without");
  const withT = el("tab-with");
  const viewWithout = el("verdict-without");
  const viewWith = el("verdict-with");
  function show(name) {
    without.classList.toggle("active", name === "without");
    withT.classList.toggle("active", name === "with");
    viewWithout.classList.toggle("active", name === "without");
    viewWith.classList.toggle("active", name === "with");
  }
  without.addEventListener("click", () => show("without"));
  withT.addEventListener("click", () => show("with"));
}

function bindBibtexCopy() {
  const btn = el("copy-bibtex");
  if (!btn) return;
  btn.addEventListener("click", async () => {
    const text = el("bibtex").innerText;
    try {
      await navigator.clipboard.writeText(text);
      btn.textContent = "Copied ✓";
      setTimeout(() => (btn.textContent = "Copy BibTeX"), 1500);
    } catch (e) {
      btn.textContent = "Copy failed";
    }
  });
}

async function renderCase(c) {
  renderMeta(c);
  await Promise.all([
    renderInstruction(c),
    renderVisualOrExec("A", c),
    renderVisualOrExec("B", c),
    renderCode("A", c),
    renderCode("B", c),
  ]);
  renderVerdictPanels(c);
  renderNarrative(c);
  // Always reset to the "Without HPAG" tab when switching cases.
  el("tab-without").click();
}

async function main() {
  const cases = await loadManifest();
  if (!cases.length) {
    document.getElementById("viewer").innerHTML = "<p>No examples found.</p>";
    return;
  }
  bindVerdictTabs();
  bindBibtexCopy();
  renderCaseTabs(cases, async (i) => {
    setActiveTab(i);
    await renderCase(cases[i]);
  });
  await renderCase(cases[0]);
}

main().catch((err) => {
  console.error(err);
  const v = document.getElementById("viewer");
  if (v) v.innerHTML = `<p style="color:#b42318;">Failed to load examples: ${err.message}</p>`;
});
