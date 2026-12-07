"use strict";
// VaultOS Web front end. Every request that changes something sends X-VaultOS: 1.

const $ = (sel) => document.querySelector(sel);
const $$ = (sel) => document.querySelectorAll(sel);
let options = null;
let me = { user: null, role: null };
let version = "";
let containers = [];      // Last list from the server
let fetchedAt = 0;        // When it was fetched (ms), for local countdowns
let currentView = null;

const VIEWS = {
  containers: { title: "Containers", subtitle: "Desktop containers on this Docker host." },
  store: { title: "App Store", subtitle: "Download desktops and apps ahead of time and keep them up to date." },
  docker: { title: "Docker", subtitle: "Docker status and the VaultOS images on this host." },
  users: { title: "Users", subtitle: "Who can log in, and what they can do.", admin: true },
  sessions: { title: "Sessions", subtitle: "Users logged in now.", admin: true },
  history: { title: "History", subtitle: "Logins, desktop opens and every action.", admin: true },
  account: { title: "Account", subtitle: "Your own password." },
};
const EXPIRING_SOON = 3600; // Seconds: highlight and count as "expiring"

const can = {
  manage: () => me.role === "admin" || me.role === "operator",
  admin: () => me.role === "admin",
};

// ---------- helpers ----------

async function api(method, path, body) {
  const init = { method, headers: { "X-VaultOS": "1" }, credentials: "same-origin" };
  if (body !== undefined) {
    init.headers["Content-Type"] = "application/json";
    init.body = JSON.stringify(body);
  }
  const res = await fetch(path, init);
  const data = await res.json().catch(() => ({}));
  if (res.status === 401 && path !== "/api/login") showLogin();
  if (!res.ok) throw new Error(data.error || `Request failed (${res.status})`);
  return data;
}

function el(tag, cls, text) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text !== undefined && text !== null) e.textContent = text;
  return e;
}

function icon(name) {
  return el("i", `bi bi-${name}`);
}

function toast(text, isError) {
  const t = el("div", `toast align-items-center ${isError ? "toast-error" : "toast-ok"}`);
  t.setAttribute("role", isError ? "alert" : "status");
  const row = el("div", "d-flex");
  const body = el("div", "toast-body");
  const i = icon(isError ? "exclamation-circle" : "check-circle");
  i.classList.add("toast-icon");
  body.append(i, el("span", "", text));
  const close = el("button", "btn-close me-2 m-auto");
  close.type = "button";
  close.setAttribute("data-bs-dismiss", "toast");
  close.setAttribute("aria-label", "Close");
  row.append(body, close);
  t.appendChild(row);
  $("#toasts").appendChild(t);
  const instance = bootstrap.Toast.getOrCreateInstance(t, { delay: isError ? 8000 : 4000 });
  t.addEventListener("hidden.bs.toast", () => t.remove());
  instance.show();
}

function fail(e) {
  toast(e.message || String(e), true);
}

function confirmDialog(title, text, okLabel) {
  return new Promise((resolve) => {
    const modal = $("#confirm-modal");
    $("#confirm-title").textContent = title;
    $("#confirm-text").textContent = text;
    const ok = $("#confirm-ok");
    ok.textContent = okLabel;
    let answer = false;
    const onOk = () => { answer = true; bootstrap.Modal.getInstance(modal).hide(); };
    ok.addEventListener("click", onOk, { once: true });
    modal.addEventListener("hidden.bs.modal", () => {
      ok.removeEventListener("click", onOk);
      resolve(answer);
    }, { once: true });
    bootstrap.Modal.getOrCreateInstance(modal).show();
  });
}

function emptyRow(body, cols, iconName, text) {
  const tr = el("tr", "empty-row");
  const td = el("td");
  td.colSpan = cols;
  td.append(icon(iconName), el("span", "", text));
  tr.appendChild(td);
  body.appendChild(tr);
}

function iconButton(iconName, title, cls, handler) {
  const b = el("button", `btn-icon ${cls || ""}`);
  b.type = "button";
  b.title = title;
  b.setAttribute("aria-label", title);
  b.appendChild(icon(iconName));
  b.addEventListener("click", handler);
  return b;
}

// "More" button with a dropdown of actions (Bootstrap dropdown)
function moreMenu() {
  const root = el("div", "dropdown");
  const toggle = iconButton("three-dots-vertical", "More actions", "", () => {});
  toggle.dataset.bsToggle = "dropdown";
  // Fixed positioning so the menu is not clipped by the scrolling table
  toggle.dataset.bsPopperConfig = JSON.stringify({ strategy: "fixed" });
  toggle.setAttribute("aria-expanded", "false");
  const list = el("ul", "dropdown-menu dropdown-menu-end");
  root.append(toggle, list);
  return {
    root,
    toggle,
    add(iconName, text, cls, handler) {
      const item = el("button", `dropdown-item ${cls}`);
      item.type = "button";
      item.append(icon(iconName), " ", text);
      item.addEventListener("click", handler);
      const li = el("li");
      li.appendChild(item);
      list.appendChild(li);
    },
    divider() {
      const li = el("li");
      li.appendChild(el("hr", "dropdown-divider"));
      list.appendChild(li);
    },
  };
}

function textButton(text, cls, handler) {
  const b = el("button", `btn-text ${cls || ""}`, text);
  b.type = "button";
  b.addEventListener("click", handler);
  return b;
}

async function busy(button, work) {
  button.disabled = true;
  try {
    await work();
  } catch (e) {
    fail(e);
  } finally {
    button.disabled = false;
  }
}

function formatTime(seconds) {
  return new Date(seconds * 1000).toLocaleString();
}

function formatRemaining(seconds) {
  if (seconds <= 0) return "Expired";
  const d = Math.floor(seconds / 86400), h = Math.floor(seconds % 86400 / 3600);
  const m = Math.floor(seconds % 3600 / 60), s = seconds % 60;
  const hms = [h, m, s].map((n) => String(n).padStart(2, "0")).join(":");
  return d ? `${d}d ${hms}` : hms;
}

