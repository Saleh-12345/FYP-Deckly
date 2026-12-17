const $ = id => document.getElementById(id);
const apiRoot = "api/evaluation";
const presets = {
  "6–10": {
    title: "Floyd–Warshall",
    concepts: ["Intermediate vertices", "Distance recurrence", "Recurrence in pseudocode", "Predecessor matrix", "Path recovery"],
    dependencies: ["Introduce the intermediate-vertex index before explaining the recurrence.",
      "Explain the recurrence before applying it in pseudocode.",
      "Define the predecessor matrix before using it to recover a path."],
  },
  "20–26": {
    title: "Johnson’s algorithm",
    concepts: ["Nonnegative-weight requirement for Dijkstra", "Shortest-path preservation under reweighting",
      "Bellman–Ford potentials", "Dijkstra on the reweighted graph", "Recovering original distances"],
    dependencies: ["Explain the nonnegative-weight requirement before motivating reweighting.",
      "Explain how Bellman–Ford supplies the potentials before applying the reweighting.",
      "Explain the reweighting before running Dijkstra on the new weights."],
  },
};
const answerLevels = [["full", "Fully"], ["partial", "Partially"], ["missing", "Missing"]];
const orderLevels = [["met", "Met"], ["reversed", "Reversed"], ["missing", "Missing"]];

function node(tag, text, className) {
  const result = document.createElement(tag);
  if (text !== undefined) result.textContent = text;
  if (className) result.className = className;
  return result;
}

function button(text, action) {
  const result = node("button", text);
  result.type = "button";
  result.addEventListener("click", action);
  return result;
}

function options(select, items, empty) {
  const current = select.value;
  select.replaceChildren();
  if (empty) select.append(new Option(empty, ""));
  for (const [value, label] of items) select.append(new Option(label, value));
  if (items.some(([value]) => value === current)) select.value = current;
}

function field(label, control) {
  const wrapper = node("label", label);
  wrapper.append(control);
  return wrapper;
}

function table(headers, rows) {
  const frame = node("div", undefined, "benchmark-table");
  frame.tabIndex = 0;
  frame.setAttribute("role", "region");
  frame.setAttribute("aria-label", "Scrollable comparison metrics");
  const result = node("table");
  const head = result.createTHead().insertRow();
  for (const header of headers) {
    const cell = node("th", header);
    cell.scope = "col";
    head.append(cell);
  }
  const body = result.createTBody();
  for (const cells of rows) {
    const row = body.insertRow();
    for (const [index, value] of cells.entries()) {
      const cell = node(index === 0 ? "th" : "td");
      if (index === 0) cell.scope = "row";
      if (value instanceof Node) cell.append(value);
      else cell.textContent = value;
      row.append(cell);
    }
  }
  frame.append(result);
  return frame;
}

async function request(path, {token, body, method = "GET"} = {}) {
  const headers = {};
  if (token) headers.Authorization = "Bearer " + token;
  if (body && !(body instanceof FormData)) {
    headers["Content-Type"] = "application/json";
    body = JSON.stringify(body);
  }
  const response = await fetch(apiRoot + path, {method, headers, body, cache: "no-store"});
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    const invalid = Array.isArray(data.detail) && data.detail[0]?.msg;
    const error = new Error(typeof data.detail === "string" ? data.detail : invalid || "That request could not be completed.");
    error.status = response.status;
    throw error;
  }
  return data;
}

const seconds = value => value == null || !Number.isFinite(Number(value)) ? "—" : `${Number(value).toFixed(1)} s`;
const jobMessage = job => job.retry_at
  ? `${job.message} Retrying in ${Math.max(0, Math.ceil(job.retry_at - Date.now() / 1000))}s.`
  : job.message;
const providerWait = row => row.provider_wait_seconds ?? row.retry_wait_seconds ?? row.rate_limit_wait_seconds;
const displayStatus = row => {
  if (row.status === "failed" && row.requests?.length && row.requests.every(attempt =>
    attempt.http_status === 408 || (attempt.http_status >= 500 && attempt.http_status < 600))) {
    return "provider_unavailable";
  }
  return row.status;
};
const hasVisibleTime = value => typeof value === "number" && Number(value.toFixed(1)) > 0;
const names = (methods, id) => methods[id] || id;
const toLines = value => value.split("\n").map(line => line.trim()).filter(Boolean);
const ratio = (counts, key) => {
  const total = Object.values(counts).reduce((sum, value) => sum + value, 0);
  return total ? `${counts[key] || 0}/${total}` : "—";
};

function initializeBenchmarkForm(state, methods, config) {
  const form = $("evaluation-run-form");
  const fields = form.elements;
  const status = $("evaluation-run-status");
  const help = $("evaluation-run-help");
  const submit = form.querySelector('button[type="submit"]');
  const supported = new Map(config.providers.map(item => [item.id, item.model]));
  options(fields.provider, config.providers.map(item => [item.id, item.id === "gemini" ? "Gemini" : item.id]));
  if (!supported.size) {
    options(fields.provider, [], "No provider keys available");
    help.textContent = "No provider API keys are configured. Local-only can run without a key; Single prompt, Stepwise, and Hybrid methods need a provider key. Add one to .env and restart the app to enable them.";
  } else {
    help.textContent = "Upload a file, choose a page/slide range, and select methods. Model-based methods use the pinned provider and model; Local-only makes no model calls.";
  }
  fields.source.closest("label").hidden = !config.sample;
  if (supported.has("gemini")) fields.provider.value = "gemini";
  if (config.sample) {
    fields.source.append(new Option("APSP sample deck", "sample"));
    fields.source.value = "upload";
  }
  for (const id of config.methods) {
    const input = node("input");
    input.type = "checkbox";
    input.name = "method";
    input.value = id;
    input.checked = Boolean(supported.size || id === "local");
    input.disabled = !supported.size && id !== "local";
    $("evaluation-methods").append(field(names(methods, id), input));
    input.addEventListener("change", syncProvider);
  }

  function syncProvider() {
    const modelNeeded = [...form.querySelectorAll('[name="method"]:checked')].some(input => input.value !== "local");
    fields.provider.disabled = fields.model.disabled = !modelNeeded;
    fields.model.required = modelNeeded;
    $("evaluation-endpoint").hidden = !modelNeeded || fields.provider.value !== "openrouter";
    fields.endpoint.required = modelNeeded && fields.provider.value === "openrouter";
    fields.planner_ab.disabled = !modelNeeded;
  }

  const setModel = () => {
    const provider = fields.provider.value;
    const previous = state.batches.find(batch => batch.model && batch.model !== "Local-only" &&
      batch.status === "finished" && batch.provider === provider);
    const current = previous?.model || (provider === "gemini" ? "gemini-3.5-flash-lite" : supported.get(provider));
    fields.model.value = current === "openrouter/free" ? "" : current || "";
    syncProvider();
  };
  const fileExtension = name => {
    const index = name.lastIndexOf(".");
    return index < 0 ? "" : name.slice(index).toLowerCase();
  };
  let countRequest = 0;
  let selectedCount;
  const applySection = () => {
    if (fields.section.value) {
      [fields.first_slide.value, fields.last_slide.value] = fields.section.value.split("-");
    }
  };
  const syncSource = () => {
    const sample = fields.source.value === "sample";
    $("evaluation-section").hidden = !sample;
    $("evaluation-upload").hidden = sample;
    fields.file.required = !sample;
    const singleDocument = !sample && fields.file.files[0]
      && fileExtension(fields.file.files[0].name) === ".docx";
    fields.first_slide.disabled = fields.last_slide.disabled = Boolean(singleDocument);
    if (sample) applySection();
    else {
      fields.first_slide.value = "1";
      fields.last_slide.value = singleDocument ? "1" : selectedCount || "1";
    }
  };
  fields.provider.addEventListener("change", setModel);
  fields.source.addEventListener("change", syncSource);
  fields.file.addEventListener("change", () => {
    const file = fields.file.files[0];
    $("evaluation-file-name").textContent = file?.name || "No file selected";
    selectedCount = undefined;
    const requestId = ++countRequest;
    syncSource();
    if (!file || fileExtension(file.name) === ".docx") return;
    const statusCount = $("evaluation-slide-count");
    statusCount.textContent = "Counting slides…";
    const body = new FormData();
    body.append("file", file);
    request("/slide-count", {method: "POST", body}).then(result => {
      if (requestId !== countRequest || fields.file.files[0] !== file) return;
      selectedCount = result.count;
      fields.last_slide.value = String(result.count);
      statusCount.textContent = `${result.count} slides detected`;
    }).catch(error => {
      if (requestId === countRequest) statusCount.textContent = error.message;
    });
  });
  fields.section.addEventListener("change", applySection);
  for (const range of [fields.first_slide, fields.last_slide]) {
    range.addEventListener("input", () => { fields.section.value = ""; });
  }
  setModel();
  syncSource();
  form.addEventListener("submit", async event => {
    event.preventDefault();
    const selected = [...form.querySelectorAll('[name="method"]:checked')].map(input => input.value);
    if (!selected.length) {
      status.textContent = "Choose at least one method.";
      return;
    }
    const settings = {
      first_slide: Number(fields.first_slide.value), last_slide: Number(fields.last_slide.value),
      provider: fields.provider.value, model: fields.model.value.trim(), endpoint: fields.endpoint.value.trim(),
      methods: selected, repeats: Number(fields.repeats.value), max_output_tokens: Number(fields.max_output_tokens.value),
      planner_ab: !fields.planner_ab.disabled && fields.planner_ab.checked, sample: fields.source.value === "sample",
    };
    const body = new FormData();
    body.append("settings", JSON.stringify(settings));
    if (!settings.sample && fields.file.files[0]) body.append("file", fields.file.files[0]);
    submit.disabled = true;
    status.textContent = "Queueing benchmark…";
    try {
      const job = await request("/benchmarks", {method: "POST", body});
      await state.watch(job.id);
    } catch (error) {
      status.textContent = error.message;
      submit.disabled = false;
    }
  });
}

