"use strict";
(() => {
const $ = id => document.getElementById(id);
const st = { home: null, cls: null, plan: null, parents: [], imp: null, batch: null, countdown: null, skip: true, kind: "grade", sel: 0, modal: null, wrong: {}, phoneNote: "" };
let drawing = false, pointerDown = false, polling = 0, saving = Promise.resolve(), noticeTimer;

// Build an element. Text always goes in as text, so names from a CSV can't act as code.
function h(tag, props, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(props || {})) {
    if (v === undefined || v === null) continue;
    if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else if (k in el && k !== "list") el[k] = v;
    else el.setAttribute(k, v);
  }
  el.append(...kids.flat(9).filter(k => k !== null && k !== undefined && k !== false && k !== ""));
  return el;
}
async function api(method, path, body) {
  let res, data;
  try {
    res = await fetch("/api" + path, { method, headers: { "X-Bulk-Message": "1", "Content-Type": "application/json" }, body: body ? JSON.stringify(body) : undefined });
    data = await res.json();
  } catch { throw new Error("The app isn't responding. Check that its window is still open."); }
  if (!res.ok) throw new Error(data.error || "Something went wrong.");
  return data;
}
const post = (path, body) => api("POST", path, body || {}), del = path => api("DELETE", path);
const pretty = p => p.replace(/^\+1(\d{3})(\d{3})(\d{4})$/, "($1) $2-$3");
const day = t => new Date(t * 1000).toLocaleDateString([], { month: "short", day: "numeric" });
const when = t => new Date(t * 1000).toLocaleString([], { dateStyle: "medium", timeStyle: "short" });
const plural = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;
const checked = () => st.cls.students.filter(s => s.checked && s.active).map(s => s.id);
function notice(text, ...buttons) {
  clearTimeout(noticeTimer);
  $(st.modal ? "notice" : "modalnotice").replaceChildren();
  $(st.modal ? "modalnotice" : "notice").replaceChildren(...(text ? [h("span", {}, text), ...buttons] : []));
  if (text && !buttons.length) noticeTimer = setTimeout(() => notice(""), 9000);
}

// Changes run one after another, then the page refreshes from what was really saved.
function run(fn, key) {
  const job = saving.then(async () => {
    try { await fn(); if (key) delete st.wrong[key]; await load(); draw(key ? [key] : []); return true; }
    catch (e) { if (key) st.wrong[key] = true; notice(e.message); draw(); return false; }
  });
  saving = job.catch(() => {});
  return job;
}
const btn = (label, fn, cls, more) => h("button", { type: "button", className: cls || "", onclick: fn, ...more }, label);
// First click asks, second click does it. No pop-up needed.
function sure(label, question, fn, cls, more) {
  const b = btn(label, () => { if (b.dataset.armed) return fn(); b.dataset.armed = "1"; b.textContent = question; setTimeout(() => { delete b.dataset.armed; b.textContent = label; }, 5000); }, cls, more);
  return b;
}
// A text box that remembers unsaved typing when the page refreshes. With save, it saves when you leave it.
function field(key, value, props, save) {
  const { area, ...rest } = props || {}, el = h(area ? "textarea" : "input", { ...rest, value, "data-key": key });
  el.dataset.was = value;
  if (st.wrong[key]) el.classList.add("wrong");
  if (save) {
    const go = () => { if (area && !drawing && el.value !== el.dataset.was && el.value.trimEnd() === el.dataset.was) { el.value = el.dataset.was; fit([el]); } // only blank lines were added
      if (!drawing && el.isConnected && el.value !== el.dataset.was && !el.dataset.busy) { el.dataset.busy = "1"; run(() => save(el.value), key); } };
    el.addEventListener("focusout", go);
    if (!area) el.addEventListener("keydown", e => { if (e.key === "Enter") { e.preventDefault(); go(); } if (e.key === "Escape") { el.value = el.dataset.was; delete st.wrong[key]; el.classList.remove("wrong"); } });
  }
  return el;
}
// Text areas are as tall as their text, up to the limit set in the stylesheet.
function fit(list) { list = [...list]; list.forEach(e => e.style.height = "auto"); const tall = list.map(e => e.scrollHeight + 2); list.forEach((e, i) => { e.style.height = `${tall[i]}px`; e.classList.toggle("more", tall[i] > 66); }); }
// Notes in the table show three lines until she clicks in. They close only after the mouse is released, so nothing moves mid-click.
addEventListener("focusin", e => { if (e.target.closest(".notes")) e.target.classList.add("open"); });
addEventListener("focusout", async e => {
  if (!e.target.closest(".notes")) return;
  while (pointerDown) await new Promise(r => setTimeout(r, 15));
  if (document.activeElement !== e.target) { e.target.classList.remove("open"); e.target.scrollTop = 0; }
});
addEventListener("input", e => { if (e.target.tagName === "TEXTAREA") { const top = e.target.scrollTop; fit([e.target]); e.target.scrollTop = top; } });
const val = key => document.querySelector(`[data-key="${key}"]`).value;

async function load() {
  st.home = await api("GET", "/home");
  const id = +(location.hash.match(/^#(\d+)$/) || [])[1], list = st.home.classes;
  const pick = list.find(c => c.id === id) || list[0];
  if (!pick) { st.cls = st.plan = null; return; }
  st.cls = await api("GET", `/classes/${pick.id}`);
  if (!st.cls.students.some(s => s.id === st.sel)) st.sel = (st.cls.students.find(s => s.active) || st.cls.students[0] || {}).id || 0;
  [st.plan, st.parents] = await Promise.all([post(`/classes/${pick.id}/plan`, { checked: checked(), skip_repeats: st.skip, kind: st.kind }), api("GET", "/parents")]);
  const running = st.cls.history.find(b => b.state === "running");
  if (running && !polling) watch(running.id);
}
async function draw(forget = []) {
  while (pointerDown) await new Promise(r => setTimeout(r, 15)); // don't swap a button out mid-click
  drawing = true;
  const typed = {}, focus = document.activeElement && document.activeElement.dataset.key, caret = focus && document.activeElement.selectionStart, inner = focus && document.activeElement.scrollTop;
  document.querySelectorAll("[data-key]").forEach(e => { if (e.value !== e.dataset.was && !forget.includes(e.dataset.key)) typed[e.dataset.key] = e.value; });
  const scroll = ["side", "main", "panel"].map(i => $(i).scrollTop), texts = document.querySelector(".texts")?.scrollTop;
  $("mode").textContent = st.home.settings.mode === "practice" ? "Practice mode: no real texts are sent" : "";
  $("parents").replaceChildren(...st.parents.map(p => h("option", { value: linkText(p) })));
  $("side").replaceChildren(...side()); $("main").replaceChildren(...[middle()].flat(9).filter(Boolean)); $("panel").replaceChildren(...[panel()].flat(9).filter(Boolean));
  drawModal();
  document.querySelectorAll("[data-key]").forEach(e => { if (e.dataset.key in typed) e.value = typed[e.dataset.key]; });
  fit(document.querySelectorAll("textarea"));
  ["side", "main", "panel"].forEach((i, n) => $(i).scrollTop = scroll[n]); if (texts) document.querySelector(".texts") && (document.querySelector(".texts").scrollTop = texts);
  const again = focus && document.querySelector(`[data-key="${CSS.escape(focus)}"]`);
  if (again) { again.focus({ preventScroll: true }); try { again.setSelectionRange(caret, caret); again.scrollTop = inner; } catch { /* not a text box */ } }
  drawing = false;
}
const linkText = p => `${p.name || "No name"}, ${p.phones ? p.phones.split(", ").map(pretty).join(", ") : "no number"} (parent of ${p.students})`;

function side() {
  const add = async () => { const name = val("newclass"); await run(async () => { const r = await post("/classes", { name }); st.imp = null; history.replaceState(null, "", `#${r.id}`); }, "newclass"); };
  return [...st.home.classes.map(c => h("button", { className: `cls ${st.cls && c.id === st.cls.id ? "on" : ""}`, onclick: () => { if (st.countdown) return notice("Cancel or finish sending first."); location.hash = c.id; } }, c.name,
    h("small", {}, plural(c.students, "student"), c.no_phone ? `, ${c.no_phone} without a number` : ""), c.undecided ? h("small", {}, h("span", { className: "tag" }, `${c.undecided} not in latest CSV`)) : null)),
  h("form", { className: "pad", onsubmit: e => { e.preventDefault(); add(); } }, field("newclass", "", { placeholder: "New class name", "aria-label": "New class name", maxLength: 80 }), h("button", { className: "go" }, "+ Add class"))];
}

function middle() {
  const c = st.cls;
  if (!c) return h("div", { className: "box" }, h("h2", {}, "Add your first class"), h("p", {}, "Type a class name on the left. Then upload its grade CSV, or type the students in yourself."));
  const active = c.students.filter(s => s.active), on = checked().length;
  const file = h("input", { type: "file", accept: ".csv,.txt,text/csv", onchange: () => { const f = file.files[0]; file.value = ""; if (f) startImport(f); } });
  const pick = () => file.click();
  const all = () => run(() => post(`/classes/${c.id}/checked`, { checked: on < active.length ? active.map(s => s.id) : [] }));
  return [h("div", { className: "bar" },
    h("div", { className: "row" }, field(`class${c.id}`, c.name, { className: "cell title", "aria-label": "Class name", maxLength: 80 }, name => post(`/classes/${c.id}`, { name })),
      h("label", { className: "cut" }, "List work below", field(`cut${c.id}`, c.low_cut, { inputMode: "decimal", "aria-label": "Class percent: list assignments below this" }, cutoff => post(`/classes/${c.id}/cutoff`, { cutoff })), "%"),
      active.length ? btn(on < active.length ? "Check everyone" : "Uncheck everyone", all) : null,
      btn(c.last_upload ? "Upload new CSV" : "Upload CSV", pick, "go"), file, sure("Delete class", "Really delete this class?", () => run(async () => { await del(`/classes/${c.id}`); st.imp = null; }), "x")),
    h("div", { className: "row" }, h("span", { className: "soft" }, `${on} of ${active.length} checked. `, c.last_upload ? `Grades from ${c.last_file}, ${when(c.last_upload)}.` : "No CSV uploaded yet."))),
    st.imp ? importBox(pick) : [missingBox(), addForm(c), c.students.length ? table(c) : h("p", { className: "pad soft" }, "No students yet. Upload a CSV or add them above.")]];
}
function addForm(c) {
  const keys = ["name", "grade", "parent", "phone"], hints = ["Student name", "Grade %", "Parent (optional)", "Phone (optional)"];
  return h("form", { className: "bar", onsubmit: async e => { e.preventDefault(); const body = Object.fromEntries(keys.map(k => [k, val("add" + k)]));
    const ok = await run(async () => { await post(`/classes/${c.id}/students`, body); document.querySelectorAll('[data-key^="add"]').forEach(x => x.value = ""); }); if (ok) document.querySelector('[data-key="addname"]').focus(); } },
  h("div", { className: "addrow" }, keys.map((k, i) => field("add" + k, "", { placeholder: hints[i], "aria-label": `New student: ${hints[i]}` })), h("button", {}, "+ Add student")));
}
function missingBox() {
  const list = st.cls.students.filter(s => s.undecided);
  if (!list.length) return null;
  const choose = (s, choice) => run(() => post(`/students/${s.id}/missing`, { choice }));
  return h("div", { className: "box warn" }, h("h2", {}, `${plural(list.length, "student")} not in the latest CSV. What should happen?`), h("p", {}, "They are unchecked and won't be texted until you choose."),
    list.map(s => h("div", { className: "row choice" }, h("b", { className: "grow" }, s.name), field(`miss${s.id}`, "", { placeholder: "New grade %", "aria-label": `New grade for ${s.name}` }, grade => post(`/students/${s.id}/grade`, { grade })),
      s.percent !== null ? btn(`Text old grade: ${s.percent}%${s.graded ? ` from ${day(s.graded)}` : ""}`, () => choose(s, "use old grade")) : null, btn("Keep, don't text", () => choose(s, "keep")), sure("Remove from class", "Really remove?", () => run(() => del(`/students/${s.id}`))))));
}

// The first click opens an empty line under the assignments. Once she has notes, clicks are left alone.
function startNote(el, s) {
  if (!s.low.length || s.notes || el.value !== el.dataset.was || el.selectionStart !== el.selectionEnd) return;
  el.value += "\n\n"; fit([el]);
  el.setSelectionRange(el.value.length, el.value.length); el.scrollTop = el.scrollHeight;
}
function choose(id) { if (st.sel !== id) { st.sel = id; draw(); } }
const reasonFor = s => (st.plan.skipped.find(x => x.id === s.id) || {}).reason;
function table(c) {
  return h("table", {}, h("thead", {}, h("tr", {}, ["Text", "Student", "Grade", "Notes", "Parents", "Phone numbers", "Status"].map(t => h("th", {}, t)))), h("tbody", {}, c.students.map(s => {
    const box = h("input", { type: "checkbox", checked: !!s.checked && !!s.active, disabled: !s.active, "aria-label": `Text the parents of ${s.name}`, onchange: () => { st.cls.students.find(x => x.id === s.id).checked = +box.checked; const ids = checked(); run(() => post(`/classes/${c.id}/checked`, { checked: ids })); } });
    const reason = reasonFor(s);
    return h("tr", { className: `${s.active ? "" : "off"} ${s.id === st.sel ? "sel" : ""}`, onclick: e => { if (!e.target.closest("button, input[type=checkbox]")) choose(s.id); } }, h("td", { className: "mid" }, box),
      h("td", { className: "name" }, h("button", { type: "button", className: "pick", title: "Show this student's text", "aria-pressed": String(s.id === st.sel), onclick: () => choose(s.id) }, s.name), s.is_new && s.active ? [" ", h("span", { className: "tag" }, "New")] : null),
      h("td", {}, h("div", { className: "grade" }, field(`grade${s.id}`, s.percent ?? "", { className: s.percent === null ? "add" : "cell", placeholder: "Grade", "aria-label": `Grade for ${s.name}`, inputMode: "decimal" }, grade => post(`/students/${s.id}/grade`, { grade })), s.percent === null ? "" : "%", s.letter ? h("b", {}, s.letter) : null), s.by_hand ? h("div", { className: "small soft" }, "typed in") : null),
      h("td", { className: "notes" }, field(`note${s.id}`, s.note_text, { area: true, rows: 1, className: s.note_text ? "cell" : "add", placeholder: "+ note", onclick: e => startNote(e.target, s), "aria-label": `Notes for ${s.name}` }, text => post(`/students/${s.id}/notes`, { text }))),
      h("td", {}, parentNames(s)), h("td", {}, phoneList(s)),
      h("td", { className: "mid" }, h("div", { className: reason ? "no" : "ok" }, reason ? reason[0].toUpperCase() + reason.slice(1) : "Ready"), s.edited ? h("div", { className: "small soft" }, "Text edited") : null, s.last_sent ? h("div", { className: "small soft" }, `Sent ${s.last_sent.grade}, ${day(s.last_sent.when)}`) : null, sure("Remove", "Really remove?", () => run(() => del(`/students/${s.id}`)), "x", { "aria-label": `Remove ${s.name} from class` })));
  })));
}
// Names and numbers are separate lists. Every number gets the text, whoever it belongs to.
function parentNames(s) {
  const add = v => { const old = st.parents.find(p => linkText(p) === v); return post(`/students/${s.id}/parents`, old ? { parent_id: old.id } : { name: v, phones: [] }); };
  return [s.parents.filter(p => p.name).map(p => h("div", {}, h("div", { className: "with" }, field(`pn${s.id}-${p.id}`, p.name, { className: "cell", "aria-label": `Parent name for ${s.name}` }, name => post(`/parents/${p.id}`, { name })),
      sure("✕", "Remove?", () => run(() => del(`/students/${s.id}/parents/${p.id}?keep_phones=1`)), "x", { "aria-label": `Remove ${p.name} from ${s.name}` })), p.links > 1 ? h("div", { className: "small soft" }, `Shared by ${p.links} student entries`) : null)),
    field(`ap${s.id}`, "", { className: "add", list: "parents", placeholder: "+ parent", "aria-label": `Add or link a parent for ${s.name}` }, add)];
}
function phoneList(s) {
  return [s.parents.flatMap(p => p.phones).map(f => h("div", { className: "with" }, field(`ph${s.id}-${f.id}`, pretty(f.phone), { className: "cell", type: "tel", "aria-label": `Phone number for ${s.name}` }, v => v.trim() ? post(`/phones/${f.id}`, { phone: v }) : dropPhone(f)), btn("✕", () => run(() => dropPhone(f)), "x", { "aria-label": `Delete ${pretty(f.phone)}` }))),
    field(`an${s.id}`, "", { className: "add", type: "tel", placeholder: "+ number", "aria-label": `Add a number for ${s.name}` }, phone => post(`/students/${s.id}/phones`, { phone }))];
}
async function dropPhone(f) {
  const others = await api("GET", `/phones/${f.id}/elsewhere`);
  if (!others.length) return del(`/phones/${f.id}`);
  const go = every => () => { notice(""); run(() => del(`/phones/${f.id}${every ? "?everywhere=1" : ""}`)); };
  notice(`${pretty(f.phone)} is also listed for ${others.join(", ")}. If this parent asked for no more texts, delete it everywhere.`, btn("Delete everywhere", go(true)), btn("Only here", go(false)), btn("Keep it", () => { notice(""); draw(); }));
}

const FIELDS = [["name", "Student"], ["grade", "Current score"], ["letter", "Current grade"]]; // everything else is found automatically
async function startImport(file) {
  try {
    const data = await new Promise((ok, no) => { const r = new FileReader(); r.onload = () => ok(r.result.split(",")[1] || ""); r.onerror = () => no(new Error("That file couldn't be read.")); r.readAsDataURL(file); });
    const imp = { data, filename: file.name, cid: st.cls.id };
    if (document.activeElement) document.activeElement.blur(); // save whatever she is still typing, so it is listed too
    await saving;
    imp.p = await post(`/classes/${imp.cid}/csv`, { data, filename: file.name });
    const p = imp.p;
    if (p.reused && !p.error && !p.wrong_file && !p.ask_sections && !p.warnings.length && !erases(p).length) return await saveImport(imp);
    st.imp = imp; notice(""); await draw(); $("main").scrollTop = 0;
  } catch (e) { notice(e.message); }
}
// What uploading would wipe, in her words. Empty means nothing she wrote is lost.
function erases({ clears: c }) {
  const who = (what, names) => names.length ? `${what} ${names.join(", ")}` : "";
  return [who("Notes you typed for", c.notes), who("Texts you edited for", c.edited), who("Grades you typed by hand for", c.grades), c.custom ? `Your custom message: "${c.custom.length > 80 ? c.custom.slice(0, 80) + "..." : c.custom}"` : ""].filter(Boolean);
}
const saveImport = ({ p, data, filename, cid }) => run(async () => {
  const r = await post(`/classes/${cid}/csv`, { data, filename, header_row: p.header_row, mapping: p.mapping, sections: p.sections.filter(s => s.chosen).map(s => s.name), commit: true, right_file: p.wrong_file });
  st.imp = null;
  notice(`${p.reused ? "Updated grades for" : "Saved"} ${plural(r.count, "student")}.` + (r.blocked ? ` ${plural(r.blocked, "phone number")} you deleted before stayed deleted.` : ""));
});
function importBox(pick) {
  const { p, data, filename, cid } = st.imp;
  const redo = async choice => { try { st.imp.p = await post(`/classes/${cid}/csv`, { data, filename, sections: p.sections.filter(s => s.chosen).map(s => s.name), ...choice }); } catch (e) { notice(e.message); } draw(); };
  const save = () => saveImport(st.imp);
  const cancel = () => { st.imp = null; draw(); };
  const selects = FIELDS.map(([f, label]) => { const sel = h("select", { onchange: () => { const m = { ...p.mapping }; if (sel.value === "") delete m[f]; else { m[f] = +sel.value; if (f === "name") { delete m.first; delete m.last; } } redo({ header_row: p.header_row, mapping: m }); } },
    h("option", { value: "" }, "Choose a column"), p.headers.map((t, i) => h("option", { value: i }, t || `Column ${i + 1}`))); sel.value = p.mapping[f] ?? ""; return h("label", {}, label, sel); });
  const erased = erases(p), again = p.reused && !p.error && !p.ask_sections; // same class, same columns: only ask about what matters
  const pickSections = names => redo({ header_row: p.header_row, mapping: p.mapping, sections: names });
  const sectionBox = p.ask_sections ? h("fieldset", {}, h("legend", {}, "Which sections are in this class?"), p.sections.map(s => { const b = h("input", { type: "checkbox", checked: s.chosen, onchange: () => pickSections(p.sections.filter(x => x === s ? b.checked : x.chosen).map(x => x.name)) }); return h("label", { className: "line" }, b, ` ${s.name} (${plural(s.count, "student")})`); }), btn("Use all sections", () => pickSections(p.sections.map(s => s.name)))) : null;
  return [p.wrong_file ? h("div", { className: "box warn" }, h("h2", {}, "Is this the right file for this class?"), h("p", {}, `Only ${p.matched} of the ${p.class_size} students in ${st.cls.name} are in ${filename}. Missing: ${p.missing.join(", ")}.`), h("div", { className: "row" }, btn("Yes, use this file", save), btn("Choose another file", pick), btn("Cancel", cancel))) : null,
    h("div", { className: "box" }, h("h2", {}, again ? `Upload ${filename}?` : `Check ${filename}`), sectionBox, erased.length ? h("div", { className: "no" }, h("b", {}, "This will erase:"), h("ul", {}, erased.map(e => h("li", {}, e))), h("p", { className: "soft" }, "Parents, phone numbers and history stay.")) : null, p.changed ? h("p", { className: "no" }, "This file's columns are different from last time. Please check them.") : null,
      again ? null : h("div", { className: "fields" }, selects), p.error ? h("p", { className: "bad", role: "alert" }, p.error) : null,
      p.warnings.length || p.missing.length && !p.wrong_file ? h("ul", { className: "no" }, p.warnings.map(w => h("li", {}, w)), p.missing.length && !p.wrong_file ? h("li", {}, `Not in this file: ${p.missing.join(", ")}. You can decide what to do after saving.`) : null) : null,
      p.wrong_file ? null : h("div", { className: "row" }, btn(again ? (erased.length ? "Erase and upload" : "Upload") : p.error ? "Save grades" : `Save ${plural(p.students.length, "student")}`, save, "go", { disabled: !!p.error }), btn("Cancel", cancel))),
    p.students.length && !again ? h("table", {}, h("thead", {}, h("tr", {}, ["Student", "Current grade", "Current score"].map(t => h("th", {}, t)))), h("tbody", {}, p.students.map(s => h("tr", {}, h("td", { className: "name" }, s.listed, " ", st.cls.students.length && !s.known ? h("span", { className: "tag" }, "New") : null), h("td", { className: "mid" }, s.letter || ""), h("td", { className: "mid" }, s.percent === null ? "None" : `${s.percent}%`))))) : null];
}

function groups(items) { const g = {}; items.forEach(i => (g[i.reason] ??= new Set()).add(i.name)); return h("ul", {}, Object.entries(g).map(([r, n]) => h("li", {}, `${[...n].join(", ")} (${r})`))); }
function outcome(b) {
  const by = (...s) => b.messages.filter(m => s.includes(m.status)), unsure = by("unknown");
  const missed = [...b.skipped, ...by("failed", "stopped").map(m => ({ name: m.student, reason: m.status === "failed" ? (m.error || "failed").replace(/\.$/, "") : "sending stopped first" }))];
  return [h("p", {}, h("b", {}, `${by("sent").length} of ${plural(b.messages.length, "text")} sent`), `${b.kind === "custom" ? ", custom message" : ""}${b.mode === "practice" ? " (practice)" : ""}, ${when(b.created)}`), b.note ? h("p", { className: "no" }, b.note) : null,
    unsure.length ? h("div", { className: "no" }, "Not sure these were sent. Check Messages on the phone before trying again:", h("ul", {}, unsure.map(m => h("li", {}, `${m.student}, ${pretty(m.phone)}`)))) : null,
    missed.length ? h("div", {}, "Not sent:", groups(missed)) : null];
}
function panel() {
  if (!st.cls) return null;
  const p = st.plan, n = p.messages.length, b = st.batch && st.batch.state === "running" ? st.batch : null;
  const skip = h("input", { type: "checkbox", checked: st.skip, onchange: () => { st.skip = skip.checked; run(async () => {}); } });
  const fix = s => field(`fix${s.id}`, "", { type: "tel", placeholder: "Add number", "aria-label": `Add a number for ${s.name}` }, phone => post(`/students/${s.id}/phones`, { phone }));
  const skipped = p.skipped.filter(x => x.reason !== "unchecked"), off = p.skipped.filter(x => x.reason === "unchecked");
  const what = p.kind === "custom" ? "custom message" : "grade text";
  let top;
  if (st.countdown) top = [h("div", { className: "big", role: "status" }, `Sending in ${st.countdown.left}`), h("p", {}, `${plural(n, what)} to ${st.cls.name} parents`), btn("Cancel", cancelSend, "send")];
  else if (b) { const done = b.messages.filter(m => !["queued", "sending"].includes(m.status)).length;
    top = [h("div", { className: "big", role: "status" }, `Sent ${done} of ${b.messages.length}`), h("progress", { max: b.messages.length, value: done }), h("p", { className: "soft" }, done === b.messages.length ? "Checking with the phone that they went out." : "Keep the phone nearby and connected."), btn("Stop sending", () => post("/stop").catch(e => notice(e.message)), "send")]; }
  else top = [h("div", { className: "big" }, n ? `${plural(n, what)} ready` : `No ${what}s ready`), p.kind === "custom" ? h("p", { className: "soft" }, st.cls.custom ? "Goes to every parent in this class, checked or not." : "Type your message in the Custom message bubble below.") : null, n && p.mode === "gateway" ? h("p", { className: "soft" }, `Takes about ${plural(Math.max(1, Math.round(n * (st.home.settings.delay + .5) / 60)), "minute")}`) : null, btn(n ? `Send ${plural(n, what)}` : "Send", () => startSend(p.digest), "go send", { disabled: !n || !!st.imp }),
    p.repeats ? h("p", {}, h("label", {}, skip, ` Skip ${plural(p.repeats, "text")} already sent, or possibly sent, in the last 24 hours`)) : null];
  const last = st.cls.history.find(x => x.state === "done"), lost = last ? last.messages.filter(m => m.status !== "sent").length : 0;
  return [h("div", { className: "card" }, top, lost ? h("p", { className: "no" }, `Last send: ${plural(lost, "text")} not confirmed as sent. See History.`) : null, h("p", {}, btn("History", () => openModal("history")))), exampleCard(),
    skipped.length || off.length ? h("div", { className: "card warn" }, h("h2", {}, "Won't be sent"), skipped.map(x => { const s = st.cls.students.find(y => y.id === x.id); return h("div", { className: "row choice" }, h("span", { className: "grow" }, h("b", {}, x.name), h("br"), x.reason), s && ["no parent", "no phone number"].includes(x.reason) ? h("span", {}, fix(s)) : null); }), off.length ? h("p", {}, h("b", {}, "Unchecked: "), off.map(x => x.name).join(", ")) : null) : null,];
}
// The two bubbles. The blue one is what the Send button sends.
function pickKind(kind) {
  if (st.kind === kind) return;
  if (st.countdown) return notice("Cancel or finish sending first.");
  st.kind = kind; run(async () => {});
}
function bubble(kind, title, sent, ...inside) {
  const on = st.kind === kind;
  return h("div", { className: `bubble ${on ? "on" : ""}`, onclick: () => pickKind(kind) },
    h("div", { className: "row" }, h("button", { type: "button", className: "choose grow", "aria-pressed": String(on) }, title), h("span", { className: "small" }, on ? "Selected to send" : "Click to select")), inside, sent ? h("div", { className: "small sent" }, sent) : null);
}
// Long texts are split by the phone network and joined again on the parent's phone. Only worth mentioning when it's a lot.
function size(text) {
  if (!text) return null;
  const plain = /^[\x00-\x7f]*$/.test(text), n = [...text].length, parts = n <= (plain ? 160 : 70) ? 1 : Math.ceil(n / (plain ? 153 : 67));
  return parts < 4 ? null : h("div", { className: "small" }, `Long message: counts as about ${parts} texts`);
}
function exampleCard() {
  const c = st.cls, s = c.students.find(x => x.id === st.sel), tag = c.settings.mode === "practice" ? " (practice)" : "";
  const sent = s && s.last_sent && (s.last_sent.same ? `✓ Sent ${when(s.last_sent.when)}${tag}` : s.last_sent.when > (c.last_upload || 0) ? `An earlier version was sent ${when(s.last_sent.when)}${tag}` : null);
  return h("div", { className: "card" }, h("h2", {}, "Example text"),
    s ? [h("p", { className: "soft" }, "Showing ", h("b", {}, s.name), ". Click another student to see theirs."),
      h("label", { className: "cut" }, "List work below", field(`scut${s.id}`, s.low_cut ?? "", { inputMode: "decimal", placeholder: c.low_cut, "aria-label": `Percent for ${s.name} only: list assignments below this` }, cutoff => post(`/students/${s.id}/cutoff`, { cutoff })), "% for this student"),
      s.low_cut !== null ? btn(`Use class percent (${c.low_cut}%)`, () => run(() => post(`/students/${s.id}/cutoff`, { cutoff: "" }), `scut${s.id}`)) : null] : null,
    bubble("grade", s ? `Grade text for ${s.name}` : "Grade text", sent,
      s && s.body ? [field(`text${s.id}`, s.body, { area: true, rows: 3, "aria-label": `Grade text for ${s.name}` }, text => post(`/students/${s.id}/text`, { text })), size(s.body)] : h("p", {}, s ? "This student has no grade yet." : "Add students to see an example."),
      s && s.edited ? h("div", {}, h("div", { className: "small" }, s.edited_from === s.auto ? "You edited this text. It's only for this student, until the next CSV." : "The grade or notes changed after you edited this text. Check that it's still right."), btn("Reset to automatic", () => run(() => post(`/students/${s.id}/text`, { text: "" }), `text${s.id}`))) : null),
    bubble("custom", "Custom message for the whole class", c.custom_sent ? `✓ Sent ${when(c.custom_sent.when)}${tag}` : null,
      field(`custom${c.id}`, c.custom, { area: true, rows: 3, placeholder: "Example: The science fair is in a week. Please get everything ready.", "aria-label": "Custom message for the whole class" }, text => post(`/classes/${c.id}/custom`, { text })), size(c.custom)));
}
function phoneCard() {
  const s = st.home.settings, mode = h("select", { "data-key": "setmode" }, h("option", { value: "practice" }, "Practice (pretend to send)"), h("option", { value: "gateway" }, "Real texts"));
  mode.value = s.mode; mode.dataset.was = s.mode;
  const look = fn => async () => { st.phoneNote = "Looking for the phone"; await draw(); try { const r = await fn(); st.phoneNote = "The phone answered."; await draw(); document.querySelector('[data-key="setaddress"]').value = r.address; } catch (e) { st.phoneNote = e.message; draw(); } };
  const keys = ["setmode", "setaddress", "setuser", "setpass", "setdelay"];
  const save = async e => { e.preventDefault(); const [m, address, username, password, delay] = keys.map(val);
    await run(async () => { await post("/settings", { mode: m, address, username, password, delay }); keys.forEach(k => { const x = document.querySelector(`[data-key="${k}"]`); x.dataset.was = x.value; }); st.phoneNote = "Saved."; }); };
  return h("form", { onsubmit: save }, h("h2", {}, "Phone connection"), h("div", { className: "fields" }, h("label", {}, "Mode", mode), h("label", {}, "Phone address", field("setaddress", s.address, { placeholder: "192.168.1.20:8080" })), h("label", {}, "Username", field("setuser", s.username, { autocomplete: "off" })), h("label", {}, "Password", field("setpass", "", { type: "password", autocomplete: "new-password", placeholder: s.has_password ? "Saved" : "" })), h("label", {}, "Seconds between texts", field("setdelay", String(s.delay), { inputMode: "decimal" }))),
    h("p", { className: "small", role: "status" }, st.phoneNote), h("div", { className: "row" }, h("button", {}, "Save"), btn("Find my phone", look(() => post("/settings/find"))), btn("Test", look(() => post("/settings/test", { address: val("setaddress") })))),
    h("p", { className: "small soft" }, "Connect this computer to the phone's hotspot. Shared Wi-Fi may block the connection or let others see it."));
}

// One click sends. The short countdown is only a chance to cancel.
async function startSend(seen) { // seen: the exact list that was on screen when she clicked
  if (st.countdown) return;
  await saving;
  if (st.countdown || polling) return;
  if (st.plan.digest !== seen) return notice("The list just changed. Check it, then click Send again.");
  const job = st.countdown = { left: 5, cid: st.cls.id, body: { checked: checked(), skip_repeats: st.skip, kind: st.kind, digest: seen } };
  while (job.left) { draw(); await new Promise(r => setTimeout(r, 1000)); if (st.countdown !== job) return; job.left--; }
  st.countdown = null;
  await run(async () => { const r = await post(`/classes/${job.cid}/send`, job.body); watch(r.batch); });
}
function cancelSend() { st.countdown = null; notice("Cancelled. Nothing was sent."); draw(); }
async function watch(id) {
  if (polling) return;
  polling = id;
  for (;;) {
    try {
      st.batch = await api("GET", `/batches/${id}`);
      if (st.batch.state === "done") break;
      draw();
    } catch (e) { notice(e.message); }
    await new Promise(r => setTimeout(r, 700));
  }
  polling = 0;
  const sent = st.batch.messages.filter(m => m.status === "sent").length;
  await run(async () => {});
  notice(`Finished: ${sent} of ${plural(st.batch.messages.length, "text")} sent. Details are under History.`);
}

// Looks are remembered by this browser. The first choice is the default.
const PREFS = { look: [["blue", "Light"], ["dark", "Dark"]], size: [["normal", "Normal"], ["large", "Large"]] };
function prefer(key, choice) {
  if (choice) try { localStorage.setItem(key, choice); } catch { /* it just won't be remembered */ }
  let now = choice; try { now = now || localStorage.getItem(key); } catch { /* same */ }
  document.documentElement.dataset[key] = PREFS[key].some(([k]) => k === now) ? now : PREFS[key][0][0];
}
const prefButtons = (key, title) => h("div", { className: "row" }, h("span", { className: "label" }, title), PREFS[key].map(([k, t]) => btn(t, () => { prefer(key, k); draw(); }, "", { "aria-pressed": String(document.documentElement.dataset[key] === k) })));

function openModal(name) { notice(""); st.modal = name; if (name === "settings") st.phoneNote = ""; draw(); }
function drawModal() {
  if (!st.modal) return;
  const done = st.cls ? st.cls.history.filter(b => b.state === "done") : [], title = st.modal === "settings" ? "Settings" : `History for ${st.cls.name}`;
  $("modalbody").replaceChildren(h("div", { className: "row head" }, h("h2", { id: "modaltitle", className: "grow" }, title), btn("Close", () => $("modal").close())),
    ...(st.modal === "settings" ? [
      h("section", {}, prefButtons("look", "Style"), prefButtons("size", "Text size")),
      h("section", {}, phoneCard()),
      h("section", {}, h("h2", {}, "Back up"), h("p", { className: "small soft" }, "Saves all classes, parents, phone numbers and history to a file. Keep it private."), h("a", { className: "button", href: "/api/backup", download: "" }, "Save a backup"))]
    : done.length ? done.map(b => h("section", {}, outcome(b))) : [h("p", { className: "soft" }, "Nothing sent for this class yet.")]));
  if (!$("modal").open) $("modal").showModal();
}
addEventListener("pointerdown", () => pointerDown = true, true);
for (const e of ["pointerup", "pointercancel", "blur"]) addEventListener(e, ev => { if (e !== "blur" || ev.target === window) setTimeout(() => pointerDown = false); }, true);
addEventListener("hashchange", () => { st.imp = null; st.wrong = {}; run(async () => {}); });
$("gear").onclick = () => openModal("settings");
$("modal").addEventListener("close", () => { st.modal = null; $("modalnotice").replaceChildren(); $("modalbody").replaceChildren(); });
$("modal").addEventListener("click", e => { if (e.target === $("modal")) $("modal").close(); });
prefer("look"); prefer("size"); run(async () => {});
})();