function label(value) {
  if (!value || value === "N/A") return "N/A";
  return value.length <= 3 ? value.toUpperCase() : value[0].toUpperCase() + value.slice(1);
}

const OS_NAMES = { kali: "Kali Linux" };

function osLabel(value) {
  return (options && options.os_labels && options.os_labels[value]) || OS_NAMES[value] || label(value);
}

// App groups (browser, developer, ...) hold single-app images; the "desktop" is the app
function isApp(os) {
  return Boolean(options && options.apps && options.apps.includes(os));
}

function desktopLabel(os, desktop) {
  const known = options && options.os[os] && options.os[os].find((d) => d.value === desktop);
  return known ? known.label : label(desktop);
}

function formatBytes(n) {
  let value = Number(n) || 0;
  for (const unit of ["B", "KB", "MB", "GB", "TB"]) {
    if (value < 1024 || unit === "TB") return unit === "B" ? `${value} B` : `${value.toFixed(1)} ${unit}`;
    value /= 1024;
  }
  return "";
}

function roleBadge(role) {
  return el("span", `role-badge role-${role}`, role);
}

// ---------- screens ----------

function showLogin() {
  me = { user: null, role: null };
  $("#app-view").classList.add("d-none");
  $("#login-view").classList.remove("d-none");
  $$(".modal.show").forEach((m) => bootstrap.Modal.getInstance(m)?.hide());
  $("#login-password").focus();
}

async function showApp(session) {
  me = { user: session.user, role: session.role };
  $("#login-view").classList.add("d-none");
  $("#app-view").classList.remove("d-none");
  const initial = (me.user || "?")[0];
  $("#profile-avatar").textContent = initial;
  $("#topbar-avatar").textContent = initial;
  $("#profile-name").textContent = me.user;
  $("#profile-role").textContent = me.role;
  $("#topbar-name").textContent = me.user;
  $$(".admin-only").forEach((e) => e.classList.toggle("d-none", !can.admin()));
  $$(".manage-only").forEach((e) => e.classList.toggle("d-none", !can.manage()));
  if (!options) {
    options = await api("GET", "/api/options");
    fillOs();
    $$(".role-select").forEach((sel) =>
      sel.replaceChildren(...options.roles.map((r) => new Option(r, r, r === "viewer", r === "viewer"))));
  }
  await route();
}

async function route() {
  let view = location.hash.slice(1);
  if (!VIEWS[view] || (VIEWS[view].admin && !can.admin())) view = "containers";
  currentView = view;
  $$(".view").forEach((v) => v.classList.add("d-none"));
  $(`#${view}-view`).classList.remove("d-none");
  $$(".sidebar-link").forEach((a) => a.classList.toggle("active", a.dataset.view === view));
  $$(".view-action").forEach((b) => b.classList.toggle("d-none", b.dataset.for !== view || !can.manage()));
  $("#page-title").textContent = VIEWS[view].title;
  $("#page-subtitle").textContent = VIEWS[view].subtitle;
  $("#refresh").classList.toggle("d-none", view === "account");
  $("#sidebar").classList.remove("open");
  await reload();
}

async function reload() {
  const loaders = {
    containers: loadContainers, store: loadStore, docker: loadDocker, users: loadUsers, sessions: loadSessions, history: loadHistory,
  };
  if (loaders[currentView]) await loaders[currentView]().catch(fail);
}

// ---------- containers ----------

let usageStarted = false;

async function loadContainers() {
  containers = await api("GET", "/api/containers");
  fetchedAt = Date.now();
  renderContainers();
  if (!usageStarted) {
    usageStarted = true;
    loadUsage().catch(() => {});
  }
}

let usage = {};

function usageCell(td, text, pct) {
  const bar = el("div", "usage-bar");
  const fill = el("div", "usage-fill");
  fill.style.width = `${Math.min(100, pct)}%`;
  fill.classList.toggle("usage-high", pct >= 80);
  bar.appendChild(fill);
  td.replaceChildren(el("div", "", text), bar);
}

function fillUsage(cpuTd, memTd, c) {
  const u = c.status === "running" ? usage[c.id] : null;
  if (!u) {
    cpuTd.replaceChildren(el("span", "text-muted-green", "-"));
    memTd.replaceChildren(el("span", "text-muted-green", "-"));
    return;
  }
  usageCell(cpuTd, `${u.cpu.toFixed(1)}%`, u.cpu);
  const memText = u.mem_limit ? `${formatBytes(u.mem_used)} / ${formatBytes(u.mem_limit)}` : formatBytes(u.mem_used);
  usageCell(memTd, memText, u.mem_limit ? (u.mem_used / u.mem_limit) * 100 : 0);
}

async function loadUsage() {
  usage = await api("GET", "/api/stats");
  document.querySelectorAll("#rows td.stat-cpu").forEach((cpuTd) => {
    const c = containers.find((x) => x.id === cpuTd.dataset.id);
    const memTd = cpuTd.parentElement.querySelector("td.stat-mem");
    if (c && memTd) fillUsage(cpuTd, memTd, c);
  });
}

function remaining(c) {
  if (c.expires_in === null || c.expires_in === undefined) return null;
  return Math.max(0, c.expires_in - Math.floor((Date.now() - fetchedAt) / 1000));
}

function renderStats() {
  const running = containers.filter((c) => c.status === "running").length;
  $("#stat-total").textContent = containers.length;
  $("#stat-running").textContent = running;
  $("#stat-stopped").textContent = containers.length - running;
  $("#stat-expiring").textContent = containers.filter((c) => {
    const r = remaining(c);
    return r !== null && r < EXPIRING_SOON;
  }).length;
}

function matches(c) {
  const status = $("#status-filter .active").dataset.status;
  if (status === "running" && c.status !== "running") return false;
  if (status === "stopped" && c.status === "running") return false;
  const q = $("#container-search").value.trim().toLowerCase();
  if (!q) return true;
  return [c.name, c.short_id, c.os, c.desktop, String(c.port || "")].some((v) => (v || "").toLowerCase().includes(q));
}

