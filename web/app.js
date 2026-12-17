// Andaaz web page: record or upload a voice note, follow its progress,
// show the recipe card, and list the family's recipes.
// Plain JavaScript, no framework. Data from the API is always shown with
// textContent (never innerHTML), so a title can't inject code into the page.

const API = window.ANDAAZ_CONFIG.apiUrl;
const POLL_MS = 3000;                 // check progress every 3 seconds
const GIVE_UP_MS = 6 * 60 * 1000;     // stop checking after 6 minutes
const MAX_RECORDING_SECONDS = 10 * 60;

// The file types the API accepts.
const ALLOWED = ["webm", "ogg", "opus", "m4a", "mp3", "mp4", "wav", "flac", "amr"];

const $ = (id) => document.getElementById(id);

// ---------- small helpers ----------

/** Make an element with optional class and text. */
function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined && text !== null) node.textContent = text;
  return node;
}

function show(node, visible) { node.hidden = !visible; }

async function api(path, options = {}) {
  const response = await fetch(API + path, options);
  const body = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(body.error || `The server replied ${response.status}`);
  return body;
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
  if (quantity === 1 || quantity < 1) return base;
  return base + (/(s|sh|ch)$/.test(base) ? "es" : "s");
}

// ---------- the kolam in the header ----------
// Rice-flour dots (pulli) with a loop drawn around each square of four dots.
function drawKolam() {
  const svg = $("kolam");
  const NS = "http://www.w3.org/2000/svg";
  const gap = 25, count = 5;                  // 5 x 5 dots
  for (let row = 0; row < count - 1; row++) {
    for (let col = 0; col < count - 1; col++) {
      const cx = col * gap + gap / 2, cy = row * gap + gap / 2, r = gap / 2;
      // A loop through the midpoints, bending out around the four dots.
      const d = `M ${cx} ${cy - r} Q ${cx + r} ${cy - r} ${cx + r} ${cy}` +
                ` Q ${cx + r} ${cy + r} ${cx} ${cy + r} Q ${cx - r} ${cy + r} ${cx - r} ${cy}` +
                ` Q ${cx - r} ${cy - r} ${cx} ${cy - r} Z`;
      const path = document.createElementNS(NS, "path");
      path.setAttribute("d", d);
      path.setAttribute("class", "line");
      path.setAttribute("pathLength", "1");
      path.style.animationDelay = `${(row + col) * 0.12}s`;
      svg.appendChild(path);
    }
  }
  for (let row = 0; row < count; row++) {
    for (let col = 0; col < count; col++) {
      const dot = document.createElementNS(NS, "circle");
      dot.setAttribute("cx", col * gap);
      dot.setAttribute("cy", row * gap);
      dot.setAttribute("r", 2.6);
      dot.setAttribute("class", "pulli");
      svg.appendChild(dot);
    }
  }
}

// ---------- recording ----------

let recorder = null, chunks = [], timerId = null, cancelled = false;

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
    show($("recorder"), false);
    setStartButtons(true);
    if (!cancelled) sendRecipe(new Blob(chunks, { type: choice.type }), choice.ext);
  };
  recorder.start(1000);

  const started = Date.now();
  $("timer").textContent = "0:00";
  timerId = setInterval(() => {
    const seconds = Math.floor((Date.now() - started) / 1000);
    $("timer").textContent = `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`;
    if (seconds >= MAX_RECORDING_SECONDS) recorder.stop();
  }, 250);

  setStartButtons(false);
  show($("recorder"), true);
  $("stop-btn").focus();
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

function onFileChosen(event) {
  const file = event.target.files[0];
  event.target.value = "";          // lets the same file be chosen again
  if (!file) return;
  const ext = extensionOf(file);
  if (!ALLOWED.includes(ext)) {
    showStartError(`That file type (.${ext}) isn't supported. Use one of: ${ALLOWED.join(", ")}.`);
    return;
  }
  sendRecipe(file, ext);
}

// ---------- sending and following progress ----------

let pollId = null;

async function sendRecipe(audio, ext) {
  showStartError("");
  setStartButtons(false);
  showProgress("UPLOADING");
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
    followProgress(created.recipeId);
  } catch (error) {
    showProgressError(error.message);
    setStartButtons(true);
  }
}

function followProgress(recipeId) {
  clearInterval(pollId);
  const startedAt = Date.now();
  const check = async () => {
    try {
      const item = await api(`/recipes/${recipeId}`);
      showProgress(item.status);
      if (item.status === "READY") {
        clearInterval(pollId);
        setStartButtons(true);
        showCard(item);
        loadList();
      } else if (item.status === "FAILED") {
        clearInterval(pollId);
        setStartButtons(true);
        showProgressError(`This recording couldn't be turned into a recipe: ${item.failureReason || "unknown reason"}. Try recording again, a little closer to the phone.`);
        loadList();
      } else if (Date.now() - startedAt > GIVE_UP_MS) {
        clearInterval(pollId);
        setStartButtons(true);
        showProgressError("This is taking longer than usual. It will appear in the family's recipes below when it's ready.");
      }
    } catch (error) {
      // A dropped connection: keep trying on the next tick.
      console.warn(error);
    }
  };
  check();
  pollId = setInterval(check, POLL_MS);
}

