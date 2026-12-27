/* Accounts, the profile and the practice trails. */

let me = { user: null };
let practice = null; // the answer of /api/practice
let step = null; // the open exercise
let wantsTrail = false; // "study this song" was pressed before signing in
const exercise = new Loop("exercise");

/** el("p", { className: "hint" }, "text", child...) */
function el(tag, attributes = {}, ...children) {
  const element = Object.assign(document.createElement(tag), attributes);
  element.append(...children.filter((child) => child != null));
  return element;
}

async function api(method, path, body) {
  let res;
  try {
    res = await fetch(path, {
      method,
      headers: body ? { "Content-Type": "application/json" } : {},
      body: body && JSON.stringify(body),
    });
  } catch (_) {
    throw new Error("O app parou de responder. Confira a conexão e tente de novo.");
  }
  const data = await res.json().catch(() => ({}));
  if (res.ok) return data;
  const error = new Error(typeof data.detail === "string" ? data.detail : "Confira os campos e tente de novo.");
  error.status = res.status;
  throw error;
}

/* ---------- Account ---------- */

async function loadMe() {
  me = await api("GET", "/api/me");
  $("navAccountName").textContent = me.user ? me.user.name : "Entrar";
  $("inviteField").hidden = !me.invite_needed;
  $("passwordHint").textContent = `Pelo menos ${me.min_password} caracteres. Uma frase funciona bem.`;
}

function setAccountMode(isNew) {
  $("accountForm").dataset.mode = isNew ? "new" : "login";
  for (const button of $("accountMode").children) button.setAttribute("aria-pressed", (button.dataset.mode === "new") === isNew);
  $("newFields").hidden = $("passwordHint").hidden = !isNew;
  $("passwordInput").autocomplete = isNew ? "new-password" : "current-password";
  $("accountSubmit").textContent = isNew ? "Criar conta" : "Entrar";
  $("forgotHint").hidden = isNew;
  setError("accountError");
}
$("accountMode").addEventListener("click", (e) => { if (e.target.dataset.mode) setAccountMode(e.target.dataset.mode === "new"); });

function askToSignIn(message) {
  $("accountLead").textContent = message || "Guarde suas partituras e siga uma trilha de estudo no seu ritmo.";
  setAccountMode(true);
  show("account");
}

$("accountForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const isNew = e.target.dataset.mode === "new";
  const body = { email: $("emailInput").value, password: $("passwordInput").value };
  if (isNew) {
    Object.assign(body, { name: $("nameInput").value.trim(), invite: $("inviteInput").value });
    if (!body.name) return setError("accountError", "Escreva como quer ser chamado.");
    if (body.password.length < me.min_password) return setError("accountError", `A senha precisa ter pelo menos ${me.min_password} caracteres.`);
  }
  $("accountSubmit").disabled = true;
  try {
    await api("POST", isNew ? "/api/account" : "/api/session", body);
    $("passwordInput").value = "";
    await loadMe();
    if (job) await api("POST", `/api/songs/${job.job_id}`).catch(() => {}); // keep the open sheet
    if (!me.user.profile.level) openProfile();
    else await carryOn();
  } catch (err) {
    setError("accountError", err.message);
  } finally {
    $("accountSubmit").disabled = false;
  }
});

/** After signing in: finish what the person was doing. */
async function carryOn() {
  if (wantsTrail && job) return studySong(job.job_id);
  return openPractice();
}

/* ---------- Profile ---------- */

function openProfile() {
  const { level, styles = ["prog"], minutes = 20, days = 3 } = me.user.profile;
  const form = $("profileForm");
  for (const input of form.elements.level) input.checked = input.value === (level || "beginner");
  for (const input of form.elements.styles) input.checked = styles.includes(input.value);
  form.elements.minutes.value = minutes;
  form.elements.days.value = days;
  $("profileTitle").textContent = level ? "Seu perfil" : `Oi, ${me.user.name}. Como você toca hoje?`;
  $("profileEmail").textContent = me.user.email;
  $("accountActions").hidden = !level;
  $("deleteBox").open = false;
  setError("profileError");
  setError("deleteError");
  show("profile");
}

$("profileForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const form = e.target;
  try {
    await api("PUT", "/api/me/profile", {
      level: form.elements.level.value,
      styles: [...form.elements.styles].filter((input) => input.checked).map((input) => input.value),
      minutes: Number(form.elements.minutes.value),
      days: Number(form.elements.days.value),
    });
    await loadMe();
    await carryOn();
  } catch (err) {
    setError("profileError", err.message);
  }
});