function renderContainers() {
  renderStats();
  const body = $("#rows");
  body.replaceChildren();
  const list = containers.filter(matches);
  if (!list.length) {
    const none = !containers.length;
    emptyRow(body, 8, none ? "display" : "search",
      none ? (can.manage() ? "No containers yet. Click Create to make one." : "No containers yet.")
        : "No container matches the search.");
    return;
  }
  for (const c of list) {
    const tr = el("tr");

    const name = el("td");
    const main = el("div", "cell-main", c.base_name || c.name);
    if (c.hardened) {
      const t = el("span", "tag tag-hardened");
      t.append(icon("shield-lock"), "hardened");
      main.appendChild(t);
    }
    if (c.gpu) {
      const t = el("span", "tag tag-gpu");
      t.append(icon("gpu-card"), "gpu");
      main.appendChild(t);
    }
    name.append(main, el("div", "cell-sub", c.short_id));

    const status = el("td");
    status.appendChild(el("span", `pill pill-${c.status}`, c.status));

    const os = el("td");
    os.append(el("div", "fw-semibold", osLabel(c.os)), el("div", "cell-sub cell-sub-plain", desktopLabel(c.os, c.desktop)));

    const port = el("td");
    if (c.port) {
      port.appendChild(el("span", "mono fw-semibold", c.port));
      if (c.network === "host") port.appendChild(el("span", "tag", "host"));
    } else {
      port.appendChild(el("span", "text-muted-green", "N/A"));
    }

    const cpu = el("td", "stat-cpu mono");
    const mem = el("td", "stat-mem mono");
    cpu.dataset.id = mem.dataset.id = c.id;
    fillUsage(cpu, mem, c);

    const expires = el("td", "expires mono");
    expires.dataset.id = c.id;
    fillExpires(expires, c);

    const actionsTd = el("td");
    const actions = el("div", "actions");
    if (c.status === "running" && c.port) {
      actions.appendChild(iconButton("box-arrow-up-right", "Open desktop", "icon-open", () => openDesktop(c)));
    }
    if (can.manage()) {
      if (c.status === "running") {
        actions.appendChild(iconButton("stop-fill", "Stop", "icon-stop", (e) => busy(e.currentTarget, async () => {
          await api("POST", `/api/containers/${c.id}/stop`);
          toast(`Stopped ${c.base_name || c.name}.`);
          await loadContainers();
        })));
      } else {
        actions.appendChild(iconButton("play-fill", "Start", "icon-start", (e) => busy(e.currentTarget, async () => {
          await api("POST", `/api/containers/${c.id}/start`);
          toast(`Started ${c.base_name || c.name}.`);
          await loadContainers();
        })));
      }
      const menu = moreMenu();
      actions.appendChild(menu.root);
      if (c.status === "running") {
        menu.add("terminal", "Shell", "", () => openShell(c, false));
        if (can.admin()) menu.add("terminal-fill", "Root shell", "", () => openShell(c, true));
      }
      menu.add("file-earmark-text", "Logs", "", () => showLogs(c));
      menu.add("clock-history", "Change expiry", "", () => showExpiry(c));
      menu.divider();
      menu.add("trash3", "Delete", "text-danger", async () => {
        if (!await confirmDialog(`Delete ${c.base_name || c.name}?`, "The container is removed. This cannot be undone.", "Delete")) return;
        await busy(menu.toggle, async () => {
          await api("DELETE", `/api/containers/${c.id}`);
          toast(`Deleted ${c.base_name || c.name}.`);
          await loadContainers();
        });
      });
    }
    actionsTd.appendChild(actions);

    tr.append(name, status, os, port, cpu, mem, expires, actionsTd);
    body.appendChild(tr);
  }
}

// ---------- shell ----------

// The terminal is its own page (/shell) in a frame: closing the dialog unloads it, which ends the shell
function openShell(c, root) {
  $("#shell-title").textContent = `Shell: ${c.base_name || c.name} as ${root ? "root" : "desktop user"}`;
  $("#shell-frame").src = `/shell?id=${encodeURIComponent(c.id)}&root=${root ? 1 : 0}`;
  bootstrap.Modal.getOrCreateInstance($("#shell-modal")).show();
}

const LOG_MAX_LINES = 5000;
const LOG_POLL_MS = 2000;
const logs = { container: null, last: null, timer: null, lines: 0, busy: false };

function showLogs(c) {
  stopLogs();
  logs.container = c;
  logs.last = null;
  logs.lines = 0;
  $("#logs-title").textContent = `Logs: ${c.base_name || c.name}`;
  $("#logs-view").textContent = "";
  $("#logs-status").textContent = "Loading...";
  $("#logs-follow").checked = true;
  bootstrap.Modal.getOrCreateInstance($("#logs-modal")).show();
  pollLogs();
}

function stopLogs() {
  clearTimeout(logs.timer);
  logs.timer = null;
  logs.container = null;
}

function appendLogLines(lines) {
  if (!lines.length) return;
  const view = $("#logs-view");
  const atBottom = view.parentElement.scrollHeight - view.parentElement.scrollTop - view.parentElement.clientHeight < 40;
  view.appendChild(document.createTextNode(lines.join("\n") + "\n"));
  logs.lines += lines.length;
  if (logs.lines > LOG_MAX_LINES) {
    // Keep the newest lines only
    const all = view.textContent.split("\n");
    view.textContent = all.slice(all.length - LOG_MAX_LINES - 1).join("\n");
    logs.lines = LOG_MAX_LINES;
  }
  if ($("#logs-follow").checked || atBottom) view.parentElement.scrollTop = view.parentElement.scrollHeight;
}

async function pollLogs() {
  const c = logs.container;
  if (!c || logs.busy) return;
  logs.busy = true;
  try {
    const q = logs.last === null ? "" : `&since=${logs.last}`;
    const r = await api("GET", `/api/containers/${c.id}/logs?tail=500${q}`);
    if (logs.container !== c) return;
    appendLogLines(r.lines);
    if (r.last !== null) logs.last = r.last;
    $("#logs-status").textContent = logs.lines ? `${logs.lines} lines` : "No log lines yet.";
  } catch (err) {
    if (logs.container === c) $("#logs-status").textContent = err.message;
  } finally {
    logs.busy = false;
    if (logs.container === c && $("#logs-follow").checked) logs.timer = setTimeout(pollLogs, LOG_POLL_MS);
  }
}

