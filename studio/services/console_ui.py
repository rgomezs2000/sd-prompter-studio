"""Console and notebook interface helpers.

This module intentionally has no Django dependency so it can be used by the
local installers *before* Django is installed, by management commands and by
Jupyter/Colab/Kaggle/Lightning kernels.

It provides:

* :class:`ConsoleUI`: a phased status line with progress bars, a console log,
  warning/error capture and a final summary.  In a Jupyter kernel the same object
  renders a small HTML panel instead of writing to stdout.
* :func:`widget_form`: an optional ``ipywidgets`` form with masked password
  fields and a run button for notebooks whose frontend does not support native
  ``#@param`` forms (Lightning/JupyterLab).

The UI is deliberately standard-library only (ipywidgets and IPython are
imported lazily when running in a notebook).
"""

from __future__ import annotations

import html
import os
import re
import shlex
import subprocess
import sys
import time
from contextlib import contextmanager
from typing import Any, Dict, Iterator, List, Mapping, Optional, Sequence

_ANSI_RE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
_WARNING_RE = re.compile(
    r"(?i)(?:^|[\s:\[(])(?:warning|warn|aviso)(?:\b|:)|warnings\.warn|UserWarning|DeprecationWarning|FutureWarning"
)
_ERROR_RE = re.compile(
    r"(?i)(?:^|[\s:\[(])(?:error(?:es)?|critical|fatal|traceback)(?:\b|:)|Exception:|ModuleNotFoundError|ImportError"
)
_PRINCIPAL_URL_RE = re.compile(
    r"(?i)^\s*principal\s*:\s*(?P<url>https?://\S+)(?:\s*\((?P<label>[^)]+)\))?\s*$"
)
_NAMED_URL_RE = re.compile(
    r"(?i)^\s*(?P<label>url\s+de\s+colab\s*\(proxy\)|interno|interna|local|proxy|t[uú]nel(?:\s*\((?P<kind>[^)]+)\))?)\s*:\s*(?P<url>https?://\S+)"
)
_REPORT_LINE_RE = re.compile(
    r"(?i)^\s*(?:sd\s+prompter\s+studio|entorno|interno|local|proxy|t[uú]nel|url\s+de\s+colab)\b"
)
_MAX_LOGS = 500
_MAX_ISSUES = 50
_PANEL_LOGS = 200


class ConsoleCommandError(RuntimeError):
    """A command launched through :class:`ConsoleUI` returned non-zero.

    The command output and detected warnings/errors have already been rendered
    through the UI before this exception is raised.
    """

    def __init__(self, message: str, returncode: int = 1):
        super().__init__(message)
        self.returncode = int(returncode)


def strip_ansi(value: str) -> str:
    return _ANSI_RE.sub("", str(value or ""))


def detect_environment() -> str:
    """Best-effort cloud/local environment label (does not import Django)."""

    if os.environ.get("COLAB_GPU") or os.environ.get("COLAB_TPU_ADDR") or os.environ.get("COLAB_RELEASE_TAG"):
        return "colab"
    if os.environ.get("KAGGLE_KERNEL_RUN_TYPE") or os.environ.get("KAGGLE_URL_BASE"):
        return "kaggle"
    if os.environ.get("LIGHTNING_APP_STATE_URL") or os.environ.get("LIGHTNING_STUDIO") or os.environ.get("LIGHTNING_CLOUD_PROJECT_ID"):
        return "lightning"
    return "local"


def environment_label(environment: Optional[str] = None) -> str:
    labels = {
        "colab": "Google Colab",
        "kaggle": "Kaggle",
        "lightning": "Lightning.ai",
        "local": "Local",
    }
    return labels.get(str(environment or detect_environment()), str(environment or "Local"))


def running_in_notebook() -> bool:
    """Return True when executing inside a Jupyter/Colab/Kaggle kernel."""

    try:
        from IPython import get_ipython  # type: ignore
    except Exception:
        return False
    try:
        shell = get_ipython()
    except Exception:
        return False
    if shell is None:
        return False
    try:
        return shell.__class__.__name__ in {"ZMQInteractiveShell", "Shell", "SHELL"} or bool(getattr(shell, "kernel", None))
    except Exception:
        return False


def _trim_issue(message: str, limit: int = 500) -> str:
    clean = " ".join(str(message or "").split())
    return clean if len(clean) <= limit else clean[: limit - 1] + "…"


