# Troubleshooting

| Problem | Fix |
|---------|-----|
| "Docker not connected" | Start Docker. On Linux, make sure your user can use Docker (for example the `docker` group). |
| Browser certificate warning | Expected: the desktop uses a self-signed certificate. Accept it. |
| Port already in use | Choose another port. In host network mode, the port and port + 1 must be free. |
| Desktop does not open | Start the container first. Wait a few seconds after start for the desktop to load. |
| Shell: "The shell could not start" | The image has no `sh`, or the user does not exist. Try the root shell (`S`). |
| Shell: `Ctrl+]` does not close the popup | Some terminals do not send `Ctrl+]`. Type `exit` or click *Close*. |
| Shell: "Start the container before opening a shell" | Start the container, then try again. |
| GPU: creation fails | The host has no `/dev/dri`. Use a Linux host with an Intel or AMD GPU. |
| Host network does not work on Windows / Mac | Docker Desktop limits host networking. Use bridge mode. |
| Custom user: desktop disconnects | Update VaultOS. It patches the container init scripts for the custom user. |
| Persistent folder has wrong owner (Linux) | VaultOS tries to `chown` the folder. Docker user-namespace remapping can change the result. Fix ownership on the host. |
| Expiry change lost on another computer | Expiry changes are stored in `~/.vaultos/expiry.json` on the computer where you made them. |
| Web: "too many failed logins" | Wait 60 seconds. |
| Web: forgotten admin password | Run `vaultos web --set-password` on the server. |
| Web: logged out after restart | Expected: sessions are kept in memory. Log in again. |
| Web: a feature is missing | Some features are TUI only. See [TUI vs Web](TUI-vs-Web). |
