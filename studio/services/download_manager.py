"""Persistent, resumable direct-download queue.

The queue is file-backed (no database).  In ``inline`` mode (the local default)
downloads run in daemon threads inside the Django process.  In ``worker`` mode
(``STUDIO_QUEUE_MODE=worker``) the web process only manages job state and a
separate process runs ``manage.py studio_queue_worker``, which polls the same
``queue.json`` and performs the downloads; pause/cancel requests travel through
a per-job ``control`` field, and stale jobs are recovered defensively.

A job can be paused, resumed, cancelled or retried.  When a download is
interrupted/restarted, resume uses the server's ``Range`` support with the
stored ``ETag``/``Last-Modified`` validator; if the server ignores the range
the partial file is discarded and the download restarts safely.
"""

from __future__ import annotations

import copy
import os
import re
import subprocess
import threading
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from django.conf import settings

from .assets import register_existing_file, update_asset
from .download_tools import build_tool_command, external_engine_plan
from .hardware import low_memory_active
from .hub import (
    _filename_from_response,
    _open_download,
    _validate_download_url,
    provider_for_url,
    resolve_share_url,
)
from .settings_store import load_settings
from .storage import ASSET_TYPES, ensure_dirs, read_json, utc_now, write_json

QUEUE_VERSION = 1
TERMINAL_STATUSES = {"done", "error", "canceled", "interrupted"}
# Defensive recovery when the queue worker process dies: a downloading job that
# has not reported progress for this long is marked interrupted, and a cancel
# request that the worker never acknowledged is finalized as canceled.
STALE_DOWNLOAD_SECONDS = 300
STALE_CANCEL_SECONDS = 120
# An external tool that makes no measurable file progress for this long is
# terminated and reported as an error (aria2c/wget/gdown may otherwise wait
# indefinitely on a stalled connection).
TOOL_STALL_SECONDS = 900
STATUS_LABELS = {
    "queued": "En cola",
    "downloading": "Descargando",
    "paused": "Pausada",
    "canceling": "Cancelando",
    "cancelling": "Cancelando",
    "done": "Completada",
    "error": "Error",
    "canceled": "Cancelada",
    "interrupted": "Interrumpida",
}


class DownloadStreamError(Exception):
    """Internal error while streaming a direct download."""


def _now() -> str:
    return utc_now()


def _sanitize_display_url(url: str) -> str:
    try:
        parsed = urlsplit(url or "")
        host = parsed.hostname or ""
        if parsed.port:
            host = f"{host}:{parsed.port}"
        return urlunsplit((parsed.scheme, host, parsed.path, "", ""))
    except ValueError:
        return ""


def _content_length(headers) -> int | None:
    raw = headers.get("Content-Length")
    if raw is None:
        return None
    try:
        value = int(raw)
        return value if value >= 0 else None
    except (TypeError, ValueError):
        return None


def _content_range(headers) -> tuple[int, int | None] | None:
    raw = headers.get("Content-Range") or ""
    match = re.match(r"bytes\s+(\d+)-(\d+)/(\d+|\*)", raw, re.I)
    if not match:
        return None
    start = int(match.group(1))
    end = int(match.group(2))
    total = None if match.group(3) == "*" else int(match.group(3))
    if end < start:
        return None
    return start, total


def _max_download_bytes() -> int:
    try:
        limit_mb = float(load_settings().get("max_download_mb", 0) or 0)
    except (TypeError, ValueError):
        limit_mb = 0.0
    return int(max(0.0, min(1048576.0, limit_mb)) * 1024 * 1024)


def _max_download_label(limit_bytes: int) -> str:
    megabytes = limit_bytes / (1024 * 1024)
    return f"{megabytes:g} MB"


def _progress_value(done: int, total: int) -> float | None:
    if not total:
        return None
    return round(max(0.0, min(100.0, done * 100.0 / total)), 1)


def _base_job(job_id: str, url: str, *, asset_type: str, display_name: str, license: str, adult: bool) -> dict:
    now = _now()
    return {
        "id": job_id,
        "url": url,
        "provider": provider_for_url(url) or "url",
        "asset_type": asset_type,
        "display_name": display_name,
        "license": license,
        "adult": bool(adult),
        "status": "queued",
        # Cross-process control signal ("", "pause" or "cancel"); written by
        # the web process in worker mode and consumed by the queue worker.
        "control": "",
        "bytes_total": 0,
        "bytes_done": 0,
        "progress": None,
        "speed_bps": None,
        "filename": "",
        "content_type": "",
        "etag": "",
        "last_modified": "",
        "final_url": "",
        "engine": "",
        "engine_note": "",
        "asset_id": "",
        "asset_name": "",
        "error": "",
        "attempts": 0,
        "created_at": now,
        "started_at": "",
        "updated_at": now,
        "completed_at": "",
    }