def _remember(items: List[str], message: str, limit: int = _MAX_ISSUES) -> None:
    clean = _trim_issue(message)
    if not clean or clean in items:
        return
    if len(items) < limit:
        items.append(clean)


def _as_command(command: Any) -> List[str]:
    if isinstance(command, (str, bytes, os.PathLike)):
        text = os.fspath(command) if isinstance(command, os.PathLike) else command.decode() if isinstance(command, bytes) else str(command)
        return shlex.split(text, posix=(os.name != "nt"))
    return [str(part) for part in command]


class ConsoleUI:
    """Phased console/notebook status UI.

    Typical use::

        ui = ConsoleUI("Instalación", total=3)
        with ui.phase("Comprobar Python"):
            ...
        with ui.phase("Instalar dependencias"):
            ui.run([sys.executable, "-m", "pip", "install", "-r", "requirements.txt"])
        with ui.phase("Verificar"):
            ui.run([sys.executable, "manage.py", "check"])
        result = ui.finish("Instalación completa")

    In a notebook a small HTML panel is displayed and updated in place.  In a
    terminal the same object prints a header, phased progress bars and a final
    status summary.  Child output is streamed into the console area; lines
    matching warning/error patterns are collected and included in the summary.
    """

    def __init__(
        self,
        title: str = "SD Prompter Studio",
        *,
        notebook: Optional[bool] = None,
        stream: Any = None,
        output: Any = None,
        total: int = 0,
        details: str = "",
        environment: Optional[str] = None,
    ) -> None:
        self.title = str(title or "SD Prompter Studio")
        self.notebook = running_in_notebook() if notebook is None else bool(notebook)
        self.stream = stream if stream is not None else sys.stdout
        self.output = output
        self.total = max(0, int(total or 0))
        self.step = 0
        self.percent = 0.0
        self.state = "running"
        self.current = "Preparando"
        self.details = str(details or "")
        self.environment = str(environment or detect_environment())
        self.logs: List[str] = []
        self.warnings: List[str] = []
        self.errors: List[str] = []
        self.finished = False
        self.message = ""
        self.public_url = ""
        self.public_url_kind = ""
        self.public_urls: Dict[str, str] = {}
        self.primary_url = ""
        self.primary_label = ""
        self._started = time.monotonic()
        self._last_render = 0.0
        self._plain = os.environ.get("STUDIO_CONSOLE_PLAIN") == "1"
        self._color = (
            not self.notebook
            and not self._plain
            and bool(getattr(self.stream, "isatty", lambda: False)())
            and os.environ.get("NO_COLOR") is None
            and (os.name != "nt" or bool(os.environ.get("WT_SESSION") or os.environ.get("TERM_PROGRAM")))
        )
        self._header_printed = False
        self._render(force=True)

    # ------------------------------------------------------------------
    # Public state helpers
    # ------------------------------------------------------------------
    def set_total(self, total: int) -> None:
        self.total = max(0, int(total or 0))
        if self.total and not self.finished:
            self.percent = max(0.0, min(100.0, (min(self.step, self.total) / self.total) * 100.0))
        self._render(force=True)

    def update(self, percent: Optional[float] = None, *, label: Optional[str] = None, details: Optional[str] = None) -> None:
        """Manually advance the progress bar (useful for file downloads)."""

        if percent is not None:
            self.percent = max(0.0, min(100.0, float(percent)))
        if label:
            self.current = str(label)
        if details is not None:
            self.details = str(details)
        self.state = "running"
        self._render()

    def info(self, message: str) -> None:
        text = _trim_issue(message, limit=2000)
        if not text:
            return
        self._append_log(text)
        self._register_public_url(text)
        self._emit_issue("info", text)
        self._render(force=True)

    def warning(self, message: str) -> None:
        text = _trim_issue(message, limit=1000)
        if not text:
            return
        _remember(self.warnings, text)
        self._append_log("Aviso: " + text)
        self._emit_issue("warning", "Aviso: " + text)
        self._render(force=True)

    def error(self, message: str) -> None:
        text = _trim_issue(message, limit=1000)
        if not text:
            return
        _remember(self.errors, text)
        self._append_log("Error: " + text)
        self._emit_issue("error", "Error: " + text)
        self._render(force=True)

    def console_line(self, line: str, *, echo: bool = True, check_issues: bool = True) -> None:
        clean = strip_ansi(str(line or "")).strip("\r\n")
        if not clean:
            return
        force_render = False
        for part in clean.replace("\r", "\n").splitlines():
            part = part.rstrip()
            if not part:
                continue
            self._append_log(part)
            if self._register_public_url(part):
                force_render = True
            if check_issues:
                if _WARNING_RE.search(part):
                    _remember(self.warnings, part)
                    force_render = True
                if _ERROR_RE.search(part):
                    _remember(self.errors, part)
                    force_render = True
            if _REPORT_LINE_RE.match(part):
                force_render = True
            if echo and not self.notebook:
                self._write(self._prefix_console(part))
        self._render(force=force_render)

    def _register_public_url(self, text: str) -> bool:
        line = str(text or "").strip()
        primary = _PRINCIPAL_URL_RE.match(line)
        if primary:
            self.primary_url = primary.group("url").rstrip(".,;")
            self.primary_label = str(primary.group("label") or "").strip()
            self.public_url = self.primary_url
            return True
        match = _NAMED_URL_RE.match(line)
        if not match:
            return False
        url = match.group("url").rstrip(".,;")
        label = match.group("label").lower()
        if label.startswith("url de colab") or label == "proxy":
            key = "proxy"
        elif label in {"interno", "interna", "local"}:
            key = "internal"
        elif label.startswith("túnel") or label.startswith("tunel"):
            kind = str(match.group("kind") or "").lower()
            if "gradio" in kind:
                key = "gradio"
            elif "pinggy" in kind:
                key = "pinggy"
            elif "cloudflare" in kind:
                key = "cloudflare"
            elif "ngrok" in kind:
                key = "ngrok"
            else:
                key = "tunnel"
        else:
            return False
        self.public_urls[key] = url
        if not self.primary_url:
            self.public_url = url
            self.public_url_kind = key
        return True

    def result(self) -> Dict[str, Any]:
        return {
            "ok": not self.errors,
            "state": self.state,
            "step": self.step,
            "total": self.total,
            "percent": self.percent,
            "message": self.message,
            "warnings": list(self.warnings),
            "errors": list(self.errors),
        }

    def finish(
        self,
        message: str = "",
        *,
        state: Optional[str] = None,
        raise_on_error: bool = False,
    ) -> Dict[str, Any]:
        if self.finished and not message and state is None:
            return self.result()
        if state is None:
            if self.errors:
                state = "error"
            elif self.warnings:
                state = "warning"
            else:
                state = "ok"
        self.state = str(state)
        self.message = str(message or self.message or "")
        if self.state in {"ok", "warning"}:
            self.percent = 100.0
        self.finished = True
        self._render(force=True)
        if not self.notebook:
            self._render_cli_summary()
        if raise_on_error and self.errors:
            raise ConsoleCommandError(self.errors[-1], 1)
        return self.result()

    def panel_html(self) -> str:
        """Return the notebook panel HTML (also used by tests)."""

        state = self.state
        state_labels = {
            "running": "En ejecución",
            "ok": "Completado",
            "warning": "Completado con avisos",
            "error": "Con errores",
            "stopped": "Detenido",
        }
        colors = {
            "running": "#0d6efd",
            "ok": "#198754",
            "warning": "#b58100",
            "error": "#dc3545",
            "stopped": "#6c757d",
        }
        color = colors.get(state, "#6c757d")
        percent = max(0.0, min(100.0, float(self.percent or 0)))
        bar_width = f"{percent:.1f}%"
        bar_animation = ""
        panel_style = ""
        if state == "running":
            bar_animation = (
                "background-image:linear-gradient(45deg,rgba(255,255,255,.25) 25%,transparent 25%,"
                "transparent 50%,rgba(255,255,255,.25) 50%,rgba(255,255,255,.25) 75%,transparent 75%,"
                "transparent);background-size:16px 16px;animation:sp-nb-stripes 1s linear infinite;"
            )
            panel_style = "<style>@keyframes sp-nb-stripes{from{background-position:0 0}to{background-position:16px 0}}</style>"
        if self.total and self.step:
            phase_text = f"Fase {min(self.step, self.total)}/{self.total}: {html.escape(self.current)}"
        else:
            phase_text = html.escape(self.current)
        env = html.escape(environment_label(self.environment))
        title = html.escape(self.title)
        details = f" · {html.escape(self.details)}" if self.details else ""
        logs = self.logs[-_PANEL_LOGS:]
        omitted = max(0, len(self.logs) - len(logs))
        console = "\n".join([f"… {omitted} línea(s) anteriores omitidas"] if omitted else [])
        if logs:
            console = (console + "\n" if console else "") + "\n".join(logs)
        issues = ""
        if self.warnings or self.errors:
            issue_bits: List[str] = []
            if self.warnings:
                issue_bits.append(f"<span style='color:#b58100'>Avisos: {len(self.warnings)}</span>")
            if self.errors:
                issue_bits.append(f"<span style='color:#dc3545'>Errores: {len(self.errors)}</span>")
            issues = " · ".join(issue_bits)
            last_issues: List[str] = []
            for label, entries, color_issue in (
                ("Aviso", self.warnings[-3:], "#b58100"),
                ("Error", self.errors[-3:], "#dc3545"),
            ):
                for entry in entries:
                    last_issues.append(
                        f"<div style='color:{color_issue}'><strong>{label}:</strong> {html.escape(entry)}</div>"
                    )
            if last_issues:
                issues += "<div style='margin-top:6px;font-size:12px'>" + "".join(last_issues) + "</div>"
        finished_note = ""
        if self.finished and self.message:
            finished_note = f"<div style='margin-top:6px'><strong>{html.escape(self.message)}</strong></div>"
        console_html = html.escape(console) if console else "Sin salida todavía."
        public_block = ""
        public_rows = []
        shown_urls: set[str] = set()
        if self.primary_url:
            safe_primary = html.escape(self.primary_url, quote=True)
            suffix = f" ({html.escape(self.primary_label)})" if self.primary_label else ""
            public_rows.append(
                f'<div style="margin-top:4px;"><strong>URL principal{suffix}:</strong> '
                f'<a href="{safe_primary}" target="_blank" rel="noopener noreferrer">{safe_primary}</a></div>'
            )
            shown_urls.add(self.primary_url)
        ordered = (
            ("proxy", "URL pública (Proxy)"),
            ("gradio", "URL pública (Gradio)"),
            ("pinggy", "URL pública (Pinggy)"),
            ("cloudflare", "URL pública (Cloudflare)"),
            ("ngrok", "URL pública (ngrok)"),
            ("tunnel", "URL pública (Túnel)"),
            ("internal", "URL interna (VM)"),
        )
        for key, label in ordered:
            url = self.public_urls.get(key, "")
            if not url or url in shown_urls:
                continue
            safe_url = html.escape(url, quote=True)
            public_rows.append(
                f'<div style="margin-top:4px;"><strong>{label}:</strong> '
                f'<a href="{safe_url}" target="_blank" rel="noopener noreferrer">{safe_url}</a></div>'
            )
            shown_urls.add(url)
        if public_rows:
            public_block = (
                '<div style="margin-top:6px;font-size:12px;word-break:break-all;">'
                + "".join(public_rows)
                + "</div>"
            )
        issue_block = (
            '<div style="font-size:12px;margin-top:6px;">' + issues + "</div>"
            if issues
            else ""
        )
        return f"""{panel_style}
<div class="sp-nb-panel" role="status" aria-live="polite" style="border:1px solid rgba(128,128,128,.35);border-radius:10px;padding:12px 14px;margin:6px 0;background:rgba(128,128,128,.06);color:inherit;font-family:system-ui,-apple-system,'Segoe UI',sans-serif;">
  <div style="display:flex;flex-wrap:wrap;gap:8px;align-items:center;justify-content:space-between;">
    <strong style="font-size:15px;">{title}</strong>
    <span style="font-size:12px;opacity:.8;">{env}{details}</span>
  </div>
  <div style="display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin-top:8px;font-size:13px;">
    <span style="display:inline-block;padding:2px 8px;border-radius:999px;background:{color};color:white;">{html.escape(state_labels.get(state, state))}</span>
    <span>{phase_text}</span>
    <span style="margin-left:auto;font-variant-numeric:tabular-nums;">{percent:.0f}%</span>
  </div>
  <div style="height:10px;border-radius:999px;background:rgba(128,128,128,.18);overflow:hidden;margin-top:7px;" role="progressbar" aria-valuemin="0" aria-valuemax="100" aria-valuenow="{percent:.0f}">
    <div style="height:100%;width:{bar_width};background:{color};{bar_animation}transition:width .15s ease;"></div>
  </div>
  {public_block}
  {issue_block}
  {finished_note}
  <div style="margin-top:8px;">
    <div style="font-size:12px;opacity:.8;font-weight:600;">Consola</div>
    <pre style="margin:6px 0 0;padding:8px;max-height:280px;overflow:auto;white-space:pre-wrap;font-size:12px;line-height:1.35;background:rgba(128,128,128,.12);border-radius:6px;">{console_html}</pre>
  </div>
</div>
""".strip()

    # ------------------------------------------------------------------
    # Phases and commands
    # ------------------------------------------------------------------
    @contextmanager
    def phase(self, label: str, *, details: str = "") -> Iterator["ConsoleUI"]:
        self.step += 1
        self.current = str(label or f"Fase {self.step}")
        if details:
            self.details = str(details)
        self.state = "running"
        if self.total:
            self.percent = max(self.percent, (max(self.step - 1, 0) / self.total) * 100.0)
        self._render(force=True)
        if not self.notebook and not self._plain:
            self._print_cli_progress()
        try:
            yield self
        except BaseException as exc:
            if self.state != "stopped":
                self.state = "error"
            if not isinstance(exc, ConsoleCommandError):
                self.error(f"{self.current}: {exc}")
            self._render(force=True)
            raise
        else:
            if self.total:
                self.percent = max(self.percent, (min(self.step, self.total) / self.total) * 100.0)
            self._render(force=True)
            if not self.notebook and not self._plain:
                self._print_cli_progress()

    def run(
        self,
        command: Sequence[str] | str,
        *,
        cwd: Optional[str] = None,
        env: Optional[Mapping[str, str]] = None,
        label: str = "",
        check: bool = True,
        shell: bool = False,
    ) -> subprocess.CompletedProcess:
        """Run a command, streaming its output into the console panel."""

        argv = _as_command(command)
        if label:
            self.current = str(label)
            self._render(force=True)
        env_map = dict(os.environ)
        if env:
            env_map.update({str(key): str(value) for key, value in env.items() if value is not None})
        env_map["PYTHONUNBUFFERED"] = "1"
        # The child output is decoded as UTF-8 below; force the same encoding
        # for Windows subprocesses instead of relying on the console code page.
        env_map["PYTHONUTF8"] = "1"
        env_map["PYTHONIOENCODING"] = "utf-8"
        if self.notebook:
            env_map["STUDIO_CONSOLE_PLAIN"] = "1"
        if not shell:
            display_command = " ".join(shlex.quote(part) for part in argv) if os.name != "nt" else " ".join(argv)
        else:
            display_command = str(command)
        self.console_line("$ " + display_command)
        self._render(force=True)
        try:
            process = subprocess.Popen(
                command if shell else argv,
                cwd=cwd,
                env=env_map,
                shell=shell,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
            )
        except OSError as exc:
            self.error(f"No se pudo iniciar el comando: {exc}")
            if check:
                raise ConsoleCommandError(str(exc), 127) from exc
            return subprocess.CompletedProcess(argv, 127, "", str(exc))
        output_lines: List[str] = []
        command_errors: List[str] = []
        try:
            assert process.stdout is not None
            for raw_line in process.stdout:
                clean = strip_ansi(raw_line).rstrip("\r\n")
                output_lines.append(clean)
                if clean.strip() == "SD Prompter Studio":
                    # The server prints this header only after the tunnels
                    # were generated and Django is listening.  Mark the
                    # surrounding notebook cell as running at that point,
                    # not before.
                    self.update(100, label="Servidor en ejecución")
                self.console_line(clean)
                if _ERROR_RE.search(clean):
                    command_errors.append(clean)
            returncode = process.wait()
        except KeyboardInterrupt:
            self._stop_process(process)
            self.state = "stopped"
            self.current = "Detenido por el usuario"
            self._append_log("Comando interrumpido por el usuario.")
            self._render(force=True)
            raise
        finally:
            try:
                if process.stdout is not None:
                    process.stdout.close()
            except Exception:
                pass
        if returncode != 0:
            message = f"El comando terminó con código {returncode}: {display_command}"
            if not command_errors:
                self.error(message)
            else:
                _remember(self.errors, message)
            if check:
                raise ConsoleCommandError(message, returncode)
        return subprocess.CompletedProcess(argv, returncode, "\n".join(output_lines), "")

    # ------------------------------------------------------------------
    # Rendering: notebook and CLI
    # ------------------------------------------------------------------
    def _append_log(self, line: str) -> None:
        if len(self.logs) >= _MAX_LOGS:
            self.logs = self.logs[-(_MAX_LOGS - 1) :]
        self.logs.append(line)

    def _render(self, *, force: bool = False) -> None:
        if not self.notebook:
            self._render_cli_initial()
            return
        now = time.monotonic()
        if not force and now - self._last_render < 0.15:
            return
        self._last_render = now
        try:
            from IPython.display import HTML, clear_output, display  # type: ignore
        except Exception:
            return
        markup = HTML(self.panel_html())
        if self.output is not None:
            try:
                self.output.clear_output(wait=True)
                with self.output:
                    display(markup)
                return
            except Exception:
                pass
        try:
            clear_output(wait=True)
            display(markup)
        except Exception:
            return

    def _render_cli_initial(self) -> None:
        if self._header_printed:
            return
        self._header_printed = True
        self._write(self._tag("cyan", "=== " + self.title + " ===") + "\n")
        self._write(self._dims + f"Entorno: {environment_label(self.environment)}\n")

    def _print_cli_progress(self) -> None:
        if self.total:
            filled = int(round(22 * max(0.0, min(100.0, self.percent)) / 100.0))
            bar = "#" * filled + "-" * (22 - filled)
            phase = f"Fase {min(self.step, self.total)}/{self.total}"
            self._write(f"{self._dims}[{bar}] {self.percent:3.0f}%  {phase} · {self.current}\n")
        else:
            self._write(f"{self._dims}[Fase {self.step}] {self.current}\n")

    def _render_cli_summary(self) -> None:
        state = self.state
        state_word = {
            "ok": "COMPLETADO",
            "warning": "COMPLETADO CON AVISOS",
            "error": "CON ERRORES",
            "stopped": "DETENIDO",
            "running": "EN EJECUCIÓN",
        }.get(state, state.upper())
        color = {"ok": "green", "warning": "yellow", "error": "red", "stopped": "dim"}.get(state, "dim")
        message = self.message or self.current or self.title
        self._write(self._tag(color, f"[{state_word}]") + " " + message + "\n")
        if self.warnings:
            self._write(self._tag("yellow", f"Avisos detectados: {len(self.warnings)}") + "\n")
            for item in self.warnings[-5:]:
                self._write(self._dims + "  - " + item + "\n")
            if len(self.warnings) > 5:
                self._write(self._dims + f"  … y {len(self.warnings) - 5} aviso(s) más\n")
        if self.errors:
            self._write(self._tag("red", f"Errores detectados: {len(self.errors)}") + "\n")
            for item in self.errors[-5:]:
                self._write(self._dims + "  - " + item + "\n")
            if len(self.errors) > 5:
                self._write(self._dims + f"  … y {len(self.errors) - 5} error(es) más\n")
        elapsed = time.monotonic() - self._started
        self._write(self._dims + f"Duración: {elapsed:.1f}s\n")

    def _write(self, text: str) -> None:
        try:
            self.stream.write(text)
            self.stream.flush()
        except Exception:
            pass

    def _emit_issue(self, level: str, text: str) -> None:
        if self.notebook:
            return
        color = {"info": "dim", "warning": "yellow", "error": "red"}.get(level, "dim")
        self._write(self._tag(color, f"[{level.upper()}]") + " " + text + "\n")

    def _prefix_console(self, text: str) -> str:
        return self._dims + "   " + text + "\n"

    @property
    def _dims(self) -> str:
        return "\033[2m" if self._color else ""

    def _tag(self, color: str, text: str) -> str:
        if not self._color:
            return strip_ansi(text)
        codes = {"green": "32", "yellow": "33", "red": "31", "dim": "2", "cyan": "36"}
        return f"\033[{codes.get(color, '0')}m{text}\033[0m"

    def _stop_process(self, process: subprocess.Popen) -> None:
        if process.poll() is not None:
            return
        try:
            process.terminate()
        except Exception:
            pass
        try:
            process.wait(timeout=8)
        except subprocess.TimeoutExpired:
            try:
                process.kill()
            except Exception:
                pass
            try:
                process.wait(timeout=5)
            except Exception:
                pass