async function signedOut() {
  source = job = practice = null;
  await loadMe();
  startOver();
}
$("signOutBtn").addEventListener("click", async () => {
  try {
    await api("DELETE", "/api/session");
    await signedOut();
  } catch (err) {
    setError("profileError", err.message);
  }
});
$("deleteForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  try {
    await api("POST", "/api/me/delete", { password: $("deletePassword").value });
    $("deletePassword").value = "";
    await signedOut();
  } catch (err) {
    setError("deleteError", err.message);
  }
});

/* ---------- Practice ---------- */

async function openPractice() {
  if (!me.user) return askToSignIn("Para seguir uma trilha, o app precisa lembrar onde você parou. Crie uma conta ou entre.");
  if (!me.user.profile.level) return openProfile();
  wantsTrail = false;
  try {
    const [plan, songs] = await Promise.all([api("GET", "/api/practice"), api("GET", "/api/songs")]);
    practice = plan;
    drawPractice(songs);
    setError("practiceError");
  } catch (err) {
    if (err.status === 401) {
      await loadMe();
      return askToSignIn(err.message);
    }
    setError("practiceError", err.message);
  }
  history.replaceState(null, "", "#praticar");
  document.title = "Praticar | aa-drums";
  show("practice");
}

/** Progress as a polygon: one vertex per exercise, filled when done. */
function progressFigure(steps) {
  const svg = node("svg", { viewBox: "-60 -60 120 120", class: "progress", "aria-hidden": "true" });
  const points = steps.map((_, i) => onCircle(i / steps.length, 44));
  if (points.length > 1) node("polygon", { points: points.map((p) => p.join()).join(" ") }, svg);
  points.forEach(([cx, cy], i) => node("circle", { cx, cy, r: 10, class: steps[i].done ? "done" : "" }, svg));
  return svg;
}

function stepRow(item, note) {
  const button = el("button", { type: "button", className: "step-row" },
    miniature(item.slots, item.voices),
    el("span", {}, el("strong", {}, item.title), el("span", { className: "hint" }, note)),
    el("span", { className: "math tempo-now" }, item.done ? "feito" : `${item.bpm} BPM`));
  button.addEventListener("click", () => openExercise(item));
  return el("li", {}, button);
}

function drawPractice(songs) {
  const { today, trails, week, goal } = practice;
  const count = week.filter(Boolean).length;
  $("weekDays").replaceChildren(...week.map((on, i) => el("span", { className: on ? "on" : "" }, "STQQSSD"[i])));
  $("weekText").textContent = count >= goal ? `Meta da semana cumprida: ${plural(count, "dia", "dias")}.` : `${count} de ${plural(goal, "dia", "dias")} nesta semana.`;
  $("todayList").replaceChildren(...today.map((item) => stepRow(item, item.reason)));
  $("todayEmpty").hidden = today.length > 0;
  $("trailList").replaceChildren(...trails.map((trail) => {
    const box = el("details", { className: "trail" },
      el("summary", {}, progressFigure(trail.steps),
        el("span", {}, el("strong", {}, trail.title), el("span", { className: "hint" }, `${trail.about} ${trail.done} de ${trail.steps.length} feitos.`))),
      el("ol", { className: "step-list" }, ...trail.steps.map((item) => stepRow(item, `${item.meter}, meta ${item.target} BPM`))));
    return box;
  }));
  $("songsEmpty").hidden = songs.length > 0;
  $("songList").replaceChildren(...songs.map(songRow));
}

function songRow(song) {
  const act = (label, action) => {
    const button = el("button", { type: "button", className: "link-btn" }, label);
    button.addEventListener("click", async () => {
      try {
        await action(button);
      } catch (err) {
        setError("practiceError", err.message);
      }
    });
    return button;
  };
  return el("li", { className: "song-row" },
    el("strong", {}, song.title),
    el("span", { className: "song-actions" },
      act("Abrir", () => openSong(song.job_id)),
      act(song.trail ? "Tirar da trilha" : "Criar trilha", async () => {
        await api("PUT", `/api/songs/${song.job_id}`, { trail: !song.trail });
        await openPractice();
      }),
      act("Apagar", async (button) => {
        if (!button.dataset.sure) {
          button.dataset.sure = "1";
          button.textContent = "Apagar de vez?";
          return;
        }
        await api("DELETE", `/api/songs/${song.job_id}`);
        if (job?.job_id === song.job_id) job = null;
        await openPractice();
      })));
}

async function openSong(jobId, measure) {
  if (job?.job_id !== jobId) {
    source = null;
    await openJob(await api("GET", `/api/jobs/${jobId}`));
  } else {
    openSheet();
  }
  if (measure) goTo(measure, true);
}

