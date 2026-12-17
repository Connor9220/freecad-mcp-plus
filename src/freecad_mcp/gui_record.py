# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 Billy Huddleston <billy@ivdc.com>
# SPDX-FileNotice: Part of MCP+.

"""Record the display FreeCAD runs on into an .mp4 (ffmpeg x11grab), whatever drives it.

One recording at a time: :func:`start`, then :func:`stop` encodes the final H.264 video
(faststart, at most MAX_WIDTH wide). X11 only (also XWayland apps on a nested display);
the MCP server must run on the same computer as FreeCAD. Every subprocess has a bounded
timeout.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import re
import shutil
import subprocess  # nosec B404
import tempfile
import time
from pathlib import Path
from typing import Any

from freecad_mcp.bridge.wire import work_dir

MAX_WIDTH = 1600
FPS = 30
_LOCAL_DISPLAY_RE = re.compile(r"^(?:unix)?:(\d+)(?:\.\d+)?$")
# X servers that only make a private test display, never someone's own screen (an RDP,
# VNC or ssh-forwarded display is a real screen even with a high number)
_TEST_SERVERS = ("Xvfb", "Xephyr")
_PROC = Path("/proc")


def is_nested(display: str | None) -> bool:
    """Whether ``display`` is a test display (an Xvfb or Xephyr here), not someone's screen."""
    m = _LOCAL_DISPLAY_RE.match(str(display or "").strip())
    if m is None:
        return False
    number = f":{m.group(1)}".encode()
    for proc in _PROC.glob("[0-9]*"):
        with contextlib.suppress(OSError):
            args = (proc / "cmdline").read_bytes().split(b"\0")
            if (
                Path(args[0].decode(errors="replace")).name in _TEST_SERVERS
                and number in args
            ):
                return True
    return False


def _run(cmd: list[str], timeout: float) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603 - fixed tool, no shell  # nosec B603
        cmd, capture_output=True, text=True, timeout=timeout, check=False
    )


def display_size(display: str) -> tuple[int, int]:
    """Current size of an X display, read with xdpyinfo."""
    r = _run(["xdpyinfo", "-display", display], 10)
    m = re.search(r"dimensions:\s+(\d+)x(\d+) pixels", r.stdout)
    if r.returncode != 0 or not m:
        raise RuntimeError(f"xdpyinfo -display {display} failed: {r.stderr.strip()}")
    return int(m.group(1)), int(m.group(2))


def probe_duration(path: Path) -> float:
    """Container duration in seconds (ffprobe)."""
    r = _run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "csv=p=0",
            str(path),
        ],
        30,
    )
    try:
        return float(r.stdout.strip())
    except ValueError as exc:
        raise RuntimeError(f"ffprobe {path}: {r.stderr.strip()}") from exc


class Recorder:
    """ffmpeg x11grab of one display into a raw mp4, stopped with 'q' on stdin."""

    def __init__(
        self, display: str, size: tuple[int, int], fps: int, path: Path
    ) -> None:
        self.display, self.size, self.fps, self.path = display, size, fps, path
        self.proc: subprocess.Popen[bytes] | None = None
        fd, name = tempfile.mkstemp(
            prefix="record-ffmpeg-", suffix=".log", dir=work_dir()
        )
        os.close(fd)
        self.log = Path(name)
        self.t_popen = 0.0

    def start(self, ready_timeout: float = 8.0) -> None:
        """Start ffmpeg and wait until it is capturing frames."""
        w, h = self.size
        cmd = [
            "ffmpeg", "-hide_banner", "-nostats", "-loglevel", "info", "-y",
            "-f", "x11grab", "-draw_mouse", "1", "-framerate", str(self.fps),
            "-video_size", f"{w}x{h}", "-i", self.display,
            "-vf", "crop=trunc(iw/2)*2:trunc(ih/2)*2",
            "-c:v", "libx264", "-preset", "ultrafast", "-crf", "16",
            "-pix_fmt", "yuv420p", str(self.path),
        ]  # fmt: skip
        with self.log.open("wb") as err:
            self.proc = subprocess.Popen(  # noqa: S603 - fixed tool, no shell  # nosec B603
                cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=err
            )
        self.t_popen = time.time()
        deadline = time.time() + ready_timeout
        while time.time() < deadline:
            if self.proc.poll() is not None:
                raise RuntimeError("ffmpeg exited at start:\n" + self.log_tail())
            if self.path.exists() and self.path.stat().st_size > 0:
                time.sleep(0.3)  # a few frames in
                return
            time.sleep(0.1)
        self.kill()
        raise RuntimeError("ffmpeg did not start capturing:\n" + self.log_tail())

    def stop(self, timeout: float = 20.0) -> float:
        """Stop cleanly ('q', then SIGINT, then kill). Returns the stop time."""
        t_stop = time.time()
        proc = self.proc
        if proc is None or proc.poll() is not None:
            return t_stop
        try:
            assert proc.stdin is not None  # noqa: S101 - opened with PIPE
            proc.stdin.write(b"q")
            proc.stdin.flush()
            proc.stdin.close()
        except OSError:
            pass
        try:
            proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            proc.send_signal(2)
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.kill()
        return t_stop

    def kill(self) -> None:
        """Kill ffmpeg (last resort)."""
        if self.proc is not None and self.proc.poll() is None:
            self.proc.kill()
            with contextlib.suppress(subprocess.TimeoutExpired):
                self.proc.wait(timeout=5)

    def log_tail(self, n: int = 15) -> str:
        """Last lines of the ffmpeg log."""
        try:
            return "\n".join(self.log.read_text(errors="replace").splitlines()[-n:])
        except OSError:
            return ""


