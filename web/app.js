// Andaaz web page: record or upload a voice note, follow its progress,
// show the recipe card, and list the family's recipes.
// Plain JavaScript, no framework. Data from the API is always shown with
// textContent (never innerHTML), so a title can't inject code into the page.

const API = window.ANDAAZ_CONFIG.apiUrl;
const POLL_MS = 3000;                 // check progress every 3 seconds
const GIVE_UP_MS = 6 * 60 * 1000;     // stop checking after 6 minutes
const MAX_RECORDING_SECONDS = 10 * 60;
const MAX_UPLOAD_BYTES = 20 * 1024 * 1024;   // the server refuses bigger files
const SAVED_KEY = "andaaz-recipes";          // recipe IDs this browser knows
const MAX_SAVED = 50;

// The file types the API accepts.
const ALLOWED = ["webm", "ogg", "opus", "m4a", "mp3", "mp4", "wav", "flac", "amr"];

const $ = (id) => document.getElementById(id);
const SVG_NS = "http://www.w3.org/2000/svg";

// ---------- small helpers ----------

/** Make an element with optional class and text. */
function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined && text !== null) node.textContent = text;
  return node;
}

/** A small icon from the <symbol>s at the top of index.html. */
// Which brass measure icon goes beside an amount, by its unit.
const MEASURE_ICONS = {
  glass: "tumbler", tumbler: "tumbler", cup: "tumbler",
  ladle: "ladle",
  spoon: "spoon", teaspoon: "spoon", tablespoon: "spoon",
  handful: "handful", pinch: "handful",
};

/** A small brass drawing of the measure (glass, ladle, spoon...), or null. */
function measureIcon(unit) {
  const name = MEASURE_ICONS[(unit || "").toLowerCase()];
  if (!name) return null;
  const svg = document.createElementNS(SVG_NS, "svg");
  svg.setAttribute("class", "measure");
  svg.setAttribute("aria-hidden", "true");
  const use = document.createElementNS(SVG_NS, "use");
  use.setAttribute("href", `#m-${name}`);
  svg.append(use);
  return svg;
}

function icon(name) {
  const svg = document.createElementNS(SVG_NS, "svg");
  svg.setAttribute("aria-hidden", "true");
  const use = document.createElementNS(SVG_NS, "use");
  use.setAttribute("href", `#i-${name}`);
  svg.append(use);
  return svg;
}

function show(node, visible) { node.hidden = !visible; }

async function api(path, options = {}) {
  const response = await fetch(API + path, options);
  const body = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(body.error || `The server replied ${response.status}`);
  return body;
}

let toastTimer = null;
function toast(message) {
  const box = $("toast");
  box.textContent = message;
  box.classList.add("show");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => box.classList.remove("show"), 3200);
}

function formatNumber(n) {
  // 1.5 -> "1½", 0.25 -> "¼"; other numbers as they are.
  const fractions = { 0.25: "¼", 0.5: "½", 0.75: "¾" };
  const whole = Math.floor(n);
  const part = Math.round((n - whole) * 100) / 100;
  if (fractions[part]) return (whole ? whole : "") + fractions[part];
  return String(n);
}

function plural(unit, quantity) {
  if (!unit) return "";
  const base = unit.split(" (")[0];
  if (quantity <= 1) return base;
  return base + (/(s|sh|ch)$/.test(base) ? "es" : "s");
}

function relativeDay(iso) {
  if (!iso) return "";
  const days = Math.round((new Date(iso).setHours(0, 0, 0, 0) - new Date().setHours(0, 0, 0, 0)) / 86400000);
  if (days > -7) return new Intl.RelativeTimeFormat(undefined, { numeric: "auto" }).format(days, "day");
  return new Date(iso).toLocaleDateString(undefined, { day: "numeric", month: "short" });
}

// ---------- the kolam in the header ----------
// A "sikku" kolam: ONE unbroken line that weaves diagonally between a grid
// of dots and loops round the dots at the edges. With 5 x 4 dots (5 and 4
// share no common factor) the line closes on itself after visiting every gap.
// The name "ANDAAZ" drawn as a kolam. The letters are thick, rounded lines,
// like rice flour poured from the fingers. The dots (pulli) sit around and
// between the letters, never inside them: a row above, a row below, and a
// short column in each gap. Each letter is 2 units wide and 4 tall.
const KOLAM_LETTERS = {
  // A: two legs joined by a round top, and a crossbar.
  A: "M0 4 V1 A1 1 0 0 1 2 1 V4 M0 2.2 H2",
  // N: up, diagonal down, up.
  N: "M0 4 V0 L2 4 V0",
  // D: a straight back and a rounded front.
  D: "M0 0 V4 H1 A1 1 0 0 0 2 3 V1 A1 1 0 0 0 1 0 Z",
  // Z: top, diagonal, bottom.
  Z: "M0 0 H2 L0 4 H2",
};