function runLabel(methods, row) {
  return row.phase === "methods" ? names(methods, row.approach)
    : `${row.requested_planner === "llm" ? "Model" : "Local"} planner`;
}

function metricRatio(value, total) {
  return typeof value === "number" && typeof total === "number" && total > 0 ? value / total : null;
}

function metricValue(value, total) {
  const ratio = metricRatio(value, total);
  if (ratio == null) return {text: "N/A", tone: "neutral"};
  return {
    text: `${value} / ${total}`,
    tone: ratio >= 1 ? "good" : ratio > 0 ? "partial" : "bad",
  };
}

function renderMetrics(batch, methods, compare) {
  const body = $("evaluation-report-body");
  body.replaceChildren();
  const reports = batch.rows || [];
  if (reports.length) {
    const download = node("a", "Download benchmark CSV");
    download.href = `${apiRoot}/benchmarks/${batch.id}/results.csv`;
    const pricing = node("p", "Expected PKR uses the benchmark timestamp to select DeepSeek Flash peak or off-peak pricing. " +
      "Input without cache counts uses the cache-miss rate. ", "muted");
    const source = node("a", "Official DeepSeek pricing");
    source.href = "https://api-docs.deepseek.com/quick_start/pricing/";
    pricing.append(source);
    const timing = node("p", "Elapsed time includes all attempts and waits. Latency counts completed work and excludes failed attempts and retry waits.", "muted");
    body.append(download, pricing, timing);
  }

  for (const [phase, heading] of [["methods", "Method runs"], ["planner_ab", "Slide-plan comparison"]]) {
    const runs = reports.filter(row => row.phase === phase);
    if (!runs.length) continue;
    body.append(node("h3", heading));
    let order = {key: "original", direction: 1};
    const indexedRuns = runs.map((row, index) => ({row, index}));
    const columns = [
      {key: "status", label: "Status", value: row => ({success: 0, fallback: 1, provider_unavailable: 2, failed: 3}[displayStatus(row)] ?? 4)},
      {key: "latency", label: "Latency", value: row => row.latency_seconds},
      {key: "time", label: "Elapsed", title: "Total elapsed time", value: row => row.total_seconds},
      {key: "provider_wait", label: "Provider wait", value: providerWait},
      {key: "failed_time", label: "Failed attempt time", value: row => row.failed_request_seconds},
      {key: "calls", label: "Attempts", title: "Model requests", value: row => row.request_count},
      {key: "question_count", label: "Questions", title: "Generated question count, including the main question", value: row => row.question_count},
      {key: "input_tokens", label: "Input tokens", title: "Input token count; marked partial when usage data is incomplete", value: row => row.input_tokens},
      {key: "output_tokens", label: "Output tokens", title: "Output token count; marked partial when usage data is incomplete", value: row => row.output_tokens},
      {key: "prompt_bytes", label: "Prompt bytes", value: row => row.prompt_bytes},
      {key: "cost", label: "Cost", title: "Estimated cost in USD", value: row => row.cost_usd},
      {key: "expected_cost", label: "Expected DeepSeek cost (PKR)", value: row => row.deepseek_flash_expected_pkr},
      {key: "source_ids", label: "Source IDs", value: row => metricRatio(row.quality?.placed_units, row.quality?.source_units)},
      {key: "formulas", label: "Formulas", title: "Formulas preserved / detected", value: row => metricRatio(row.quality?.formulas_preserved, row.quality?.formulas_total)},
      {key: "terms", label: "Defined terms", value: row => metricRatio(row.quality?.defined_terms_preserved, row.quality?.defined_terms_total)},
      {key: "slowest_stage", label: "Slowest stage", title: "Slowest processing stage and elapsed time", value: row => row.bottleneck?.seconds},
    ];
    const frame = node("div", undefined, "benchmark-table benchmark-metrics-table");
    frame.tabIndex = 0;
    frame.setAttribute("role", "region");
    frame.setAttribute("aria-label", `${heading} metrics table`);
    const result = node("table");
    const header = result.createTHead().insertRow();
    const sortHeaders = new Map();
    const sortArrows = new Map();
    const methodHeader = node("th", "Run");
    methodHeader.scope = "col";
    header.append(methodHeader);
    for (const column of columns) {
      const cell = node("th");
      cell.scope = "col";
      if (column.title) cell.title = column.title;
      cell.tabIndex = 0;
      cell.className = "benchmark-sortable";
      const label = node("span", column.label);
      const arrow = node("span", "↕", "benchmark-sort-arrow");
      cell.append(label, arrow);
      const sort = () => {
        order = order.key === column.key
          ? {key: column.key, direction: -order.direction}
          : {key: column.key, direction: 1};
        renderHeaders();
        renderRows();
      };
      cell.addEventListener("click", sort);
      cell.addEventListener("keydown", event => {
        if (event.key === "Enter" || event.key === " ") {
          event.preventDefault();
          sort();
        }
      });
      sortHeaders.set(column.key, cell);
      sortArrows.set(column.key, arrow);
      header.append(cell);
    }
    const planHeader = node("th", "Plan");
    planHeader.scope = "col";
    header.append(planHeader);
    const tableBody = result.createTBody();
    frame.append(result);

    function renderCells(row) {
      const quality = row.quality || {};
      const tableRow = tableBody.insertRow();
      const method = node("th", runLabel(methods, row));
      method.scope = "row";
      tableRow.append(method);

      const status = displayStatus(row);
      const outcome = {provider_unavailable: "Provider unavailable", failed: "Method error"}[status] || status;
      const statusTone = status === "success" ? "good" : status === "failed" ? "bad" : "partial";
      const statusCell = tableRow.insertCell();
      statusCell.append(node("span", outcome, `benchmark-metric-tag metric-${statusTone}`));
      const failure = row.error || row.planner_fallback;
      if (failure) {
        const details = node("details");
        details.append(node("summary", "Details"), node("p", failure));
        statusCell.append(details);
      }

      const estimate = row.deepseek_flash_expected_pkr == null ? "Unknown"
        : `PKR ${row.deepseek_flash_expected_pkr.toFixed(6)} · ${row.deepseek_flash_pricing_period}` +
          (row.deepseek_flash_attempts_without_usage ? " (partial)" : "");
      const tokenMetric = value => ({
        text: value == null || (row.usage_unknown_requests && !value)
          ? "Unknown"
          : `${value}${row.usage_unknown_requests ? " (partial)" : ""}`,
        tone: value == null || (row.usage_unknown_requests && !value)
          ? "neutral"
          : row.usage_unknown_requests ? "partial" : "neutral",
      });
      const values = [
        {text: seconds(row.latency_seconds), tone: "neutral"},
        {text: seconds(row.total_seconds), tone: "neutral"},
        {text: seconds(providerWait(row)), tone: "neutral"},
        {text: seconds(row.failed_request_seconds), tone: "neutral"},
        {text: row.request_count ?? "—", tone: "neutral"},
        {text: row.question_count_unavailable ? "Unavailable" : row.question_count ?? "—", tone: "neutral"},
        tokenMetric(row.input_tokens),
        tokenMetric(row.output_tokens),
        {text: row.prompt_bytes ?? "—", tone: "neutral"},
        {text: row.cost_usd == null ? "Unknown" : `$${row.cost_usd}`, tone: row.cost_usd == null ? "neutral" : "good"},
        {text: estimate, tone: row.deepseek_flash_attempts_without_usage ? "partial" : "neutral"},
        metricValue(quality.placed_units, quality.source_units),
        metricValue(quality.formulas_preserved, quality.formulas_total),
        metricValue(quality.defined_terms_preserved, quality.defined_terms_total),
      ];
      for (const item of values) {
        const cell = tableRow.insertCell();
        cell.append(node("span", String(item.text), `benchmark-metric-tag metric-${item.tone}`));
      }
      const stageCell = tableRow.insertCell();
      if (row.bottleneck) {
        const bottleneck = node("details", undefined, "benchmark-stage-breakdown");
        bottleneck.append(node("summary", `${row.bottleneck.stage.replaceAll("_", " ")} · ${seconds(row.bottleneck.seconds)}`));
        const stages = node("ul", undefined, "benchmark-stage-list");
        const entries = Object.entries(row.stages || {}).filter(([stage, detail]) =>
          stage === row.bottleneck.stage || hasVisibleTime(detail.seconds));
        for (const [stage, detail] of entries) {
          const parts = [
            ["Completed model calls", detail.successful_request_seconds],
            ["Failed attempts", detail.failed_request_seconds],
            ["Retry wait", detail.retry_wait_seconds],
            ["Local", detail.local_seconds],
          ].filter(([, value]) => hasVisibleTime(value));
          if (stage === row.bottleneck.stage) {
            for (const [label, value] of parts) stages.append(node("li", `${label} · ${seconds(value)}`));
            continue;
          }
          const item = node("li");
          const stageDetails = node("details");
          stageDetails.append(node("summary", `${stage.replaceAll("_", " ")} · ${seconds(detail.seconds)}`));
          if (parts.length) {
            const breakdown = node("ul", undefined, "benchmark-stage-parts");
            for (const [label, value] of parts) breakdown.append(node("li", `${label} · ${seconds(value)}`));
            stageDetails.append(breakdown);
          }
          item.append(stageDetails);
          stages.append(item);
        }
        if (stages.childElementCount) {
          bottleneck.append(stages);
          stageCell.append(bottleneck);
        } else {
          stageCell.textContent = `${row.bottleneck.stage.replaceAll("_", " ")} · ${seconds(row.bottleneck.seconds)}`;
        }
      } else {
        stageCell.textContent = "—";
      }
      const planCell = tableRow.insertCell();
      if (["success", "fallback"].includes(row.status)) {
        planCell.append(button("Compare", () => compare(row.run_id)));
      } else {
        planCell.textContent = "—";
      }
    }

    function renderRows() {
      let sorted = indexedRuns.slice();
      const column = columns.find(item => item.key === order.key);
      if (column) {
        sorted.sort((a, b) => {
          const first = column.value(a.row);
          const second = column.value(b.row);
          if (first == null || Number.isNaN(first)) return second == null || Number.isNaN(second) ? a.index - b.index : 1;
          if (second == null || Number.isNaN(second)) return -1;
          const comparison = typeof first === "string" ? first.localeCompare(second) : first - second;
          return comparison * order.direction || a.index - b.index;
        });
      }
      tableBody.replaceChildren();
      for (const {row} of sorted) renderCells(row);
    }

    function renderHeaders() {
      for (const column of columns) {
        const active = order.key === column.key;
        const arrow = active ? (order.direction === 1 ? "↑" : "↓") : "↕";
        sortArrows.get(column.key).textContent = arrow;
        sortHeaders.get(column.key).setAttribute("aria-sort", active ? (order.direction === 1 ? "ascending" : "descending") : "none");
        sortHeaders.get(column.key).setAttribute("aria-label", `${column.label}, sort ${active ? (order.direction === 1 ? "ascending" : "descending") : "ascending"}`);
      }
    }

    renderHeaders();
    renderRows();
    body.append(frame);

    const missingCounts = runs.filter(row =>
      row.question_count == null && !row.question_count_pending && !row.question_count_unavailable &&
      ["success", "fallback"].includes(row.status) && row.run_id);
    if (missingCounts.length) {
      for (const row of missingCounts) row.question_count_pending = true;
      Promise.all(missingCounts.map(async row => {
        try {
          const plan = await request(`/benchmarks/${batch.id}/plan/${row.run_id}`);
          row.question_count = countPyramidQuestions(plan.pyramid);
        } catch (error) {
          row.question_count_unavailable = true;
          console.error(`Could not load question count for ${row.run_id}.`, error);
        } finally {
          row.question_count_pending = false;
        }
      })).then(() => {
        if (body.contains(frame)) renderRows();
      });
    }
  }
}

