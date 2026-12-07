"use strict";
// VaultOS Web front end. Every request that changes something sends X-VaultOS: 1.

const $ = (sel) => document.querySelector(sel);
let options = null;
let me = { user: null, role: null };
const VIEWS = ["containers", "users", "sessions", "history", "account"];
const can = {
  manage: () => me.role === "admin" || me.role === "operator",
  admin: () => me.role === "admin",
};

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

function say(text, isError) {
  const el = $("#message");
  el.textContent = text || "";
  el.className = isError ? "error" : "";
}

function hideViews() {
  for (const v of VIEWS) $(`#${v === "containers" ? "dash" : v}-view`).classList.add("hidden");
}

function showLogin() {
  me = { user: null, role: null };
  hideViews();
  $("#login-view").classList.remove("hidden");
  $("#nav").classList.add("hidden");
  $("#logout").classList.add("hidden");
  $("#whoami").textContent = "";
  $("#login-password").focus();
}

async function showDashboard(session) {
  me = { user: session.user, role: session.role };
  $("#login-view").classList.add("hidden");
  $("#nav").classList.remove("hidden");
  $("#logout").classList.remove("hidden");
  $("#whoami").textContent = `${me.user} (${me.role})`;
  document.querySelectorAll(".admin-only").forEach((el) => el.classList.toggle("hidden", !can.admin()));
  document.querySelectorAll(".manage-only").forEach((el) => el.classList.toggle("hidden", !can.manage()));
  $("#create-form").classList.add("hidden");
  if (!options) {
    options = await api("GET", "/api/options");
    fillOs();
    document.querySelectorAll(".role-select").forEach((sel) =>
      sel.replaceChildren(...options.roles.map((r) => new Option(r, r, r === "viewer", r === "viewer"))));
  }
  await showView("containers");
}

async function showView(view) {
  hideViews();
  document.querySelectorAll(".tab").forEach((t) => t.classList.toggle("active", t.dataset.view === view));
  $(`#${view === "containers" ? "dash" : view}-view`).classList.remove("hidden");
  say("");
  const loaders = { containers: loadContainers, users: loadUsers, sessions: loadSessions, history: loadHistory };
  if (loaders[view]) await loaders[view]().catch((e) => say(e.message, true));
}

function formatTime(seconds) {
  return new Date(seconds * 1000).toLocaleString();
}

function formatRemaining(seconds) {
  if (seconds === null || seconds === undefined) return "No Expire";
  if (seconds <= 0) return "Expired";
  const d = Math.floor(seconds / 86400), h = Math.floor(seconds % 86400 / 3600);
  const m = Math.floor(seconds % 3600 / 60), s = seconds % 60;
  return [d, h, m, s].map((n) => String(n).padStart(2, "0")).join(":");
}

function label(value) {
  if (!value || value === "N/A") return "N/A";
  return value.length <= 3 ? value.toUpperCase() : value[0].toUpperCase() + value.slice(1);
}

function cell(row, text, cls) {
  const td = document.createElement("td");
  td.textContent = text;
  if (cls) td.className = cls;
  row.appendChild(td);
  return td;
}

function actionButton(text, handler, cls) {
  const b = document.createElement("button");
  b.textContent = text;
  if (cls) b.className = cls;
  b.addEventListener("click", handler);
  return b;
}

async function act(button, work, done, reload = loadContainers) {
  button.disabled = true;
  try {
    await work();
    await reload();
    say(done);
  } catch (e) {
    say(e.message, true);
  } finally {
    button.disabled = false;
  }
}

