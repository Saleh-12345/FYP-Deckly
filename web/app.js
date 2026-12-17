/*
  One script for every page (index, result, engineering, login).

  Backend contract (app/server.py implements it):

  POST /api/run   multipart form: file (.pptx), approach (see METHODS)
  200 JSON:
  {
    "ids":            ["S1.1", "S1.2", ...],   every slide unit found in the deck
    "missing":        ["S4.2"],                ids the plan failed to place (empty = full coverage)
    "details_missed": ["F = ma"],              formulas or terms not found word for word in the plan
    "pyramid":        { "question": "...", "ids": [], "children": [ same shape, nested ] },
    "plan_text":      "Slide 1 ...",
    "slides":         [ { topic, subtopic, title, content: [ { text, visual_ids } ] } ],
    "visuals":        [ { id, data_url } ],
    "meta":           { "approach": "single", "provider": "gemini", "tokens": 12345, "seconds": 18.4 }
  }
  Errors: any non-2xx status with { "detail": "what went wrong" }

  GET  /api/history        { "runs": [ { id, filename, transformed_at } ] }   signed-in user's decks only
  GET  /api/history/{id}   the saved result for that deck
  GET  /api/health         { "providers": { "gemini": true, "groq": false, "mistral": true } }

  Accounts:
  POST /api/auth/register  { email, password, name }
  POST /api/auth/login     { email, password }
  POST /api/auth/google    { credential }
  POST /api/auth/logout
  GET  /api/auth/me        the signed-in user, or 401
  GET  /api/auth/config    { google_client_id }

  Add ?demo to a page to try it with sample data and no backend.
*/

const page = document.body.dataset.page;
const $ = (id) => document.getElementById(id);
const METHODS = {
  single: "Single prompt", stepwise: "Stepwise", hybrid: "Title Hybrid",
  embedding: "Embedding Hybrid", retrieval: "Retrieval Hybrid", chaptered: "Chaptered Hybrid", local: "Local-only",
};
const SUPPORTED_EXTENSIONS = [".ppt", ".pptx", ".pdf", ".docx"];

function el(tag, cls, text) {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  if (text !== undefined) node.textContent = text;
  return node;
}

/* Settings and the last result are kept in this browser so both pages can share them. */
function store(key, value) {
  try {
    if (value === undefined) return JSON.parse(localStorage.getItem(key));
    localStorage.setItem(key, JSON.stringify(value));
  } catch { /* storage blocked: the app still works, it just forgets */ }
  return null;
}
const getMethod = () => store("cne:method") || "hybrid";
const demo = new URLSearchParams(location.search).has("demo");

function saveResult(data, savedId) {
  const result = {
    runId: data.run_id || savedId,
    slides: data.lesson_slides || data.slides || [],
    visuals: data.visuals || [],
    pyramid: data.pyramid,
    lessonRevision: 3,
  };
  try {
    sessionStorage.setItem("cne:result", JSON.stringify(result));
  } catch (error) {
    if (!result.runId) throw error;
    sessionStorage.setItem("cne:result", JSON.stringify({runId: result.runId}));
  }
}

const DEMO = {
  ids: ["S1.1", "S2.1", "S2.2", "S3.1", "S4.1", "S4.2", "S5.1", "S6.1"],
  missing: ["S4.2"],
  details_missed: ["f(n) = g(n) + h(n)"],
  pyramid: {
    question: "How can a computer find the best route through a maze of choices?",
    children: [
      { question: "Why is blind search not enough?", ids: ["S1.1", "S2.1", "S2.2"] },
      { question: "How does a guess about the goal help?", children: [
        { question: "What does A* add up?", ids: ["S3.1", "S4.1"] },
        { question: "When does the guess stay honest?", ids: ["S5.1", "S6.1"] },
      ] },
    ],
  },
  plan_text: "Slide 1: How can a computer find the best route through a maze of choices?\nPause and guess: what would you try first?\n\nSlide 2: Why is blind search not enough?\nContent: S1.1, S2.1, S2.2",
  slides: [
    { topic: "Finding a path through a maze", subtopic: "Search strategies", title: "Why is blind search not enough?", content: [
      { text: "Blind search explores possible paths without using clues about the destination." },
      { text: "A heuristic estimates which choices are more promising." },
    ] },
    { topic: "Finding a path through a maze", subtopic: "Heuristic search", title: "How does A* estimate the best route?", content: [
      { text: "A* combines the cost so far with an estimate of the remaining cost." },
      { text: "f(n) = g(n) + h(n)" },
    ] },
  ],
  meta: { approach: "single", provider: "demo", tokens: 0, seconds: 0 },
};

