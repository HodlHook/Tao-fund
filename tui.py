#!/usr/bin/env python3
"""
TAO Fund TUI — terminal control panel.
Usage: python3 tui.py
"""

import asyncio
import subprocess
import threading
from collections import deque
from pathlib import Path

from textual import work
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.message import Message
from textual.reactive import reactive
from textual.widgets import Footer, RichLog, Static

PROJECT_DIR = Path(__file__).parent
FRONTEND_DIR = PROJECT_DIR / "frontend"


# ── helpers ───────────────────────────────────────────────────────────────────

def _backend_running() -> bool:
    try:
        r = subprocess.run(
            ["docker", "ps", "--filter", "name=tao_api", "--format", "{{.Names}}"],
            capture_output=True, text=True, timeout=5,
        )
        return "tao_api" in r.stdout
    except Exception:
        return False


# ── messages ──────────────────────────────────────────────────────────────────

class LogLine(Message):
    def __init__(self, text: str) -> None:
        super().__init__()
        self.text = text


# ── status bar ────────────────────────────────────────────────────────────────

VIEWS = ["pipeline", "api", "frontend"]

class StatusBar(Static):
    """Single-line status bar: service states + active view."""

    DEFAULT_CSS = """
    StatusBar {
        height: 1;
        dock: top;
        background: $panel;
        padding: 0 1;
        color: $text;
    }
    """

    _be = reactive("stopped")
    _fe = reactive("stopped")
    _view = reactive("pipeline")

    def _icon(self, state: str) -> tuple[str, str]:
        return {
            "running": ("●", "green"),
            "busy":    ("◌", "yellow"),
            "stopped": ("○", "red"),
        }.get(state, ("○", "dim"))

    def _rebuild(self) -> None:
        bi, bc = self._icon(self._be)
        fi, fc = self._icon(self._fe)
        be_url = "  [dim]localhost:8000[/dim]" if self._be == "running" else ""
        fe_url = "  [dim]localhost:5173[/dim]" if self._fe == "running" else ""

        tabs = "  ".join(
            f"[bold reverse] {v} [/bold reverse]" if v == self._view
            else f"[dim]{v}[/dim]"
            for v in VIEWS
        )

        self.update(
            f"[{bc}]{bi}[/{bc}] backend{be_url}   "
            f"[{fc}]{fi}[/{fc}] frontend{fe_url}      "
            f"{tabs}"
        )

    def watch__be(self, _):  self._rebuild()
    def watch__fe(self, _):  self._rebuild()
    def watch__view(self, _): self._rebuild()

    def set_state(self, *, backend: str | None = None,
                  frontend: str | None = None, view: str | None = None) -> None:
        if backend  is not None: self._be   = backend
        if frontend is not None: self._fe   = frontend
        if view     is not None: self._view = view


# ── app ───────────────────────────────────────────────────────────────────────

