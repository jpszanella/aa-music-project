const $ = (id) => document.getElementById(id);
const VIEWS = { choose: 0, settings: 1, working: 1, result: 2 };
const STAGES = {
  queue: "Esperando a vez",
  download: "Baixando o áudio do link",
  separate: "Separando a bateria dos outros instrumentos",
  transcribe: "Ouvindo cada peça da bateria",
  rhythm: "Achando o andamento e os compassos",
  engrave: "Desenhando a partitura",
};
const METERS = ["2/4", "3/4", "5/4", "6/4", "7/4", "5/8", "6/8", "7/8", "9/8", "11/8", "12/8", "13/8"];
const EXTENSIONS = /\.(mp3|wav|flac|ogg|m4a|aac|aiff?)$/i;
const audio = $("audio");
const sheet = $("sheet");
const calm = matchMedia("(prefers-reduced-motion: reduce)");

let source = null; // { file } or { url }
let job = null;
let activeMeasure = null;
let following = true;
let basicSeparation = false;

/* ---------- Navigation ---------- */

function show(name, focus = true) {
  if (name !== "choose") toy.stop();
  for (const view of Object.keys(VIEWS)) $(view + "View").hidden = view !== name;
  [...$("steps").children].forEach((li, i) => {
    li.classList.toggle("done", i < VIEWS[name]);
    if (i === VIEWS[name]) li.setAttribute("aria-current", "step");
    else li.removeAttribute("aria-current");
  });
  if (name !== "result") audio.pause();
  if (focus) {
    window.scrollTo(0, 0);
    $(name + "View").querySelector("h1").focus({ preventScroll: true });
  }
}

function setError(id, message) {
  $(id).textContent = message || "";
  $(id).hidden = !message;
  if (message) $(id).scrollIntoView({ block: "center" });
}

const plural = (n, one, many) => `${n} ${n === 1 ? one : many}`;

function clock(sec) {
  const s = Math.max(0, Math.floor(sec || 0));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}

/* ---------- The playable figure on the first page ---------- */

const ICONS = {
  play: '<svg viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><path d="M7 4v16l13-8z"/></svg>',
  pause: '<svg viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><path d="M6 4h4v16H6zM14 4h4v16h-4z"/></svg>',
};