function pressOnly(group, attribute, selected) {
  for (const control of group.querySelectorAll(`button[data-${attribute}]`)) {
    control.setAttribute("aria-pressed", String(control.dataset[attribute] === selected));
  }
}

function countPyramidQuestions(tree) {
  if (!tree) return 0;
  return 1 + (tree.children || []).reduce((total, child) => total + countPyramidQuestions(child), 0);
}

function comparisonTreeMarkup(tree, level = 2) {
  const item = node("li");
  const headingLevel = Math.min(level + 2, 6);
  item.append(node(`h${headingLevel}`, tree.question, `comparison-question comparison-question-level-${Math.min(level, 5)}`));
  if (tree.ids?.length) item.append(sourceReferences(tree.ids));
  const children = tree.children || [];
  if (children.length) {
    const list = node("ul");
    for (const child of children) list.append(comparisonTreeMarkup(child, level + 1));
    item.append(list);
  }
  return item;
}

function pyramidMarkup(tree) {
  if (!tree) return node("p", "This saved plan has no question pyramid.", "muted");
  const content = node("div", undefined, "comparison-pyramid");
  const questionCount = countPyramidQuestions(tree);
  content.append(node("p", `${questionCount} ${questionCount === 1 ? "question" : "questions"}`, "comparison-question-count"));
  content.append(node("h3", tree.question, "comparison-root"));
  if (tree.setup) content.append(node("p", tree.setup, "question-setup"));
  const list = node("ul", undefined, "evaluation-tree");
  for (const child of tree.children || []) list.append(comparisonTreeMarkup(child));
  if (list.childElementCount) content.append(list);
  if (tree.ids?.length) content.append(sourceReferences(tree.ids));
  return content;
}