class TaoTUI(App):
    TITLE    = "tao-fund"
    CSS_PATH = None

    CSS = """
    Screen   { background: $surface; }
    RichLog  { height: 1fr; padding: 0 1; border: tall $panel; margin: 0; }
    Footer   { height: 1; }
    """

    BINDINGS = [
        Binding("1",   "view('pipeline')",  "pipeline",      show=True),
        Binding("2",   "view('api')",        "api",           show=True),
        Binding("3",   "view('frontend')",   "frontend-log",  show=True),
        Binding("b",   "toggle_backend",     "backend on/off", show=True),
        Binding("f",   "toggle_frontend",    "frontend on/off", show=True),
        Binding("c",   "clear_log",          "clear",         show=True),
        Binding("q",   "quit",               "quit",          show=True),
    ]

    def __init__(self):
        super().__init__()
        self._fe_proc: asyncio.subprocess.Process | None = None
        self._fe_buf:  deque[str] = deque(maxlen=500)
        self._active_view = "pipeline"
        self._be_state  = "stopped"
        self._fe_state  = "stopped"
        self._stop_event = threading.Event()

    # ── layout ────────────────────────────────────────────────────────────────

    def compose(self) -> ComposeResult:
        yield StatusBar()
        yield RichLog(id="log", highlight=True, markup=True, wrap=True)
        yield Footer()

    def on_mount(self) -> None:
        self._poll_backend()
        self._status().set_state(view=self._active_view)
        self._stream_docker("tao_pipeline")

    # ── helpers ───────────────────────────────────────────────────────────────

    def _status(self) -> StatusBar:
        return self.query_one(StatusBar)

    def _richlog(self) -> RichLog:
        return self.query_one("#log", RichLog)

    def on_log_line(self, msg: LogLine) -> None:
        try:
            self._richlog().write(msg.text)
        except Exception:
            pass

    def _log(self, text: str) -> None:
        self.post_message(LogLine(text))

    def _set_be(self, state: str) -> None:
        self._be_state = state
        self._status().set_state(backend=state)

    def _set_fe(self, state: str) -> None:
        self._fe_state = state
        self._status().set_state(frontend=state)

    # ── view switching ────────────────────────────────────────────────────────

    def action_view(self, name: str) -> None:
        self._active_view = name
        self._status().set_state(view=name)
        log = self._richlog()
        if name in ("pipeline", "api"):
            container = "tao_pipeline" if name == "pipeline" else "tao_api"
            self._stream_docker(container)
        else:
            self._stop_docker_stream()
            log.clear()
            for line in self._fe_buf:
                log.write(line)
            if not self._fe_buf:
                msg = (
                    "[dim]frontend running — output will appear here[/dim]"
                    if self._fe_proc else
                    "[dim]frontend not running — press [bold]f[/bold] to start[/dim]"
                )
                log.write(msg)

    def action_clear_log(self) -> None:
        self._richlog().clear()

    # ── backend ───────────────────────────────────────────────────────────────

    def action_toggle_backend(self) -> None:
        if self._be_state == "running":
            self._do_stop_backend()
        else:
            self._do_start_backend()

    @work(thread=True)
    def _do_start_backend(self) -> None:
        self.call_from_thread(self._set_be, "busy")
        self._log("[yellow]▶ starting backend…[/yellow]")
        r = subprocess.run(
            ["docker", "compose", "up", "-d"],
            cwd=PROJECT_DIR, capture_output=True, text=True,
        )
        if r.returncode == 0:
            self._log("[green]✓ backend up  →  http://localhost:8000[/green]")
            self.call_from_thread(self._set_be, "running")
        else:
            self._log(f"[red]✗ start failed[/red]\n{r.stderr.strip()}")
            self.call_from_thread(self._set_be, "stopped")

    @work(thread=True)
    def _do_stop_backend(self) -> None:
        self.call_from_thread(self._set_be, "busy")
        self._log("[yellow]■ stopping backend…[/yellow]")
        r = subprocess.run(
            ["docker", "compose", "down"],
            cwd=PROJECT_DIR, capture_output=True, text=True,
        )
        if r.returncode == 0:
            self._log("[green]✓ backend down[/green]")
        else:
            self._log(f"[red]✗ stop failed[/red]\n{r.stderr.strip()}")
        self.call_from_thread(self._set_be, "stopped")

    @work(thread=True, exclusive=True, name="poll")
    def _poll_backend(self) -> None:
        while not self._stop_event.wait(6):
            try:
                running = _backend_running()
                if self._be_state != "busy":
                    new = "running" if running else "stopped"
                    if self._be_state != new:
                        self.call_from_thread(self._set_be, new)
            except Exception:
                pass

    # ── frontend ──────────────────────────────────────────────────────────────

    def action_toggle_frontend(self) -> None:
        if self._fe_state == "running":
            self._kill_frontend()
        else:
            self._run_frontend()

    @work(exclusive=True, name="frontend")
    async def _run_frontend(self) -> None:
        self._set_fe("busy")
        self._fe_buf.clear()
        self._log("[yellow]▶ starting frontend…[/yellow]")
        proc = None
        try:
            proc = await asyncio.create_subprocess_exec(
                "npm", "run", "dev",
                cwd=FRONTEND_DIR,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT,
            )
            self._fe_proc = proc
            self._set_fe("running")
            self._log("[green]✓ frontend up  →  http://localhost:5173[/green]")
            async for raw in proc.stdout:
                line = raw.decode(errors="replace").rstrip()
                self._fe_buf.append(line)
                if self._active_view == "frontend":
                    self._richlog().write(line)
            await proc.wait()
        except asyncio.CancelledError:
            if proc and proc.returncode is None:
                proc.terminate()
            raise
        except Exception as e:
            self._log(f"[red]frontend error: {e}[/red]")
        finally:
            self._fe_proc = None
            self._set_fe("stopped")
            self._log("[dim]frontend process ended[/dim]")

    def _kill_frontend(self) -> None:
        if self._fe_proc and self._fe_proc.returncode is None:
            self._fe_proc.terminate()
            self._log("[yellow]■ frontend stopped[/yellow]")

    # ── log streaming ─────────────────────────────────────────────────────────

    @work(exclusive=True, name="log-stream")
    async def _stream_docker(self, container: str) -> None:
        log = self._richlog()
        log.clear()
        log.write(f"[dim]↳ {container}[/dim]")
        proc = None
        try:
            proc = await asyncio.create_subprocess_exec(
                "docker", "logs", container, "-f", "--tail", "200",
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT,
            )
            async for raw in proc.stdout:
                log.write(raw.decode(errors="replace").rstrip())
        except asyncio.CancelledError:
            if proc and proc.returncode is None:
                proc.terminate()
            raise
        except Exception as e:
            log.write(f"[red]stream error: {e}[/red]")
            log.write("[dim]is the container running?[/dim]")

    @work(exclusive=True, name="log-stream")
    async def _stop_docker_stream(self) -> None:
        pass  # exclusive worker cancels the previous one

    # ── cleanup ───────────────────────────────────────────────────────────────

    async def on_unmount(self) -> None:
        self._stop_event.set()
        if self._fe_proc and self._fe_proc.returncode is None:
            self._fe_proc.terminate()
            try:
                await asyncio.wait_for(self._fe_proc.wait(), timeout=3)
            except asyncio.TimeoutError:
                self._fe_proc.kill()


if __name__ == "__main__":
    TaoTUI().run()