const toy = {
  presets: {
    "Rock 4/4": { meter: "4/4", slots: 16, voices: { cymbal: [0, 2, 4, 6, 8, 10, 12, 14], snare: [4, 12], kick: [0, 8, 10] } },
    Tresillo: { meter: "4/4", slots: 16, voices: { cymbal: [0, 4, 8, 12], snare: [4, 12], kick: [0, 6, 12] } },
    "7/8": { meter: "7/8", slots: 14, voices: { cymbal: [0, 2, 4, 6, 8, 10, 12], snare: [4, 12], kick: [0, 8] } },
    "5/4": { meter: "5/4", slots: 20, voices: { cymbal: [0, 4, 8, 12, 16], snare: [8, 16], kick: [0, 6, 12] } },
    "Valsa 3/4": { meter: "3/4", slots: 12, voices: { cymbal: [0, 2, 4, 6, 8, 10], snare: [4, 8], kick: [0] } },
  },
  dial: new Dial($("toyDial")),
  voice: "click", // or "drum"

  load(name) {
    const preset = this.presets[name];
    this.bar = { ...preset, voices: structuredClone(preset.voices) };
    this.setTempo(Number($("toyTempo").value));
    for (const chip of $("toyPresets").children) chip.setAttribute("aria-pressed", chip.textContent === name);
    this.restart();
    this.refresh();
  },

  refresh() {
    this.dial.draw({ ...this.bar, beats: beatTurns(this.bar.meter) });
    listVoices($("toyVoices"), this.bar.slots, this.bar.voices);
  },

  restart() {
    if (sound.context) this.began = sound.context.currentTime + 0.08;
    this.next = 0;
  },

  setTempo(bpm) {
    const before = this.seconds;
    this.seconds = (this.bar.slots / 4) * (60 / bpm);
    $("toyBpm").textContent = `${bpm} BPM`;
    if (!this.playing) return;
    const now = sound.context.currentTime; // keep the hand where it is
    this.began = now - ((now - this.began) * this.seconds) / before;
  },

  /** Queue the strokes of the next tenth of a second, then draw. */
  tick() {
    if (!this.playing) return;
    const now = sound.context.currentTime;
    const step = this.seconds / this.bar.slots;
    while (this.began + this.next * step < now + 0.1) {
      const slot = this.next % this.bar.slots;
      const when = Math.max(now, this.began + this.next * step);
      for (const [voice, slots] of Object.entries(this.bar.voices)) if (slots.includes(slot)) sound[this.voice](voice, when);
      this.next++;
    }
    this.dial.move((Math.max(0, now - this.began) / this.seconds) % 1, this.seconds);
    requestAnimationFrame(() => this.tick());
  },

  start() {
    sound.wake();
    this.playing = true;
    setTimeout(() => { $("toyStatus").hidden = !this.playing || sound.context.state === "running"; }, 800);
    this.restart();
    this.showButton();
    this.tick();
  },

  stop() {
    if (!this.playing) return;
    this.playing = false;
    sound.sleep();
    $("toyStatus").hidden = true;
    this.dial.rest();
    this.showButton();
  },

  showButton() {
    $("toyPlay").innerHTML = this.playing ? ICONS.pause : ICONS.play;
    $("toyPlay").setAttribute("aria-label", this.playing ? "Parar a figura" : "Tocar a figura");
  },

  /** Add or remove the stroke closest to a tap. */
  tap(event) {
    const { x, y } = new DOMPoint(event.clientX, event.clientY).matrixTransform($("toyDial").getScreenCTM().inverse());
    const radius = Math.hypot(x, y);
    const rings = VOICES.filter(({ id }) => id !== "tom");
    const ring = rings.reduce((a, b) => (Math.abs(b.radius - radius) < Math.abs(a.radius - radius) ? b : a));
    if (Math.abs(ring.radius - radius) > 18) return;
    const turn = (Math.atan2(y, x) / (2 * Math.PI) + 1.25) % 1;
    const slot = Math.round(turn * this.bar.slots) % this.bar.slots;
    const slots = new Set(this.bar.voices[ring.id] || []);
    if (!slots.delete(slot)) slots.add(slot);
    if (slots.size) this.bar.voices[ring.id] = [...slots].sort((a, b) => a - b);
    else delete this.bar.voices[ring.id];
    for (const chip of $("toyPresets").children) chip.setAttribute("aria-pressed", "false");
    this.refresh();
  },
};

$("toyPresets").append(
  ...Object.keys(toy.presets).map((name) => {
    const chip = document.createElement("button");
    chip.type = "button";
    chip.className = "chip";
    chip.textContent = name;
    chip.addEventListener("click", () => toy.load(name));
    return chip;
  })
);
$("toyPlay").addEventListener("click", () => (toy.playing ? toy.stop() : toy.start()));
$("toyTempo").addEventListener("input", (e) => toy.setTempo(Number(e.target.value)));
$("toySound").addEventListener("click", (e) => {
  const { voice } = e.target.dataset;
  if (!voice) return;
  toy.voice = voice;
  for (const button of $("toySound").children) button.setAttribute("aria-pressed", button === e.target);
});
$("toyDial").addEventListener("click", (e) => toy.tap(e));
document.addEventListener("visibilitychange", () => { if (document.hidden) toy.stop(); });

/* ---------- 1. Choose the song ---------- */

function useSource(next, kind, name) {
  source = next;
  job = null; // a new song has no sheet to go back to
  $("sourceKind").textContent = kind;
  $("sourceName").textContent = name;
  resetSettings();
  if (next.file) $("titleInput").value = name.replace(/\.[^.]+$/, "").replace(/[_-]+/g, " ").trim();
  $("titleInput").placeholder = next.url ? "Em branco, usa o título do vídeo" : "";
  setError("chooseError");
  openSettings();
}

function chooseFile(file) {
  if (!file) return;
  if (!EXTENSIONS.test(file.name)) {
    return setError("chooseError", "Esse arquivo não é um áudio que o app consegue ler. Use MP3, WAV, FLAC, OGG ou M4A.");
  }
  if (file.size > 100 * 1024 * 1024) {
    return setError("chooseError", "O arquivo passa de 100 MB. Converta para MP3 e tente de novo.");
  }
  useSource({ file }, "Arquivo", file.name);
}

