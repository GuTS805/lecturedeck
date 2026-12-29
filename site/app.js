"use strict";
const $ = (s, at = document) => at.querySelector(s), view = $("#view");
const make = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; };
let leave = () => {}, uploading = null;

async function api(path, options) {
  const r = await fetch(path, options);
  const body = await r.json().catch(() => ({}));
  if (!r.ok) throw Object.assign(new Error(body.error || "Something went wrong. Please try again."), { status: r.status });
  return body;
}

/* ---------- small pieces ---------- */
function wave(el, count, height = n => .28 + .72 * Math.abs(Math.sin(n * 1.7) * Math.cos(n * .43))) {
  el.replaceChildren(...Array.from({ length: count }, (_, n) => {
    const bar = make("i"); bar.style.setProperty("--h", height(n).toFixed(3)); bar.style.setProperty("--n", n); return bar;
  }));
}
const fill = (el, part) => [...el.children].forEach((b, n, all) => b.classList.toggle("on", n < part * all.length));

/* Card text is untrusted: it only ever becomes text nodes or KaTeX output. */
function math(tex) {
  const e = make("span");
  try { katex.render(tex, e, { throwOnError: false, trust: false }); } catch { e.textContent = tex; }
  return e;
}
function write(el, text, open) {
  const hole = /\{\{c1::([\s\S]*?)\}\}(?!\})/;
  const plain = part => {
    const at = part.match(hole);
    if (!at) return el.append(part);
    el.append(part.slice(0, at.index));
    if (open) { const m = make("mark"); write(m, at[1].split("::")[0], true); el.append(m); }
    else { const g = make("span", "gap"); g.setAttribute("role", "img"); g.setAttribute("aria-label", "hidden word"); el.append(g); }
    el.append(part.slice(at.index + at[0].length));
  };
  // A gap that holds a whole formula must stay in one piece, so gaps are split off before formulas.
  const pieces = text.split(/(\{\{c1::[\s\S]*?\}\}(?!\}))/);
  if (pieces.length === 3 && (pieces[0].match(/\\\(/g) || []).length === (pieces[0].match(/\\\)/g) || []).length) {
    write(el, pieces[0], open); plain(pieces[1]); write(el, pieces[2], open); return;
  }
  for (const part of text.split(/(\\\([\s\S]*?\\\)|\\\[[\s\S]*?\\\])/)) {
    if (/^\\[([]/.test(part)) el.append(math(part.slice(2, -2).replace(hole, (_, a) => open ? `\\boxed{${a.split("::")[0]}}` : "\\boxed{\\,?\\,}")));
    else if (part) plain(part);
  }
}
const topicOf = q => { const m = q.match(/^([^:{}\\?]{2,60}):\s+(?=\S)/); return m ? [m[1], q.slice(m[0].length)] : ["", q]; };
const upper = s => s.charAt(0).toUpperCase() + s.slice(1);
const length = s => s >= 3600 ? `${Math.floor(s / 3600)} h ${Math.round(s % 3600 / 60)} min` : s >= 60 ? `${Math.round(s / 60)} min` : `${Math.round(s)} sec`;
const many = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;

/* ---------- study ---------- */
function study(root, cards, clipUrl, key) {
  const store = "study:" + key;
  let known = new Set(), again = 0, open = false, sound = null, turn = 0, line = [];
  try { known = new Set(JSON.parse(localStorage.getItem(store) || "[]").filter(n => n < cards.length)); } catch {}
  const keep = () => { try { localStorage.setItem(store, JSON.stringify([...known])); } catch {} };
  const deal = () => { line = cards.map((_, n) => n).filter(n => !known.has(n)); };
  deal();

  root.innerHTML = `<p class="count"><span></span><span></span></p><div class="bar"><i></i></div><div class="card" tabindex="-1"></div><div class="choices"></div>`;
  const [left, right] = root.querySelectorAll(".count span"), bar = $(".bar i", root), card = $(".card", root), choices = $(".choices", root);
  const hush = () => { turn++; if (sound) { sound.pause(); URL.revokeObjectURL(sound.src); sound = null; } };
  const button = (text, cls, act) => { const b = make("button", "button " + cls, text); b.onclick = act; return b; };

  function clip(c) {
    const box = make("div", "said"), quote = make("p", "", `“${c.quote}”`);
    if (c.clip == null) { if (c.where) quote.append(` (${c.where})`); box.append(quote); return box; }
    const play = make("button", "play"), bars = make("div", "wave"), mine = turn;
    play.setAttribute("aria-label", `Play the lecturer at ${c.where}`);
    play.innerHTML = `<svg class="a" viewBox="0 0 20 20"><path d="M6 3.200v13.600a1 1 0 0 0 1.500.86l11-6.800a1 1 0 0 0 0-1.720l-11-6.800A1 1 0 0 0 6 3.200z"/></svg><svg class="b" viewBox="0 0 20 20"><rect x="4" y="3" width="4.500" height="14" rx="1.500"/><rect x="11.500" y="3" width="4.500" height="14" rx="1.500"/></svg>`;
    wave(bars, 56, () => .12);
    // Loaded as soon as the answer shows, so the button plays at once, also on iPhones.
    const loaded = fetch(clipUrl(c)).then(r => { if (!r.ok) throw 0; return r.blob(); }).then(async blob => {
      if (mine !== turn) return;
      sound = new Audio(URL.createObjectURL(blob));
      const tick = () => { if (mine !== turn || !sound) return; fill(bars, sound.currentTime / (sound.duration || 1)); if (!sound.paused) requestAnimationFrame(tick); };
      sound.onplay = () => { play.classList.add("on"); tick(); };
      sound.onpause = () => play.classList.remove("on");
      sound.onended = () => { play.classList.remove("on"); fill(bars, 0); };
      try {
        const heard = await new OfflineAudioContext(1, 1, 22050).decodeAudioData(await blob.arrayBuffer());
        const data = heard.getChannelData(0), size = Math.floor(data.length / 56), tops = Array.from({ length: 56 }, (_, n) => {
          let sum = 0; for (let i = n * size; i < (n + 1) * size; i++) sum += data[i] * data[i]; return Math.sqrt(sum / size); });
        const top = Math.max(...tops) || 1;
        if (mine === turn && sound.paused) wave(bars, 56, n => Math.max(.1, tops[n] / top));
      } catch {}
    }).catch(() => { if (mine === turn) quote.append(" (The clip did not load.)"); });
    play.onclick = () => { const go = () => sound && (sound.paused ? sound.play().catch(() => {}) : sound.pause()); sound ? go() : loaded.then(go); };
    box.append(play, bars, quote);
    return box;
  }

  function draw(fresh) {
    hush();
    left.textContent = line.length ? `${many(line.length, "card")} to go` : "All done";
    right.textContent = `${known.size} of ${cards.length} known`;
    bar.style.width = known.size / cards.length * 100 + "%";
    card.replaceChildren(); choices.replaceChildren();
    card.className = "card " + (fresh ? "" : "still"); if (fresh) { void card.offsetWidth; card.classList.add("enter"); }
    if (!line.length) {
      card.classList.add("finish");
      card.append(make("h2", "", "You know this lecture"), make("p", "sub", again ? `${many(cards.length, "card")} done. ${many(again, "card")} came back for a second look.` : `${many(cards.length, "card")} done, all on the first try.`));
      const b = button("Start over", "light wide", () => { known.clear(); again = 0; keep(); deal(); open = false; draw(true); });
      choices.append(b);
      return;
    }
    const c = cards[line[0]], [topic, rest] = topicOf(c.question), q = make("p", "question");
    if (topic) card.append(make("p", "topic", topic));
    write(q, topic ? upper(rest) : rest, open); card.append(q);
    if (!open) return choices.append(button("Show answer", "wide", flip));
    const back = make("div", "reveal"), text = c.cloze ? c.extra : c.answer;
    if (text) { const a = make("p", "answer"); write(a, text, true); back.append(a); }
    back.append(clip(c)); card.append(back);
    choices.append(button("Show me again", "light", () => { const n = line.shift(); again++; line.splice(Math.min(line.length, 6), 0, n); next(); }),
                   button("I knew it", "", () => { known.add(line.shift()); keep(); next(); }));
  }
  function flip() { open = true; draw(false); choices.lastChild.focus({ preventScroll: true }); }
  function next() { open = false; draw(true); choices.firstChild.focus({ preventScroll: true }); }
  draw(false);
  // The same keys as in Anki. A focused button or link keeps its own Space.
  const keys = e => {
    if (e.ctrlKey || e.metaKey || e.altKey || e.repeat || e.target.closest("input, textarea, summary, a, button.play")) return;
    // On the home page Space also scrolls, so there the keys wait until the sample has been clicked.
    if (!line.length || key === "sample" && !root.contains(e.target)) return;
    if (!open && (e.key === " " || e.key === "Enter") && !e.target.closest("button")) { e.preventDefault(); flip(); }
    else if (open && (e.key === "1" || e.key === "2")) { e.preventDefault(); choices.children[e.key - 1].click(); }
  };
  addEventListener("keydown", keys);
  return () => { removeEventListener("keydown", keys); hush(); };
}

/* ---------- pages ---------- */
function page(id) {
  leave(); leave = () => {};
  view.replaceChildren($("#" + id).content.cloneNode(true));
  $("#again").hidden = id === "home";
}

const STATUS = { queued: "Waiting", working: "Making cards", failed: "Needs attention" };
function home(problem) {
  page("home");
  document.title = "LectureDeck: turn a lecture into flashcards";
  wave($(".drop .wave"), 38);
  const drop = $("#drop"), file = $("#file"), alive = {};
  const say = text => { $("#problem").textContent = text; $("#problem").hidden = !text; };
  if (problem) say(problem);
  const half = unfinished.read();
  if (half) { $("#resume").textContent = `Your upload of ${half.name} did not finish. Choose the same file to continue.`; $("#resume").hidden = false; }
  file.onchange = () => file.files[0] && send(file.files[0]);
  drop.ondragover = e => { e.preventDefault(); drop.classList.add("over"); };
  drop.ondragleave = () => drop.classList.remove("over");
  drop.ondrop = e => { e.preventDefault(); drop.classList.remove("over"); if (e.dataTransfer.files[0]) send(e.dataTransfer.files[0]); };
  let hush = () => {}, gone = false;
  leave = () => { gone = true; hush(); };
  api("api/lectures").then(all => {
    if (gone || !all.length) return;
    $("#mine").hidden = false;
    $("#list").append(...all.map(l => {
      const li = make("li"), a = make("a"); a.href = "#/l/" + l.id;
      a.append(make("b", "", l.title), make("span", "", l.status === "ready" ? many(l.cards, "card") : STATUS[l.status])); li.append(a); return li;
    }));
  }).catch(() => {});
  fetch("cards.json").then(r => r.json()).then(cards => { if (!gone) hush = study($("#sample"), cards, c => "clips/" + c.clip, "sample"); })
    .catch(() => { if (!gone) $("#sample").textContent = "The sample did not load. Refresh the page to try again."; });
}

const STEPS = { audio: [["upload", "Upload"], ["prepare", "Prepare the sound"], ["listen", "Listen to the lecture"], ["write", "Write the cards"], ["clips", "Cut the voice clips"]],
                notes: [["upload", "Upload"], ["read", "Read your notes"], ["write", "Write the cards"]] };
const SHARE = { upload: [0, .2], prepare: [.2, .06], listen: [.26, .14], read: [.2, .1], write: [.4, .52], clips: [.92, .08] };
function progress(kind, step, part, text, name) {
  if (!$("#meter")) { page("working"); wave($("#meter"), 44); $("#meter").classList.add("busy"); }
  const steps = STEPS[kind], at = Math.max(0, steps.findIndex(s => s[0] === step));
  $("#doing").textContent = { upload: "Uploading", prepare: "Preparing the sound", listen: "Listening to the lecture", read: "Reading your notes", write: "Writing your cards", clips: "Cutting the voice clips" }[step] || "Getting started";
  $("#detail").textContent = text; $("#which").textContent = name;
  const [from, size] = SHARE[step] || [.2, 0]; fill($("#meter"), from + size * part);
  $("#steps").replaceChildren(...steps.map(([, label], n) => { const li = make("li", n < at ? "done" : n === at ? "now" : "", label); if (n === at) li.setAttribute("aria-current", "step"); return li; }));
}

/* An upload that stopped can go on later, also after the page was closed. The server keeps the parts for a day. */
const unfinished = {
  read() { try { const u = JSON.parse(localStorage.getItem("upload")); return u && Date.now() - u.at < 864e5 ? u : null; } catch { return null; } },
  save(u) { try { localStorage.setItem("upload", JSON.stringify({ ...u, at: Date.now() })); } catch {} },
  forget() { try { localStorage.removeItem("upload"); } catch {} },
};
const online = () => navigator.onLine ? Promise.resolve() : new Promise(r => addEventListener("online", r, { once: true }));

async function start(file) {
  const key = [file.name, file.size, file.lastModified].join(":"), old = unfinished.read();
  if (old && old.key === key) {
    try { return { ...old, have: (await api(`api/uploads/${old.id}?offset=0`, { method: "PUT", body: new Blob([]) })).have }; }
    catch (e) { if (!e.status || e.status >= 500) return { ...old, have: 0 }; }      // offline: the first part will tell
  }
  const made = await api("api/uploads", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ name: file.name, size: file.size }) });
  unfinished.save({ key, name: file.name, ...made });
  return { ...made, have: 0 };
}