function drawKolam() {
  const svg = $("kolam");
  const word = "ANDAAZ";
  const step = 3.5;                              // letter width 2 + gap 1.5
  const width = word.length * step - 1.5;        // 19.5 units
  const height = 4;
  svg.setAttribute("viewBox", `-1.5 -1.75 ${width + 3} ${height + 3.5}`);

  const placed = [...word].map((letter, i) => shiftPath(KOLAM_LETTERS[letter], i * step)).join(" ");
  for (const cls of ["line", "trace"]) {
    const path = document.createElementNS(SVG_NS, "path");
    path.setAttribute("d", placed);
    path.setAttribute("class", cls);
    path.setAttribute("pathLength", "1");
    svg.append(path);
  }

  const addDot = (cx, cy) => {
    const dot = document.createElementNS(SVG_NS, "circle");
    dot.setAttribute("cx", cx);
    dot.setAttribute("cy", cy);
    dot.setAttribute("r", 0.17);
    dot.setAttribute("class", "pulli");
    svg.append(dot);
  };
  // Dots every half step: over each letter's middle and each gap's middle,
  // plus one more at both ends. Gap columns carry three dots between the rows.
  for (let x = -0.75; x <= width + 0.75 + 0.01; x += step / 2) {
    addDot(x, -1);
    addDot(x, height + 1);
    const isGap = Math.round((x + 0.75) / (step / 2)) % 2 === 0;
    if (isGap) [0.5, 2, 3.5].forEach((y) => addDot(x, y));
  }
}

/** Move a letter path right by dx grid units. */
function shiftPath(d, dx) {
  return d.replace(/([MLHVAZ])([^MLHVAZ]*)/g, (_, cmd, args) => {
    const n = args.trim() ? args.trim().split(/[\s,]+/).map(Number) : [];
    if (cmd === "H") return `H${n[0] + dx} `;
    if (cmd === "V" || cmd === "Z") return `${cmd}${n.join(" ")} `;
    if (cmd === "A") {                           // rx ry rotation large sweep x y
      n[5] += dx;
      return `A${n.join(" ")} `;
    }
    return `${cmd}${n[0] + dx} ${n[1]} `;        // M and L: one x y pair
  });
}

// ---------- recording ----------

let recorder = null, chunks = [], timerId = null, cancelled = false;
let audioContext = null, levelFrame = null;

function pickRecordingType() {
  // Chrome/Android: webm. iPhone Safari: mp4. Firefox: ogg.
  const options = [
    ["audio/webm;codecs=opus", "webm"], ["audio/webm", "webm"],
    ["audio/mp4", "m4a"], ["audio/ogg;codecs=opus", "ogg"],
  ];
  for (const [type, ext] of options) {
    if (window.MediaRecorder && MediaRecorder.isTypeSupported(type)) return { type, ext };
  }
  return null;
}

/** Make the kolam dots and the meter move with the microphone's loudness. */
function followVoiceLevel(stream) {
  try {
    audioContext = new (window.AudioContext || window.webkitAudioContext)();
    const analyser = audioContext.createAnalyser();
    analyser.fftSize = 512;
    audioContext.createMediaStreamSource(stream).connect(analyser);
    const samples = new Uint8Array(analyser.fftSize);
    const meterDots = [...document.querySelectorAll("#meter span")];
    const shape = [0.45, 0.7, 0.9, 1, 0.9, 0.7, 0.45];   // middle dots move most
    let smooth = 0;
    const tick = () => {
      analyser.getByteTimeDomainData(samples);
      let sum = 0;
      for (const s of samples) sum += ((s - 128) / 128) ** 2;
      const level = Math.min(1, Math.sqrt(sum / samples.length) * 4);
      smooth = smooth * 0.7 + level * 0.3;
      $("kolam").style.setProperty("--level", smooth.toFixed(3));
      meterDots.forEach((dot, i) => dot.style.setProperty("--l", (smooth * shape[i]).toFixed(3)));
      levelFrame = requestAnimationFrame(tick);
    };
    tick();
  } catch (error) {
    console.warn("No sound level meter:", error);   // recording still works
  }
}