$("audioInput").addEventListener("change", (e) => {
  chooseFile(e.target.files[0]);
  e.target.value = ""; // choosing the same file again must still fire
});
const dropzone = $("dropzone");
for (const type of ["dragover", "dragleave", "drop"]) {
  dropzone.addEventListener(type, (e) => {
    e.preventDefault();
    dropzone.classList.toggle("dragover", type === "dragover");
    if (type === "drop") chooseFile(e.dataTransfer.files[0]);
  });
}

$("urlForm").addEventListener("submit", (e) => {
  e.preventDefault();
  const url = $("urlInput").value.trim();
  if (!/^https?:\/\/\S+\.\S+/i.test(url)) {
    return setError("chooseError", "Cole o endereço completo, começando com https://");
  }
  useSource({ url }, "Link", url);
});

$("demoBtn").addEventListener("click", () => {
  source = null;
  resetSettings();
  run("/api/demo", {}, ["separate"], "choose", "chooseError");
});

/* ---------- 2. Settings ---------- */

const picked = (name) => document.querySelector(`input[name="${name}"]:checked`).value;
function pick(name, value) {
  document.querySelector(`input[name="${name}"][value="${value}"]`).checked = true;
}

function meterOptions(select, value) {
  const all = METERS.includes(value) || value === "4/4" ? METERS : [value, ...METERS];
  const list = select.id === "singleSelect" ? all : ["4/4", ...all];
  select.replaceChildren(...list.map((m) => new Option(m, m, false, m === value)));
}

function addSection(meter, count) {
  const row = document.createElement("div");
  row.className = "section-row";
  row.innerHTML = `
    <input class="input count" type="number" inputmode="numeric" min="1" max="999" aria-label="Quantos compassos" />
    <span class="words"></span>
    <select class="input meter" aria-label="Compasso do trecho"></select>
    <span class="until">até o fim</span>
    <button class="link-btn remove" type="button">Tirar</button>`;
  row.querySelector(".count").value = count;
  meterOptions(row.querySelector(".meter"), meter);
  row.querySelector(".remove").addEventListener("click", () => {
    row.remove();
    refreshSections();
  });
  $("sections").append(row);
  refreshSections();
}

function refreshSections() {
  const rows = [...$("sections").children];
  rows.forEach((row, i) => {
    const last = i === rows.length - 1;
    row.querySelector(".count").hidden = last;
    row.querySelector(".until").hidden = !last;
    row.querySelector(".words").textContent = last ? "Depois," : "compassos de";
    row.querySelector(".remove").hidden = rows.length <= 2;
  });
}

function setSections(sections) {
  $("sections").replaceChildren();
  sections.forEach(([meter, count]) => addSection(meter, count));
}

$("addSection").addEventListener("click", () => {
  const rows = $("sections").children;
  const last = rows[rows.length - 1].querySelector(".meter").value;
  addSection(last === "4/4" ? "7/8" : "4/4", 4);
  rows[rows.length - 2].querySelector(".count").focus();
});

function refreshSettings() {
  const meter = picked("meter");
  $("singleMeter").hidden = meter !== "single";
  $("changingMeter").hidden = meter !== "changes";
  $("autoNote").hidden = meter !== "auto";
  $("basicSeparation").hidden = !(basicSeparation && picked("content") === "full");
  $("detailNote").hidden = $("detailSelect").value !== "32";
  drawMeter(meter);
}

const meterDial = new Dial($("meterDial"));

