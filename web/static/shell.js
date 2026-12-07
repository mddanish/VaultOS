// VaultOS web shell: xterm.js joined to /api/containers/<id>/shell over a WebSocket.
// Opened in a frame of the main page as /shell?id=<container id>&root=0|1
"use strict";

(function () {
  const params = new URLSearchParams(location.search);
  const id = params.get("id") || "";
  const root = params.get("root") === "1";
  const status = document.getElementById("status");

  if (!/^[0-9a-f]{12,64}$/.test(id)) {
    status.textContent = "No container given.";
    return;
  }

  const term = new Terminal({
    cursorBlink: true, fontSize: 14, scrollback: 5000,
    fontFamily: 'ui-monospace, SFMono-Regular, Menlo, Consolas, "Liberation Mono", monospace',
    theme: { background: "#0b1a14", foreground: "#d8f3dc", cursor: "#c6f432", selectionBackground: "#2d6a4f" },
  });
  const fit = new FitAddon.FitAddon();
  term.loadAddon(fit);
  term.open(document.getElementById("term"));
  fit.fit();
  term.focus();

  const scheme = location.protocol === "https:" ? "wss" : "ws";
  const ws = new WebSocket(`${scheme}://${location.host}/api/containers/${id}/shell${root ? "?root=true" : ""}`);
  ws.binaryType = "arraybuffer";
  const send = (msg) => { if (ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify(msg)); };
  let ended = false;

  ws.onopen = () => {
    status.textContent = `Connected as ${root ? "root" : "the desktop user"}. Close the dialog to end the shell.`;
    send({ type: "resize", rows: term.rows, cols: term.cols });
  };
  ws.onmessage = (e) => {
    if (typeof e.data !== "string") {
      term.write(new Uint8Array(e.data));
      return;
    }
    const msg = JSON.parse(e.data);
    if (msg.type === "exit") {
      ended = true;
      const code = msg.code === null || msg.code === undefined ? "" : ` (exit code ${msg.code})`;
      term.write(`\r\n[Shell ended${code}]\r\n`);
      status.textContent = `Shell ended${code}.`;
    }
  };
  ws.onclose = (e) => {
    if (ended) return;
    const reason = e.reason || "Connection closed.";
    term.write(`\r\n[${reason}]\r\n`);
    status.textContent = reason;
  };

  term.onData((data) => send({ type: "input", data }));
  term.onResize(({ rows, cols }) => send({ type: "resize", rows, cols }));
  window.addEventListener("resize", () => fit.fit());
  window.addEventListener("focus", () => term.focus());
  window.addEventListener("pagehide", () => ws.close());
})();