function stopVoiceLevel() {
  cancelAnimationFrame(levelFrame);
  $("kolam").style.setProperty("--level", 0);
  document.querySelectorAll("#meter span").forEach((dot) => dot.style.setProperty("--l", 0));
  if (audioContext) audioContext.close();
  audioContext = null;
}

async function startRecording() {
  showStartError("");
  const choice = pickRecordingType();
  if (!choice) {
    showStartError("This browser can't record audio. Use \"Upload a voice note\" instead.");
    return;
  }
  let stream;
  try {
    stream = await navigator.mediaDevices.getUserMedia({ audio: true });
  } catch (error) {
    showStartError("The microphone is blocked. Allow microphone access for this page, then try again.");
    return;
  }

  chunks = []; cancelled = false;
  recorder = new MediaRecorder(stream, { mimeType: choice.type });
  recorder.ondataavailable = (event) => { if (event.data.size) chunks.push(event.data); };
  recorder.onstop = () => {
    stream.getTracks().forEach((track) => track.stop());   // turn the mic off
    clearInterval(timerId);
    stopVoiceLevel();
    document.body.classList.remove("is-recording");
    show($("recorder"), false);
    show($("choices"), true);
    setStartButtons(true);
    if (cancelled) toast("Recording cancelled");
    else sendRecipe(new Blob(chunks, { type: choice.type }), choice.ext);
  };
  recorder.start(1000);
  followVoiceLevel(stream);

  const started = Date.now();
  $("timer").textContent = "0:00";
  timerId = setInterval(() => {
    const seconds = Math.floor((Date.now() - started) / 1000);
    $("timer").textContent = `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`;
    if (seconds >= MAX_RECORDING_SECONDS) recorder.stop();
  }, 250);

  document.body.classList.add("is-recording");
  show($("choices"), false);
  show($("recorder"), true);
  $("recorder").scrollIntoView({ behavior: "smooth", block: "center" });
  $("stop-btn").focus({ preventScroll: true });
}

function stopRecording(cancel) {
  cancelled = cancel;
  if (recorder && recorder.state !== "inactive") recorder.stop();
}

// ---------- uploading ----------

function extensionOf(file) {
  const fromName = (file.name.split(".").pop() || "").toLowerCase();
  if (ALLOWED.includes(fromName)) return fromName;
  if (file.type.includes("ogg") || file.type.includes("opus")) return "ogg";
  if (file.type.includes("mp4") || file.type.includes("m4a")) return "m4a";
  if (file.type.includes("mpeg")) return "mp3";
  return fromName;
}

function useFile(file) {
  if (!file) return;
  const ext = extensionOf(file);
  if (!ALLOWED.includes(ext)) {
    showStartError(`That file type (.${ext}) isn't supported. Use one of: ${ALLOWED.join(", ")}.`);
    return;
  }
  if (file.size > MAX_UPLOAD_BYTES) {
    showStartError("That voice note is bigger than 20 MB. Please choose a shorter one.");
    return;
  }
  sendRecipe(file, ext);
}

/** Let a voice note be dropped onto the upload button (on a computer). */
function enableDragAndDrop() {
  const target = $("upload-btn");
  ["dragenter", "dragover"].forEach((type) => target.addEventListener(type, (event) => {
    event.preventDefault();
    target.classList.add("drag-over");
  }));
  ["dragleave", "drop"].forEach((type) => target.addEventListener(type, () => target.classList.remove("drag-over")));
  target.addEventListener("drop", (event) => {
    event.preventDefault();
    useFile(event.dataTransfer.files[0]);
  });
}

// ---------- sending and following progress ----------

let pollId = null, progressClock = null;

async function sendRecipe(audio, ext) {
  showStartError("");
  setStartButtons(false);
  showProgress("UPLOADING");
  startProgressClock();
  try {
    const created = await api("/recipes", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ title: $("title").value.trim() || undefined, ext }),
    });
    // Upload straight to S3 with the short-lived link. The Content-Type must
    // match the one the link was signed with.
    const upload = await fetch(created.uploadUrl, {
      method: "PUT", headers: created.uploadHeaders, body: audio,
    });
    if (!upload.ok) throw new Error(`The upload failed (${upload.status}). Check the connection and try again.`);
    rememberRecipe(created.recipeId);
    followProgress(created.recipeId);
    loadList();
  } catch (error) {
    stopProgressClock();
    showProgressError(error.message);
    setStartButtons(true);
  }
}