async function loadContainers() {
  const rows = await api("GET", "/api/containers");
  const body = $("#rows");
  body.replaceChildren();
  for (const c of rows) {
    const tr = document.createElement("tr");
    cell(tr, c.short_id);
    cell(tr, c.name);
    cell(tr, c.status, `status-${c.status}`);
    cell(tr, label(c.os));
    cell(tr, label(c.desktop));
    cell(tr, c.port ? `${c.port}${c.network === "host" ? " host" : ""}` : "N/A");
    cell(tr, formatRemaining(c.expires_in));
    const actions = cell(tr, "", "actions");
    if (c.status === "running" && c.port) {
      actions.appendChild(actionButton("Open", () => openDesktop(c), "primary"));
    }
    if (can.manage()) {
      if (c.status === "running") {
        actions.appendChild(actionButton("Stop", (e) =>
          act(e.target, () => api("POST", `/api/containers/${c.id}/stop`), `Stopped ${c.short_id}.`)));
      } else {
        actions.appendChild(actionButton("Start", (e) =>
          act(e.target, () => api("POST", `/api/containers/${c.id}/start`), `Started ${c.short_id}.`)));
      }
      actions.appendChild(actionButton("Delete", (e) => {
        if (confirm(`Delete ${c.name}? This cannot be undone.`)) {
          act(e.target, () => api("DELETE", `/api/containers/${c.id}`), `Deleted ${c.short_id}.`);
        }
      }, "danger"));
    }
    body.appendChild(tr);
  }
  const running = rows.filter((c) => c.status === "running").length;
  $("#summary").textContent = `${rows.length} containers, ${running} running`;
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
      say(`Pop-up blocked. Open ${url}`);
    }
  } catch (e) {
    if (tab) tab.close();
    say(e.message, true);
  }
}

async function loadUsers() {
  const users = await api("GET", "/api/users");
  const body = $("#user-rows");
  body.replaceChildren();
  for (const u of users) {
    const tr = document.createElement("tr");
    cell(tr, u.name + (u.name === me.user ? " (you)" : ""));
    const roleCell = cell(tr, "");
    const sel = document.createElement("select");
    sel.replaceChildren(...options.roles.map((r) => new Option(r, r, false, r === u.role)));
    sel.addEventListener("change", async () => {
      try {
        await api("PATCH", `/api/users/${encodeURIComponent(u.name)}`, { role: sel.value });
        say(`${u.name} is now ${sel.value}.`);
        if (u.name === me.user) await refreshSession();
      } catch (e) {
        say(e.message, true);
      }
      await loadUsers();
    });
    roleCell.appendChild(sel);
    const actions = cell(tr, "", "actions");
    actions.appendChild(actionButton("Reset password", async () => {
      const password = prompt(`New password for ${u.name} (min 8 characters):`);
      if (password === null) return;
      try {
        await api("PATCH", `/api/users/${encodeURIComponent(u.name)}`, { password });
        say(`Password for ${u.name} changed.`);
      } catch (e) {
        say(e.message, true);
      }
    }));
    if (u.name !== me.user) {
      actions.appendChild(actionButton("Remove", async () => {
        if (!confirm(`Remove user ${u.name}? Their sessions end now.`)) return;
        try {
          await api("DELETE", `/api/users/${encodeURIComponent(u.name)}`);
          say(`Removed ${u.name}.`);
        } catch (e) {
          say(e.message, true);
        }
        await loadUsers();
      }, "danger"));
    }
    body.appendChild(tr);
  }
  const filter = $("#history-user");
  const current = filter.value;
  filter.replaceChildren(new Option("All users", ""), ...users.map((u) => new Option(u.name, u.name)));
  filter.value = current;
}

async function loadSessions() {
  const list = await api("GET", "/api/sessions");
  const body = $("#session-rows");
  body.replaceChildren();
  for (const s of list) {
    const tr = document.createElement("tr");
    cell(tr, s.user + (s.current ? " (this session)" : ""));
    cell(tr, s.ip || "-");
    cell(tr, formatTime(s.created));
    cell(tr, formatTime(s.last_seen));
    const actions = cell(tr, "", "actions");
    if (!s.current) {
      actions.appendChild(actionButton("End session", (e) =>
        act(e.target, () => api("DELETE", `/api/sessions/${s.id}`), `Ended ${s.user}'s session.`, loadSessions),
      "danger"));
    }
    body.appendChild(tr);
  }
}

async function loadHistory() {
  if ($("#history-user").options.length <= 1) await loadUsers().catch(() => {});
  const user = $("#history-user").value;
  const list = await api("GET", `/api/history?limit=500${user ? `&user=${encodeURIComponent(user)}` : ""}`);
  const body = $("#history-rows");
  body.replaceChildren();
  for (const h of list) {
    const tr = document.createElement("tr");
    cell(tr, formatTime(h.time));
    cell(tr, h.user || "-");
    cell(tr, h.action);
    cell(tr, h.target || "");
    cell(tr, h.ip || "");
    cell(tr, h.ok ? "ok" : `failed: ${h.detail}`, h.ok ? "" : "fail");
    body.appendChild(tr);
  }
  if (!list.length) say("No history yet.");
}