/** Shows the chosen meter as a polygon; `focus` is the section being edited. */
function drawMeter(choice, focus) {
  if (choice === "auto") {
    const svg = $("meterDial");
    svg.replaceChildren();
    node("circle", { r: 100, class: "unknown" }, svg);
    node("text", { y: 30, class: "unknown-mark" }, svg).textContent = "?";
    $("meterEquation").textContent = "";
    $("meterCaption").textContent = "O app procura a figura que se repete.";
    return;
  }
  const first = $("sections").querySelector(".meter");
  const meter = { common: "4/4", single: $("singleSelect").value, changes: focus || first?.value }[choice];
  if (!meter) return;
  meterDial.draw(meterFigure(meter));
  const groups = beatGroups(meter);
  const count = Number(meter.split("/")[0]);
  $("meterEquation").textContent = groups.length === count ? meter : `${count} = ${groups.join(" + ")}`;
  const figure = POLYGONS[count] || `${count} lados`;
  $("meterCaption").textContent = groups.length === count
    ? `${figure[0].toUpperCase()}${figure.slice(1)}: ${count} tempos iguais.`
    : `${meter} é ${figure}: ${count} colcheias em ${groups.length} apoios.`;
}
$("sections").addEventListener("focusin", (e) => {
  const row = e.target.closest(".section-row");
  if (row) drawMeter("changes", row.querySelector(".meter").value);
});
$("settingsForm").addEventListener("change", (e) => {
  refreshSettings();
  if (e.target.matches(".section-row .meter")) drawMeter("changes", e.target.value);
});

function resetSettings() {
  $("settingsForm").reset();
  meterOptions($("singleSelect"), "3/4");
  setSections([["7/8", 8], ["4/4", 4]]);
  $("moreOptions").open = false;
  refreshSettings();
}

function meterValue() {
  const choice = picked("meter");
  if (choice === "common") return null;
  if (choice === "auto") return "auto";
  if (choice === "single") return $("singleSelect").value;
  const rows = [...$("sections").children];
  return rows
    .map((row, i) => {
      const meter = row.querySelector(".meter").value;
      if (i === rows.length - 1) return meter;
      const count = Number(row.querySelector(".count").value);
      if (!Number.isInteger(count) || count < 1 || count > 999) {
        row.querySelector(".count").focus();
        throw new Error("Diga quantos compassos tem cada trecho, com um número de 1 a 999.");
      }
      return `${meter}x${count}`;
    })
    .join(",");
}

/** Opens the questions; `fix` is the id of the field to correct, when coming from a sheet. */
function openSettings(fix) {
  setError("settingsError");
  $("settingsTitle").textContent = job ? "O que precisa mudar?" : "Conte um pouco sobre a música";
  $("settingsLead").textContent = job
    ? "Corrija e gere de novo. O resto continua igual."
    : "São duas perguntas. Na dúvida, deixe como está.";
  $("submitBtn").textContent = job ? "Gerar de novo" : "Gerar partitura";
  $("backToSheet").hidden = !job;
  $("tempoHints").hidden = !job;
  if (job) {
    const bpm = job.report.bpm_avg;
    const options = [["Metade", bpm / 2], ["Dobro", bpm * 2]].filter(([, v]) => v >= 30 && v <= 300);
    $("tempoHints").replaceChildren(
      ...options.map(([label, value]) => {
        const chip = document.createElement("button");
        chip.type = "button";
        chip.className = "chip";
        chip.textContent = `${label} do atual: ${Math.round(value)}`;
        chip.addEventListener("click", () => { $("bpmInput").value = Math.round(value); });
        return chip;
      })
    );
  }
  show("settings");
  if (!fix) return;
  if (fix === "meterField") loadDetectedMeter();
  if (fix === "detailField") $("detailSelect").value = "32";
  if (fix !== "meterField") $("moreOptions").open = true;
  refreshSettings();
  $(fix).scrollIntoView({ block: "center" });
  $(fix).querySelector("input:checked, input:not([type=radio]), select").focus({ preventScroll: true });
}

/** Start the correction from what the app wrote, so only the wrong bars need touching. */
function loadDetectedMeter() {
  if (picked("meter") !== "auto") return;
  const sections = job.report.meter_map.split(",").map((part) => {
    const [meter, count] = part.split("x");
    return [meter, Number(count) || 1];
  });
  if (sections.length > 1) {
    setSections(sections);
    pick("meter", "changes");
  } else if (sections[0][0] !== "4/4") {
    meterOptions($("singleSelect"), sections[0][0]);
    pick("meter", "single");
  }
}

$("changeSourceBtn").addEventListener("click", () => show("choose"));
$("backToSheet").addEventListener("click", () => show("result"));