class DownloadManager:
    def __init__(self, data_dir: str, *, threaded: bool = True, external_controls: bool = False):
        ensure_dirs()
        self.data_dir = str(data_dir)
        self.queue_path = Path(settings.STUDIO_DOWNLOADS_DIR) / "queue.json"
        self.parts_dir = Path(settings.STUDIO_DOWNLOADS_DIR) / "parts"
        self.parts_dir.mkdir(parents=True, exist_ok=True)
        self.jobs: dict[str, dict] = {}
        self.lock = threading.RLock()
        self.cv = threading.Condition(self.lock)
        self._active = 0
        self._threads: dict[str, threading.Thread] = {}
        self._pause: set[str] = set()
        self._cancel: set[str] = set()
        self._stop = False
        self._stop_pause = False
        # threaded=True: this process performs downloads in daemon threads.
        # threaded=False: web-side manager in worker mode; only job state is
        # managed here and a separate queue worker process does the downloads.
        self.threaded = bool(threaded)
        # external_controls=True: this manager runs in the queue worker process
        # and honors the per-job ``control`` field written by the web process.
        self.external_controls = bool(external_controls)
        self._last_progress_persist = 0.0
        self._desired_cache = (0.0, 1)
        self._load_jobs(shift_interrupted=self.threaded)
        self._baseline: dict[str, dict] = {
            job_id: copy.deepcopy(job) for job_id, job in self.jobs.items()
        }
        if self.threaded:
            self._start_queued_jobs()

    # ------------------------------------------------------------------
    # Persistence / lifecycle
    # ------------------------------------------------------------------

    def _normalize_job_item(self, item: dict) -> dict:
        job = dict(item)
        for key, value in _base_job(
            job["id"], str(job.get("url") or ""), asset_type=str(job.get("asset_type") or "other"),
            display_name=str(job.get("display_name") or ""), license=str(job.get("license") or ""),
            adult=bool(job.get("adult")),
        ).items():
            job.setdefault(key, value)
        return job

    def _load_jobs(self, *, shift_interrupted: bool) -> None:
        raw = read_json(self.queue_path, {"jobs": []})
        items = raw.get("jobs", []) if isinstance(raw, dict) else (raw if isinstance(raw, list) else [])
        if not isinstance(items, list):
            items = []
        changed = False
        for item in items:
            if not isinstance(item, dict) or not item.get("id"):
                continue
            job = self._normalize_job_item(item)
            shifted = False
            if shift_interrupted:
                if job.get("status") == "downloading":
                    job["status"] = "interrupted"
                    job["error"] = "La descarga se interrumpió al reiniciar el servidor; se puede reintentar."
                    shifted = True
                elif job.get("status") in {"canceling", "cancelling"}:
                    job["status"] = "canceled"
                    shifted = True
            if shifted:
                changed = True
                job["updated_at"] = _now()
            self.jobs[job["id"]] = job
        if changed:
            self._persist_locked(force=True)

    def _reload_locked(self) -> None:
        """Refresh in-memory jobs from disk (web-side manager in worker mode)."""
        if self.threaded:
            return
        raw = read_json(self.queue_path, {"jobs": []})
        items = raw.get("jobs", []) if isinstance(raw, dict) else (raw if isinstance(raw, list) else [])
        if not isinstance(items, list):
            items = []
        self.jobs = {
            job["id"]: job
            for item in items
            if isinstance(item, dict) and item.get("id")
            for job in [self._normalize_job_item(item)]
        }
        self._baseline = {job_id: copy.deepcopy(job) for job_id, job in self.jobs.items()}

    def _recover_stale_locked(self) -> None:
        """Recover jobs abandoned by a dead queue worker (web-side only)."""
        if self.threaded or not self.external_controls:
            return
        now = datetime.now(timezone.utc)
        for job_id, job in list(self.jobs.items()):
            raw_updated = job.get("updated_at") or ""
            try:
                updated = datetime.fromisoformat(raw_updated)
                if updated.tzinfo is None:
                    updated = updated.replace(tzinfo=timezone.utc)
            except (TypeError, ValueError):
                continue
            age = (now - updated).total_seconds()
            if job.get("status") == "downloading" and age > STALE_DOWNLOAD_SECONDS:
                job["status"] = "interrupted"
                job["error"] = "El worker de descargas no ha reportado progreso; se puede reintentar."
                job["updated_at"] = _now()
                self._persist_locked(force=True)
            elif job.get("status") in {"canceling", "cancelling"} and job.get("control") == "cancel" and age > STALE_CANCEL_SECONDS:
                job["status"] = "canceled"
                job["error"] = ""
                job["control"] = ""
                job["bytes_done"] = 0
                job["bytes_total"] = 0
                job["progress"] = None
                job["speed_bps"] = None
                job["completed_at"] = _now()
                job["updated_at"] = _now()
                self._discard_part_files(self._part_path(job_id))
                self._persist_locked(force=True)

    def _start_queued_jobs(self) -> None:
        with self.cv:
            for job_id, job in list(self.jobs.items()):
                if job.get("status") == "queued":
                    self._start_worker_locked(job_id)

    def shutdown(self) -> None:
        with self.cv:
            self._stop = True
            for job_id in list(self._threads):
                self._cancel.add(job_id)
                job = self.jobs.get(job_id)
                if job and job.get("status") == "queued":
                    job["status"] = "canceled"
                    job["updated_at"] = _now()
            self.cv.notify_all()
        for thread in list(self._threads.values()):
            if thread is not threading.current_thread():
                thread.join(timeout=5)
        with self.cv:
            self._threads.clear()
            self._cancel.clear()
            self._pause.clear()
            self._active = 0

    def worker_stop(self) -> None:
        """Graceful stop for the queue worker process.

        Active downloads are asked to pause (partial files and validators are
        kept, so resume continues with ``Range``) and pending queued jobs stay
        queued for the next run.
        """
        with self.cv:
            self._stop_pause = True
            self.cv.notify_all()
        for thread in list(self._threads.values()):
            if thread is not threading.current_thread():
                thread.join(timeout=10)
        with self.cv:
            self._persist_locked(force=True)

    def persist_now(self) -> None:
        with self.cv:
            self._persist_locked(force=True)

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def list_jobs(self) -> list[dict]:
        with self.cv:
            if not self.threaded:
                self._reload_locked()
                self._recover_stale_locked()
            jobs = [self._public_locked(job) for job in self.jobs.values()]
        return sorted(jobs, key=lambda item: item.get("created_at", ""), reverse=True)

    def get_job(self, job_id: str) -> dict:
        with self.cv:
            if not self.threaded:
                self._reload_locked()
                self._recover_stale_locked()
            return self._public_locked(self._require_job_locked(job_id))

    def enqueue(self, url: str, *, asset_type: str = "checkpoint", display_name: str = "", license: str = "", adult: bool = False) -> dict:
        url = resolve_share_url(str(url or "").strip())
        if asset_type not in ASSET_TYPES:
            raise ValueError("Tipo de asset inválido.")
        _validate_download_url(url)
        job_id = "dl_" + uuid.uuid4().hex[:12]
        with self.cv:
            job = _base_job(job_id, url, asset_type=asset_type, display_name=display_name, license=license, adult=adult)
            self.jobs[job_id] = job
            self._persist_locked(force=True)
            if self.threaded:
                self._start_worker_locked(job_id)
            return self._public_locked(job)

    def pause(self, job_id: str) -> dict:
        with self.cv:
            if not self.threaded:
                self._reload_locked()
                self._recover_stale_locked()
            job = self._require_job_locked(job_id)
            status = job.get("status")
            if status in {"paused"}:
                return self._public_locked(job)
            if status == "queued":
                job["status"] = "paused"
                job["control"] = ""
                job["updated_at"] = _now()
                self._persist_locked(force=True)
                self.cv.notify_all()
                return self._public_locked(job)
            if status == "downloading":
                if self.external_controls:
                    # Ask the queue worker process to pause; it clears the
                    # control field once the job is paused.
                    job["control"] = "pause"
                    job["updated_at"] = _now()
                    self._persist_locked(force=True)
                    return self._public_locked(job)
                self._pause.add(job_id)
                return self._public_locked(job)
            raise ValueError(f"No se puede pausar un trabajo en estado '{status}'.")

    def resume(self, job_id: str) -> dict:
        with self.cv:
            if not self.threaded:
                self._reload_locked()
                self._recover_stale_locked()
            job = self._require_job_locked(job_id)
            if job.get("status") != "paused":
                raise ValueError("Solo se puede reanudar una descarga pausada.")
            self._wait_previous_thread_locked(job_id)
            self._pause.discard(job_id)
            self._cancel.discard(job_id)
            job["status"] = "queued"
            job["control"] = ""
            job["error"] = ""
            job["updated_at"] = _now()
            self._persist_locked(force=True)
            if self.threaded:
                self._start_worker_locked(job_id)
            self.cv.notify_all()
            return self._public_locked(job)

    def cancel(self, job_id: str) -> dict:
        part_path = self._part_path(job_id)
        with self.cv:
            if not self.threaded:
                self._reload_locked()
                self._recover_stale_locked()
            job = self._require_job_locked(job_id)
            status = job.get("status")
            if status == "done":
                raise ValueError("La descarga ya está completada.")
            if status in {"canceled", "canceling", "cancelling"}:
                return self._public_locked(job)
            self._pause.discard(job_id)
            if status in {"downloading"}:
                if self.external_controls:
                    # The queue worker finalizes the cancellation.
                    job["control"] = "cancel"
                    job["status"] = "cancelling"
                    job["updated_at"] = _now()
                    self._persist_locked(force=True)
                    self.cv.notify_all()
                    return self._public_locked(job)
                self._cancel.add(job_id)
                job["status"] = "cancelling"
                job["updated_at"] = _now()
                self._persist_locked(force=True)
                self.cv.notify_all()
                return self._public_locked(job)
            # queued, paused, error or interrupted: no active worker owns the part.
            job["status"] = "canceled"
            job["error"] = ""
            job["control"] = ""
            job["bytes_done"] = 0
            job["bytes_total"] = 0
            job["progress"] = None
            job["speed_bps"] = None
            job["completed_at"] = _now()
            job["updated_at"] = _now()
            self._cancel.discard(job_id)
            self._persist_locked(force=True)
            self.cv.notify_all()
        self._discard_part_files(part_path)
        return self.get_job(job_id)

    def retry(self, job_id: str) -> dict:
        with self.cv:
            if not self.threaded:
                self._reload_locked()
                self._recover_stale_locked()
            job = self._require_job_locked(job_id)
            if job.get("status") not in {"error", "interrupted", "canceled"}:
                raise ValueError("Solo se puede reintentar una descarga con error, interrumpida o cancelada.")
            self._wait_previous_thread_locked(job_id)
            self._pause.discard(job_id)
            self._cancel.discard(job_id)
            job["status"] = "queued"
            job["control"] = ""
            job["error"] = ""
            job["completed_at"] = ""
            job["updated_at"] = _now()
            self._persist_locked(force=True)
            if self.threaded:
                self._start_worker_locked(job_id)
            self.cv.notify_all()
            return self._public_locked(job)

    def wait_for_job(self, job_id: str, timeout: float = 15.0, outcome_statuses: set[str] | None = None) -> dict | None:
        deadline = time.monotonic() + timeout
        terminal = outcome_statuses or TERMINAL_STATUSES
        while time.monotonic() < deadline:
            with self.cv:
                if not self.threaded:
                    self._reload_locked()
                    self._recover_stale_locked()
                job = self.jobs.get(job_id)
                if job is None:
                    return None
                if job.get("status") in terminal:
                    return self._public_locked(job)
                self.cv.wait(timeout=0.05)
        with self.cv:
            if not self.threaded:
                self._reload_locked()
                self._recover_stale_locked()
            job = self.jobs.get(job_id)
            return self._public_locked(job) if job else None

    def refresh_external_state(self) -> None:
        """Queue-worker side: adopt new/changed jobs and honor control signals.

        Called periodically by the ``studio_queue_worker`` command.  New queued
        jobs from the web process are started; ``control`` fields are converted
        into pause/cancel requests or applied directly for jobs that are not
        actively downloading.
        """
        if not self.external_controls or not self.threaded:
            return
        raw = read_json(self.queue_path, {"jobs": []})
        items = raw.get("jobs", []) if isinstance(raw, dict) else (raw if isinstance(raw, list) else [])
        if not isinstance(items, list):
            items = []
        changed = False
        with self.cv:
            for item in items:
                if not isinstance(item, dict) or not item.get("id"):
                    continue
                job_id = item["id"]
                control = str(item.get("control") or "")
                status = str(item.get("status") or "")
                job = self.jobs.get(job_id)
                if job is None:
                    job = self._normalize_job_item(item)
                    job["control"] = ""
                    self.jobs[job_id] = job
                    changed = True
                else:
                    if job.get("status") in {"queued", "paused", "error", "interrupted", "canceled", "done"}:
                        if status != job.get("status") and status in {"queued", "paused", "canceled", "done", "error", "interrupted"}:
                            job["status"] = status
                            changed = True
                    if job.get("control") != control:
                        job["control"] = control
                        changed = True
                if control == "cancel":
                    if job.get("status") in {"queued", "paused", "interrupted", "error"}:
                        # Not actively downloading: cancel directly.
                        self._mark_canceled(job_id)
                        changed = True
                        continue
                    if job.get("status") == "downloading":
                        self._cancel.add(job_id)
                elif control == "pause":
                    if job.get("status") in {"queued"}:
                        job["status"] = "paused"
                        job["error"] = ""
                        job["updated_at"] = _now()
                        changed = True
                    elif job.get("status") == "downloading":
                        self._pause.add(job_id)
                if job.get("status") == "queued":
                    self._start_worker_locked(job_id)
            if changed:
                for job_id in set(self._pause) | set(self._cancel):
                    if job_id not in self.jobs:
                        self._pause.discard(job_id)
                        self._cancel.discard(job_id)
            self._persist_locked(force=True)
            self.cv.notify_all()

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _part_path(self, job_id: str) -> Path:
        return self.parts_dir / f"{job_id}.part"

    def _discard_part_files(self, part_path: Path) -> None:
        """Remove a partial file and aria2c's sidecar control file."""
        for candidate in (part_path, Path(str(part_path) + ".aria2")):
            try:
                candidate.unlink()
            except OSError:
                pass

    def _record_engine(self, job_id: str, plan: dict) -> None:
        with self.cv:
            job = self.jobs.get(job_id)
            if not job:
                return
            job["engine"] = str(plan.get("engine") or "requests")
            job["engine_note"] = str(plan.get("note") or "")
            job["updated_at"] = _now()
            self._persist_locked(force=False)

    def _tool_log_path(self, job_id: str) -> Path:
        return self.parts_dir / f"{job_id}.tool.log"

    @staticmethod
    def _terminate_process(process: subprocess.Popen) -> None:
        try:
            process.terminate()
        except OSError:
            pass
        try:
            process.wait(timeout=8)
        except subprocess.TimeoutExpired:
            try:
                process.kill()
            except OSError:
                pass
            try:
                process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                pass

    def _tail_tool_log(self, log_path: Path) -> str:
        try:
            lines = log_path.read_text(encoding="utf-8", errors="replace").strip().splitlines()
        except OSError:
            return ""
        text = " ".join(line.strip() for line in lines[-3:])[-600:]
        return re.sub(r"https?://\S+", "<url>", text)

    def _require_job_locked(self, job_id: str) -> dict:
        job = self.jobs.get(job_id)
        if not job:
            raise FileNotFoundError(f"Trabajo de descarga no encontrado: {job_id}")
        return job

    def _public_locked(self, job: dict) -> dict:
        public = {
            key: value
            for key, value in job.items()
            if not key.startswith("_") and key not in {"url", "etag", "last_modified", "final_url", "control"}
        }
        public["url"] = _sanitize_display_url(job.get("url", ""))
        public["can_pause"] = job.get("status") in {"queued", "downloading"}
        public["can_resume"] = job.get("status") == "paused"
        public["can_cancel"] = job.get("status") in {"queued", "downloading", "paused"}
        public["can_retry"] = job.get("status") in {"error", "interrupted", "canceled"}
        return public

    @contextmanager
    def _queue_file_lock(self):
        """Cross-process lock for read-merge-write of ``queue.json``."""
        lock_path = self.queue_path.with_name(self.queue_path.name + ".lock")
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        handle = open(lock_path, "a+b")
        try:
            if os.name == "nt":
                import msvcrt

                deadline = time.monotonic() + 10
                while True:
                    try:
                        handle.seek(0)
                        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                        break
                    except OSError:
                        if time.monotonic() > deadline:
                            raise
                        time.sleep(0.01)
            else:
                import fcntl

                fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
            yield
        finally:
            try:
                if os.name == "nt":
                    import msvcrt

                    handle.seek(0)
                    msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
            except OSError:
                pass
            handle.close()

    def _persist_locked(self, *, force: bool = False) -> None:
        now = time.monotonic()
        if not force and self._last_progress_persist and now - self._last_progress_persist < 0.5:
            return
        self.queue_path.parent.mkdir(parents=True, exist_ok=True)
        # Single-process mode: this manager is the only writer.
        if self.threaded and not self.external_controls:
            write_json(self.queue_path, {"version": QUEUE_VERSION, "jobs": list(self.jobs.values())})
            self._baseline = {job_id: copy.deepcopy(job) for job_id, job in self.jobs.items()}
            self._last_progress_persist = now
            return
        # Worker mode: both the web process and the queue worker write
        # queue.json.  Merge under a file lock so a stale in-memory snapshot
        # never drops jobs created by the other process (lost-update bug) and
        # fields owned by the other side survive.  Only keys that changed since
        # our last baseline are applied over the on-disk job.
        with self._queue_file_lock():
            raw = read_json(self.queue_path, {"jobs": []})
            items = raw.get("jobs", []) if isinstance(raw, dict) else (raw if isinstance(raw, list) else [])
            if not isinstance(items, list):
                items = []
            merged: dict[str, dict] = {}
            for item in items:
                if isinstance(item, dict) and item.get("id"):
                    job_id = str(item["id"])
                    merged[job_id] = self._normalize_job_item(item)
            for job_id, local_job in self.jobs.items():
                disk_job = merged.get(job_id)
                if disk_job is None:
                    merged[job_id] = copy.deepcopy(local_job)
                    continue
                base = self._baseline.get(job_id)
                result = copy.deepcopy(disk_job)
                if base is None:
                    result.update(copy.deepcopy(local_job))
                else:
                    for key, value in local_job.items():
                        if key not in base or base.get(key) != value:
                            result[key] = copy.deepcopy(value)
                    for key in list(base.keys()):
                        if key not in local_job:
                            result.pop(key, None)
                merged[job_id] = result
            write_json(self.queue_path, {"version": QUEUE_VERSION, "jobs": list(merged.values())})
        # Keep object identity for worker threads that hold job references.
        for job_id, merged_job in merged.items():
            local = self.jobs.get(job_id)
            if local is None:
                self.jobs[job_id] = merged_job
            else:
                local.clear()
                local.update(merged_job)
        self._baseline = {job_id: copy.deepcopy(job) for job_id, job in self.jobs.items()}
        self._last_progress_persist = now

    def _desired_concurrency(self) -> int:
        now = time.monotonic()
        cached_at, cached_value = self._desired_cache
        if now - cached_at < 1.0:
            return cached_value
        prefs = load_settings()
        try:
            desired = int(prefs.get("download_concurrency", 1))
        except (TypeError, ValueError):
            desired = 1
        if low_memory_active(prefs):
            desired = min(desired, 1)
        desired = max(1, min(4, desired))
        self._desired_cache = (now, desired)
        return desired

    def _start_worker_locked(self, job_id: str) -> None:
        if not self.threaded:
            return
        existing = self._threads.get(job_id)
        if existing and existing.is_alive():
            return
        self._pause.discard(job_id)
        self._cancel.discard(job_id)
        thread = threading.Thread(
            target=self._job_thread,
            args=(job_id,),
            name=f"studio-download-{job_id}",
            daemon=True,
        )
        self._threads[job_id] = thread
        thread.start()

    def _wait_previous_thread_locked(self, job_id: str, timeout: float = 5.0) -> None:
        thread = self._threads.get(job_id)
        if not thread or not thread.is_alive():
            return
        deadline = time.monotonic() + timeout
        while thread.is_alive() and time.monotonic() < deadline:
            self.cv.wait(timeout=0.05)
        if thread.is_alive():
            raise ValueError("La pausa/cierre anterior todavía está terminando; vuelve a intentar en un momento.")

    def _is_pause_requested(self, job_id: str) -> bool:
        with self.cv:
            return job_id in self._pause or self._stop_pause

    def _is_cancel_requested(self, job_id: str) -> bool:
        with self.cv:
            return job_id in self._cancel or self._stop

    def _acquire_slot(self, job_id: str) -> bool:
        with self.cv:
            while True:
                job = self.jobs.get(job_id)
                if job is None or self._stop or self._stop_pause or job_id in self._cancel or job_id in self._pause:
                    return False
                if job.get("status") != "queued":
                    return False
                if self._active < self._desired_concurrency():
                    self._active += 1
                    job["status"] = "downloading"
                    job["error"] = ""
                    job["control"] = ""
                    job["attempts"] = int(job.get("attempts") or 0) + 1
                    if not job.get("started_at"):
                        job["started_at"] = _now()
                    job["updated_at"] = _now()
                    self._persist_locked(force=True)
                    return True
                self.cv.wait(timeout=1.0)

    def _job_thread(self, job_id: str) -> None:
        acquired = False
        try:
            acquired = self._acquire_slot(job_id)
            if acquired:
                self._run_job(job_id)
        except Exception as exc:  # noqa: BLE001 - never leave a job stuck in downloading
            self._mark_error(job_id, f"{type(exc).__name__}: {exc}")
        finally:
            with self.cv:
                if acquired:
                    self._active = max(0, self._active - 1)
                self._threads.pop(job_id, None)
                self._pause.discard(job_id)
                self._cancel.discard(job_id)
                self.cv.notify_all()
                self._persist_locked(force=True)

    def _mark_error(self, job_id: str, error: str) -> None:
        with self.cv:
            job = self.jobs.get(job_id)
            if not job:
                return
            job["status"] = "error"
            job["error"] = (error or "Error desconocido")[:1000]
            job["speed_bps"] = None
            job["control"] = ""
            job["updated_at"] = _now()
            self._persist_locked(force=True)
            self.cv.notify_all()

    def _mark_paused(self, job_id: str) -> None:
        with self.cv:
            job = self.jobs.get(job_id)
            if not job:
                return
            job["status"] = "paused"
            job["error"] = ""
            job["speed_bps"] = None
            job["control"] = ""
            job["updated_at"] = _now()
            self._persist_locked(force=True)
            self.cv.notify_all()

    def _mark_canceled(self, job_id: str) -> None:
        self._discard_part_files(self._part_path(job_id))
        with self.cv:
            job = self.jobs.get(job_id)
            if not job:
                return
            job["status"] = "canceled"
            job["error"] = ""
            job["control"] = ""
            job["bytes_done"] = 0
            job["bytes_total"] = 0
            job["progress"] = None
            job["speed_bps"] = None
            job["completed_at"] = _now()
            job["updated_at"] = _now()
            self._persist_locked(force=True)
            self.cv.notify_all()

    def _run_job(self, job_id: str) -> None:
        part_path = self._part_path(job_id)
        outcome, error = self._stream_to_part(job_id, part_path)
        if outcome == "paused":
            self._mark_paused(job_id)
            return
        if outcome == "canceled":
            self._mark_canceled(job_id)
            return
        if outcome == "error":
            self._mark_error(job_id, error or "Error al descargar.")
            return
        if self._is_cancel_requested(job_id):
            self._mark_canceled(job_id)
            return
        if self._is_pause_requested(job_id):
            self._mark_paused(job_id)
            return
        try:
            record = self._register_downloaded_asset(job_id, part_path)
        except Exception as exc:  # noqa: BLE001
            self._mark_error(job_id, f"No se pudo registrar el asset: {exc}")
            return
        self._discard_part_files(part_path)
        with self.cv:
            job = self.jobs.get(job_id)
            if not job:
                return
            job["status"] = "done"
            job["error"] = ""
            job["control"] = ""
            job["asset_id"] = record.get("id", "")
            job["asset_name"] = record.get("name", "")
            job["bytes_done"] = int(job.get("bytes_done") or 0)
            job["bytes_total"] = job["bytes_done"]
            job["progress"] = 100.0
            job["speed_bps"] = None
            job["completed_at"] = _now()
            job["updated_at"] = _now()
            self._persist_locked(force=True)
            self.cv.notify_all()

    def _stream_to_part(self, job_id: str, part_path: Path, *, force_internal: bool = False, engine_note: str = "") -> tuple[str, str | None]:
        with self.cv:
            job = self.jobs.get(job_id)
            if not job:
                return "error", "Trabajo no encontrado."
            url = job.get("url", "")
            bytes_done = int(job.get("bytes_done") or 0)
            etag = str(job.get("etag") or "")
            last_modified = str(job.get("last_modified") or "")
            current_filename = str(job.get("filename") or "")
        if self._is_cancel_requested(job_id):
            return "canceled", None
        if self._is_pause_requested(job_id):
            return "paused", None
        part_path.parent.mkdir(parents=True, exist_ok=True)
        if part_path.exists():
            actual = part_path.stat().st_size
            if actual != bytes_done:
                bytes_done = actual
        else:
            bytes_done = 0
        if bytes_done > 0 and not (etag or last_modified):
            # No validator means a range response cannot be trusted.
            self._discard_part_files(part_path)
            bytes_done = 0
        if force_internal:
            plan = {"engine": "requests", "note": engine_note, "command": []}
        else:
            plan = external_engine_plan(load_settings().get("download_engine"), url)
        self._record_engine(job_id, plan)
        if plan.get("engine") == "unsupported":
            return "error", plan.get("note") or "Este tipo de enlace no se puede descargar en la cola."
        if plan.get("engine") in {"aria2c", "wget", "gdown"}:
            outcome, error = self._stream_with_external(job_id, part_path, plan)
            if outcome == "error":
                note = (
                    f"El motor {plan.get('engine')} falló y se intentó el descargador interno. "
                    f"{error or ''}"
                ).strip()[:1000]
                return self._stream_to_part(job_id, part_path, force_internal=True, engine_note=note)
            return outcome, error
        headers = {}
        use_range = bytes_done > 0 and bool(etag or last_modified)
        if use_range:
            headers["Range"] = f"bytes={bytes_done}-"
            headers["If-Range"] = etag or last_modified

        with self.cv:
            auto = self.jobs.get(job_id)
            if auto:
                auto["bytes_done"] = bytes_done
                auto["updated_at"] = _now()
                auto["speed_bps"] = None

        try:
            with _open_download(url, headers=headers) as response:
                if self._is_cancel_requested(job_id):
                    return "canceled", None
                if self._is_pause_requested(job_id):
                    return "paused", None
                content_type = response.headers.get("Content-Type", "").lower()
                if "text/html" in content_type:
                    return "error", "La URL devolvió una página HTML, no un archivo de asset."
                status = response.status_code
                if use_range and status == 206:
                    content_range = _content_range(response.headers)
                    if not content_range or content_range[0] != bytes_done:
                        self._discard_part_files(part_path)
                        self._reset_download_progress(job_id)
                        return "error", "El servidor devolvió un rango inesperado; vuelve a intentar la descarga."
                    total = content_range[1]
                    if total is None:
                        content_length = _content_length(response.headers)
                        total = (bytes_done + content_length) if content_length is not None else 0
                    mode = "ab"
                else:
                    # A full response (including a server that ignored Range)
                    # replaces any partial file.
                    bytes_done = 0
                    mode = "wb"
                    total = _content_length(response.headers) or 0
                filename = current_filename or _filename_from_response(response, response.url or url)
                etag_new = response.headers.get("ETag") or etag
                last_modified_new = response.headers.get("Last-Modified") or last_modified
                limit_bytes = _max_download_bytes()
                if limit_bytes and total and total > limit_bytes:
                    return "error", (
                        f"El archivo ({total} bytes) supera el límite de descarga configurado "
                        f"({_max_download_label(limit_bytes)})."
                    )
                with self.cv:
                    job = self.jobs.get(job_id)
                    if not job:
                        return "error", "Trabajo no encontrado."
                    job["bytes_done"] = bytes_done
                    job["bytes_total"] = total
                    job["progress"] = _progress_value(bytes_done, total)
                    job["filename"] = filename
                    job["content_type"] = response.headers.get("Content-Type", "")
                    job["etag"] = etag_new
                    job["last_modified"] = last_modified_new
                    job["final_url"] = response.url or url
                    job["updated_at"] = _now()
                    self._persist_locked(force=True)
                attempt_start = time.monotonic()
                attempt_bytes = 0
                with part_path.open(mode) as handle:
                    for chunk in response.iter_content(chunk_size=64 * 1024):
                        if self._is_cancel_requested(job_id):
                            self._set_progress(job_id, bytes_done, total, attempt_bytes, attempt_start)
                            return "canceled", None
                        if self._is_pause_requested(job_id):
                            self._set_progress(job_id, bytes_done, total, attempt_bytes, attempt_start)
                            return "paused", None
                        if not chunk:
                            continue
                        if limit_bytes and bytes_done + len(chunk) > limit_bytes:
                            try:
                                handle.close()
                            except Exception:  # noqa: BLE001 - best effort cleanup
                                pass
                            self._discard_part_files(part_path)
                            self._reset_download_progress(job_id)
                            return "error", (
                                "Descarga detenida: el archivo supera el límite configurado "
                                f"({_max_download_label(limit_bytes)})."
                            )
                        handle.write(chunk)
                        bytes_done += len(chunk)
                        attempt_bytes += len(chunk)
                        self._set_progress(job_id, bytes_done, total, attempt_bytes, attempt_start)
                if self._is_cancel_requested(job_id):
                    return "canceled", None
                if self._is_pause_requested(job_id):
                    return "paused", None
                if total and bytes_done < total:
                    self._set_progress(job_id, bytes_done, total, attempt_bytes, attempt_start)
                    return "error", f"Descarga incompleta ({bytes_done} de {total} bytes)."
                return "done", None
        except Exception as exc:  # noqa: BLE001
            if self._is_cancel_requested(job_id):
                return "canceled", None
            return "error", f"{type(exc).__name__}: {exc}"

    def _stream_with_external(self, job_id: str, part_path: Path, plan: dict) -> tuple[str, str | None]:
        with self.cv:
            job = self.jobs.get(job_id)
            if not job:
                return "error", "Trabajo no encontrado."
            url = str(job.get("url") or "")
            current_filename = str(job.get("filename") or "")
            stored_etag = str(job.get("etag") or "")
            stored_last_modified = str(job.get("last_modified") or "")
        if self._is_cancel_requested(job_id):
            return "canceled", None
        if self._is_pause_requested(job_id):
            return "paused", None
        engine = str(plan.get("engine") or "")
        command = list(plan.get("command") or [])
        if engine not in {"aria2c", "wget", "gdown"} or not command:
            return "error", "La herramienta de descarga externa no está disponible."
        part_path.parent.mkdir(parents=True, exist_ok=True)
        previous_size = part_path.stat().st_size if part_path.exists() else 0
        if previous_size and not (stored_etag or stored_last_modified):
            self._discard_part_files(part_path)
            previous_size = 0
        # Metadata preflight through the SSRF-validating opener, then close it:
        # the external tool performs the actual transfer.  This also supplies the
        # expected total/validators for limits and safe resume decisions.
        try:
            with _open_download(url) as response:
                content_type = response.headers.get("Content-Type", "") or ""
                if "text/html" in content_type.lower():
                    return "error", (
                        "La URL devolvió una página HTML, no un archivo de asset. "
                        "Usa el enlace directo de descarga autorizado."
                    )
                total = _content_length(response.headers) or 0
                etag_new = response.headers.get("ETag") or ""
                last_modified_new = response.headers.get("Last-Modified") or ""
                final_url = response.url or url
                filename = current_filename or _filename_from_response(response, final_url)
        except Exception as exc:  # noqa: BLE001
            return "error", f"{type(exc).__name__}: {exc}"
        limit_bytes = _max_download_bytes()
        if limit_bytes and total and total > limit_bytes:
            return "error", (
                f"El archivo ({total} bytes) supera el límite de descarga configurado "
                f"({_max_download_label(limit_bytes)})."
            )
        if previous_size:
            validators_match = bool(etag_new or last_modified_new)
            if stored_etag and etag_new and stored_etag != etag_new:
                validators_match = False
            if stored_last_modified and last_modified_new and stored_last_modified != last_modified_new:
                validators_match = False
            if not validators_match:
                self._discard_part_files(part_path)
                previous_size = 0
        else:
            # Remove an orphan .aria2 sidecar if no part file remains.
            self._discard_part_files(part_path)
        if previous_size and total and previous_size > total:
            self._discard_part_files(part_path)
            previous_size = 0
        continue_download = previous_size > 0 and bool(etag_new or last_modified_new)
        with self.cv:
            job = self.jobs.get(job_id)
            if not job:
                return "error", "Trabajo no encontrado."
            if self._is_cancel_requested(job_id):
                return "canceled", None
            if self._is_pause_requested(job_id):
                return "paused", None
            job["bytes_done"] = previous_size
            job["bytes_total"] = total
            job["progress"] = _progress_value(previous_size, total)
            job["filename"] = filename
            job["content_type"] = content_type
            job["etag"] = etag_new
            job["last_modified"] = last_modified_new
            job["final_url"] = final_url
            job["engine"] = engine
            job["engine_note"] = str(plan.get("note") or "")
            job["updated_at"] = _now()
            self._persist_locked(force=True)
        tool_url = url if engine == "gdown" else final_url
        try:
            args = build_tool_command(engine, command, tool_url, part_path, continue_download=continue_download)
        except ValueError as exc:
            return "error", str(exc)
        log_path = self._tool_log_path(job_id)
        process: subprocess.Popen | None = None
        log_handle = None
        try:
            try:
                log_handle = log_path.open("wb")
                process = subprocess.Popen(
                    args,
                    cwd=str(part_path.parent),
                    stdout=log_handle,
                    stderr=subprocess.STDOUT,
                    stdin=subprocess.DEVNULL,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
            except OSError as exc:
                return "error", f"No se pudo iniciar {engine}: {exc}"
            attempt_start = time.monotonic()
            last_size = previous_size
            last_change = attempt_start
            while True:
                if self._is_cancel_requested(job_id) or self._is_pause_requested(job_id):
                    self._terminate_process(process)
                    outcome = "canceled" if self._is_cancel_requested(job_id) else "paused"
                    try:
                        actual = part_path.stat().st_size
                    except OSError:
                        actual = last_size
                    self._set_progress(
                        job_id,
                        actual,
                        total,
                        max(0, actual - previous_size),
                        max(0.001, time.monotonic() - attempt_start),
                    )
                    return outcome, None
                returncode = process.poll()
                try:
                    size = part_path.stat().st_size if part_path.exists() else 0
                except OSError:
                    size = 0
                if size != last_size:
                    last_size = size
                    last_change = time.monotonic()
                    if limit_bytes and size > limit_bytes:
                        self._terminate_process(process)
                        self._discard_part_files(part_path)
                        self._reset_download_progress(job_id)
                        return "error", (
                            "Descarga detenida: el archivo supera el límite configurado "
                            f"({_max_download_label(limit_bytes)})."
                        )
                    self._set_progress(
                        job_id,
                        size,
                        total,
                        max(0, size - previous_size),
                        max(0.001, time.monotonic() - attempt_start),
                    )
                if returncode is not None:
                    break
                if time.monotonic() - last_change > TOOL_STALL_SECONDS:
                    self._terminate_process(process)
                    return "error", f"{engine} no reportó progreso durante {TOOL_STALL_SECONDS} s; descarga detenida."
                time.sleep(0.2)
            if log_handle is not None:
                try:
                    log_handle.flush()
                    log_handle.close()
                except OSError:
                    pass
                log_handle = None
            try:
                final_size = part_path.stat().st_size if part_path.exists() else 0
            except OSError:
                final_size = 0
            if self._is_cancel_requested(job_id):
                return "canceled", None
            if self._is_pause_requested(job_id):
                return "paused", None
            if returncode != 0:
                tail = self._tail_tool_log(log_path)
                detail = tail or f"código de salida {returncode}"
                return "error", f"{engine} no pudo completar la descarga: {detail}"
            if final_size <= 0:
                return "error", f"{engine} terminó sin crear el archivo de descarga."
            if total and final_size != total:
                return "error", f"Descarga incompleta ({final_size} de {total} bytes)."
            try:
                Path(str(part_path) + ".aria2").unlink()
            except OSError:
                pass
            self._set_progress(
                job_id,
                final_size,
                total or final_size,
                max(0, final_size - previous_size),
                max(0.001, time.monotonic() - attempt_start),
            )
            return "done", None
        finally:
            if process is not None and process.poll() is None:
                self._terminate_process(process)
            if log_handle is not None:
                try:
                    log_handle.close()
                except OSError:
                    pass
            try:
                log_path.unlink()
            except OSError:
                pass

    def _set_progress(self, job_id: str, bytes_done: int, total: int, attempt_bytes: int, attempt_start: float) -> None:
        elapsed = max(0.001, time.monotonic() - attempt_start)
        speed = round(attempt_bytes / elapsed, 2) if attempt_bytes > 0 else None
        with self.cv:
            job = self.jobs.get(job_id)
            if not job:
                return
            job["bytes_done"] = bytes_done
            job["bytes_total"] = total
            job["progress"] = _progress_value(bytes_done, total)
            job["speed_bps"] = speed
            job["updated_at"] = _now()
            self._persist_locked(force=False)

    def _reset_download_progress(self, job_id: str) -> None:
        with self.cv:
            job = self.jobs.get(job_id)
            if not job:
                return
            job["bytes_done"] = 0
            job["bytes_total"] = 0
            job["progress"] = None
            job["speed_bps"] = None
            job["etag"] = ""
            job["last_modified"] = ""
            job["updated_at"] = _now()
            self._persist_locked(force=True)

    def _register_downloaded_asset(self, job_id: str, part_path: Path) -> dict:
        with self.cv:
            job = self.jobs.get(job_id)
            if not job:
                raise ValueError("Trabajo no encontrado.")
            url = str(job.get("url") or "")
            filename = str(job.get("filename") or "") or part_path.name
            asset_type = str(job.get("asset_type") or "other")
            display_name = str(job.get("display_name") or filename)
            license_value = str(job.get("license") or "")
            adult = bool(job.get("adult"))
            provider = str(job.get("provider") or provider_for_url(url) or "url")
        record, _created = register_existing_file(
            part_path,
            asset_type=asset_type,
            display_name=display_name,
            source_provider=provider,
            source_url=url,
            license=license_value,
            move=True,
            filename=filename,
        )
        if adult:
            updated = update_asset(record["id"], {"content_flags": ["nsfw"]})
            if updated:
                record = updated
        return record


_manager_lock = threading.Lock()
_manager: DownloadManager | None = None
_manager_key: tuple[str, bool, bool] | None = None


def _queue_mode_flags() -> tuple[bool, bool]:
    mode = str(getattr(settings, "STUDIO_QUEUE_MODE", "inline") or "inline").lower()
    if mode == "worker":
        return False, True
    return True, False


def get_download_manager() -> DownloadManager:
    global _manager, _manager_key
    ensure_dirs()
    current_data_dir = str(settings.STUDIO_DATA_DIR)
    threaded, external_controls = _queue_mode_flags()
    key = (current_data_dir, threaded, external_controls)
    with _manager_lock:
        if _manager is None or _manager_key != key:
            if _manager is not None:
                _manager.shutdown()
            _manager = DownloadManager(current_data_dir, threaded=threaded, external_controls=external_controls)
            _manager_key = key
        return _manager


def reset_download_manager() -> None:
    global _manager, _manager_key
    with _manager_lock:
        manager = _manager
        _manager = None
        _manager_key = None
    if manager is not None:
        manager.shutdown()