function initHistoryPicker() {
  const select = $("history-select"), button = $("show-history"), status = $("history-status");
  const toggle = $("toggle-history"), panel = $("previous-uploads");
  if (!select || !button || !status) return;

  if (toggle && panel) toggle.addEventListener("click", () => {
    const open = panel.hidden;
    panel.hidden = !open;
    toggle.setAttribute("aria-expanded", String(open));
    toggle.textContent = open ? "Hide previous uploads" : "Previous uploads";
    if (open) panel.scrollIntoView({ behavior: "smooth", block: "start" });
    else toggle.scrollIntoView({ behavior: "smooth", block: "center" });
  });

  fetch("api/history")
    .then((response) => {
      if (!response.ok) throw new Error("Could not load saved decks.");
      return response.json();
    })
    .then(({ runs }) => {
      select.replaceChildren();
      select.append(new Option(runs.length ? "Select a previous deck" : "No transformed decks yet", ""));
      (runs || []).forEach((run) => {
        const date = new Date(run.transformed_at);
        const when = Number.isNaN(date.getTime()) ? "" : " · " + date.toLocaleString();
        const method = run.approach ? " · " + (METHODS[run.approach] || run.approach) : "";
        select.append(new Option(run.filename + method + when, run.id));
      });
      select.disabled = !runs || !runs.length;
      status.textContent = runs && runs.length ? "" : "Completed runs will appear here.";
    })
    .catch((error) => {
      select.replaceChildren(new Option("Saved decks unavailable", ""));
      select.disabled = true;
      status.textContent = error.message;
    });

  select.addEventListener("change", () => { button.disabled = !select.value; });
  button.addEventListener("click", async () => {
    if (!select.value) return;
    button.disabled = true;
    status.textContent = "Opening saved slides…";
    try {
      const response = await fetch("api/history/" + encodeURIComponent(select.value));
      const data = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(data.detail || "Could not open those saved slides.");
      if (page === "engineering") {
        showRun(data);
        status.textContent = "Breakdown loaded.";
        button.disabled = false;
        $("run-info").scrollIntoView({ behavior: "smooth", block: "start" });
        return;
      }
      saveResult(data, select.value);
      window.location.assign("result.html");
    } catch (error) {
      status.textContent = error.message || "Could not open saved slides.";
      button.disabled = !select.value;
    }
  });
}

/* ====================== Home ====================== */

