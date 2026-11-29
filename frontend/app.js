"use strict";
// Minimal test console. All business rules live on the server; this file only calls the API.
const $ = (id) => document.getElementById(id);
let session = null; // { token, userId, displayName, role }

try { session = JSON.parse(sessionStorage.getItem("lockin-session")); } catch (e) { session = null; }

function show(text, kind) {
  const el = $("message");
  el.textContent = text;
  el.className = kind || "";
  el.hidden = !text;
}

function fmt(iso) {
  return new Date(iso).toLocaleString([], { dateStyle: "medium", timeStyle: "short" });
}

async function api(method, path, body, extraHeaders) {
  const headers = { ...(extraHeaders || {}) };
  if (body !== undefined) headers["Content-Type"] = "application/json";
  if (session) headers["Authorization"] = "Bearer " + session.token;
  let res;
  try {
    res = await fetch(path, { method, headers, body: body === undefined ? undefined : JSON.stringify(body) });
  } catch (e) {
    throw new Error("Cannot reach the server. Is it running?");
  }
  if (res.status === 204) return null;
  let data = null;
  try { data = await res.json(); } catch (e) { /* non-JSON body */ }
  if (!res.ok) {
    const detail = data && (data.detail || data.title) ? (data.detail || data.title) : res.statusText;
    const err = new Error(detail + (data && data.code ? " (" + data.code + ")" : ""));
    err.status = res.status;
    if (res.status === 401 && session) { signOut(); show("Session expired. Please sign in again.", "error"); }
    throw err;
  }
  return data;
}

const run = (fn) => async (...args) => {
  try { await fn(...args); } catch (e) { show(e.message, "error"); }
};

function signOut() {
  session = null;
  sessionStorage.removeItem("lockin-session");
  render();
}

function el(tag, attrs, ...children) {
  const node = document.createElement(tag);
  Object.entries(attrs || {}).forEach(([k, v]) => {
    if (k === "class") node.className = v;
    else if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
    else node.setAttribute(k, v);
  });
  children.flat().forEach((c) => node.append(c));
  return node;
}

function itemRow(title, meta, ...actions) {
  return el("div", { class: "item" },
    el("div", {}, el("div", {}, title), el("div", { class: "meta" }, meta)),
    el("div", { class: "actions" }, ...actions));
}

function newKey() {
  return crypto.randomUUID ? crypto.randomUUID() : String(Date.now()) + Math.random().toString(16).slice(2);
}

async function loadBalance() {
  const c = await api("GET", "/users/me/credits");
  $("balance").textContent = c.credits + " credits" + (c.role === "tutor" ? " · " + c.hoursEarned.toFixed(2) + " h earned" : "");
}

async function loadSlots() {
  const course = $("filter-course").value.trim();
  const q = course ? "?courseCode=" + encodeURIComponent(course) : "";
  const slots = await api("GET", "/slots" + q);
  const box = $("slots");
  box.replaceChildren();
  if (!slots.length) box.append(el("div", { class: "empty" }, "No open slots match. Try clearing the filter."));
  slots.forEach((s) => {
    const actions = [];
    if (session.role === "student") {
      actions.push(el("button", { onclick: run(() => book(s)) }, "Book"));
    } else if (s.tutorId === session.userId) {
      actions.push(el("button", { class: "danger", onclick: run(() => removeSlot(s)) }, "Remove"));
    }
    box.append(itemRow(s.courseCode + " · " + fmt(s.startTime),
      s.location + " · " + s.tutorName + " · " + s.durationMinutes + " min", ...actions));
  });
}

// One row per slot and student: a live booking replaces older cancelled ones.
function onePerSlot(list) {
  const rows = new Map();
  list.forEach((a) => {
    const key = a.slotId + "|" + a.studentId;
    if (!rows.has(key) || a.status !== "cancelled") rows.set(key, a);
  });
  return [...rows.values()];
}

