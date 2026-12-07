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
    containers: loadContainers, docker: loadDocker, users: loadUsers, sessions: loadSessions, history: loadHistory,
  };
  if (loaders[currentView]) await loaders[currentView]().catch(fail);
}

// ---------- containers ----------

async function loadContainers() {
  containers = await api("GET", "/api/containers");
  fetchedAt = Date.now();
  renderContainers();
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
    emptyRow(body, 6, none ? "display" : "search",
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
    os.append(el("div", "fw-semibold", label(c.os)), el("div", "cell-sub cell-sub-plain", label(c.desktop)));

    const port = el("td");
    if (c.port) {
      port.appendChild(el("span", "mono fw-semibold", c.port));
      if (c.network === "host") port.appendChild(el("span", "tag", "host"));
    } else {
      port.appendChild(el("span", "text-muted-green", "N/A"));
    }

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
      actions.appendChild(iconButton("trash3", "Delete", "icon-danger", async (e) => {
        const button = e.currentTarget;
        if (!await confirmDialog(`Delete ${c.base_name || c.name}?`, "The container is removed. This cannot be undone.", "Delete")) return;
        await busy(button, async () => {
          await api("DELETE", `/api/containers/${c.id}`);
          toast(`Deleted ${c.base_name || c.name}.`);
          await loadContainers();
        });
      }));
    }
    actionsTd.appendChild(actions);

    tr.append(name, status, os, port, expires, actionsTd);
    body.appendChild(tr);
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
  if (!data.images.length) emptyRow(body, 5, "layers", "No VaultOS images downloaded yet.");
  for (const i of data.images) {
    const tr = el("tr");
    const tags = el("td");
    i.tags.forEach((t, n) => tags.appendChild(el("div", n ? "cell-sub" : "cell-main mono", t)));
    const created = el("td", "text-nowrap", i.created ? new Date(i.created).toLocaleDateString() : "-");
    const status = el("td");
    status.appendChild(el("span", `pill ${i.in_use ? "pill-running" : "pill-unused"}`, i.in_use ? "In use" : "Unused"));
    tr.append(tags, el("td", "mono", i.id), el("td", "text-nowrap", formatBytes(i.size)), created, status);
    body.appendChild(tr);
  }
}

// ---------- create ----------

function fillOs() {
  const os = $("#create-form [name=os]");
  os.replaceChildren(...Object.keys(options.os).map((o) => new Option(label(o), o)));
  os.addEventListener("change", fillDesktops);
  fillDesktops();
}

function fillDesktops() {
  const os = $("#create-form [name=os]").value;
  const desktop = $("#create-form [name=desktop]");
  desktop.replaceChildren(...options.os[os].map((d) => new Option(d.label, d.value)));
}

function selectedMode() {
  return $("#create-form [name=type]:checked").value;
}

function updateModeFields() {
  const mode = selectedMode();
  $$(".needs-os").forEach((e) => e.classList.toggle("d-none", mode === "default"));
  $$(".needs-timer").forEach((e) => e.classList.toggle("d-none", mode !== "ephemeral"));
  $$(".needs-volume").forEach((e) => e.classList.toggle("d-none", mode !== "persistent"));
}

function resetCreateForm() {
  const form = $("#create-form");
  form.reset();
  if (options) fillDesktops();
  updateModeFields();
  $("#create-error").classList.add("d-none");
  $("#create-progress").classList.add("d-none");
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
  if (f.type === "persistent") body.volume = f.volume;
  const error = $("#create-error");
  error.classList.add("d-none");
  if (!body.name || !f.port) {
    error.textContent = "Enter a name and a port.";
    error.classList.remove("d-none");
    return;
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
  $("#create-form").addEventListener("submit", createContainer);
  updateModeFields();

  $("#container-search").addEventListener("input", renderContainers);
  $$("#status-filter button").forEach((b) => b.addEventListener("click", () => {
    $$("#status-filter button").forEach((x) => x.classList.toggle("active", x === b));
    renderContainers();
  }));

  $("#history-user").addEventListener("change", () => loadHistory().catch(fail));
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

  const session = await api("GET", "/api/session");
  version = session.version;
  $("#login-version").textContent = `VaultOS Web ${version}`;
  $("#topbar-version").textContent = `VaultOS ${version}`;
  if (session.authenticated) await showApp(session); else showLogin();
});