$("settingsForm").addEventListener("submit", (e) => {
  e.preventDefault();
  setError("settingsError");
  const values = { subdivision: Number($("detailSelect").value) };
  try {
    const meter = meterValue();
    if (meter) values.meter = meter;
    const bpm = $("bpmInput").value.trim();
    if (!$("bpmInput").checkValidity()) {
      $("moreOptions").open = true;
      $("bpmInput").focus();
      throw new Error("O andamento precisa ser um número entre 30 e 300 BPM.");
    }
    if (bpm) values.bpm_hint = Number(bpm);
  } catch (err) {
    return setError("settingsError", err.message);
  }
  const title = $("titleInput").value.trim();
  if (title) values.title = title;
  values.skip_separation = picked("content") === "isolated";

  const expected = values.skip_separation ? [] : ["separate"];
  if (source.url) {
    const body = JSON.stringify({ url: source.url, ...values });
    run("/api/transcribe-url", { body, headers: { "Content-Type": "application/json" } },
      ["download", ...expected], "settings", "settingsError");
  } else {
    const body = new FormData();
    body.append("file", source.file);
    for (const [key, value] of Object.entries(values)) body.append(key, value);
    run("/api/transcribe", { body }, expected, "settings", "settingsError");
  }
});

/* ---------- Working ---------- */

function drawStages(list, current) {
  const at = list.indexOf(current);
  $("stages").replaceChildren(
    ...list.map((key, i) => {
      const li = document.createElement("li");
      li.className = i < at ? "done" : i === at ? "now" : "";
      const mark = document.createElement("span");
      mark.className = "mark";
      li.append(mark, STAGES[key]);
      return li;
    })
  );
  if (current) $("stageStatus").textContent = STAGES[current];
  // The figure gains one voice per finished stage.
  const order = ["kick", "snare", "cymbal", "tom"];
  const voices = { kick: [0, 6, 12], snare: [4, 12], cymbal: [0, 2, 4, 6, 8, 10, 12, 14], tom: [3, 7, 11, 15] };
  const known = order.slice(0, at + 1);
  workingDial.draw({ slots: 16, voices: Object.fromEntries(known.map((v) => [v, voices[v]])), beats: beatTurns("4/4"), labels: false });
}
const workingDial = new Dial($("workingDial"));

async function run(path, options, expected, backTo, errorId) {
  const id = [...crypto.getRandomValues(new Uint8Array(6))].map((b) => b.toString(16).padStart(2, "0")).join("");
  let list = [...expected, "transcribe", "rhythm", "engrave"];
  let current = list[0];
  const began = Date.now();
  const tick = () => { $("elapsed").textContent = clock((Date.now() - began) / 1000); };
  drawStages(list, current);
  tick();
  show("working");
  const timer = setInterval(async () => {
    tick();
    try {
      const { stage } = await (await fetch(`/api/progress/${id}`)).json();
      if (!stage || stage === current) return;
      if (stage === "queue" && !list.includes("queue")) list = ["queue", ...list];
      current = stage;
      drawStages(list, current);
    } catch (_) { /* the main request reports connection problems */ }
  }, 700);
  try {
    let res;
    try {
      res = await fetch(path, { method: "POST", ...options, headers: { ...options.headers, "X-Progress-Id": id } });
    } catch (_) {
      throw new Error("O app parou de responder. Veja se ele ainda está aberto no computador e tente de novo.");
    }
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      throw new Error(typeof data.detail === "string" ? data.detail : "Não deu para gerar a partitura. Confira os ajustes e tente de novo.");
    }
    await openJob(data);
  } catch (err) {
    show(backTo);
    setError(errorId, err.message);
  } finally {
    clearInterval(timer);
  }
}

/* ---------- 3. The sheet ---------- */