function compositionMarkup(report, url) {
  const link = node("a", "Download composition CSV");
  link.href = apiRoot + url + "/results.csv";
  const ratio = (value, total) => value == null ? "—" : (total ? `${value}/${total}` : "—");
  const rows = report.rows.map(row => {
    const quality = row.quality;
    let artifact = "—";
    if (row.artifact) {
      artifact = node("a", "PowerPoint");
      artifact.href = apiRoot + url + "/" + row.artifact;
      artifact.setAttribute("aria-label", `Download ${row.label} PowerPoint`);
    }
    const name = node("div", row.label);
    if (row.error) {
      const error = node("details");
      const outcome = {provider_unavailable: "Provider unavailable", failed: "Method error", fallback: "Rules fallback"};
      error.append(node("summary", outcome[displayStatus(row)] || "Details"), node("p", row.error));
      name.append(error);
    } else if (row.status === "fallback") {
      name.append(node("p", "Rules fallback", "muted"));
    }
    return [name, artifact, quality?.slides ?? "—", seconds(row.latency_seconds), seconds(row.total_seconds),
      seconds(providerWait(row)), seconds(row.failed_request_seconds),
      row.request_count && row.usage_unknown_requests ? "Partial" : (row.total_tokens ?? "—"),
      ratio(quality?.source_in_notes_or_on_slide, quality?.source_units),
      ratio(quality?.source_on_slide, quality?.source_units),
      ratio(quality?.images_embedded, quality?.images),
      ratio(quality?.images_with_same_page_context, quality?.images),
      quality?.image_bounds_violations ?? "—", row.teaching_briefs_applied ?? "—", row.model_sections_repaired ?? "—"];
  });
  return [link, table(["Method", "Slides file", "Slides", "Latency", "Elapsed", "Provider wait", "Failed attempt time", "Tokens", "Source in slides or notes",
    "Source visible", "Images embedded", "Images with same-page text", "Image region violations", "Briefs applied", "Rule repairs"], rows)];
}

function comparisonPlanMarkup(plan) {
  const content = node("div");
  if (plan.lesson_slides?.length) {
    content.append(comparisonSlidesMarkup(plan.lesson_slides, plan.visuals || []));
    const sourcePlan = node("details", undefined, "comparison-slide-details");
    sourcePlan.append(node("summary", "Full slide plan"), node("pre", plan.plan_text));
    content.append(sourcePlan);
  } else {
    content.append(node("pre", plan.plan_text));
  }
  return content;
}

function comparisonSlidesMarkup(slides, visuals) {
  if (!Array.isArray(slides) || !slides.length) {
    return node("p", "No slide content is available for this saved plan.", "muted");
  }
  const viewer = node("div", undefined, "slide-viewer comparison-slide-viewer");
  const previous = node("button", "Previous slide", "slide-nav-arrow previous");
  previous.type = "button";
  previous.setAttribute("aria-label", "Previous slide");
  const card = node("article", undefined, "slide-card comparison-slide-card");
  const next = node("button", "Next slide", "slide-nav-arrow next");
  next.type = "button";
  next.setAttribute("aria-label", "Next slide");
  const frame = node("div", undefined, "comparison-slide-frame");
  const position = node("p", undefined, "comparison-slide-count");
  const sourceDetails = node("details", undefined, "comparison-slide-details");
  const visualsById = new Map(visuals.map(visual => [visual.id, visual]));
  let current = 0;

  function renderSlide() {
    const slide = slides[current];
    card.replaceChildren();
    const title = slide.title || `Slide ${current + 1}`;
    if (slide.topic) card.append(node("p", slide.topic, "slide-topic"));
    card.append(node("h3", title, "comparison-slide-title"));
    if (slide.setup || slide.question) card.append(node("p", slide.setup || slide.question, "slide-setup"));
    const content = node("ul", undefined, "comparison-slide-points");
    for (const item of slide.content || []) {
      const point = node("li");
      if (item.label) point.append(node("strong", item.label), document.createElement("br"));
      if (item.format === "code") {
        const code = node("pre");
        code.style.overflowX = "auto";
        code.append(node("code", item.text));
        point.append(code);
      } else if (item.text) {
        point.append(document.createTextNode(item.text));
      }
      for (const id of item.visual_ids || []) {
        const visual = visualsById.get(id);
        if (!visual) continue;
        const image = node("img", undefined, "slide-visual");
        image.src = visual.data_url;
        image.alt = "Lecture diagram or image";
        point.append(image);
      }
      if (point.hasChildNodes()) content.append(point);
    }
    if (content.childElementCount) card.append(content);
    sourceDetails.hidden = !slide.notes?.length;
    sourceDetails.open = false;
    sourceDetails.replaceChildren();
    if (!sourceDetails.hidden) {
      sourceDetails.append(node("summary", "Speaker notes"));
      const fullText = node("ul");
      for (const note of slide.notes) fullText.append(node("li", note.text, "slide-content-block"));
      sourceDetails.append(fullText);
    }
    position.textContent = `Slide ${current + 1} of ${slides.length}`;
    previous.disabled = current === 0;
    next.disabled = current === slides.length - 1;
  }

  previous.addEventListener("click", () => {
    if (current > 0) {
      current -= 1;
      renderSlide();
    }
  });
  next.addEventListener("click", () => {
    if (current < slides.length - 1) {
      current += 1;
      renderSlide();
    }
  });
  viewer.append(previous, card, next);
  frame.append(viewer, position, sourceDetails);
  renderSlide();
  return frame;
}

