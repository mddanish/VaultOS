"use strict";
// VaultOS Web front end. Every request that changes something sends X-VaultOS: 1.

const $ = (sel) => document.querySelector(sel);
let options = null;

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

function showLogin() {
  $("#login-view").classList.remove("hidden");
  $("#dash-view").classList.add("hidden");
  $("#logout").classList.add("hidden");
  $("#login-password").focus();
}

async function showDashboard() {
  $("#login-view").classList.add("hidden");
  $("#dash-view").classList.remove("hidden");
  $("#logout").classList.remove("hidden");
  if (!options) {
    options = await api("GET", "/api/options");
    fillOs();
  }
  await loadContainers();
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

async function act(button, work, done) {
  button.disabled = true;
  try {
    await work();
    await loadContainers();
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
    if (c.status === "running") {
      if (c.port) {
        actions.appendChild(actionButton("Open", () => {
          window.open(`https://${location.hostname}:${c.port}/`, "_blank", "noopener");
        }, "primary"));
      }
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
    body.appendChild(tr);
  }
  const running = rows.filter((c) => c.status === "running").length;
  $("#summary").textContent = `${rows.length} containers, ${running} running`;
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
      await api("POST", "/api/login", { password: $("#login-password").value });
      $("#login-password").value = "";
      say("");
      await showDashboard();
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

  // Keep countdowns and status current while the dashboard is open
  setInterval(() => {
    if (!$("#dash-view").classList.contains("hidden")) loadContainers().catch(() => {});
  }, 10000);

  const session = await api("GET", "/api/session");
  $("#version").textContent = `Web ${session.version}`;
  if (session.authenticated) await showDashboard(); else showLogin();
});