let expiryContainer = null;

function showExpiry(c) {
  expiryContainer = c;
  const r = remaining(c);
  $("#expiry-title").textContent = `Expiry for ${c.base_name || c.name}`;
  $("#expiry-current").textContent = r === null ? "Never" : formatRemaining(r);
  $("#expiry-form").reset();
  bootstrap.Modal.getOrCreateInstance($("#expiry-modal")).show();
}

async function saveExpiry(body) {
  const c = expiryContainer;
  const name = c.base_name || c.name;
  try {
    const r = await api("POST", `/api/containers/${c.id}/expiry`, body);
    bootstrap.Modal.getInstance($("#expiry-modal")).hide();
    toast(r.expires_in === null ? `${name} never expires.` : `${name} expires in ${formatRemaining(r.expires_in)}.`);
    await loadContainers();
  } catch (err) {
    fail(err);
  }
}

function fillExpires(td, c) {
  const r = remaining(c);
  td.classList.toggle("expires-soon", r !== null && r < EXPIRING_SOON);
  if (r === null) {
    td.replaceChildren(el("span", "text-muted-green", "Never"));
  } else {
    td.replaceChildren(icon("hourglass-split"), " ", formatRemaining(r));
  }
}

function tickCountdowns() {
  if (currentView !== "containers" || $("#app-view").classList.contains("d-none")) return;
  const byId = new Map(containers.map((c) => [c.id, c]));
  $$("#rows td.expires").forEach((td) => {
    const c = byId.get(td.dataset.id);
    if (c && c.expires_in !== null && c.expires_in !== undefined) fillExpires(td, c);
  });
  renderStats();
}

async function openDesktop(c) {
  // Open the tab now (browsers block pop-ups opened after an await), then point it at the desktop
  const tab = window.open("about:blank", "_blank");
  try {
    const res = await api("POST", `/api/containers/${c.id}/open`);
    const url = `https://${location.hostname}:${res.port}/`;
    if (tab) {
      tab.opener = null;
      tab.location.href = url;
    } else {
      toast(`Pop-up blocked. Open ${url}`, true);
    }
  } catch (e) {
    if (tab) tab.close();
    fail(e);
  }
}

// ---------- app store ----------

const store = { entries: [], jobs: [], checked: null, tab: "downloaded", polling: null, autoChecked: false };

function jobFor(image) {
  return store.jobs.find((j) => j.image === image && (j.state === "queued" || j.state === "running"));
}

async function loadStore() {
  const error = $("#store-error");
  try {
    const data = await api("GET", "/api/store");
    Object.assign(store, { entries: data.entries, jobs: data.jobs, checked: data.checked });
    error.classList.add("d-none");
  } catch (e) {
    error.textContent = e.message;
    error.classList.remove("d-none");
    store.entries = [];
  }
  renderStore();
  if (store.jobs.some((j) => j.state === "queued" || j.state === "running")) startPolling();
  // The first visit checks for updates once (it asks the registry, so not on every load)
  if (!store.autoChecked && store.checked === null && store.entries.some((e) => e.downloaded)) {
    store.autoChecked = true;
    checkUpdates(false);
  }
}

function storeLists() {
  const downloaded = store.entries.filter((e) => e.downloaded);
  return {
    downloaded,
    available: store.entries.filter((e) => !e.downloaded),
    updates: downloaded.filter((e) => e.update === true),
  };
}

function renderStore() {
  const lists = storeLists();
  for (const k of Object.keys(lists)) $(`#count-${k}`).textContent = lists[k].length;
  $$(".store-tab").forEach((t) => t.classList.toggle("active", t.dataset.tab === store.tab));
  $("#store-update-all").classList.toggle("d-none", !can.manage() || store.tab !== "updates" || !lists.updates.length);
  $("#store-checked").textContent = store.checked
    ? `Checked ${new Date(store.checked * 1000).toLocaleTimeString()}` : "";
  const cards = $("#store-cards");
  cards.replaceChildren();
  const list = lists[store.tab];
  if (!list.length) {
    const col = el("div", "col-12");
    const box = el("div", "store-empty");
    const text = {
      downloaded: "No desktops downloaded yet. See Available.",
      available: "Every desktop is downloaded.",
      updates: store.checked ? "Every downloaded desktop is up to date." : "Click Check for updates.",
    }[store.tab];
    box.append(icon(store.tab === "updates" ? "check2-circle" : "bag"), el("span", "", text));
    col.appendChild(box);
    cards.appendChild(col);
    return;
  }
  for (const e of list) cards.appendChild(appCard(e));
}

function appCard(e) {
  const col = el("div", "col-md-6 col-xxl-4");
  const card = el("div", "app-card");
  card.dataset.image = e.image;

  const head = el("div", "app-head");
  const known = ["alpine", "arch", "debian", "fedora", "ubuntu", "kali"].includes(e.os) || isApp(e.os);
  const title = isApp(e.os) ? desktopLabel(e.os, e.desktop) : osLabel(e.os);
  head.appendChild(el("div", `app-logo os-${known ? e.os : "other"}`, title.slice(0, 2)));
  const names = el("div");
  names.append(el("div", "app-title", title),
    el("div", "app-desktop", isApp(e.os) ? `${osLabel(e.os)} app` : desktopLabel(e.os, e.desktop)));
  head.appendChild(names);

  const meta = el("div", "app-meta");
  if (e.downloaded) {
    meta.appendChild(el("span", "pill pill-downloaded", `Downloaded · ${formatBytes(e.size)}`));
    if (e.in_use) meta.appendChild(el("span", "pill pill-running", "In use"));
    if (e.update === true) meta.appendChild(el("span", "pill pill-update", "Update available"));
    if (e.update === false) meta.appendChild(el("span", "pill pill-uptodate", "Up to date"));
  } else {
    meta.appendChild(el("span", "pill pill-unused", "Not downloaded"));
  }

  card.append(head, el("div", "app-image", e.image), meta);
  const job = jobFor(e.image);
  if (job) card.appendChild(progressBlock(job));

  if (can.manage() && !job) {
    const actions = el("div", "app-actions");
    if (!e.downloaded) {
      actions.appendChild(actionBtn("cloud-arrow-down", "Download", "btn-brand", () => pullImages([e.image])));
    } else {
      actions.appendChild(actionBtn("arrow-repeat", e.update === true ? "Update" : "Re-download",
        e.update === true ? "btn-brand" : "btn-outline-brand", () => pullImages([e.image])));
      if (!e.in_use) actions.appendChild(actionBtn("trash3", "Remove", "btn-outline-danger", () => removeImage(e)));
    }
    card.appendChild(actions);
  }
  col.appendChild(card);
  return col;
}

