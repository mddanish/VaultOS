"""
Web shell: joins a browser WebSocket to a Docker exec shell (DockerManager.open_shell).

Browser to server: JSON text frames
    {"type": "input", "data": "<keys>"}
    {"type": "resize", "rows": 24, "cols": 80}
Server to browser: binary frames with the shell's output, then one JSON text frame
    {"type": "exit", "code": <exit code or null>}
before the server closes the WebSocket.
"""
import asyncio
import json

from starlette.websockets import WebSocket, WebSocketDisconnect

MAX_INPUT = 64 * 1024     # Characters in one input frame (a paste)
MAX_SIZE = 1000           # Rows / columns


def parse_message(text):
    """('input', bytes), ('resize', (rows, cols)), or None for anything else."""
    try:
        msg = json.loads(text)
    except (TypeError, ValueError):
        return None
    if not isinstance(msg, dict):
        return None
    if msg.get("type") == "input" and isinstance(msg.get("data"), str) and len(msg["data"]) <= MAX_INPUT:
        return "input", msg["data"].encode("utf-8", "replace")
    if msg.get("type") == "resize":
        rows, cols = msg.get("rows"), msg.get("cols")
        if all(isinstance(v, int) and not isinstance(v, bool) and 1 <= v <= MAX_SIZE for v in (rows, cols)):
            return "resize", (rows, cols)
    return None


async def bridge(ws: WebSocket, session, still_allowed=lambda: True):
    """
    Copies shell output to the WebSocket and browser input to the shell until either
    side ends. still_allowed() is checked on every browser message (logout, removed
    user or changed role end the shell). Returns the shell's exit code, or None.
    """
    loop = asyncio.get_running_loop()

    async def output():
        while True:
            data = await loop.run_in_executor(None, session.recv)
            if not data:
                return
            await ws.send_bytes(data)

    async def input_():
        while True:
            text = await ws.receive_text()
            if not still_allowed():
                return
            parsed = parse_message(text)
            if parsed is None:
                continue
            kind, value = parsed
            if kind == "input":
                await loop.run_in_executor(None, session.send, value)
            else:
                await loop.run_in_executor(None, session.resize, *value)

    reader = asyncio.create_task(output())
    writer = asyncio.create_task(input_())
    try:
        done, _ = await asyncio.wait({reader, writer}, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for task in (reader, writer):
            task.cancel()
        await loop.run_in_executor(None, session.close)
        await asyncio.gather(reader, writer, return_exceptions=True)

    code = None
    if reader in done and reader.exception() is None:
        try:
            code = await loop.run_in_executor(None, session.exit_code)
        except Exception:
            code = None
        try:
            await ws.send_text(json.dumps({"type": "exit", "code": code}))
        except (WebSocketDisconnect, RuntimeError):
            pass
    return code
