# SPDX-License-Identifier: AGPL-3.0-or-later
"""Start the core: `python -m jobs_core`, `jobs-core`, or the bundled binary.

The desktop shell starts this as a child process with JOBS_LAUNCH_TOKEN set, reads
the first line we print (JSON with the port), then opens the window.

Run by hand for development: it prints a link with the token after "#", which the
page reads and then removes from the address bar. The part after "#" is never sent
to any server.
"""

from __future__ import annotations

import argparse
import copy
import json
import os
import secrets
import socket
import sys
import threading

import uvicorn

from . import prefs
from .app import create_app
from .paths import data_dir


def main() -> None:
    parser = argparse.ArgumentParser(prog="jobs-core")
    parser.add_argument("--port", type=int, default=0, help="0 = pick a free port")
    args = parser.parse_args()

    token = os.environ.get("JOBS_LAUNCH_TOKEN") or secrets.token_urlsafe(32)

    # Bind the socket ourselves so we know the port before the server starts
    # (and nobody can grab it in between). 127.0.0.1 only: never reachable from outside.
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", args.port))
    port = sock.getsockname()[1]

    app = create_app(token, port)
    # The shell opens the window in the saved mode (full screen unless changed).
    window = prefs.read(data_dir())["window"]
    print(json.dumps({"event": "listening", "port": port, "window": window}), flush=True)
    if not os.environ.get("JOBS_LAUNCH_TOKEN"):
        print(f"Open http://127.0.0.1:{port}/#token={token}", file=sys.stderr, flush=True)

    # JOBS_LOG_LEVEL=info shows every request (for debugging; off by default).
    level = os.environ.get("JOBS_LOG_LEVEL", "warning").lower()
    # stdout is the message channel to the shell, so every log line goes to stderr.
    log_config = copy.deepcopy(uvicorn.config.LOGGING_CONFIG)
    log_config["handlers"]["access"]["stream"] = "ext://sys.stderr"
    config = uvicorn.Config(app, log_level=level, access_log=level in ("info", "debug"), log_config=log_config)
    server = uvicorn.Server(config)

    if os.environ.get("JOBS_EXIT_WITH_PARENT") == "1":
        # Set by the desktop shell: stop when the shell goes away. The shell holds
        # our stdin pipe; when it exits (or crashes, or is killed) the pipe closes and
        # we read end-of-file. This also covers the PyInstaller one-file launcher, where
        # killing the launcher alone would leave this Python process running.
        def watch_parent() -> None:
            while sys.stdin.buffer.read(4096):
                pass
            server.should_exit = True

        threading.Thread(target=watch_parent, name="watch-parent", daemon=True).start()

    server.run(sockets=[sock])


if __name__ == "__main__":
    main()