function initHome() {
  const form = $("form"), fileInput = $("file"), drop = $("drop"), runBtn = $("run"), statusEl = $("status");
  const pendingKey = "cne:pending-deck";
  initHistoryPicker();
  const method = getMethod();
  document.querySelectorAll('#home-methods input[name="approach"]').forEach((radio) => {
    radio.checked = radio.value === method;
    radio.addEventListener("change", () => store("cne:method", radio.value));
  });

  const setStatus = (text, isError = false) => {
    statusEl.textContent = text;
    statusEl.classList.toggle("error", isError);
  };

  function openResult(duplicate, runId) {
    const url = new URL("result.html", location.href);
    url.searchParams.set("uploaded", "success");
    if (duplicate) url.searchParams.set("duplicate", "1");
    if (runId) url.searchParams.set("run", runId);
    location.assign(url.href);
  }

  async function watchDeck(pending) {
    let last;
    let disconnected = false;
    const tick = () => {
      const elapsed = Math.round((Date.now() - pending.started) / 1000);
      const retry = last?.retry_at ? Math.max(0, Math.ceil(last.retry_at - Date.now() / 1000)) : null;
      const message = disconnected ? "Reconnecting. The deck may still be processing…" : last?.message || "Processing slides…";
      setStatus(message + (retry > 0 && !disconnected ? ` Retrying in ${retry}s.` : "") + ` · ${elapsed}s elapsed`);
    };
    runBtn.disabled = true;
    tick();
    const timer = setInterval(tick, 1000);
    try {
      for (;;) {
        let response;
        try {
          response = await fetch(`api/deck-jobs/${pending.id}`, {cache: "no-store"});
        } catch {
          disconnected = true;
        }
        if (response?.status === 401) return location.replace(loginUrl());
        if (response && response.status < 500) {
          disconnected = false;
          last = await response.json().catch(() => ({}));
          if (!response.ok || !["queued", "running"].includes(last.status)) {
            try { sessionStorage.removeItem(pendingKey); } catch {}
            if (last.status === "finished") return openResult(pending.duplicate, pending.id);
            throw new Error(last.message || last.detail || "Could not find this deck job.");
          }
        }
        tick();
        await new Promise(resolve => setTimeout(resolve, 1200));
      }
    } finally {
      clearInterval(timer);
      runBtn.disabled = false;
    }
  }

  function showFile(file) {
    $("drop-title").textContent = file ? file.name : "Upload a file";
    $("drop-hint").textContent = file ? (file.size / 1048576).toFixed(1) + " MB · ready to upload · click to change" : "or drag it here";
    drop.classList.toggle("has-file", !!file);
  }
  fileInput.addEventListener("change", () => showFile(fileInput.files[0]));
  ["dragenter", "dragover"].forEach((e) => drop.addEventListener(e, (ev) => { ev.preventDefault(); drop.classList.add("over"); }));
  ["dragleave", "drop"].forEach((e) => drop.addEventListener(e, (ev) => { ev.preventDefault(); drop.classList.remove("over"); }));
  drop.addEventListener("drop", (ev) => {
    const file = ev.dataTransfer.files[0];
    if (!file) return;
    if (!SUPPORTED_EXTENSIONS.includes(fileExtension(file.name))) {
      return setStatus("Supported file types are .ppt, .pptx, .pdf, and .docx.", true);
    }
    const dt = new DataTransfer();
    dt.items.add(file);
    fileInput.files = dt.files;
    showFile(file);
  });

  form.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const file = fileInput.files[0];
    if (!file) return setStatus("Choose a PowerPoint, PDF, or Word file first.", true);
    if (!SUPPORTED_EXTENSIONS.includes(fileExtension(file.name))) {
      return setStatus("Supported file types are .ppt, .pptx, .pdf, and .docx.", true);
    }
    const body = new FormData();
    body.append("file", file);
    body.append("approach", getMethod());
    runBtn.disabled = true;
    setStatus("Uploading deck…");
    try {
      const digest = await crypto.subtle.digest("SHA-256", await file.arrayBuffer());
      const sha256 = [...new Uint8Array(digest)].map(byte => byte.toString(16).padStart(2, "0")).join("");
      const check = await fetch("api/uploads/check", {
        method: "POST",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify({sha256}),
      });
      if (check.status === 401) return location.replace(loginUrl());
      const duplicateResult = await check.json().catch(() => ({}));
      if (!check.ok) throw new Error(duplicateResult.detail || "Could not check whether this deck was uploaded before.");
      const duplicate = duplicateResult.duplicate === true;
      let res = await fetch("api/deck-jobs", {method: "POST", body});
      if ([404, 405].includes(res.status)) res = await fetch("api/run", {method: "POST", body});
      if (res.status === 401) return location.replace(loginUrl());
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || "The server returned an error (" + res.status + ").");
      if (res.status === 202) {
        const pending = {id: data.id, duplicate, started: Date.now()};
        try { sessionStorage.setItem(pendingKey, JSON.stringify(pending)); } catch {}
        await watchDeck(pending);
      } else {
        saveResult(data);
        openResult(duplicate);
      }
    } catch (err) {
      setStatus(err.message || "Could not reach the server. Is it running?", true);
    } finally {
      runBtn.disabled = false;
    }
  });

  if (demo) {
    sessionStorage.setItem("cne:result", JSON.stringify({ slides: DEMO.slides, visuals: DEMO.visuals || [] }));
    window.location.replace("result.html?demo");
    return;
  }
  let pending;
  try { pending = JSON.parse(sessionStorage.getItem(pendingKey)); } catch {}
  if (pending?.id) watchDeck(pending).catch(error => setStatus(error.message, true));
}

function fileExtension(name) {
  const index = name.lastIndexOf(".");
  return index < 0 ? "" : name.slice(index).toLowerCase();
}

