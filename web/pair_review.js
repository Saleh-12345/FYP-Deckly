const $ = id => document.getElementById(id);
const api = "api/evaluation/pair-reviewer";
const questions = [
  ["engagement", "Which deck made you more curious about the topic?"],
  ["clarity", "Which deck explained the topic more clearly?"],
  ["study_preference", "Which deck would you choose to study from?"],
];

function element(tag, label, className) {
  const node = document.createElement(tag);
  if (label) node.textContent = label;
  if (className) node.className = className;
  return node;
}

function control(label, action) {
  const button = element("button", label);
  button.type = "button";
  button.addEventListener("click", action);
  return button;
}

async function call(path, token, method = "GET", body) {
  const headers = {Authorization: `Bearer ${token}`};
  if (body) headers["Content-Type"] = "application/json";
  const response = await fetch(api + path, {headers, method, body: body && JSON.stringify(body), cache: "no-store"});
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    const error = new Error(typeof data.detail === "string" ? data.detail : "The review could not be loaded. Try again.");
    error.status = response.status;
    throw error;
  }
  return data;
}

function voteFields() {
  return questions.map(([key, question]) => {
    const field = element("fieldset", null, "pair-question");
    field.append(element("legend", question));
    const choices = element("div", null, "pair-choices");
    for (const [value, text] of [["a", "Deck A"], ["b", "Deck B"], ["tie", "Tie"]]) {
      const label = element("label");
      const input = document.createElement("input");
      Object.assign(input, {type: "radio", value, name: key, required: true});
      label.append(input, element("span", text));
      choices.append(label);
    }
    field.append(choices);
    return field;
  });
}

function slidePane(pair, side, token, controller) {
  const title = side === 0 ? "Deck A" : "Deck B";
  const count = pair.pages[side];
  const pane = element("section", null, "pair-deck");
  pane.dataset.deck = side;
  pane.setAttribute("aria-label", title);
  const heading = element("h2", title);
  const viewer = element("div", null, "pair-image-wrap");
  const image = element("img");
  const imageStatus = element("span", null, "pair-image-status");
  imageStatus.setAttribute("role", "status");
  const zoom = control("Enlarge slide", () => {
    const dialog = $("pair-zoom");
    const enlarged = image.cloneNode();
    dialog.append(enlarged);
    dialog.addEventListener("close", () => enlarged.remove(), {once: true});
    dialog.showModal();
  });
  viewer.append(image, imageStatus);
  const position = element("span");
  position.setAttribute("aria-live", "polite");
  const previous = control("‹", () => show(page - 1));
  const next = control("›", () => show(page + 1));
  previous.setAttribute("aria-label", `Previous slide in ${title}`);
  next.setAttribute("aria-label", `Next slide in ${title}`);
  const slides = element("div", null, "pair-slide-nav");
  const picker = document.createElement("select");
  picker.setAttribute("aria-label", `Go to slide in ${title}`);
  for (let number = 1; number <= count; number++) picker.add(new Option(`${number} / ${count}`, number));
  picker.addEventListener("change", () => show(Number(picker.value)));
  slides.append(previous, picker, next, zoom);
  pane.append(heading, viewer, slides, position);
  position.className = "pair-visually-hidden";
  const cache = new Map();
  let page;
  let version = 0;
  controller.signal.addEventListener("abort", () => {
    for (const value of cache.values()) value.then(URL.revokeObjectURL).catch(() => {});
  });

  function load(number) {
    if (!cache.has(number)) {
      const path = `${api}/${pair.id}/slide/${side}/${number}`;
      cache.set(number, fetch(path, {headers: {Authorization: `Bearer ${token}`}, signal: controller.signal})
        .then(response => {
          if (!response.ok) throw new Error("Could not load this slide.");
          return response.blob();
        })
        .then(blob => URL.createObjectURL(blob))
        .catch(error => {
          cache.delete(number);
          throw error;
        }));
    }
    return cache.get(number);
  }

  async function show(number) {
    if (number < 1 || number > count) return;
    page = number;
    const current = ++version;
    picker.value = page;
    previous.disabled = page === 1;
    next.disabled = page === count;
    image.hidden = zoom.disabled = true;
    imageStatus.textContent = "Loading slide…";
    try {
      const src = await load(number);
      if (current !== version || controller.signal.aborted) return;
      image.src = src;
      image.alt = `${title}, slide ${page} of ${count}`;
      position.textContent = image.alt;
      image.hidden = zoom.disabled = false;
      imageStatus.textContent = "";
      if (number < count) load(number + 1).catch(() => {});
    } catch (error) {
      if (current !== version || controller.signal.aborted) return;
      imageStatus.replaceChildren(control("Retry loading slide", () => show(number)));
    }
  }

  show(1);
  return pane;
}