async function refreshSession() {
  const session = await api("GET", "/api/session");
  if (session.authenticated) await showDashboard(session); else showLogin();
}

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

function updateModeFields() {
  const mode = $("#create-form [name=type]").value;
  document.querySelectorAll(".needs-os").forEach((el) => el.classList.toggle("hidden", mode === "default"));
  document.querySelectorAll(".needs-timer").forEach((el) => el.classList.toggle("hidden", mode !== "ephemeral"));
  document.querySelectorAll(".needs-volume").forEach((el) => el.classList.toggle("hidden", mode !== "persistent"));
}

async function createContainer(event) {
  event.preventDefault();
  const form = event.target;
  const f = Object.fromEntries(new FormData(form));
  const body = {
    name: f.name, port: Number(f.port), type: f.type, network: f.network,
    cpus: Number(f.cpus), memory_gb: Number(f.memory_gb),
    web_user: f.web_user || "", web_password: f.web_password || "",
    harden: form.harden.checked, gpu: form.gpu.checked,
  };
  if (f.type !== "default") Object.assign(body, { os: f.os, desktop: f.desktop, image: f.image || null });
  if (f.type === "ephemeral") body.timer = f.timer;
  if (f.type === "persistent") body.volume = f.volume;
  const submit = form.querySelector("[type=submit]");
  submit.disabled = true;
  say("Creating... the first use of a desktop downloads its image, which can take several minutes.");
  try {
    const res = await api("POST", "/api/containers", body);
    say(`Container created: ${res.id.slice(0, 12)}.`);
    form.reset();
    updateModeFields();
    form.classList.add("hidden");
    await loadContainers();
  } catch (e) {
    say(e.message, true);
  } finally {
    submit.disabled = false;
  }
}

document.addEventListener("DOMContentLoaded", async () => {
  $("#login-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      await api("POST", "/api/login", {
        username: $("#login-username").value.trim(), password: $("#login-password").value,
      });
      $("#login-password").value = "";
      say("");
      await refreshSession();
    } catch (err) {
      say(err.message, true);
    }
  });
  $("#logout").addEventListener("click", async () => {
    await api("POST", "/api/logout").catch(() => {});
    showLogin();
  });
  $("#refresh").addEventListener("click", () => loadContainers().catch((e) => say(e.message, true)));
  $("#show-create").addEventListener("click", () => $("#create-form").classList.toggle("hidden"));
  $("#cancel-create").addEventListener("click", () => $("#create-form").classList.add("hidden"));
  $("#create-form [name=type]").addEventListener("change", updateModeFields);
  $("#create-form").addEventListener("submit", createContainer);
  updateModeFields();

  document.querySelectorAll(".tab").forEach((t) => t.addEventListener("click", () => showView(t.dataset.view)));
  $("#refresh-sessions").addEventListener("click", () => loadSessions().catch((e) => say(e.message, true)));
  $("#refresh-history").addEventListener("click", () => loadHistory().catch((e) => say(e.message, true)));
  $("#history-user").addEventListener("change", () => loadHistory().catch((e) => say(e.message, true)));
  $("#user-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const f = Object.fromEntries(new FormData(e.target));
    try {
      await api("POST", "/api/users", f);
      say(`Added ${f.name.trim().toLowerCase()} (${f.role}).`);
      e.target.reset();
      await loadUsers();
    } catch (err) {
      say(err.message, true);
    }
  });
  $("#password-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const f = Object.fromEntries(new FormData(e.target));
    try {
      await api("POST", "/api/account/password", f);
      say("Password changed.");
      e.target.reset();
    } catch (err) {
      say(err.message, true);
    }
  });

  // Keep countdowns and status current while the dashboard is open
  setInterval(() => {
    if (!$("#dash-view").classList.contains("hidden")) loadContainers().catch(() => {});
  }, 10000);

  const session = await api("GET", "/api/session");
  $("#version").textContent = `Web ${session.version}`;
  if (session.authenticated) await showDashboard(session); else showLogin();
});