function startProgressClock() {
  const started = Date.now();
  clearInterval(progressClock);
  $("progress-time").textContent = "";
  progressClock = setInterval(() => {
    $("progress-time").textContent = `${Math.round((Date.now() - started) / 1000)}s`;
  }, 1000);
}
function stopProgressClock() { clearInterval(progressClock); }

function followProgress(recipeId) {
  clearInterval(pollId);
  const startedAt = Date.now();
  const check = async () => {
    try {
      const item = await api(`/recipes/${recipeId}`);
      showProgress(item.status);
      if (item.status === "READY") {
        finish();
        showCard(item);
        loadList();
      } else if (item.status === "FAILED") {
        finish();
        showProgressError(`This recording couldn't be turned into a recipe: ${item.failureReason || "unknown reason"}. Try recording again, a little closer to the phone.`);
        loadList();
      } else if (Date.now() - startedAt > GIVE_UP_MS) {
        finish();
        showProgressError("This is taking longer than usual. It will appear in the family's recipes below when it's ready.");
      }
    } catch (error) {
      console.warn(error);   // a dropped connection: try again on the next tick
    }
  };
  const finish = () => { clearInterval(pollId); stopProgressClock(); setStartButtons(true); };
  check();
  pollId = setInterval(check, POLL_MS);
}

const STAGES = ["UPLOADING", "TRANSCRIBING", "TRANSCRIBED", "READY"];
const STATUS_WORDS = {
  UPLOADING: "Uploading", TRANSCRIBING: "Listening in Tamil",
  TRANSCRIBED: "Writing the recipe", READY: "Ready", FAILED: "Couldn't be read",
};

function showProgress(status) {
  show($("progress"), true);
  show($("progress-error"), false);
  show($("card"), false);
  const current = STAGES.indexOf(status);
  const done = status === "READY" ? 3 : Math.max(current, 0);
  document.querySelector(".tracker").style.setProperty("--done", done);
  document.querySelectorAll(".tracker li").forEach((li, index) => {
    li.classList.toggle("done", index < current || status === "READY");
    li.classList.toggle("current", index === current && status !== "READY");
  });
  $("progress-text").textContent = (STATUS_WORDS[status] || status) + (status === "READY" ? "" : "…");
}

function showProgressError(message) {
  show($("progress"), true);
  $("progress-error").textContent = message;
  show($("progress-error"), true);
}

function showStartError(message) {
  $("start-error").textContent = message;
  show($("start-error"), Boolean(message));
}

function setStartButtons(enabled) {
  $("record-btn").disabled = !enabled;
  $("upload-btn").disabled = !enabled;
}

// ---------- the recipe card ----------

let openRecipeId = null;

/** Ticked ingredients and steps are remembered on this phone, per recipe. */
function loadTicks(id) {
  try { return JSON.parse(localStorage.getItem(`andaaz-ticks-${id}`)) || { ing: [], steps: [] }; }
  catch { return { ing: [], steps: [] }; }
}
function saveTicks(id, ticks) {
  try { localStorage.setItem(`andaaz-ticks-${id}`, JSON.stringify(ticks)); } catch { /* private mode */ }
}

/** A row that can be ticked off by tapping anywhere on it. */
function makeTickable(row, button, list, index, ticks, recipeId, label) {
  const set = (on) => {
    row.classList.toggle("done", on);
    button.setAttribute("aria-pressed", String(on));
  };
  set(ticks[list].includes(index));
  button.setAttribute("aria-label", label);
  row.addEventListener("click", (event) => {
    if (event.target.closest(".chip-ask")) return;   // the Ask chip does its own thing
    const on = !row.classList.contains("done");
    set(on);
    ticks[list] = on ? [...ticks[list], index] : ticks[list].filter((i) => i !== index);
    saveTicks(recipeId, ticks);
  });
}