function actionBtn(iconName, text, cls, handler) {
  const b = el("button", `btn ${cls}`);
  b.type = "button";
  b.append(icon(iconName), ` ${text}`);
  b.addEventListener("click", (ev) => busy(ev.currentTarget, handler));
  return b;
}

function progressBlock(job) {
  const box = el("div", "app-progress");
  const top = el("div", "app-progress-label");
  const pct = el("span", "percent", job.state === "queued" ? "Queued" : `${job.percent}%`);
  top.append(pct, el("span", "msg", job.message || ""));
  const bar = el("div", "progress");
  bar.setAttribute("role", "progressbar");
  bar.setAttribute("aria-label", `Download of ${job.image}`);
  bar.setAttribute("aria-valuemin", "0");
  bar.setAttribute("aria-valuemax", "100");
  bar.setAttribute("aria-valuenow", String(job.percent));
  const fill = el("div", "progress-bar");
  fill.style.width = `${job.percent}%`;
  bar.appendChild(fill);
  box.append(top, bar);
  return box;
}

async function pullImages(images) {
  const res = await api("POST", "/api/store/pull", { images });
  store.jobs = store.jobs.filter((j) => !res.jobs.some((n) => n.id === j.id)).concat(res.jobs);
  toast(images.length === 1 ? `Download started: ${images[0]}` : `${images.length} downloads started.`);
  renderStore();
  startPolling();
}

async function removeImage(e) {
  const name = isApp(e.os) ? desktopLabel(e.os, e.desktop) : `${osLabel(e.os)} ${desktopLabel(e.os, e.desktop)}`;
  if (!await confirmDialog(`Remove ${name}?`, `${e.image} is deleted from this host. It can be downloaded again.`,
    "Remove")) return;
  await api("POST", "/api/store/remove", { image: e.image });
  toast(`Removed ${name}.`);
  await loadStore();
}

async function checkUpdates(force) {
  const button = $("#store-check");
  button.disabled = true;
  $("#store-checked").textContent = "Checking...";
  try {
    const res = await api("POST", "/api/store/check", { force });
    store.checked = res.checked;
    for (const e of store.entries) if (e.image in res.updates) e.update = res.updates[e.image];
    const n = Object.values(res.updates).filter((v) => v === true).length;
    if (force) toast(n ? `${n} update${n === 1 ? "" : "s"} available.` : "Every downloaded desktop is up to date.");
  } catch (e) {
    fail(e);
  } finally {
    button.disabled = false;
    renderStore();
  }
}

function startPolling() {
  if (store.polling) return;
  store.polling = setInterval(pollJobs, 1000);
}

async function pollJobs() {
  let list;
  try {
    list = await api("GET", "/api/store/jobs");
  } catch (e) {
    return;
  }
  const before = new Map(store.jobs.map((j) => [j.id, j.state]));
  store.jobs = list;
  const finished = list.filter((j) => (j.state === "done" || j.state === "failed")
    && ["queued", "running"].includes(before.get(j.id)));
  for (const j of finished) {
    if (j.state === "done") toast(`${j.image}: ${j.result}.`); else toast(`${j.image}: ${j.error}`, true);
  }
  const running = list.some((j) => j.state === "queued" || j.state === "running");
  if (!running) {
    clearInterval(store.polling);
    store.polling = null;
  }
  if (currentView !== "store") return;
  if (finished.length) {
    await loadStore();
  } else {
    // Update progress in place, so buttons and scroll position stay
    for (const j of list.filter((x) => x.state === "queued" || x.state === "running")) {
      const card = document.querySelector(`.app-card[data-image="${CSS.escape(j.image)}"]`);
      const old = card && card.querySelector(".app-progress");
      if (old) old.replaceWith(progressBlock(j));
    }
  }
}

// ---------- docker ----------