function initializeComparison(methods, createPairReview) {
  const benchmark = $("evaluation-report");
  const status = $("evaluation-report-status");
  const controls = $("comparison-views");
  const pickers = $("comparison-pickers");
  const mobile = $("comparison-mobile");
  const panes = $("comparison-panes");
  const selects = {left: $("comparison-left"), right: $("comparison-right")};
  const metrics = $("evaluation-report-body");
  const savedPlans = new Map();
  let batch;
  let available = [];
  let mode = "pyramid";
  let revision = 0;
  let loadRevision = 0;

  function getPlan(runId) {
    const url = `/benchmarks/${batch.id}/plan/${runId}`;
    if (!savedPlans.has(url)) {
      savedPlans.set(url, request(url).catch(error => {
        savedPlans.delete(url);
        throw error;
      }));
    }
    return savedPlans.get(url);
  }

  function choose(runId) {
    if (runId !== selects.left.value) selects.right.value = runId;
    setSide(runId === selects.left.value ? "left" : "right");
    setMode("pyramid");
    selects.right.focus({preventScroll: true});
  }

  async function renderComposition(run, article, current) {
    if (run.phase !== "methods") {
      article.replaceChildren(node("p", "Select a question-pyramid method to compare its slide layouts."));
      return;
    }
    const url = `/benchmarks/${batch.id}/plan/${run.run_id}/composition`;
    const refresh = async start => {
      const status = node("p", start ? "Starting slide composition…" : "Checking available comparisons…", "muted");
      status.setAttribute("role", "status");
      article.replaceChildren(status);
      try {
        let result = await request(url, start ? {method: "POST"} : {});
        while (result.status === "running" && current === revision) {
          status.textContent = jobMessage(result);
          await new Promise(resolve => setTimeout(resolve, 1500));
          if (current === revision) result = await request(url);
        }
        if (current !== revision) return;
        const compareLayouts = button(result.status === "finished" ? "Rerun layout benchmark" : "Benchmark layouts",
          () => refresh(true));
        if (result.status === "finished") {
          const review = result.current_layout
            ? pairReviewAction("Create blind layout review", batch.id, run.run_id, createPairReview)
            : node("p", "Rerun the layout benchmark to compare decks made with the updated composer.", "muted");
          article.replaceChildren(...compositionMarkup(result, url), review, compareLayouts);
        } else {
          status.textContent = result.message || "Compare slide layouts using this same saved question plan.";
          article.replaceChildren(status, compareLayouts);
        }
      } catch (error) {
        if (current !== revision) return;
        status.textContent = error.message;
        article.append(button("Back to layout results", () => refresh(false)));
      }
    };
    await refresh(false);
  }

  async function render() {
    const current = ++revision;
    const showingMetrics = mode === "metrics";
    panes.hidden = showingMetrics || !available.length;
    pickers.hidden = showingMetrics || !available.length;
    mobile.hidden = showingMetrics || !selects.right.value;
    panes.classList.toggle("single-plan", !selects.right.value);
    metrics.hidden = !showingMetrics;
    $("comparison-swap").disabled = available.length < 2 || selects.left.value === selects.right.value;
    pressOnly(controls, "view", mode);
    if (showingMetrics) {
      if (batch) renderMetrics(batch, methods, choose);
      return;
    }
    await Promise.all(Object.entries(selects).map(async ([side, select]) => {
      const title = $("comparison-name-" + side);
      const article = $("comparison-content-" + side);
      const download = $("comparison-download-" + side);
      article.classList.toggle("comparison-scroll-slides", mode === "plan");
      const run = available.find(row => row.run_id === select.value);
      $("comparison-pane-" + side).hidden = !run;
      download.hidden = true;
      if (!run) return;
      title.textContent = runLabel(methods, run);
      article.replaceChildren(node("p", "Loading plan…", "muted"));
      try {
        const plan = await getPlan(run.run_id);
        if (current !== revision) return;
        if (plan.has_study_slides) {
          download.href = `${apiRoot}/benchmarks/${batch.id}/plan/${run.run_id}/powerpoint`;
          download.setAttribute("aria-label", `Download PowerPoint for ${title.textContent}`);
          download.hidden = false;
        }
        if (mode === "composition") {
          await renderComposition(run, article, current);
          return;
        }
        article.replaceChildren(mode === "plan" ? comparisonPlanMarkup(plan) : pyramidMarkup(plan.pyramid));
        article.scrollTop = 0;
      } catch (error) {
        if (current === revision) article.replaceChildren(node("p", error.message));
      }
    }));
  }

  function setMode(value) {
    mode = value;
    render();
  }

  function setSide(value) {
    panes.dataset.side = value;
    pressOnly(mobile, "side", value);
  }

  for (const item of controls.querySelectorAll("[data-view]")) {
    item.addEventListener("click", () => setMode(item.dataset.view));
  }
  for (const item of mobile.querySelectorAll("[data-side]")) {
    item.addEventListener("click", () => setSide(item.dataset.side));
  }
  for (const [side, select] of Object.entries(selects)) {
    select.addEventListener("change", () => { setSide(select.value ? side : "left"); render(); });
  }
  $("comparison-swap").addEventListener("click", () => {
    [selects.left.value, selects.right.value] = [selects.right.value, selects.left.value];
    render();
  });

  return async function load(batchId, focusedRun) {
    const current = ++loadRevision;
    revision += 1;
    const action = $("evaluation-pair-action");
    action.hidden = true;
    action.replaceChildren();
    controls.hidden = panes.hidden = metrics.hidden = true;
    metrics.replaceChildren();
    const lastBatch = batch?.id;
    const lastPair = [selects.left.value, selects.right.value];
    available = [];
    batch = undefined;
    if (!batchId) {
      status.textContent = "Run a benchmark to open its question pyramids here.";
      return;
    }
    status.textContent = "Loading benchmark…";
    try {
      const result = await request("/benchmarks/" + batchId);
      if (current !== loadRevision || benchmark.value !== batchId) return;
      batch = result;
      const rows = result.rows || [];
      mode = rows.some(row => row.phase === "methods") ? "metrics" : "pyramid";
      available = rows.filter(row => row.status === "success" || row.status === "fallback");
      const finished = available.filter(row => row.phase === "methods");
      action.hidden = new Set(finished.filter(row => row.status === "success").map(row => row.approach)).size < 2;
      if (!action.hidden) action.append(pairReviewAction("Create blind slide review", batchId, "", createPairReview));
      const left = finished.find(row => row.approach === "embedding") || finished[0] || available[0];
      const right = finished.find(row => row.approach === "retrieval" && row.repeat === left?.repeat)
        || finished.find(row => row.approach !== left?.approach && row.repeat === left?.repeat)
        || available.find(row => row.run_id !== left?.run_id);
      const lookup = new Set(available.map(row => row.run_id));
      const choices = available.map(row => [row.run_id, runLabel(methods, row)]);
      options(selects.left, choices);
      options(selects.right, choices, "Choose a second run");
      selects.left.value = (lastBatch === batchId && lookup.has(lastPair[0]) ? lastPair[0] : left?.run_id) || "";
      selects.right.value = (lookup.has(focusedRun) ? focusedRun
        : lastBatch === batchId && lookup.has(lastPair[1]) ? lastPair[1] : right?.run_id) || "";
      selects.right.disabled = available.length < 2;
      controls.hidden = !rows.length;
      status.textContent = available.length ? ""
        : batch.message || "This benchmark has no saved plans. See Metrics for the run outcomes.";
      setSide("left");
      await render();
    } catch (error) {
      if (current === loadRevision) status.textContent = error.message;
    }
  };
}

function benchmarkLabel(batch) {
  if (batch.source_name === "Week_08_Floyd_Warshall_and_Johnson_APSP.pptx" && presets[batch.slides.join("–")]) {
    return `${presets[batch.slides.join("–")].title} · slides ${batch.slides.join("–")} · ${batch.model}${batch.status === "finished" ? "" : " · " + batch.status}`;
  }
  return `${batch.source_name} · slides ${batch.slides.join("–")} · ${batch.model}${batch.status === "finished" ? "" : " · " + batch.status}`;
}

function addTopic(state) {
  const holder = $("evaluation-topics");
  if (holder.children.length >= 6) return;
  const topic = node("fieldset", undefined, "evaluation-fields evaluation-topic");
  topic.append(node("legend", "Topic"));
  const select = node("select");
  select.name = "benchmark_id";
  select.required = true;
  options(select, state.batches.filter(batch => batch.status === "finished").map(batch => [batch.id, benchmarkLabel(batch)]),
          "Choose a finished benchmark");
  const title = node("input");
  title.name = "topic_title";
  title.required = true;
  title.maxLength = 100;
  const concepts = node("textarea");
  concepts.name = "concepts";
  concepts.rows = 4;
  concepts.required = true;
  const dependencies = node("textarea");
  dependencies.name = "dependencies";
  dependencies.rows = 4;
  dependencies.required = true;
  const template = button("Fill sample checklist", () => {
    const batch = state.batches.find(item => item.id === select.value);
    const preset = presets[batch?.slides.join("–")];
    if (!preset) return;
    title.value = preset.title;
    concepts.value = preset.concepts.join("\n");
    dependencies.value = preset.dependencies.join("\n");
  });
  template.hidden = true;
  select.addEventListener("change", () => {
    const batch = state.batches.find(item => item.id === select.value);
    template.hidden = !batch || !/apsp|floyd|johnson/i.test(batch.source_name) || !presets[batch.slides.join("–")];
  });
  const actions = node("div", undefined, "evaluation-actions");
  const remove = button("Remove topic", () => {
    if (holder.children.length > 1) topic.remove();
  });
  actions.append(template, remove);
  const grid = node("div", undefined, "evaluation-grid");
  grid.append(field("Required concepts · one per line", concepts), field("Learning dependencies · one per line", dependencies));
  topic.append(field("Benchmark", select), field("Topic name", title), grid, actions);
  holder.append(topic);
}

function refreshTopicOptions(batches) {
  const choices = batches.filter(batch => batch.status === "finished").map(batch => [batch.id, benchmarkLabel(batch)]);
  for (const select of $("evaluation-topics").querySelectorAll("select")) {
    options(select, choices, "Choose a finished benchmark");
    select.dispatchEvent(new Event("change"));
  }
}