function showCard(item) {
  const recipe = item.recipe || {};
  openRecipeId = item.recipeId;
  const ticks = loadTicks(item.recipeId);

  $("card-title").textContent = recipe.title || item.title || "Untitled recipe";
  $("card-meta").textContent = [relativeDay(item.createdAt), recipe.servings_guess ? `serves about ${recipe.servings_guess}` : ""]
    .filter(Boolean).join(", ");

  // Original voice note
  const audio = $("voice-audio");
  if (item.audioUrl) { audio.src = item.audioUrl; show($("voice"), true); }
  else { audio.removeAttribute("src"); show($("voice"), false); }

  // Ingredients: a checklist with the cook's own words and the measured amount.
  const list = $("ingredients");
  list.replaceChildren();
  const ingredients = recipe.ingredients || [];
  ingredients.forEach((ing, index) => {
    const row = el("li", "ing" + (ing.confidence === "low" ? " low" : ""));
    const tick = el("button", "tick");
    tick.type = "button";
    tick.append(icon("check"));

    const name = el("div", "ing-name");
    name.append(el("span", "en", ing.name_en || ing.name_ta || "?"));
    if (ing.name_ta && ing.name_ta !== "?") name.append(el("span", "ta", ing.name_ta));
    if (ing.amount_said) name.append(el("span", "said", ing.amount_said));

    const amount = el("div", "ing-amount");
    if (ing.quantity !== null && ing.quantity !== undefined) {
      const qty = el("span", "qty", `${formatNumber(ing.quantity)} ${plural(ing.unit, ing.quantity)}`);
      const measure = measureIcon(ing.unit);
      if (measure) qty.prepend(measure);
      amount.append(qty);
      if (ing.metric_estimate) amount.append(el("span", "metric", `about ${ing.metric_estimate}`));
    }
    if (ing.check_with_cook) {
      const ask = el("button", "chip chip-ask", "Ask");
      ask.type = "button";
      ask.setAttribute("aria-label", `See the question about ${ing.name_en || ing.name_ta}`);
      ask.addEventListener("click", () => jumpToQuestion(ing.check_with_cook));
      amount.append(ask);
    }
    row.append(tick, name, amount);
    makeTickable(row, tick, "ing", index, ticks, item.recipeId, `${ing.name_en || ing.name_ta} added`);
    list.append(row);
  });
  $("ing-count").textContent = `${ingredients.length} items`;

  // Method: numbered steps, tap to mark done.
  const steps = $("steps");
  steps.replaceChildren();
  const stepList = recipe.steps || [];
  stepList.forEach((step, index) => {
    const row = el("li", "step");
    const num = el("button", "step-num");
    num.type = "button";
    const text = el("div");
    text.append(el("span", "step-en", step.en));
    if (step.ta) text.append(el("span", "step-ta", step.ta));
    row.append(num, text);
    makeTickable(row, num, "steps", index, ticks, item.recipeId, `Step ${index + 1} done`);
    steps.append(row);
  });
  $("steps-count").textContent = `${stepList.length} ${stepList.length === 1 ? "step" : "steps"}`;

  // Questions for the cook
  const questions = $("questions");
  questions.replaceChildren();
  for (const q of recipe.questions_for_cook || []) questions.append(el("li", "", q));
  show($("check"), (recipe.questions_for_cook || []).length > 0);

  // The API's notes describe how the card was made (for developers), so the
  // family sees one plain line instead.
  $("card-notes").textContent = "Amounts are starting guesses. Check them with the cook";
  show($("card"), true);
  show($("progress"), false);
  history.replaceState(null, "", `#recipe-${item.recipeId}`);
  markOpenRow();
  $("card").scrollIntoView({ behavior: "smooth", block: "start" });
}

function jumpToQuestion(text) {
  const match = [...document.querySelectorAll("#questions li")].find((li) => li.textContent === text);
  const target = match || $("check");
  target.scrollIntoView({ behavior: "smooth", block: "center" });
  if (match) {
    match.classList.add("flash");
    setTimeout(() => match.classList.remove("flash"), 1400);
  }
}

/** Send the questions to the cook: the phone's share sheet (WhatsApp etc.), or copy. */
async function shareQuestions() {
  const title = $("card-title").textContent;
  const lines = [...document.querySelectorAll("#questions li")].map((li, i) => `${i + 1}. ${li.textContent}`);
  const text = `A few questions about "${title}":\n${lines.join("\n")}`;
  if (navigator.share) {
    try { await navigator.share({ title: `Questions about ${title}`, text }); return; }
    catch (error) { if (error.name === "AbortError") return; }
  }
  try {
    await navigator.clipboard.writeText(text);
    toast("Questions copied. Paste them into WhatsApp.");
  } catch {
    toast("Couldn't copy the questions on this browser.");
  }
}

async function openRecipe(recipeId) {
  try {
    const item = await api(`/recipes/${recipeId}`);
    // A recipe opened from a shared link joins this browser's list.
    if (rememberRecipe(item.recipeId)) loadList();
    if (item.status === "READY") showCard(item);
    else if (item.status === "FAILED") showProgressError(item.failureReason || "This recording couldn't be turned into a recipe.");
    else { showProgress(item.status); startProgressClock(); followProgress(recipeId); }
  } catch (error) {
    showProgressError(error.message);
  }
}

