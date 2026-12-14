"""Running the app of ``omnitax serve``: sockets and the process around uvicorn.

``uvicorn.run(uds=...)`` makes the socket file world-writable, so the sockets are bound here
(mode ``SOCKET_MODE``) and handed over; the socket file is removed again when the server
stops, also on SIGTERM, and a socket another server listens on is never taken.
"""

from __future__ import annotations

import os
import signal
import socket
import stat
import threading
import time
from pathlib import Path
from typing import Any

from starlette.applications import Starlette

from .paths import SOCKET_MODE


def prepare_unix_socket(path: Path) -> None:
    """Remove a stale socket file, refusing to steal a live one."""
    if not path.exists() and not path.is_symlink():
        return
    if not path.is_socket():
        raise RuntimeError(f"{path} exists and is not a socket; refusing to remove it")
    for attempt in range(3):  # a server that has bound but not yet listened refuses connections as well
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as probe:
                probe.settimeout(1.0)
                probe.connect(str(path))
        except FileNotFoundError:
            return
        except ConnectionRefusedError:
            time.sleep(0.1 if attempt < 2 else 0)
        except OSError as error:
            raise RuntimeError(f"cannot check whether {path} is in use: {error}") from error
        else:
            raise RuntimeError(f"another server is already listening on {path}")
    path.unlink(missing_ok=True)


def _bind(family: int, address: Any) -> socket.socket:
    sock = socket.socket(family, socket.SOCK_STREAM)
    try:
        if family == socket.AF_UNIX:
            sock.bind(str(address))
            os.chmod(address, SOCKET_MODE)
        else:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            sock.bind(address)
    except BaseException:
        sock.close()
        raise
    return sock


def _identity(path: Path) -> tuple[int, int] | None:
    try:
        st = path.stat()
    except OSError:
        return None
    return (st.st_dev, st.st_ino) if stat.S_ISSOCK(st.st_mode) else None


def serve(app: Starlette, *, socket_path: Path | None = None, tcp: tuple[str, int] | None = None, log_level: str = "info") -> None:
    """Run ``app`` until interrupted, on a Unix socket, on ``host:port``, or on both."""
    if socket_path is None and tcp is None:
        raise ValueError("give a socket_path, a tcp address or both")
    import uvicorn

    sockets: list[socket.socket] = []
    ours: tuple[int, int] | None = None  # the identity of the socket file we bound

    def cleanup() -> None:
        for sock in sockets:
            sock.close()
        if socket_path is not None and ours is not None and _identity(socket_path) == ours:
            socket_path.unlink(missing_ok=True)

    try:
        if socket_path is not None:
            socket_path.parent.mkdir(parents=True, exist_ok=True)
            prepare_unix_socket(socket_path)
            sockets.append(_bind(socket.AF_UNIX, socket_path))
            ours = _identity(socket_path)
        if tcp is not None:
            sockets.append(_bind(socket.AF_INET6 if ":" in tcp[0] else socket.AF_INET, tcp))
    except BaseException:
        cleanup()
        raise
    previous = None
    if socket_path is not None and threading.current_thread() is threading.main_thread():
        # uvicorn re-raises SIGTERM after its graceful shutdown, which would kill the process
        # before the ``finally`` below runs: clean up first, then terminate with the default action.
        def on_sigterm(signum: int, frame: Any) -> None:
            cleanup()
            signal.signal(signal.SIGTERM, signal.SIG_DFL)
            os.kill(os.getpid(), signal.SIGTERM)

        previous = signal.signal(signal.SIGTERM, on_sigterm)
    try:
        uvicorn.Server(uvicorn.Config(app, log_level=log_level, access_log=False)).run(sockets=sockets)
    finally:
        cleanup()
        if previous is not None:
            signal.signal(signal.SIGTERM, previous)