async function openJob(data) {
  const svg = await fetch(data.urls.svg);
  if (!svg.ok) throw new Error("A partitura foi gerada, mas não abriu. Tente de novo.");
  sheet.innerHTML = await svg.text();
  job = data;
  history.replaceState(null, "", `#${job.job_id}`); // reloading keeps the sheet
  const report = job.report;
  document.title = `${job.title} | aa-drums`;
  $("resTitle").textContent = job.title;
  const meters = [...new Set(report.meter_map.split(",").map((part) => part.split("x")[0]))];
  $("resSummary").textContent = [
    `${Math.round(report.bpm_avg)} BPM`,
    meters.length > 3 ? "vários compassos" : meters.join(" e "),
    plural(report.measure_count, "compasso", "compassos"),
  ].join(" · ");
  const links = { downloadPdf: "pdf", downloadMidi: "midi", downloadXml: "musicxml", downloadTab: "tab", downloadSvg: "svg_download" };
  for (const [id, key] of Object.entries(links)) $(id).href = job.urls[key];

  drawSongMap();
  metronome.load();
  drawReview(report.validation || []);
  $("fixBlock").hidden = !source; // an example or a reloaded page has no audio to send again
  $("restartBlock").hidden = Boolean(source);
  $("separationTip").hidden = job.separation_engine !== "hpss";

  for (const button of $("stems").children) button.hidden = !job.urls[button.dataset.stem];
  $("stems").hidden = [...$("stems").children].filter((b) => !b.hidden).length < 2;
  activeMeasure = null;
  setFollowing(true);
  $("speedSelect").value = "1";
  $("scrubber").value = 0;
  playStem(job.urls.original_audio ? "original_audio" : "drums_audio");
  highlight(job.sync_map.measures[0].number, false);
  show("result");
}

function drawReview(issues) {
  const bars = [...new Set(issues.map((i) => i.measure).filter(Boolean))].sort((a, b) => a - b);
  $("reviewBlock").hidden = !issues.length;
  $("reviewText").textContent = bars.length
    ? "Eles têm algo incomum e podem estar errados. Toque para ver e ouvir."
    : [...new Set(issues.map((i) => i.message))].join(" ");
  $("reviewChips").replaceChildren(
    ...bars.map((bar) => {
      group(bar)?.classList.add("flagged");
      miniatureOf(bar)?.classList.add("flagged");
      const chip = document.createElement("button");
      chip.type = "button";
      chip.className = "chip";
      chip.textContent = bar;
      chip.setAttribute("aria-label", `Ouvir o compasso ${bar}`);
      chip.addEventListener("click", () => goTo(bar, true));
      return chip;
    })
  );
}

$("fixChips").addEventListener("click", (e) => {
  if (e.target.dataset.fix) openSettings(e.target.dataset.fix);
});
$("printBtn").addEventListener("click", () => { $("menu").open = false; window.print(); });
const startOver = () => {
  source = job = null;
  $("urlInput").value = "";
  history.replaceState(null, "", location.pathname);
  document.title = "aa-drums | Partituras de bateria";
  show("choose");
};
$("newSongBtn").addEventListener("click", startOver);
$("restartBtn").addEventListener("click", startOver);
document.addEventListener("click", (e) => {
  if (!$("menu").contains(e.target) || e.target.closest(".menu-list a")) $("menu").open = false;
});

/* ---------- Measures as figures ---------- */

const barDial = new Dial($("barDial"));
const miniatureOf = (bar) => $("frieze").querySelector(`[data-measure="${bar}"]`);

function listVoices(target, slots, voices) {
  target.replaceChildren(
    ...VOICES.filter(({ id }) => voices[id]).map(({ id, name }) => {
      const { text: intervals, note } = describeRhythm(voices[id], slots);
      const li = document.createElement("li");
      li.className = id;
      const parts = [["", name], ["math", intervals], ["tag math", note]];
      li.append(...parts.map(([className, text]) => {
        const span = document.createElement("span");
        span.className = className;
        span.textContent = text;
        return span;
      }));
      return li;
    })
  );
}

function drawSongMap() {
  const bars = job.rhythm || [];
  $("songMap").hidden = $("nowBar").hidden = !bars.length; // sheets made by older versions
  const shapes = new Set(bars.map((bar) => JSON.stringify([bar.slots, byVoice(bar.hits)])));
  $("mapSummary").textContent = `${plural(bars.length, "compasso", "compassos")}, ${plural(shapes.size, "desenho", "desenhos diferentes")}`;
  $("frieze").replaceChildren(
    ...bars.map((bar) => {
      const button = document.createElement("button");
      button.type = "button";
      button.dataset.measure = bar.measure;
      button.tabIndex = -1; // the arrow keys already walk through the measures
      button.setAttribute("aria-label", `Compasso ${bar.measure}`);
      button.append(miniature(bar.slots, byVoice(bar.hits)), String(bar.measure));
      return button;
    })
  );
}
$("frieze").addEventListener("click", (e) => {
  const button = e.target.closest("button");
  if (button) goTo(Number(button.dataset.measure), true);
});