async function loadDocker() {
  const data = await api("GET", "/api/system");
  const d = data.docker;
  const error = $("#docker-error");
  error.classList.toggle("d-none", d.connected);
  if (!d.connected) {
    error.textContent = `Docker is not reachable: ${d.error || "unknown error"}`;
    ["#docker-engine", "#docker-os", "#docker-cpus", "#docker-images"].forEach((s) => { $(s).textContent = "-"; });
    ["#docker-api", "#docker-kernel", "#docker-memory", "#docker-images-sub"].forEach((s) => { $(s).textContent = ""; });
  } else {
    $("#docker-engine").textContent = `v${d.engine_version}`;
    $("#docker-api").textContent = `API ${d.api_version} · Connected`;
    $("#docker-os").textContent = d.os || "Unknown";
    $("#docker-os").title = d.os || "";
    $("#docker-kernel").textContent = [d.arch, d.kernel && `kernel ${d.kernel}`].filter(Boolean).join(" · ");
    $("#docker-cpus").textContent = `${d.cpus} CPU`;
    $("#docker-memory").textContent = `${formatBytes(d.memory)} memory`;
    $("#docker-images").textContent = `${d.images.count} image${d.images.count === 1 ? "" : "s"}`;
    $("#docker-images-sub").textContent = `${formatBytes(d.images.size)} · ${d.images.in_use} in use`;
  }
  const body = $("#image-rows");
  body.replaceChildren();
  if (!data.images.length) emptyRow(body, 6, "layers", "No VaultOS images downloaded yet.");
  const unused = data.images.filter((i) => !i.in_use);
  $("#images-prune").classList.toggle("d-none", !can.manage());
  $("#images-prune").disabled = !unused.length;
  $("#images-prune").dataset.count = unused.length;
  $("#images-prune").dataset.size = unused.reduce((n, i) => n + i.size, 0);
  for (const i of data.images) {
    const tr = el("tr");
    const tags = el("td");
    i.tags.forEach((t, n) => tags.appendChild(el("div", n ? "cell-sub" : "cell-main mono", t)));
    const created = el("td", "text-nowrap", i.created ? new Date(i.created).toLocaleDateString() : "-");
    const status = el("td");
    status.appendChild(el("span", `pill ${i.in_use ? "pill-running" : "pill-unused"}`, i.in_use ? "In use" : "Unused"));
    const actionsTd = el("td");
    if (can.manage() && !i.in_use) {
      const actions = el("div", "actions");
      actions.appendChild(textButton("Remove", "danger", async (e) => {
        const button = e.currentTarget;
        if (!await confirmDialog(`Remove ${i.tags[0]}?`, "The image is deleted from this host. It can be downloaded again.", "Remove")) return;
        await busy(button, async () => {
          await api("POST", "/api/images/remove", { id: i.id });
          toast(`Removed ${i.tags[0]}.`);
          await loadDocker();
        });
      }));
      actionsTd.appendChild(actions);
    }
    tr.append(tags, el("td", "mono", i.id), el("td", "text-nowrap", formatBytes(i.size)), created, status, actionsTd);
    body.appendChild(tr);
  }
}

// ---------- create ----------

function fillOs() {
  const os = $("#create-form [name=os]");
  os.replaceChildren(...Object.keys(options.os).map((o) => new Option(isApp(o) ? `${osLabel(o)} (app)` : osLabel(o), o)));
  os.addEventListener("change", fillDesktops);
  fillDesktops();
}

function fillDesktops() {
  const os = $("#create-form [name=os]").value;
  const desktop = $("#create-form [name=desktop]");
  desktop.replaceChildren(...options.os[os].map((d) => new Option(d.label, d.value)));
  $("#desktop-label").textContent = isApp(os) ? "App" : "Desktop";
  updateModeFields();
}

function selectedMode() {
  return $("#create-form [name=type]:checked").value;
}

function updateModeFields() {
  const mode = selectedMode();
  $$(".needs-os").forEach((e) => e.classList.toggle("d-none", mode === "default"));
  $$(".needs-timer").forEach((e) => e.classList.toggle("d-none", mode !== "ephemeral"));
  $$(".needs-volume").forEach((e) => e.classList.toggle("d-none", mode !== "persistent"));
  // A custom user and home folder are for desktops, not single-app images
  const app = mode !== "default" && isApp($("#create-form [name=os]").value);
  $("#create-advanced").disabled = app;
  if (app) $("#create-advanced").checked = false;
  const advanced = mode === "persistent" && !app && $("#create-advanced").checked;
  $$(".needs-advanced").forEach((e) => e.classList.toggle("d-none", !advanced));
}

function resetCreateForm() {
  const form = $("#create-form");
  form.reset();
  if (options) fillDesktops();
  updateModeFields();
  $("#create-error").classList.add("d-none");
  $("#create-progress").classList.add("d-none");
  loadTemplates().catch(fail);
}

// ---------- templates ----------

let templates = [];

async function loadTemplates(selected) {
  templates = await api("GET", "/api/templates");
  const select = $("#template-select");
  select.replaceChildren(new Option("None", ""), ...templates.map((t) => new Option(t.name, t.name)));
  select.value = templates.some((t) => t.name === selected) ? selected : "";
  $("#template-delete").disabled = !select.value;
}

// Fills the create form from template settings (same keys as the TUI wizard)
function applyTemplate(t) {
  const form = $("#create-form");
  // Fields the template does not set go back to their defaults; name, port and password stay
  const defaults = { cpus: "2", memory_gb: "1", web_user: "", timer: "", image: "", volume: "", username: "", homedir: "" };
  for (const [k, v] of Object.entries(defaults)) form[k].value = k in t ? String(t[k]) : v;
  form.advanced.checked = Boolean(t.advanced);
  form.harden.checked = Boolean(t.harden);
  form.gpu.checked = Boolean(t.gpu);
  const mode = ["default", "persistent", "ephemeral"].includes(t.type) ? t.type : "default";
  $(`#mode-${mode}`).checked = true;
  if (["bridge", "host"].includes(t.network)) form.network.value = t.network;
  if (t.os in options.os) {
    form.os.value = t.os;
    fillDesktops();
    if (options.os[t.os].some((d) => d.value === t.desktop)) form.desktop.value = t.desktop;
  }
  updateModeFields();
}

// The settings a template keeps (the server drops anything else)
function templateSettings(body) {
  const keep = ["type", "network", "harden", "gpu", "cpus", "memory_gb", "web_user", "os", "desktop", "image", "timer", "volume",
    "advanced", "username", "homedir"];
  const settings = {};
  for (const k of keep) {
    if (body[k] === undefined || body[k] === null || body[k] === "") continue;
    // Numbers as text, like the TUI wizard stores them
    settings[k] = typeof body[k] === "number" ? String(body[k]) : body[k];
  }
  return settings;
}