async function initResult() {
  const resultParams = new URLSearchParams(location.search);
  if (resultParams.get("uploaded") === "success") {
    const status = $("result-upload-status");
    status.hidden = false;
    status.textContent = resultParams.get("duplicate") === "1"
      ? "Previously uploaded deck processed successfully again."
      : "Deck uploaded and processed successfully.";
  }
  let data;
  try {
    const idFromJob = resultParams.get("run");
    data = demo ? DEMO : idFromJob ? {runId: idFromJob} : JSON.parse(sessionStorage.getItem("cne:result") || "null");
    if (!demo && data?.runId && (!data.slides || data.lessonRevision !== 3)) {
      const id = data.runId;
      const response = await fetch(`api/history/${encodeURIComponent(id)}`);
      if (response.ok) {
        const saved = await response.json();
        saveResult(saved, id);
        data = {runId: id, slides: saved.lesson_slides || saved.slides, visuals: saved.visuals, pyramid: saved.pyramid};
      }
    }
  } catch {
    data = null;
  }
  const slides = data?.slides || [];
  if (!slides.length) {
    $("result-empty").hidden = false;
    return;
  }
  if (data.pyramid) {
    $("result-tree").append(buildNode(data.pyramid, true));
    $("result-pyramid").hidden = false;
  }
  if (data.runId) {
    const download = $("download-powerpoint");
    download.href = `api/history/${encodeURIComponent(data.runId)}/powerpoint`;
    download.hidden = false;
  }

  const visualsById = Object.fromEntries((data.visuals || []).map((visual) => [visual.id, visual]));
  let currentSlide = 0;

  function renderSlide() {
    const slide = slides[currentSlide];
    const opening = slide.kind === "opening";
    $("slide-topic").textContent = opening ? "" : slide.topic || "";
    $("slide-subtopic").textContent = opening ? "" : slide.subtopic || "";
    $("slide-topic").hidden = opening || !slide.topic;
    $("slide-subtopic").hidden = opening || !slide.subtopic;
    $("slide-title").textContent = slide.title || "Key idea";
    $("slide-setup").textContent = slide.setup || slide.question || (opening ? "Take a moment to consider your answer before continuing." : "");
    $("slide-setup").hidden = !$("slide-setup").textContent;
    $("previous-slide").disabled = currentSlide === 0;
    $("next-slide").disabled = currentSlide === slides.length - 1;
    const body = $("slide-content");
    body.replaceChildren();
    (slide.content || []).forEach((item) => {
      const block = el("div", "slide-content-block");
      if (item.label) block.append(el("strong", "", item.label), document.createElement("br"));
      if (item.format === "code") {
        const code = document.createElement("pre");
        code.style.overflowX = "auto";
        code.append(el("code", "", item.text || ""));
        block.append(code);
      } else if (item.text) {
        block.append(document.createTextNode(item.text));
      }
      (item.visual_ids || []).forEach((id) => {
        const visual = visualsById[id];
        if (!visual) return;
        const img = document.createElement("img");
        img.className = "slide-visual";
        img.src = visual.data_url;
        img.alt = "Lecture diagram or image";
        block.append(img);
      });
      body.append(block);
    });
    if (slide.notes?.length) {
      const details = document.createElement("details");
      details.append(el("summary", "", "Speaker notes"));
      slide.notes.forEach(({ text, source_id }) => {
        const note = el("div", "slide-content-block", text);
        if (source_id) note.append(el("small", "slide-source", `Source · ${source_id}`));
        details.append(note);
      });
      body.append(details);
    }
    const dots = $("slide-dots");
    dots.replaceChildren();
    if (slides.length > 12) dots.textContent = "Slide " + (currentSlide + 1) + " of " + slides.length;
    if (slides.length <= 12) slides.forEach((_, index) => {
      const dot = el("button", "slide-dot" + (index === currentSlide ? " active" : ""), String(index + 1));
      dot.type = "button";
      dot.setAttribute("aria-label", "Show slide " + (index + 1));
      dot.setAttribute("aria-current", index === currentSlide ? "true" : "false");
      dot.addEventListener("click", () => { currentSlide = index; renderSlide(); });
      dots.append(dot);
    });
  }

  $("previous-slide").addEventListener("click", () => {
    if (currentSlide > 0) { currentSlide--; renderSlide(); }
  });
  $("next-slide").addEventListener("click", () => {
    if (currentSlide < slides.length - 1) { currentSlide++; renderSlide(); }
  });
  $("result-slides").hidden = false;
  renderSlide();
}