# ---------------------------------------------------------------------------
# Optional ipywidgets forms (Lightning/JupyterLab fallback for native #@param)
# ---------------------------------------------------------------------------
def widget_form(
    title: str,
    fields: Sequence[Mapping[str, Any]],
    on_run: Any,
    *,
    total: int = 1,
    run_label: str = "Ejecutar",
    intro: str = "",
    details: str = "",
    environment: Optional[str] = None,
) -> Any:
    """Render an ipywidgets form and run ``on_run(values, ui)`` on click.

    Supported field kinds: ``text``, ``password``, ``textarea``, ``bool``,
    ``int`` and ``select``.  Values are collected before calling ``on_run``;
    password fields are cleared after submission so tokens do not linger in the
    widget state.  The action receives a :class:`ConsoleUI` bound to an
    ``ipywidgets.Output`` so progress, console output and errors stay inside the
    cell without erasing the form.
    """

    try:
        import ipywidgets as widgets  # type: ignore
        from IPython.display import HTML, display  # type: ignore
    except Exception as exc:  # pragma: no cover - depends on the notebook image
        raise RuntimeError(
            "Las interfaces con widgets requieren ipywidgets. Ejecuta "
            "'%pip install ipywidgets' o usa el formulario nativo del cuaderno."
        ) from exc

    controls: Dict[str, Any] = {}
    rows: List[Any] = []
    for field in fields:
        name = str(field.get("name") or "")
        if not name:
            continue
        kind = str(field.get("kind") or "text").lower()
        label = str(field.get("label") or name)
        value = field.get("value", "")
        help_text = str(field.get("help") or "")
        if kind == "bool":
            control = widgets.Checkbox(value=bool(value), description=label, indent=False, layout=widgets.Layout(width="100%"))
        elif kind == "int":
            control = widgets.BoundedIntText(
                value=int(value or 0),
                min=int(field.get("min", 0)),
                max=int(field.get("max", 100000)),
                step=int(field.get("step", 1)),
                description=label,
                layout=widgets.Layout(width="100%"),
            )
        elif kind == "password":
            control = widgets.Password(value=str(value), description=label, layout=widgets.Layout(width="100%"))
        elif kind == "textarea":
            control = widgets.Textarea(
                value=str(value),
                description=label,
                placeholder=str(field.get("placeholder") or ""),
                layout=widgets.Layout(width="100%", height="90px"),
            )
        elif kind == "select":
            options = field.get("options") or []
            control = widgets.Dropdown(options=options, value=value if value is not None else None, description=label, layout=widgets.Layout(width="100%"))
        else:
            control = widgets.Text(
                value=str(value),
                description=label,
                placeholder=str(field.get("placeholder") or ""),
                layout=widgets.Layout(width="100%"),
            )
        controls[name] = control
        if help_text and kind != "bool":
            rows.append(widgets.HTML(f"<div style='font-size:12px;opacity:.75;margin:-2px 0 4px 0;'>{html.escape(help_text)}</div>"))
        rows.append(control)

    out = widgets.Output()
    button = widgets.Button(description=run_label, button_style="primary", icon="play")
    reset = widgets.Button(description="Restablecer", icon="rotate")

    def collect() -> Dict[str, Any]:
        values: Dict[str, Any] = {}
        for field in fields:
            name = str(field.get("name") or "")
            control = controls.get(name)
            if control is None:
                continue
            values[name] = control.value
        return values

    def click(_button: Any) -> None:
        values = collect()
        out.clear_output()
        ui = ConsoleUI(title, notebook=True, output=out, total=total, details=details, environment=environment)
        button.disabled = True
        try:
            on_run(values, ui)
            if not ui.finished:
                ui.finish("Proceso completado")
        except KeyboardInterrupt:
            ui.state = "stopped"
            ui.finish("Detenido por el usuario", state="stopped")
        except Exception as exc:
            ui.error(str(exc))
            ui.finish("Proceso con errores", state="error")
        finally:
            for field in fields:
                if str(field.get("kind") or "").lower() == "password":
                    control = controls.get(str(field.get("name") or ""))
                    if control is not None:
                        control.value = ""
            button.disabled = False

    def reset_values(_button: Any) -> None:
        for field in fields:
            name = str(field.get("name") or "")
            control = controls.get(name)
            if control is None:
                continue
            control.value = field.get("value", "")

    button.on_click(click)
    reset.on_click(reset_values)
    if intro:
        display(HTML(f"<div style='font-size:13px;margin:4px 0 8px 0'>{intro}</div>"))
    display(widgets.VBox(rows + [widgets.HBox([button, reset]), out]))
    return controls