function showFigure(number) {
  const bar = (job.rhythm || []).find((item) => item.measure === number);
  if (!bar) return;
  const { numerator, denominator } = job.sync_map.measures.find((m) => m.number === number);
  const meter = `${numerator}/${denominator}`;
  const voices = byVoice(bar.hits);
  barDial.draw({ slots: bar.slots, voices, beats: beatTurns(meter) });
  $("barName").textContent = `Compasso ${number}`;
  $("barMeter").textContent = meter;
  listVoices($("barVoices"), bar.slots, voices);
  const mini = miniatureOf(number);
  mini.classList.add("active");
  const strip = $("frieze");
  strip.scrollTo({ left: mini.offsetLeft - strip.offsetLeft - strip.clientWidth / 2 + 28, behavior: calm.matches ? "auto" : "smooth" });
}

/* ---------- Player ---------- */

const group = (bar) => sheet.querySelector(`.measure-group[data-measure="${bar}"]`);

function setFollowing(value) {
  following = value;
  $("followBtn").hidden = value;
}

function reveal(bar) {
  group(bar)?.scrollIntoView({ behavior: calm.matches ? "auto" : "smooth", block: "center", inline: "center" });
}

function highlight(bar, scroll) {
  if (activeMeasure !== bar) {
    group(activeMeasure)?.classList.remove("active");
    group(bar)?.classList.add("active");
    miniatureOf(activeMeasure)?.classList.remove("active");
    activeMeasure = bar;
    showFigure(bar);
    $("measureLabel").textContent = `Compasso ${bar}`;
    $("followBtn").textContent = `Voltar ao compasso ${bar}`;
    if (scroll && following) reveal(bar);
  }
}

function barAt(time) {
  const bars = job.sync_map.measures;
  return (bars.find((m) => time < m.end_sec) || bars[bars.length - 1]).number;
}

function showTime() {
  const total = audio.duration || job.sync_map.duration_sec;
  $("scrubber").max = total;
  $("scrubber").value = audio.currentTime;
  $("scrubber").setAttribute("aria-valuetext", `${clock(audio.currentTime)}, compasso ${activeMeasure}`);
  $("timeLabel").textContent = `${clock(audio.currentTime)} / ${clock(total)}`;
  const bar = job.sync_map.measures.find((m) => m.number === activeMeasure);
  const length = bar.end_sec - bar.start_sec;
  const turn = Math.min(1, Math.max(0, (audio.currentTime - bar.start_sec) / length));
  if (audio.paused) barDial.rest();
  else barDial.move(turn, length / audio.playbackRate);
}

function goTo(bar, scroll) {
  const measure = job.sync_map.measures.find((m) => m.number === bar);
  if (!measure) return;
  setFollowing(true);
  audio.currentTime = measure.start_sec + 0.001; // rounding must not land in the bar before
  highlight(bar, false);
  if (scroll) reveal(bar);
  showTime();
}

function playStem(stem) {
  const time = audio.currentTime;
  const playing = !audio.paused;
  const sameSong = audio.dataset.job === job.job_id;
  audio.dataset.job = job.job_id;
  for (const button of $("stems").children) button.setAttribute("aria-pressed", button.dataset.stem === stem);
  audio.src = job.urls[stem] || "";
  audio.addEventListener("loadedmetadata", () => {
    audio.playbackRate = Number($("speedSelect").value);
    if (sameSong) audio.currentTime = Math.min(time, audio.duration);
    if (sameSong && playing) audio.play().catch(() => {});
    showTime();
  }, { once: true });
}