/* ====================== Engineering ====================== */

function buildNode(node, open) {
  const d = document.createElement("details");
  d.open = !!open;
  d.append(el("summary", "", node.question || "(untitled)"));
  if (node.setup) d.append(el("p", "question-setup", node.setup));
  if (node.ids && node.ids.length) {
    const box = el("div", "ids");
    node.ids.forEach((id) => box.append(el("span", "chip", id)));
    d.append(box);
  }
  (node.children || []).forEach((c) => d.append(buildNode(c, false)));
  return d;
}

function showRun(data) {
  const ids = data.ids || [], missing = new Set(data.missing || []), m = data.meta || {};
  const models = [...new Set((m.metrics?.requests || []).map(request => request.served_model || request.model).filter(Boolean))];

  const meta = $("meta");
  meta.replaceChildren();
  [
    ["Method", METHODS[m.approach] || m.approach || "-"],
    ["Model", models.join(", ") || m.provider || "-"],
    ["Tokens", m.tokens ? m.tokens.toLocaleString() : "-"],
    ["Elapsed time", m.seconds ? m.seconds + " s" : "-"],
  ].forEach(([k, v]) => {
    const box = el("div");
    box.append(el("dt", "", k), el("dd", "", String(v)));
    meta.append(box);
  });

  if (m.metrics) {
    const metrics = m.metrics;
    const box = el("div");
    box.append(el("dt", "", "Cost and time metrics"));
    box.append(el("dd", "", JSON.stringify({
      requests: metrics.request_count, failed: metrics.failed_requests,
      input_tokens: metrics.input_tokens, output_tokens: metrics.output_tokens,
      avg_seconds_per_request: metrics.avg_seconds_per_request,
      peak_60s_rpm: metrics.peak_60s_rpm, peak_60s_input_tpm: metrics.peak_60s_input_tpm,
      cost_usd: metrics.cost_usd, usage_unknown_requests: metrics.usage_unknown_requests,
      prompt_bytes: metrics.prompt_bytes, latency_seconds: metrics.latency_seconds,
      rate_limit_wait_seconds: metrics.rate_limit_wait_seconds, retry_wait_seconds: metrics.retry_wait_seconds,
      successful_request_seconds: metrics.successful_request_seconds, failed_request_seconds: metrics.failed_request_seconds,
      planner: metrics.planner, bottleneck: metrics.bottleneck, stages: metrics.stages,
    }, null, 2)));
    meta.append(box);
  }

  const summary = $("summary");
  summary.className = missing.size ? "badge bad" : "badge";
  summary.textContent = missing.size
    ? missing.size + " of " + ids.length + " slide units not placed: " + [...missing].join(", ")
    : "All " + ids.length + " slide units placed";

  $("ledger").replaceChildren(...ids.map((id) => el("span", "chip" + (missing.has(id) ? " missing" : ""), id)));

  const details = $("details");
  details.replaceChildren();
  const dm = data.details_missed || [];
  if (dm.length) {
    const p = el("p");
    p.append("Not found word for word: ");
    dm.forEach((t, i) => { p.append(el("code", "", t)); if (i < dm.length - 1) p.append(", "); });
    details.append(p);
  } else if (ids.length) {
    details.append(el("p", "", "Every formula and defined term appears word for word."));
  }
  $("generated-plan-text").textContent = data.plan_text || "";
  $("generated-plan").hidden = !data.plan_text;
  $("generated-plan").open = false;

  const pyramid = $("pyramid");
  pyramid.replaceChildren();
  if (data.pyramid) pyramid.append(buildNode(data.pyramid, true));

  $("run-info").hidden = false;
  $("empty").hidden = true;
}

async function showProviders() {
  const box = $("providers");
  try {
    const res = await fetch("api/health");
    if (!res.ok) throw new Error();
    const { providers } = await res.json();
    box.replaceChildren(...Object.entries(providers).map(([name, ok]) =>
      el("span", "chip" + (ok ? "" : " missing"), name + (ok ? ": key set" : ": no key"))));
  } catch {
    box.replaceChildren(el("span", "muted", "Backend not reachable. Start the server to see key status."));
  }
}