const STAGE_ORDER = ["UPLOADING", "TRANSCRIBING", "TRANSCRIBED", "READY"];

function showProgress(status) {
  show($("progress"), true);
  show($("progress-error"), false);
  show($("card"), false);
  const current = STAGE_ORDER.indexOf(status);
  document.querySelectorAll(".stages li").forEach((li, index) => {
    li.classList.toggle("done", index < current || status === "READY");
    li.classList.toggle("current", index === current && status !== "READY");
  });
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

function showCard(item) {
  const recipe = item.recipe || {};
  $("card-title").textContent = recipe.title || item.title || "Untitled recipe";
  $("card-meta").textContent = recipe.servings_guess
    ? `Serves about ${recipe.servings_guess}` : "";
  show($("card-meta"), Boolean(recipe.servings_guess));

  // Original voice note
  const audio = $("voice-audio");
  if (item.audioUrl) { audio.src = item.audioUrl; show($("voice"), true); }
  else { audio.removeAttribute("src"); show($("voice"), false); }

  // Ingredients: English and Tamil name, the cook's own words, the measured amount.
  const rows = $("ingredient-rows");
  rows.replaceChildren();
  for (const ing of recipe.ingredients || []) {
    const tr = el("tr", ing.confidence === "low" ? "low" : "");
    const name = el("td");
    name.append(el("span", "en", ing.name_en || ing.name_ta || "?"));
    if (ing.name_ta && ing.name_ta !== "?") name.append(el("span", "ta", ing.name_ta));
    tr.append(name);

    tr.append(el("td", "said", ing.amount_said || "Not said"));

    const measured = el("td");
    if (ing.quantity !== null && ing.quantity !== undefined) {
      measured.append(el("span", "", `${formatNumber(ing.quantity)} ${plural(ing.unit, ing.quantity)}`));
      if (ing.metric_estimate) measured.append(el("span", "metric", `about ${ing.metric_estimate}`));
    } else {
      measured.append(el("span", "ask", "Ask the cook"));
    }
    tr.append(measured);
    rows.append(tr);
  }

  // Method
  const steps = $("steps");
  steps.replaceChildren();
  for (const step of recipe.steps || []) {
    const li = el("li", "", step.en);
    if (step.ta) li.append(el("span", "ta", step.ta));
    steps.append(li);
  }

  // Questions for the cook
  const questions = $("questions");
  questions.replaceChildren();
  for (const q of recipe.questions_for_cook || []) questions.append(el("li", "", q));
  show($("check"), (recipe.questions_for_cook || []).length > 0);

  $("card-notes").textContent = recipe.notes || "";
  show($("card"), true);
  show($("progress"), false);
  history.replaceState(null, "", `#recipe-${item.recipeId}`);
  $("card").scrollIntoView({ behavior: "smooth", block: "start" });
}

async function openRecipe(recipeId) {
  try {
    const item = await api(`/recipes/${recipeId}`);
    if (item.status === "READY") showCard(item);
    else { showProgress(item.status); if (item.status !== "FAILED") followProgress(recipeId);
           else showProgressError(item.failureReason || "This recording couldn't be turned into a recipe."); }
  } catch (error) {
    showProgressError(error.message);
  }
}

// ---------- the family's recipes ----------

const STATUS_WORDS = {
  UPLOADING: "Uploading", TRANSCRIBING: "Listening in Tamil",
  TRANSCRIBED: "Writing the recipe", READY: "Ready", FAILED: "Couldn't be read",
};

async function loadList() {
  const list = $("recipe-list");
  try {
    const { items } = await api("/recipes");
    list.replaceChildren();
    show($("list-empty"), items.length === 0);
    for (const item of items) {
      const button = el("button");
      button.type = "button";
      button.append(el("span", "recipe-name", (item.recipe && item.recipe.title) || item.title || "Untitled recipe"));
      const date = item.createdAt ? new Date(item.createdAt) : null;
      button.append(el("span", "recipe-date", date ? date.toLocaleDateString(undefined, { day: "numeric", month: "short" }) : ""));
      if (item.status !== "READY") button.append(el("span", "recipe-status", STATUS_WORDS[item.status] || item.status));
      button.addEventListener("click", () => openRecipe(item.recipeId));
      const li = el("li");
      li.append(button);
      list.append(li);
    }
  } catch (error) {
    list.replaceChildren(el("li", "error", `The family's recipes couldn't load: ${error.message}`));
  }
}

// ---------- start ----------

drawKolam();
$("record-btn").addEventListener("click", startRecording);
$("stop-btn").addEventListener("click", () => stopRecording(false));
$("cancel-btn").addEventListener("click", () => stopRecording(true));
$("upload-btn").addEventListener("click", () => $("file-input").click());
$("file-input").addEventListener("change", onFileChosen);
$("new-btn").addEventListener("click", () => {
  show($("card"), false);
  $("title").value = "";
  history.replaceState(null, "", location.pathname);
  $("start").scrollIntoView({ behavior: "smooth" });
  $("title").focus();
});
loadList();
const linked = location.hash.match(/^#recipe-([\w-]+)$/);
if (linked) openRecipe(linked[1]);