function renderQuality(result, studyId, methods) {
  const container = $("evaluation-quality-results");
  container.replaceChildren(node("h3", "Quality results"), node("p", `Pinned model · ${result.model}`));
  const download = node("a", "Download ratings CSV");
  download.href = `${apiRoot}/reviews/${studyId}/results.csv`;
  container.append(download);
  const grouped = Map.groupBy(result.results, item => item.topic);
  for (const [topic, rows] of grouped) {
    container.append(node("h3", topic));
    container.append(table(["Method", "Strong opening puzzle", "Questions fully answered", "Concepts covered", "Dependencies met",
      "Strong grouping", "Major error ratings", "Benchmark latency", "Evidence"], rows.map(row => {
      const notes = node("details");
      notes.append(node("summary", "Ratings and notes"));
      for (const rating of row.ratings) {
        const entry = node("p", `${rating.reviewer} · Curiosity ${rating.curiosity || "unrated"} · Fidelity ${rating.fidelity} · Grouping ${rating.grouping}`);
        notes.append(entry, node("p", rating.evidence || "No issue recorded."));
      }
      const link = node("a", names(methods, row.method));
      const comparison = new URLSearchParams({evaluation: "", batch: row.metrics.benchmark_id, run: row.metrics.run_id});
      link.href = "Engineering.html?" + comparison.toString() + "#compare";
      return [link, ratio(row.counts.curiosity, "strong"), ratio(row.counts.answers, "full"), ratio(row.counts.concepts, "full"),
        ratio(row.counts.dependencies, "met"), ratio(row.counts.grouping, "strong"),
        ratio(row.counts.fidelity, "major"), seconds(row.metrics.latency_seconds), notes];
    })));
  }
}

function pairReviewAction(label, batchId, runId, onCreate) {
  const area = node("div", undefined, "evaluation-actions");
  const feedback = node("span");
  feedback.setAttribute("role", "status");
  const original = node("input");
  original.type = "file";
  original.accept = ".ppt,.pptx,.pdf";
  const attachment = field("Original benchmark file", original);
  attachment.hidden = true;
  const create = button(label, async () => {
    const body = new FormData();
    if (runId) body.append("run_id", runId);
    if (original.files[0]) body.append("file", original.files[0]);
    create.disabled = true;
    feedback.textContent = "Creating slide review…";
    try {
      await onCreate(batchId, body);
      feedback.textContent = "";
    } catch (error) {
      feedback.textContent = error.message;
      if (error.status === 428) {
        attachment.hidden = false;
        original.focus();
      }
    } finally {
      create.disabled = false;
    }
  });
  create.classList.add("evaluation-primary");
  original.addEventListener("change", () => { if (original.files.length) create.click(); });
  area.append(create, attachment, feedback);
  return area;
}

async function showPairStudy(studyId, methods, status, invites) {
  const url = "/pair-reviews/" + studyId;
  let review = await request(url);
  if ($("evaluation-study").value !== studyId) return;
  if (!review.share) {
    status.textContent = review.message || "Rendering was interrupted. Create the review again from its benchmark.";
    return;
  }
  const share = new URL("Engineering.html?evaluation", location.href);
  share.hash = new URLSearchParams({pairs: `${studyId}.${review.share}`});
  const link = node("a", "Open review");
  link.href = share.href;
  link.target = "_blank";
  link.rel = "noopener noreferrer";
  const input = node("input");
  input.readOnly = true;
  input.value = share.href;
  input.addEventListener("focus", () => input.select());
  const copy = button("Copy review link", async () => {
    try {
      await navigator.clipboard.writeText(share.href);
      copy.textContent = "Copied";
    } catch {
      input.focus();
    }
  });
  copy.classList.add("evaluation-primary");
  const actions = node("div", undefined, "evaluation-actions");
  actions.append(copy, link);
  invites.replaceChildren(field("Share this link with all reviewers", input), actions);
  const local = ["localhost", "127.0.0.1", "[::1]"].includes(location.hostname);
  invites.append(node("p", local
    ? "This is a localhost link. For other devices, share the link from a Deckly address they can reach."
    : "Reviewers can open the link without signing in.", "muted"));
  while (review.status === "rendering" && $("evaluation-study").value === studyId) {
    status.textContent = review.decks
      ? `Rendering slides · ${review.rendered} of ${review.decks} decks ready`
      : "Preparing the original and variant decks…";
    await new Promise(resolve => setTimeout(resolve, 1200));
    if ($("evaluation-study").value !== studyId) return;
    review = await request(url);
  }
  if ($("evaluation-study").value !== studyId) return;
  if (review.status !== "ready") {
    invites.replaceChildren();
    status.textContent = review.message || "Rendering was interrupted. Create the review again from its benchmark.";
    return;
  }
  status.textContent = `${review.finished} of ${review.started} started reviews completed`;
  const results = $("evaluation-quality-results");
  if (!review.summary.length) {
    results.replaceChildren(node("p", "Results appear as reviewers finish. Use Refresh to check for new responses.", "muted"));
    return;
  }
  const download = node("a", "Download votes as CSV");
  download.href = apiRoot + url + "/results.csv";
  const metric = (row, key) => [row[key][row.first] || 0, row[key][row.second] || 0, row[key].Tie || 0].join(" / ");
  const rows = review.summary.sort((a, b) => a.group.localeCompare(b.group)).map(row => [
    row.group, names(methods, row.first), names(methods, row.second), row.votes,
    ...["engagement", "clarity", "study_preference"].map(key => metric(row, key)),
  ]);
  results.replaceChildren(node("h3", "Preferences from completed reviews"), download,
    node("p", "Counts show how many reviewers preferred the first deck, the second deck, or chose a tie.", "muted"),
    table(["Comparison", "First deck", "Second deck", "Responses", "Engagement", "Clarity", "Study preference"], rows));
}

async function showStudy(studyId, methods) {
  const invites = $("evaluation-invites");
  const status = $("evaluation-study-status");
  invites.replaceChildren();
  $("evaluation-quality-results").replaceChildren();
  if (!studyId) {
    status.textContent = "Create a review to get links for your teammates.";
    return;
  }
  status.textContent = "Loading review…";
  try {
    if ($("evaluation-study").selectedOptions[0]?.dataset.kind === "pairs") {
      await showPairStudy(studyId, methods, status, invites);
      return;
    }
    const study = await request("/reviews/" + studyId);
    if ($("evaluation-study").value !== studyId) return;
    const submitted = study.reviewers.filter(reviewer => reviewer.submitted).length;
    status.textContent = `${submitted}/${study.reviewers.length} reviewers submitted · results unlock after all reviews.`;
    for (const reviewer of study.reviewers) {
      const block = node("div", undefined, "evaluation-invite");
      const title = node("strong", reviewer.label);
      const progress = node("span", reviewer.submitted ? "Submitted" : `${reviewer.completed}/${study.total} saved`, "muted");
      const url = new URL("Engineering.html?evaluation&reviewer", location.href);
      url.hash = new URLSearchParams({review: reviewer.token});
      const link = node("a", "Open review");
      link.href = url.href;
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      const copy = button("Copy link", async () => {
        try {
          await navigator.clipboard.writeText(link.href);
          copy.textContent = "Copied";
        } catch {
          status.textContent = "Copy the destination of the review link.";
        }
      });
      block.append(title, progress, link, copy);
      invites.append(block);
    }
    if (submitted === study.reviewers.length) {
      const result = await request(`/reviews/${studyId}/results`);
      if ($("evaluation-study").value !== studyId) return;
      status.textContent = "All reviews submitted.";
      renderQuality(result, studyId, methods);
    }
  } catch (error) {
    if ($("evaluation-study").value === studyId) status.textContent = error.message;
  }
}