export async function startPairReviewer(invite) {
  $("engineering-home").hidden = true;
  $("engineering-links").hidden = true;
  $("engineering-heading").textContent = "Compare slides";
  $("engineering-description").textContent = "Browse both decks, then pick the one you prefer for each question.";
  document.body.dataset.evaluationMode = "pair-reviewer";
  $("pair-reviewer").hidden = false;
  const status = $("pair-status");
  const start = $("pair-start");
  const work = $("pair-work");
  const form = $("pair-vote");
  const submit = $("pair-next");
  const feedback = $("pair-save-status");
  const mobile = $("pair-mobile");
  const panes = $("pair-panes");
  const [study, secret] = invite.split(".");
  if (!/^[a-f0-9]{32}$/.test(study) || !/^[A-Za-z0-9_-]{32}$/.test(secret || "")) {
    status.textContent = "This slide review link is incomplete.";
    return;
  }
  const storageKey = `deckly-pair-session.${study}`;
  let token;
  try { token = localStorage.getItem(storageKey); } catch {}
  let pair;
  let controller;

  function side(which) {
    panes.dataset.side = which;
    for (const button of mobile.children) button.setAttribute("aria-pressed", button.dataset.side === String(which));
  }

  ["Deck A", "Deck B"].forEach((label, index) => {
    const button = control(label, () => side(index));
    button.dataset.side = index;
    mobile.append(button);
  });
  $("pair-questions").replaceChildren(...voteFields());

  function show(review, focus = false) {
    controller?.abort();
    work.hidden = review.submitted;
    pair = review.pairs[0];
    if (review.submitted) {
      $("engineering-description").hidden = true;
      status.textContent = "Thanks. Your review has been recorded.";
    } else {
      controller = new AbortController();
      status.textContent = `Comparison ${review.completed + 1} of ${review.total}`;
      panes.replaceChildren(...pair.pages.map((_, index) => slidePane(pair, index, token, controller)));
      side(0);
      form.reset();
      form.querySelector("details").open = false;
      submit.textContent = review.pairs.length === 1 ? "Finish review" : "Save and continue";
    }
    if (focus) {
      status.tabIndex = -1;
      status.focus({preventScroll: true});
      window.scrollTo({top: 0, behavior: "instant"});
    }
  }

  async function open() {
    if (!token) {
      let result = await call(`/${study}/availability`, secret);
      while (result.status === "rendering") {
        status.textContent = "The slides are being rendered. This page will update automatically.";
        await new Promise(resolve => setTimeout(resolve, 2000));
        result = await call(`/${study}/availability`, secret);
      }
      if (result.status !== "ready") {
        status.textContent = "This review could not be prepared. Ask the organizer for a fresh link.";
        start.hidden = true;
        return;
      }
      status.textContent = "You’ll see two or three comparisons.";
      start.hidden = false;
      return;
    }
    const review = await call("", token);
    start.hidden = true;
    show(review);
  }

  start.addEventListener("click", async () => {
    start.disabled = true;
    status.textContent = "Opening review…";
    try {
      if (!token) {
        ({token} = await call(`/${study}/join`, secret, "POST"));
        try { localStorage.setItem(storageKey, token); } catch {}
      }
      await open();
    } catch (error) {
      status.textContent = error.message;
    } finally {
      start.disabled = false;
    }
  });

  form.addEventListener("submit", async event => {
    event.preventDefault();
    submit.disabled = true;
    feedback.textContent = "Saving…";
    try {
      await call(`/${pair.id}`, token, "PUT", Object.fromEntries(new FormData(form)));
      show(await call("", token), true);
      feedback.textContent = "";
    } catch (error) {
      feedback.textContent = error.message;
    } finally {
      submit.disabled = false;
    }
  });

  try {
    await open();
  } catch (error) {
    if (error.status === 404) token = null;
    status.textContent = error.message;
    start.hidden = false;
  }
}