// ---------- the family's recipes ----------
// There is no sign-in: each browser keeps the IDs of the recipes it made or
// opened from a link, and asks the API for just those. A recipe's link
// (#recipe-<id>) is how it is shared with the rest of the family.

function savedRecipeIds() {
  try {
    const ids = JSON.parse(localStorage.getItem(SAVED_KEY));
    return Array.isArray(ids) ? ids.filter((id) => typeof id === "string") : [];
  } catch {
    return [];
  }
}

/** Put an ID at the front of the saved list. True if it was new. */
function rememberRecipe(id) {
  const ids = savedRecipeIds();
  const isNew = !ids.includes(id);
  const updated = [id, ...ids.filter((saved) => saved !== id)].slice(0, MAX_SAVED);
  try { localStorage.setItem(SAVED_KEY, JSON.stringify(updated)); } catch { /* private mode */ }
  return isNew;
}

function recipeLink(id) {
  return `${location.origin}${location.pathname}#recipe-${id}`;
}

/** Share the open recipe's link: the phone's share sheet, or copy it. */
async function shareRecipeLink() {
  if (!openRecipeId) return;
  const url = recipeLink(openRecipeId);
  const title = $("card-title").textContent;
  if (navigator.share) {
    try { await navigator.share({ title, url }); return; }
    catch (error) { if (error.name === "AbortError") return; }
  }
  try {
    await navigator.clipboard.writeText(url);
    toast("Link copied. Anyone with this link can open the recipe.");
  } catch {
    toast("Couldn't copy the link on this browser.");
  }
}

const CHIP_CLASS = { READY: "chip-ready", FAILED: "chip-failed" };

function markOpenRow() {
  document.querySelectorAll(".recipe-row").forEach((row) =>
    row.classList.toggle("is-open", row.dataset.id === openRecipeId));
}

async function loadList() {
  const list = $("recipe-list");
  try {
    const ids = savedRecipeIds();
    const { items } = ids.length
      ? await api(`/recipes?ids=${ids.map(encodeURIComponent).join(",")}`)
      : { items: [] };
    list.replaceChildren();
    list.setAttribute("aria-busy", "false");
    show($("list-empty"), items.length === 0);
    $("family-count").textContent = items.length ? `${items.length} saved` : "";
    items.forEach((item) => {
      const row = el("button", "recipe-row");
      row.type = "button";
      row.dataset.id = item.recipeId;
      row.append(el("span", "recipe-name", (item.recipe && item.recipe.title) || item.title || "Untitled recipe"));
      const meta = el("span", "recipe-meta");
      meta.append(el("span", `chip ${CHIP_CLASS[item.status] || "chip-busy"}`, STATUS_WORDS[item.status] || item.status));
      meta.append(el("span", "", relativeDay(item.createdAt)));
      row.append(meta, icon("chevron"));
      row.addEventListener("click", () => openRecipe(item.recipeId));
      const li = el("li");
      li.append(row);
      list.append(li);
    });
    markOpenRow();
  } catch (error) {
    list.setAttribute("aria-busy", "false");
    list.replaceChildren(el("li", "error", `The family's recipes couldn't load: ${error.message}`));
  }
}

// ---------- start ----------

drawKolam();
enableDragAndDrop();
$("record-btn").addEventListener("click", startRecording);
$("stop-btn").addEventListener("click", () => stopRecording(false));
$("cancel-btn").addEventListener("click", () => stopRecording(true));
$("upload-btn").addEventListener("click", () => $("file-input").click());
$("file-input").addEventListener("change", (event) => {
  const file = event.target.files[0];
  event.target.value = "";          // lets the same file be chosen again
  useFile(file);
});
$("share-btn").addEventListener("click", shareQuestions);
$("link-btn").addEventListener("click", shareRecipeLink);
$("new-btn").addEventListener("click", () => {
  show($("card"), false);
  openRecipeId = null;
  markOpenRow();
  $("title").value = "";
  history.replaceState(null, "", location.pathname);
  $("start").scrollIntoView({ behavior: "smooth" });
  $("title").focus({ preventScroll: true });
});
loadList();
// Open a shared #recipe-<id> link, on load and when a link is pasted later.
function openLinkedRecipe() {
  const linked = location.hash.match(/^#recipe-([\w-]+)$/);
  if (linked && linked[1] !== openRecipeId) openRecipe(linked[1]);
}
openLinkedRecipe();
window.addEventListener("hashchange", openLinkedRecipe);