async function studySong(jobId) {
  await api("PUT", `/api/songs/${jobId}`, { trail: true });
  await openPractice();
}
$("studyBtn").addEventListener("click", async () => {
  setError("studyError");
  wantsTrail = true;
  if (!me.user) return askToSignIn("Para montar a trilha desta música, crie uma conta ou entre. A partitura aberta vai junto.");
  if (!me.user.profile.level) return openProfile();
  try {
    await api("POST", `/api/songs/${job.job_id}`);
    await studySong(job.job_id);
  } catch (err) {
    setError("studyError", err.message);
  }
});

/* ---------- One exercise ---------- */

function openExercise(item) {
  step = item;
  exercise.stop();
  $("exerciseTitle").textContent = item.title;
  $("exerciseWhy").textContent = item.why;
  $("exerciseMeter").textContent = item.groups ? `${item.meter} = ${item.groups.join(" + ")}` : item.meter;
  $("exerciseSheet").hidden = !item.measure;
  exercise.setBar(item);
  $("exerciseAfter").hidden = true;
  $("exerciseMarks").hidden = false;
  setError("exerciseError");
  drawTarget();
  exercise.setTempo(item.bpm);
  document.title = `${item.title} | aa-drums`;
  show("exercise");
}

function drawTarget() {
  $("exerciseGoal").textContent = step.done
    ? `Você já chegou na meta de ${step.target} BPM.`
    : `Hoje: ${step.bpm} BPM. Meta: ${step.target} BPM.`;
}

const findStep = ({ trail, id }) => practice.trails.find((t) => t.id === trail)?.steps.find((s) => s.id === id);

$("exerciseMarks").addEventListener("click", async (e) => {
  const { result } = e.target.dataset;
  if (!result) return;
  const before = step;
  const bpm = exercise.bpm;
  for (const button of e.currentTarget.children) button.disabled = true;
  try {
    practice = await api("POST", "/api/practice", { trail: step.trail, step: step.id, bpm, result });
  } catch (err) {
    return setError("exerciseError", err.message);
  } finally {
    for (const button of $("exerciseMarks").children) button.disabled = false;
  }
  setError("exerciseError");
  step = { ...before, ...findStep(before) };
  $("exerciseAfter").hidden = false;
  $("exerciseMessage").textContent = takeMessage(result, bpm, before, step);
  $("nextBtn").hidden = !nextStep();
  drawTarget();
  if (!step.done) exercise.setTempo(step.bpm);
});

function takeMessage(result, bpm, before, after) {
  if (after.done && !before.done) return "Exercício concluído! Ele volta para revisão daqui a uma semana.";
  if (after.done) return "Anotado.";
  if (result === "clean" && bpm < before.bpm) return `Boa. Para subir, toque limpo a ${after.bpm} BPM.`;
  if (result === "clean" && after.streak) return `Boa! Mais uma vez limpo a ${after.bpm} BPM.`;
  if (result === "clean") return `Duas vezes limpo. Subiu para ${after.bpm} BPM.`;
  if (result === "almost") return `Fique em ${after.bpm} BPM até sair limpo duas vezes seguidas.`;
  return `Sem pressa: desça para ${after.bpm} BPM e toque relaxado.`;
}

const nextStep = () => practice.today.find((item) => item.id !== step.id || item.trail !== step.trail);
$("nextBtn").addEventListener("click", () => openExercise(nextStep()));
$("exerciseBack").addEventListener("click", openPractice);
$("exerciseSheet").addEventListener("click", () => {
  openSong(step.trail.replace("song-", ""), step.measure).catch((err) => setError("exerciseError", err.message));
});

/* ---------- Top bar ---------- */

/** Back to the open sheet, or to the first step. */
function openSheet() {
  if (!job) return startOver();
  history.replaceState(null, "", `#${job.job_id}`);
  document.title = `${job.title} | aa-drums`;
  show("result");
}
$("navSheet").addEventListener("click", openSheet);
$("navPractice").addEventListener("click", openPractice);
$("navAccount").addEventListener("click", () => {
  if (me.user) openProfile();
  else {
    wantsTrail = false;
    askToSignIn();
  }
});

/* ---------- Start ---------- */

(async () => {
  toy.load("Tresillo");
  show("choose", false);
  resetSettings();
  try {
    basicSeparation = !(await (await fetch("/api/health")).json()).htdemucs_available;
    refreshSettings();
  } catch (_) { /* only affects a tip */ }
  await loadMe().catch(() => {});
  const saved = location.hash.slice(1);
  if (saved === "praticar") return openPractice();
  if (me.require_login && !me.user) return askToSignIn();
  if (!/^[a-f0-9]{12}$/.test(saved)) return;
  try {
    const res = await fetch(`/api/jobs/${saved}`);
    if (res.ok) await openJob(await res.json());
    else history.replaceState(null, "", location.pathname); // sheets are kept for 24 h
  } catch (_) { /* stay on the first step */ }
})();