async function send(file) {
  if (uploading) return;
  const kind = /\.(pdf|txt|md)$/i.test(file.name) ? "notes" : "audio", wait = ms => new Promise(r => setTimeout(r, ms));
  uploading = file.name;
  const warn = e => e.preventDefault(); addEventListener("beforeunload", warn);
  try {
    let { id, part, have } = await start(file), misses = 0;
    const tell = text => progress(kind, "upload", have / file.size, text || `${Math.floor(have / file.size * 100)}% done. Keep this page open.`, file.name);
    tell();
    while (have < file.size) {
      try {
        ({ have } = await api(`api/uploads/${id}?offset=${have}`, { method: "PUT", body: file.slice(have, have + part) }));
        misses = 0; tell();
      } catch (e) {
        if (e.status && e.status < 500) { unfinished.forget(); throw e; }
        if (!navigator.onLine) { tell("You are offline. The upload goes on when you are back."); await online(); misses = 0; continue; }
        if (++misses > 20) throw new Error("The connection was lost. Choose the same file again to continue.");
        tell("The connection dropped. Trying again."); await wait(Math.min(1000 * misses, 10000));
      }
    }
    try { await api(`api/uploads/${id}/finish`, { method: "POST" }); }
    catch (e) { if (e.status && e.status < 500) unfinished.forget(); throw e; }
    unfinished.forget();
    uploading = null; location.hash = "#/l/" + id;
  } catch (e) { uploading = null; home(e.message); }
  finally { uploading = null; removeEventListener("beforeunload", warn); }
}