/** Clicks on every transcribed note, so the sheet can be checked by ear. */
const metronome = {
  mode: "off", // "with" the song, or "alone"
  notes: [],
  until: 0,

  load() {
    const bars = new Map((job.rhythm || []).map((bar) => [bar.measure, bar]));
    this.notes = job.sync_map.measures.flatMap(({ number, start_sec: start, end_sec: end }) => {
      const { slots, hits } = bars.get(number) || { slots: 1, hits: {} };
      return Object.entries(byVoice(hits)).flatMap(([voice, at]) =>
        at.map((slot) => ({ voice, time: start + ((end - start) * slot) / slots })));
    });
    $("metronomeField").hidden = !this.notes.length; // sheets made by older versions
    this.set(this.notes.length ? this.mode : "off");
  },

  set(mode) {
    this.mode = mode;
    $("metronomeSelect").value = mode;
    audio.muted = mode === "alone";
  },

  wake() {
    if (this.mode !== "off") sound.wake();
  },

  /** Queue the notes of the next moment, on the clock of the song. */
  tick() {
    if (this.mode === "off" || audio.paused || audio.seeking || !sound.context) return;
    const now = audio.currentTime;
    const ahead = now + 0.12 * audio.playbackRate;
    for (const { voice, time } of this.notes) {
      if (time < this.until || time < now - 0.03 || time >= ahead) continue;
      sound.click(voice, sound.context.currentTime + Math.max(0, time - now) / audio.playbackRate);
    }
    this.until = ahead;
  },
};
setInterval(() => metronome.tick(), 25); // a timer, because the song goes on in a hidden tab
// A little back: a jump lands just after the first note of the measure.
for (const type of ["seeked", "play"]) audio.addEventListener(type, () => { metronome.until = audio.currentTime - 0.02; });
$("metronomeSelect").addEventListener("change", (e) => {
  metronome.set(e.target.value);
  if (!audio.paused) metronome.wake();
});
audio.addEventListener("play", () => metronome.wake());
audio.addEventListener("pause", () => { if (!toy.playing) sound.sleep(); });

function toggle() {
  metronome.wake();
  if (audio.paused) {
    setFollowing(true);
    audio.play().catch(() => {});
  } else {
    audio.pause();
  }
}

function frame() {
  if (audio.paused || !job) return;
  highlight(barAt(audio.currentTime), true);
  showTime();
  requestAnimationFrame(frame);
}

for (const type of ["play", "pause"]) {
  audio.addEventListener(type, () => {
    const playing = !audio.paused;
    $("playIcon").toggleAttribute("hidden", playing);
    $("pauseIcon").toggleAttribute("hidden", !playing);
    $("playBtn").setAttribute("aria-label", playing ? "Pausar" : "Tocar");
    if (playing) requestAnimationFrame(frame);
  });
}
$("playBtn").addEventListener("click", toggle);
$("scrubber").addEventListener("input", () => {
  audio.currentTime = Number($("scrubber").value);
  highlight(barAt(audio.currentTime), true);
  showTime();
});
$("stems").addEventListener("click", (e) => { if (e.target.dataset.stem) playStem(e.target.dataset.stem); });
$("speedSelect").addEventListener("change", (e) => { audio.playbackRate = Number(e.target.value); });
$("followBtn").addEventListener("click", () => { setFollowing(true); reveal(activeMeasure); });
sheet.addEventListener("click", (e) => {
  const target = e.target.closest(".measure-group");
  if (!target) return;
  goTo(Number(target.dataset.measure), false);
  metronome.wake();
  audio.play().catch(() => {});
});
// Scrolling by hand means "let me look around": stop dragging the page back.
for (const type of ["wheel", "touchmove"]) {
  window.addEventListener(type, (e) => {
    if (!audio.paused && !e.target.closest?.(".player")) setFollowing(false);
  }, { passive: true });
}
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape") $("menu").open = false;
  if ($("resultView").hidden || e.ctrlKey || e.metaKey || e.altKey) return;
  if (e.target.closest("input, select, button, a, summary")) return;
  const step = { ArrowRight: 1, ArrowLeft: -1 }[e.key];
  if (e.key === " ") { e.preventDefault(); toggle(); }
  else if (step) { e.preventDefault(); goTo(activeMeasure + step, true); }
});

/* ---------- Start ---------- */

(async () => {
  toy.load("Tresillo");
  toy.showButton();
  show("choose", false);
  resetSettings();
  try {
    basicSeparation = !(await (await fetch("/api/health")).json()).htdemucs_available;
    refreshSettings();
  } catch (_) { /* only affects a tip */ }
  const saved = location.hash.slice(1);
  if (!/^[a-f0-9]{12}$/.test(saved)) return;
  try {
    const res = await fetch(`/api/jobs/${saved}`);
    if (res.ok) await openJob(await res.json());
    else history.replaceState(null, "", location.pathname); // sheets are kept for 24 h
  } catch (_) { /* stay on the first step */ }
})();