async function createContainer(event) {
  event.preventDefault();
  const form = event.target;
  const f = Object.fromEntries(new FormData(form));
  const body = {
    name: (f.name || "").trim(), port: Number(f.port), type: f.type, network: f.network,
    cpus: Number(f.cpus), memory_gb: Number(f.memory_gb),
    web_user: f.web_user || "", web_password: f.web_password || "",
    harden: form.harden.checked, gpu: form.gpu.checked,
  };
  if (f.type !== "default") Object.assign(body, { os: f.os, desktop: f.desktop, image: f.image || null });
  if (f.type === "ephemeral") body.timer = f.timer;
  if (f.type === "persistent") {
    body.volume = f.volume;
    if (form.advanced.checked) Object.assign(body, { advanced: true, username: (f.username || "").trim(), homedir: (f.homedir || "").trim() });
  }
  const error = $("#create-error");
  error.classList.add("d-none");
  if (!body.name || !f.port) {
    error.textContent = "Enter a name and a port.";
    error.classList.remove("d-none");
    return;
  }
  const saveName = $("#template-save").value.trim();
  if (saveName) {
    // Like the TUI: a template that cannot be saved does not stop the create
    try {
      const t = await api("POST", "/api/templates", { name: saveName, settings: templateSettings(body) });
      toast(`Template ${t.name} saved.`);
    } catch (e) {
      fail(new Error(`Template not saved: ${e.message}`));
    }
  }
  const submit = form.querySelector("[type=submit]");
  submit.disabled = true;
  $("#create-progress").classList.remove("d-none");
  try {
    const res = await api("POST", "/api/containers", body);
    bootstrap.Modal.getInstance($("#create-modal")).hide();
    toast(`Created ${body.name} (${res.id.slice(0, 12)}).`);
    await loadContainers();
  } catch (e) {
    error.textContent = e.message;
    error.classList.remove("d-none");
    error.scrollIntoView({ block: "nearest" });
  } finally {
    submit.disabled = false;
    $("#create-progress").classList.add("d-none");
  }
}

// ---------- users ----------

let resetUser = null;

async function loadUsers() {
  const users = await api("GET", "/api/users");
  const body = $("#user-rows");
  body.replaceChildren();
  for (const u of users) {
    const tr = el("tr");
    const who = el("td");
    const line = el("div", "d-flex align-items-center gap-2");
    line.append(el("span", "avatar avatar-sm", u.name[0]), el("span", "cell-main", u.name));
    if (u.name === me.user) line.appendChild(el("span", "tag", "you"));
    who.appendChild(line);

    const roleTd = el("td");
    const sel = el("select", "form-select form-select-sm");
    sel.setAttribute("aria-label", `Role of ${u.name}`);
    sel.replaceChildren(...options.roles.map((r) => new Option(r, r, false, r === u.role)));
    sel.addEventListener("change", async () => {
      try {
        await api("PATCH", `/api/users/${encodeURIComponent(u.name)}`, { role: sel.value });
        toast(`${u.name} is now ${sel.value}.`);
        if (u.name === me.user) await refreshSession();
      } catch (e) {
        fail(e);
      }
      if (currentView === "users") await loadUsers().catch(fail);
    });
    roleTd.appendChild(sel);

    const actionsTd = el("td");
    const actions = el("div", "actions");
    actions.appendChild(textButton("Reset password", "", () => {
      resetUser = u.name;
      $("#reset-title").textContent = `New password for ${u.name}`;
      $("#reset-form").reset();
      bootstrap.Modal.getOrCreateInstance($("#reset-modal")).show();
    }));
    if (u.name !== me.user) {
      actions.appendChild(textButton("Remove", "danger", async () => {
        if (!await confirmDialog(`Remove ${u.name}?`, "The user is removed and their sessions end now.", "Remove")) return;
        try {
          await api("DELETE", `/api/users/${encodeURIComponent(u.name)}`);
          toast(`Removed ${u.name}.`);
        } catch (e) {
          fail(e);
        }
        await loadUsers().catch(fail);
      }));
    }
    actionsTd.appendChild(actions);
    tr.append(who, roleTd, actionsTd);
    body.appendChild(tr);
  }
  const filter = $("#history-user");
  const current = filter.value;
  filter.replaceChildren(new Option("All users", ""), ...users.map((u) => new Option(u.name, u.name)));
  filter.value = current;
}

// ---------- sessions and history ----------

async function loadSessions() {
  const list = await api("GET", "/api/sessions");
  const body = $("#session-rows");
  body.replaceChildren();
  if (!list.length) emptyRow(body, 5, "broadcast", "Nobody is logged in.");
  for (const s of list) {
    const tr = el("tr");
    const who = el("td");
    const line = el("div", "d-flex align-items-center gap-2");
    line.append(el("span", "avatar avatar-sm", s.user[0]), el("span", "cell-main", s.user));
    if (s.current) line.appendChild(el("span", "tag", "this session"));
    who.appendChild(line);
    const actionsTd = el("td");
    const actions = el("div", "actions");
    if (!s.current) {
      actions.appendChild(textButton("End session", "danger", (e) => busy(e.currentTarget, async () => {
        await api("DELETE", `/api/sessions/${s.id}`);
        toast(`Ended ${s.user}'s session.`);
        await loadSessions();
      })));
    }
    actionsTd.appendChild(actions);
    tr.append(who, el("td", "mono", s.ip || "-"), el("td", "", formatTime(s.created)),
      el("td", "", formatTime(s.last_seen)), actionsTd);
    body.appendChild(tr);
  }
}

async function loadHistory() {
  if ($("#history-user").options.length <= 1) await loadUsers().catch(() => {});
  const user = $("#history-user").value;
  const list = await api("GET", `/api/history?limit=500${user ? `&user=${encodeURIComponent(user)}` : ""}`);
  const body = $("#history-rows");
  body.replaceChildren();
  if (!list.length) emptyRow(body, 6, "clock-history", "No history yet.");
  for (const h of list) {
    const tr = el("tr");
    const result = el("td");
    result.appendChild(el("span", `pill ${h.ok ? "pill-ok" : "pill-fail"}`, h.ok ? "ok" : "failed"));
    if (!h.ok && h.detail) result.appendChild(el("div", "cell-sub mt-1", h.detail));
    tr.append(el("td", "text-nowrap", formatTime(h.time)), el("td", "fw-semibold", h.user || "-"),
      el("td", "", h.action), el("td", "", h.target || ""), el("td", "mono", h.ip || ""), result);
    body.appendChild(tr);
  }
}

async function refreshSession() {
  const session = await api("GET", "/api/session");
  if (session.authenticated) await showApp(session); else showLogin();
}