function initializeReviewSetup(state, methods) {
  const form = $("evaluation-review-form");
  const studies = $("evaluation-study");
  const status = $("evaluation-review-status");
  const refresh = async selected => {
    const response = await request("/reviews");
    options(studies, response.studies.map(study => [study.id, study.title]), "Choose a review");
    for (const [index, study] of response.studies.entries()) studies.options[index + 1].dataset.kind = study.kind;
    studies.value = selected || studies.value || response.studies[0]?.id || "";
    if (response.studies.length) $("evaluation-reviews").prepend($("evaluation-study-panel"));
    await showStudy(studies.value, methods);
  };
  state.openPairStudy = async id => {
    location.hash = "reviews";
    await refresh(id);
  };
  addTopic(state);
  $("evaluation-add-topic").addEventListener("click", () => addTopic(state));
  studies.addEventListener("change", () => showStudy(studies.value, methods));
  $("evaluation-refresh-study").addEventListener("click", () => refresh(studies.value).catch(error => {
    $("evaluation-study-status").textContent = error.message;
  }));
  form.addEventListener("submit", async event => {
    event.preventDefault();
    const topics = [...$("evaluation-topics").children].map(topic => ({
      benchmark_id: topic.querySelector('[name="benchmark_id"]').value,
      title: topic.querySelector('[name="topic_title"]').value.trim(),
      concepts: toLines(topic.querySelector('[name="concepts"]').value),
      dependencies: toLines(topic.querySelector('[name="dependencies"]').value),
    }));
    const body = {title: form.elements.title.value.trim(), reviewers: form.elements.reviewers.value.split(",")
      .map(name => name.trim()).filter(Boolean), topics};
    const submit = form.querySelector('button[type="submit"]');
    submit.disabled = true;
    status.textContent = "Creating review…";
    try {
      const study = await request("/reviews", {method: "POST", body});
      status.textContent = "Review created. Share one link with each reviewer.";
      await refresh(study.id);
      $("evaluation-study").focus();
    } catch (error) { status.textContent = error.message; }
    finally { submit.disabled = false; }
  });
  return refresh();
}

function sourceReferences(ids) {
  const detail = node("details", undefined, "source-references");
  detail.append(node("summary", `${ids.length} source ${ids.length === 1 ? "unit" : "units"}`),
    node("code", ids.join(", ")));
  return detail;
}

function treeMarkup(tree) {
  const item = node("li");
  item.append(node("strong", tree.question));
  if (tree.ids?.length) item.append(sourceReferences(tree.ids));
  if (tree.children.length) {
    const children = node("ul");
    for (const child of tree.children) children.append(treeMarkup(child));
    item.append(children);
  }
  return item;
}

function sourceMarkup(source) {
  const list = node("div", undefined, "evaluation-source");
  if (source.warning) list.append(node("p", source.warning, "muted"));
  const visuals = new Map(source.visuals.map(visual => [visual.id, visual]));
  for (const [number, units] of Map.groupBy(source.units, unit => unit.slide)) {
    const details = node("details");
    const title = units.find(unit => unit.title)?.title;
    details.append(node("summary", title ? `Slide ${number} · ${title}` : `Slide ${number}`));
    for (const unit of units) {
      const row = node("div", undefined, "evaluation-unit");
      row.append(node("code", unit.id), node("p", unit.text));
      const visual = visuals.get(unit.id);
      if (visual && /^data:image\/[\w.+-]+;base64,/.test(visual.data_url)) {
        const img = node("img");
        img.src = visual.data_url;
        img.alt = `Original figure ${unit.id}`;
        img.loading = "lazy";
        row.append(img);
      }
      details.append(row);
    }
    list.append(details);
  }
  return list;
}

function addScore(container, name, text, choices, selected, hint) {
  const row = node("div", undefined, "evaluation-rating");
  const select = node("select");
  select.name = name;
  select.required = true;
  options(select, choices, "Choose a rating");
  if (selected) select.value = selected;
  row.append(field(text, select));
  if (hint) row.append(node("span", hint, "muted"));
  container.append(row);
}

function renderRating(task) {
  const form = $("reviewer-form");
  const ratings = $("reviewer-ratings");
  ratings.replaceChildren();
  const saved = task.rating || {};
  addScore(ratings, "curiosity", "Does the opening give you something concrete you want to figure out?",
    [["strong", "A concrete puzzle with a reason to care"], ["mixed", "A question with little tension"],
      ["weak", "A topic label or generic review question"]], saved.curiosity);
  addScore(ratings, "fidelity", "Technical fidelity", [["none", "No issue"], ["minor", "Minor issue"], ["major", "Major error"]], saved.fidelity);
  addScore(ratings, "grouping", "Hierarchy and grouping", [["strong", "Distinct and coherent"], ["mixed", "Some overlap or weak grouping"],
    ["weak", "Major overlap or weak grouping"]], saved.grouping);
  const lists = [
    ["Answerability", "answers", task.questions, item => item.question, answerLevels],
    ["Required concepts", "concepts", task.concepts, item => item, answerLevels],
    ["Learning order", "dependencies", task.dependencies, item => item, orderLevels],
  ];
  for (const [title, key, entries, label, choices] of lists) {
    ratings.append(node("h4", title));
    for (const [index, entry] of entries.entries()) {
      addScore(ratings, key, label(entry), choices, saved[key]?.[index], entry.ids?.join(", "));
    }
  }
  form.elements.evidence.value = saved.evidence || "";
}