function initEngineering() {
  initHistoryPicker();
  const current = getMethod();
  document.querySelectorAll('input[name="approach"]').forEach((r) => {
    r.checked = r.value === current;
    r.addEventListener("change", () => store("cne:method", r.value));
  });

  $("run-info").hidden = true;
  $("empty").hidden = false;
  showProviders();
}

/* ====================== Accounts ====================== */

const loginUrl = () => "login.html?next=" + encodeURIComponent(
  (location.pathname.split("/").pop() || "index.html") + (evaluationMode ? "?evaluation" : ""));

/* Every page except login needs a signed-in user. Adds a Sign out link to the nav. */
async function requireLogin() {
  if (demo) return true;
  try {
    const res = await fetch("api/auth/me");
    if (!res.ok) throw new Error("signed out");
    const out = el("a", "", "Sign out");
    out.href = "#";
    out.addEventListener("click", async (ev) => {
      ev.preventDefault();
      await fetch("api/auth/logout", { method: "POST" });
      location.replace("login.html");
    });
    const links = document.querySelector(".nav-links");
    if (links) links.append(out);
    return true;
  } catch {
    location.replace(loginUrl());
    return false;
  }
}

async function initLogin() {
  let mode = "in";
  const next = new URLSearchParams(location.search).get("next") || "";
  const target = /^[\w-]+\.html$/.test(next) || next === "Engineering.html?evaluation" ? next : "index.html";

  const setMode = (m) => {
    mode = m;
    $("tab-in").setAttribute("aria-selected", String(m === "in"));
    $("tab-up").setAttribute("aria-selected", String(m === "up"));
    $("name-row").hidden = m === "in";
    $("submit").textContent = m === "in" ? "Sign in" : "Create account";
    $("password").autocomplete = m === "in" ? "current-password" : "new-password";
    $("auth-error").textContent = "";
  };
  $("tab-in").onclick = () => setMode("in");
  $("tab-up").onclick = () => setMode("up");

  async function send(url, body) {
    $("auth-error").textContent = "";
    try {
      const res = await fetch(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(typeof data.detail === "string" ? data.detail : "Check your details and try again.");
      location.replace(target);
    } catch (err) {
      $("auth-error").textContent = err.message;
    }
  }

  $("auth-form").addEventListener("submit", (ev) => {
    ev.preventDefault();
    send(mode === "in" ? "api/auth/login" : "api/auth/register",
      { email: $("email").value, password: $("password").value, name: $("name").value });
  });

  const cfg = await fetch("api/auth/config").then((r) => r.json()).catch(() => ({}));
  if (!cfg.google_client_id) {
    $("google-block").hidden = true;
    $("google-note").hidden = false;
    return;
  }
  const draw = () => {
    if (!window.google) return setTimeout(draw, 200);
    google.accounts.id.initialize({
      client_id: cfg.google_client_id,
      callback: (r) => send("api/auth/google", { credential: r.credential }),
    });
    google.accounts.id.renderButton($("google"), { theme: "outline", size: "large", width: 280, text: "continue_with" });
  };
  draw();
}

const evaluationMode = page === "engineering" && new URLSearchParams(location.search).has("evaluation");
const reviewerToken = page === "engineering" ? new URLSearchParams(location.hash.slice(1)).get("review") : null;
const pairInvite = page === "engineering" ? new URLSearchParams(location.hash.slice(1)).get("pairs") : null;
const openEvaluation = () => import("./evaluation.js").then(module => module.startEvaluation(METHODS, reviewerToken));

if (page === "engineering") {
  window.addEventListener("hashchange", () => {
    const fragment = new URLSearchParams(location.hash.slice(1));
    if (fragment.get("review") !== reviewerToken || fragment.get("pairs") !== pairInvite) location.reload();
  });
}

if (page === "login") initLogin();
else if (pairInvite) import("./pair_review.js").then(module => module.startPairReviewer(pairInvite));
else if (reviewerToken) openEvaluation();
else requireLogin().then((ok) => {
  if (!ok) return;
  if (page === "home") initHome();
  if (page === "result") initResult();
  if (page === "engineering") {
    if (evaluationMode) openEvaluation();
    else initEngineering();
  }
});