async function logout() {
  await api("POST", "/api/logout").catch(() => {});
  showLogin();
}

// ---------- start ----------

document.addEventListener("DOMContentLoaded", async () => {
  $("#login-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const error = $("#login-error");
    error.classList.add("d-none");
    try {
      await api("POST", "/api/login", {
        username: $("#login-username").value.trim(), password: $("#login-password").value,
      });
      $("#login-password").value = "";
      await refreshSession();
    } catch (err) {
      error.textContent = err.message;
      error.classList.remove("d-none");
    }
  });
  $("#toggle-password").addEventListener("click", () => {
    const input = $("#login-password");
    const show = input.type === "password";
    input.type = show ? "text" : "password";
    $("#toggle-password i").className = `bi bi-${show ? "eye-slash" : "eye"}`;
  });
  $("#logout").addEventListener("click", logout);
  $("#logout-menu").addEventListener("click", logout);
  $("#refresh").addEventListener("click", (e) => busy(e.currentTarget, reload));
  $("#sidebar-toggle").addEventListener("click", () => $("#sidebar").classList.toggle("open"));
  $("#sidebar-backdrop").addEventListener("click", () => $("#sidebar").classList.remove("open"));
  window.addEventListener("hashchange", () => { if (me.user) route(); });

  $("#show-create").addEventListener("click", () => {
    resetCreateForm();
    bootstrap.Modal.getOrCreateInstance($("#create-modal")).show();
  });
  $("#create-modal").addEventListener("shown.bs.modal", () => $("#create-form [name=name]").focus());
  $$("#create-form [name=type]").forEach((r) => r.addEventListener("change", updateModeFields));
  $("#create-advanced").addEventListener("change", updateModeFields);
  $("#create-form").addEventListener("submit", createContainer);
  $("#template-select").addEventListener("change", (e) => {
    $("#template-delete").disabled = !e.target.value;
    const t = templates.find((x) => x.name === e.target.value);
    if (t) applyTemplate(t.settings);
  });
  $("#template-delete").addEventListener("click", async () => {
    const name = $("#template-select").value;
    if (!name) return;
    try {
      await api("DELETE", `/api/templates/${encodeURIComponent(name)}`);
      toast(`Template ${name} deleted.`);
      await loadTemplates();
    } catch (err) {
      fail(err);
    }
  });
  updateModeFields();

  $("#container-search").addEventListener("input", renderContainers);
  $$("#status-filter button").forEach((b) => b.addEventListener("click", () => {
    $$("#status-filter button").forEach((x) => x.classList.toggle("active", x === b));
    renderContainers();
  }));

  $("#history-user").addEventListener("change", () => loadHistory().catch(fail));
  $$(".store-tab").forEach((t) => t.addEventListener("click", () => { store.tab = t.dataset.tab; renderStore(); }));
  $("#store-check").addEventListener("click", () => checkUpdates(true));
  $("#store-update-all").addEventListener("click", (e) => busy(e.currentTarget,
    () => pullImages(storeLists().updates.map((x) => x.image))));
  $("#user-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const f = Object.fromEntries(new FormData(e.target));
    try {
      await api("POST", "/api/users", f);
      toast(`Added ${f.name.trim().toLowerCase()} (${f.role}).`);
      e.target.reset();
      await loadUsers();
    } catch (err) {
      fail(err);
    }
  });
  $("#images-prune").addEventListener("click", async (e) => {
    const button = e.currentTarget;
    const count = Number(button.dataset.count);
    const size = formatBytes(Number(button.dataset.size));
    if (!await confirmDialog(`Remove ${count} unused image${count === 1 ? "" : "s"}?`,
      `Up to ${size} is freed. Images are downloaded again when needed.`, "Remove")) return;
    await busy(button, async () => {
      const r = await api("POST", "/api/images/prune");
      if (r.errors.length) fail(new Error(`${r.errors.length} failed: ${r.errors[0]}`));
      toast(`Removed ${r.removed.length} tag${r.removed.length === 1 ? "" : "s"}.`);
    });
    await loadDocker().catch(fail);  // After busy(), so the button state comes from the new list
  });
  $("#logs-modal").addEventListener("hidden.bs.modal", stopLogs);
  $("#shell-modal").addEventListener("hidden.bs.modal", () => { $("#shell-frame").src = "about:blank"; });
  $("#shell-modal").addEventListener("shown.bs.modal", () => $("#shell-frame").focus());
  $("#logs-follow").addEventListener("change", (e) => {
    clearTimeout(logs.timer);
    if (e.target.checked && logs.container) pollLogs();
  });
  $("#expiry-form").addEventListener("submit", (e) => {
    e.preventDefault();
    saveExpiry({ timer: new FormData(e.target).get("timer") });
  });
  $("#expiry-never").addEventListener("click", () => saveExpiry({ never: true }));
  $("#reset-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const password = new FormData(e.target).get("password");
    try {
      await api("PATCH", `/api/users/${encodeURIComponent(resetUser)}`, { password });
      bootstrap.Modal.getInstance($("#reset-modal")).hide();
      toast(`Password for ${resetUser} changed.`);
    } catch (err) {
      fail(err);
    }
  });
  $("#password-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const f = Object.fromEntries(new FormData(e.target));
    try {
      await api("POST", "/api/account/password", f);
      toast("Password changed.");
      e.target.reset();
    } catch (err) {
      fail(err);
    }
  });

  // Countdowns tick every second; the list itself reloads every 10 seconds
  setInterval(tickCountdowns, 1000);
  setInterval(() => {
    if (me.user && currentView === "containers" && !document.hidden) loadContainers().catch(() => {});
  }, 10000);
  // CPU / memory every 5 seconds, like the TUI
  setInterval(() => {
    if (me.user && currentView === "containers" && !document.hidden) loadUsage().catch(() => {});
  }, 5000);

  const session = await api("GET", "/api/session");
  version = session.version;
  $("#login-version").textContent = `VaultOS Web ${version}`;
  $("#topbar-version").textContent = `VaultOS ${version}`;
  if (session.authenticated) await showApp(session); else showLogin();
});