def encode(raw: Path, out: Path, timeout: float) -> None:
    """Encode H.264 (faststart, at most MAX_WIDTH wide)."""
    cmd = [
        "ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", str(raw),
        "-vf", f"scale='min({MAX_WIDTH},iw)':-2:flags=lanczos",
        "-c:v", "libx264", "-preset", "medium", "-crf", "20",
        "-pix_fmt", "yuv420p", "-movflags", "+faststart", "-an", str(out),
    ]  # fmt: skip
    r = _run(cmd, timeout)
    if r.returncode != 0:
        raise RuntimeError(f"ffmpeg encode failed: {r.stderr.strip()[-800:]}")


_current: dict[str, Any] = {}


def recording() -> dict[str, Any] | None:
    """The recording in progress: {"output", "display", "t0"}, or None."""
    return dict(_current) if _current else None


async def start(display: str, platform: str, output: str) -> dict[str, Any]:
    """Start recording ``display`` into ``output`` (an .mp4 path)."""
    if _current:
        raise RuntimeError(f"already recording to {_current['output']}")
    if platform != "xcb":
        raise RuntimeError(
            f"recording needs FreeCAD on X11; it runs on {platform!r} (recording a Wayland "
            "screen is not supported yet)"
        )
    out = Path(output).expanduser().absolute()
    if out.suffix.lower() != ".mp4":
        raise ValueError("output must be an .mp4 path")
    for tool in ("ffmpeg", "ffprobe", "xdpyinfo"):
        if shutil.which(tool) is None:
            raise RuntimeError(f"{tool} is not installed")
    size = await asyncio.to_thread(display_size, display)
    out.parent.mkdir(parents=True, exist_ok=True)
    raw = out.with_name(out.stem + ".raw.mp4")
    rec = Recorder(display, size, FPS, raw)
    await asyncio.to_thread(rec.start)
    _current.update(rec=rec, output=str(out), display=display, t0=rec.t_popen)
    return {"recording": str(out), "display": display, "size": list(size)}


async def stop() -> dict[str, Any]:
    """Stop recording and encode the final video."""
    if not _current:
        raise RuntimeError("nothing is being recorded")
    rec, out = _current["rec"], Path(_current["output"])
    _current.clear()
    t_stop = await asyncio.to_thread(rec.stop)
    raw = rec.path
    raw_duration = await asyncio.to_thread(probe_duration, raw)
    try:
        await asyncio.to_thread(encode, raw, out, max(120.0, 4 * raw_duration))
        raw.unlink(missing_ok=True)
        rec.log.unlink(missing_ok=True)
        duration = await asyncio.to_thread(probe_duration, out)
    except Exception as exc:
        return {
            "output": str(raw),
            "duration_s": round(raw_duration, 2),
            "warning": str(exc),
        }
    return {
        "output": str(out),
        "duration_s": round(duration, 2),
        "t_start": t_stop - raw_duration,
    }