function lecture(id) {
  let timer = 0, gone = false, misses = 0;
  leave(); view.replaceChildren(); $("#again").hidden = false;
  const stop = () => { gone = true; clearTimeout(timer); };
  leave = stop;
  const look = async () => {
    let l;
    try { l = await api("api/lectures/" + id); misses = 0; }
    catch (e) { if (gone) return; if (e.status === 404) return home(e.message); if (++misses > 20) return home("We cannot reach LectureDeck. Please check your internet."); timer = setTimeout(look, 3000); return; }
    if (gone) return;
    if (l.status === "ready") return ready(l);
    if (l.status === "failed") {
      page("failed"); $("#why").textContent = l.error;
      $("#retry").hidden = l.error.startsWith("We ");      // the file is the problem, so trying again changes nothing
      $("#retry").onclick = async () => { try { await api(`api/lectures/${id}/retry`, { method: "POST" }); lecture(id); } catch (e) { $("#why").textContent = e.message; } };
      return;
    }
    const done = l.parts ? l.part / l.parts : 0;
    const text = l.step === "write" && l.parts > 1 ? `${l.part} of ${l.parts} parts done. You can close this page and come back.` : "You can close this page and come back.";
    leave = () => {};      // progress() may open its page, and that must not stop this loop
    progress(l.kind, l.status === "queued" ? "" : l.step, done, text, l.title); leave = stop;
    timer = setTimeout(look, 1200);
  };
  look();
}