async function loadAppointments() {
  $("appointments-title").textContent = session.role === "tutor" ? "Bookings on my slots" : "My appointments";
  const list = onePerSlot(await api("GET", "/users/me/appointments"));
  const box = $("appointments");
  box.replaceChildren();
  if (!list.length) box.append(el("div", { class: "empty" }, "Nothing here yet."));
  list.forEach((a) => {
    const actions = [];
    if (a.status === "confirmed" && session.role === "student") {
      actions.push(el("button", { class: "danger", onclick: run(() => cancel(a)) }, "Cancel"));
    }
    if (a.status === "confirmed" && session.role === "tutor") {
      actions.push(el("button", { onclick: run(() => complete(a)) }, "Mark attended"));
    }
    const who = session.role === "tutor" ? "with " + a.studentName : "with " + a.tutorName;
    box.append(itemRow(a.course + " · " + fmt(a.startTime),
      a.status + " · " + who + " · " + a.location, ...actions));
  });
}

const REASON_LABEL = {
  allocation: "Credits allocated",
  hold: "Booked a session",
  refund: "Cancelled, credit refunded",
  release: "Session completed, credit earned",
};

async function loadHistory() {
  const rows = await api("GET", "/users/me/credits/history?limit=20");
  const box = $("history");
  box.replaceChildren();
  if (!rows.length) box.append(el("div", { class: "empty" }, "No credit movements yet."));
  rows.forEach((t) => {
    const sign = t.amount > 0 ? "+" + t.amount : String(t.amount);
    box.append(itemRow(
      (REASON_LABEL[t.reason] || t.reason) + " " + sign,
      fmt(t.createdAt) + " · balance " + t.balanceAfter + (t.appointmentId ? " · " + t.appointmentId : "")));
  });
}

async function refresh() {
  await Promise.all([loadBalance(), loadSlots(), loadAppointments(), loadHistory()]);
}

async function book(slot) {
  // Each click is a NEW logical request => a new Idempotency-Key.
  const blockCount = Number($("block-count").value);
  const r = await api("POST", "/slots/" + slot.id + "/appointments", { blockCount }, { "Idempotency-Key": newKey() });
  show("Booked " + slot.courseCode + (r.blockCount > 1 ? " (" + r.blockCount * 15 + " min, " + r.blockCount + " credits)" : "") + ".", "ok");
  await refresh();
}

async function cancel(a) {
  await api("DELETE", "/appointments/" + a.appointmentId);
  show("Appointment cancelled and credit refunded.", "ok");
  await refresh();
}

async function complete(a) {
  await api("POST", "/appointments/" + a.appointmentId + "/complete", undefined, { "Idempotency-Key": newKey() });
  show("Session marked as attended.", "ok");
  await refresh();
}

async function removeSlot(s) {
  await api("DELETE", "/slots/" + s.id);
  show("Slot removed.", "ok");
  await refresh();
}

function render() {
  const loggedIn = !!session;
  $("login-panel").hidden = loggedIn;
  $("app-panel").hidden = !loggedIn;
  if (!loggedIn) return;
  $("who").textContent = session.displayName;
  $("role").textContent = session.role;
  $("tutor-panel").hidden = session.role !== "tutor";
  $("block-label").hidden = session.role !== "student";
  run(refresh)();
}

$("login-form").addEventListener("submit", run(async (ev) => {
  ev.preventDefault();
  session = null;
  const t = await api("POST", "/auth/login", { username: $("username").value.trim(), password: $("password").value });
  session = { token: t.accessToken, userId: t.userId, displayName: t.displayName, role: t.role };
  sessionStorage.setItem("lockin-session", JSON.stringify(session));
  show("");
  render();
}));

$("logout").addEventListener("click", () => { show(""); signOut(); });
$("filter-form").addEventListener("submit", (ev) => { ev.preventDefault(); run(loadSlots)(); });

$("slot-form").addEventListener("submit", run(async (ev) => {
  ev.preventDefault();
  await api("POST", "/slots", {
    courseCode: $("course").value.trim(),
    location: $("location").value.trim(),
    startTime: new Date($("start").value).toISOString(),
  });
  show("Slot published.", "ok");
  $("slot-form").reset();
  await refresh();
}));

render();