async function startReviewer(token) {
  $("engineering-links").hidden = true;
  $("engineering-heading").textContent = "Blind quality review";
  $("engineering-description").hidden = true;
  $("evaluation-reviewer").hidden = false;
  const status = $("reviewer-status");
  const content = $("reviewer-content");
  const taskSelect = $("reviewer-task");
  const form = $("reviewer-form");
  const submit = $("reviewer-submit");
  const saveStatus = $("reviewer-save-status");
  const save = form.querySelector('button[type="submit"]');
  const peer = $("reviewer-peer");
  const reading = $("reviewer-reading");
  const views = $("reviewer-views");
  const mobile = $("reviewer-mobile");
  const peerPane = $("reviewer-peer-pane");
  const drafts = new Map();
  const previews = new Map();
  let tasks = [];
  let loadedId;
  let mode = "pyramid";
  let previewVersion = 0;

  function currentRating() {
    const values = new FormData(form);
    return {fidelity: values.get("fidelity"), grouping: values.get("grouping"), curiosity: values.get("curiosity"),
      answers: values.getAll("answers"), concepts: values.getAll("concepts"),
      dependencies: values.getAll("dependencies"), evidence: values.get("evidence")};
  }

  function syncPicker() {
    const index = tasks.findIndex(task => task.id === taskSelect.value);
    $("reviewer-previous").disabled = index <= 0;
    $("reviewer-next").disabled = index < 0 || index >= tasks.length - 1;
    const peers = tasks.map((task, number) => ({...task, number: number + 1}))
      .filter(task => task.topic_index === tasks[index]?.topic_index && task.id !== taskSelect.value);
    options(peer, peers.map(task => [task.id, `Plan ${task.number}`]), "None");
    $("reviewer-peer-label").hidden = !peers.length || !["pyramid", "plan"].includes(mode);
  }

  async function renderPeer() {
    const version = ++previewVersion;
    const id = peer.value;
    peerPane.hidden = !id || reading.hidden;
    reading.classList.toggle("single-plan", peerPane.hidden);
    mobile.hidden = peerPane.hidden;
    if (peerPane.hidden) {
      showReviewerSide("primary");
      return;
    }
    const pane = $("reviewer-peer-content");
    $("reviewer-peer-name").textContent = `Plan ${tasks.findIndex(task => task.id === id) + 1}`;
    pane.replaceChildren(node("p", "Loading plan…", "muted"));
    try {
      if (!previews.has(id)) previews.set(id, await request(`/reviewer/tasks/${id}?preview=true`, {token}));
      if (version !== previewVersion) return;
      const plan = previews.get(id);
      pane.replaceChildren(mode === "plan" ? node("pre", plan.plan_text) : pyramidMarkup(plan.tree));
      pane.scrollTop = 0;
    } catch (error) {
      if (version === previewVersion) pane.replaceChildren(node("p", error.message));
    }
  }

  function showReviewerSide(side) {
    reading.dataset.side = side;
    pressOnly(mobile, "side", side);
  }

  function showView(value) {
    mode = value;
    pressOnly(views, "view", mode);
    reading.hidden = mode !== "pyramid" && mode !== "plan";
    $("reviewer-tree").hidden = mode !== "pyramid";
    $("reviewer-plan").hidden = mode !== "plan";
    $("reviewer-source").hidden = mode !== "source";
    form.hidden = mode !== "rating";
    $("reviewer-plan-name").textContent = mode === "plan" ? "Slide plan to score" : "Question pyramid to score";
    syncPicker();
    renderPeer();
  }

  async function loadTask(id) {
    if (!id) return;
    if (loadedId) drafts.set(loadedId, currentRating());
    loadedId = null;
    content.hidden = true;
    status.textContent = "Loading plan and source…";
    try {
      const task = await request(`/reviewer/tasks/${id}`, {token});
      if (taskSelect.value !== id) return;
      $("reviewer-topic").textContent = `${task.title} · slides ${task.slides.join("–")}`;
      $("reviewer-tree").replaceChildren(pyramidMarkup(task.tree));
      $("reviewer-plan").textContent = task.plan_text;
      $("reviewer-source").replaceChildren(sourceMarkup(task.source));
      renderRating({...task, rating: drafts.get(id) || task.rating});
      saveStatus.textContent = "";
      loadedId = id;
      content.hidden = false;
      showReviewerSide("primary");
      showView("pyramid");
      status.textContent = "Use the source slides to support your ratings.";
    } catch (error) { status.textContent = error.message; }
  }
  async function refresh(advance = false) {
    const review = await request("/reviewer", {token});
    $("engineering-heading").textContent = review.title;
    $("engineering-description").hidden = false;
    $("engineering-description").textContent = `Blind review · ${review.reviewer}`;
    if (review.submitted) {
      $("reviewer-work").hidden = true;
      status.textContent = "Review submitted. Your ratings are saved.";
      return;
    }
    $("reviewer-work").hidden = false;
    tasks = review.tasks;
    options(taskSelect, tasks.map((task, index) => [task.id, `Plan ${index + 1} · ${task.topic}${task.complete ? " · saved" : ""}`]));
    const next = tasks.find(task => !task.complete);
    submit.disabled = Boolean(next);
    if (advance && next) taskSelect.value = next.id;
    if (advance || !loadedId) await loadTask(taskSelect.value);
    if (!next) status.textContent = "Every rating is saved. Submit your review when ready.";
  }
  taskSelect.addEventListener("change", () => loadTask(taskSelect.value));
  const move = delta => {
    const current = tasks.findIndex(task => task.id === taskSelect.value);
    const next = tasks[current + delta];
    if (!next) return;
    taskSelect.value = next.id;
    loadTask(next.id);
  };
  $("reviewer-previous").addEventListener("click", () => move(-1));
  $("reviewer-next").addEventListener("click", () => move(1));
  peer.addEventListener("change", renderPeer);
  for (const control of views.querySelectorAll("[data-view]")) {
    control.addEventListener("click", () => {
      if (loadedId) showView(control.dataset.view);
    });
  }
  for (const control of mobile.querySelectorAll("[data-side]")) {
    control.addEventListener("click", () => showReviewerSide(control.dataset.side));
  }
  form.addEventListener("submit", async event => {
    event.preventDefault();
    if (!loadedId) return;
    const id = loadedId;
    save.disabled = taskSelect.disabled = true;
    saveStatus.textContent = "Saving rating…";
    try {
      const rating = currentRating();
      await request(`/reviewer/tasks/${id}`, {method: "PUT", token, body: rating});
      drafts.set(id, rating);
      await refresh(true);
      taskSelect.focus();
    } catch (error) { saveStatus.textContent = error.message; }
    finally { save.disabled = taskSelect.disabled = false; }
  });
  submit.addEventListener("click", async () => {
    submit.disabled = true;
    try {
      await request("/reviewer/submit", {method: "POST", token});
      await refresh();
    } catch (error) {
      submit.disabled = false;
      status.textContent = error.message;
    }
  });
  try { await refresh(true); }
  catch (error) { status.textContent = error.message; }
}

export async function startEvaluation(methods, token) {
  $("engineering-home").hidden = true;
  document.body.dataset.evaluationMode = token ? "reviewer" : "owner";
  if (token) {
    await startReviewer(token);
    return;
  }
  $("engineering-heading").textContent = "Evaluation";
  $("engineering-description").textContent = "Run benchmarks and review how well each plan teaches the source material.";
  $("engineering-links").querySelector('[aria-current="page"]')?.removeAttribute("aria-current");
  $("evaluation-link").setAttribute("aria-current", "page");
  $("evaluation-workspace").hidden = false;
  const state = {batches: []};
  const status = $("evaluation-load-status");
  const report = $("evaluation-report");
  const compare = initializeComparison(methods, async (batchId, body) => {
    const study = await request(`/benchmarks/${batchId}/pair-review`, {method: "POST", body});
    await state.openPairStudy(study.id);
  });
  const nav = [...document.querySelectorAll(".evaluation-nav a")];
  const tab = () => {
    const view = ["#reviews", "#benchmarks"].includes(location.hash) ? location.hash : "#compare";
    $("evaluation-reviews").hidden = view !== "#reviews";
    $("evaluation-benchmarks").hidden = view !== "#benchmarks";
    $("evaluation-comparison").hidden = view !== "#compare";
    $("engineering-description").hidden = view === "#compare";
    for (const link of nav) {
      if (link.hash === view) link.setAttribute("aria-current", "page");
      else link.removeAttribute("aria-current");
    }
  };
  const reload = async (selected, focusedRun) => {
    const {benchmarks} = await request("/benchmarks");
    state.batches = benchmarks;
    options(report, benchmarks.filter(batch => !["queued", "running"].includes(batch.status))
      .map(batch => [batch.id, benchmarkLabel(batch)]));
    if (selected && [...report.options].some(option => option.value === selected)) report.value = selected;
    refreshTopicOptions(benchmarks);
    await compare(report.value, focusedRun);
  };
  state.watch = async id => {
    const runStatus = $("evaluation-run-status");
    const progress = $("evaluation-progress");
    const submit = $("evaluation-run-form").querySelector('button[type="submit"]');
    submit.disabled = true;
    progress.hidden = false;
    try {
      for (;;) {
        const job = await request("/benchmarks/" + id);
        runStatus.textContent = jobMessage(job);
        progress.max = job.total || 1;
        progress.value = job.completed || 0;
        if (!["queued", "running"].includes(job.status)) {
          if (job.status === "finished" && location.hash === "#benchmarks") location.hash = "compare";
          break;
        }
        await new Promise(resolve => setTimeout(resolve, 1200));
      }
      await reload(id);
    } finally {
      submit.disabled = false;
      progress.hidden = true;
    }
  };
  try {
    const config = await request("/config");
    const params = new URLSearchParams(location.search);
    await reload(params.get("batch"), params.get("run"));
    initializeBenchmarkForm(state, methods, config);
    const loadReviews = initializeReviewSetup(state, methods);
    report.addEventListener("change", () => compare(report.value));
    window.addEventListener("hashchange", tab);
    status.hidden = true;
    tab();
    await loadReviews;
    const pending = state.batches.find(batch => ["queued", "running"].includes(batch.status));
    if (pending) state.watch(pending.id).catch(error => { $("evaluation-run-status").textContent = error.message; });
  } catch (error) { status.textContent = error.message; }
}