function ready(l) {
  page("ready");
  document.title = l.title + " · LectureDeck";
  const title = $("#title"), save = async () => {
    if (title.value.trim() === l.title) return;
    try { l.title = (await api("api/lectures/" + l.id, { method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ title: title.value }) })).title; } catch {}
    title.value = l.title; document.title = l.title + " · LectureDeck";
  };
  title.value = l.title; title.onblur = save; title.onkeydown = e => { if (e.key === "Enter") title.blur(); };
  $("#facts").textContent = l.kind === "audio" ? `${many(l.cards, "card")} from ${length(l.seconds)} of recording` : `${many(l.cards, "card")} from your notes`;
  $("#download").href = `api/lectures/${l.id}/deck`;
  $("#alltitle").textContent = `See all ${many(l.cards, "card")}`;
  $("#all").append(...l.deck.map(c => {
    const li = make("li"), q = make("p"); write(q, c.question, true); li.append(make("time", "", c.where), q);
    if (!c.cloze) { const a = make("p"); write(a, c.answer, true); li.append(a); } return li;
  }));
  leave = study($("#player"), l.deck, c => `api/lectures/${l.id}/clips/${c.clip}`, l.id);
}

function route() {
  if (uploading) return;
  const id = location.hash.match(/^#\/l\/([\w-]+)$/);
  id ? lecture(id[1]) : home();
  scrollTo(0, 0);
}
addEventListener("hashchange", route);
route();
