"""Persistent, resumable direct-download queue.

The queue is file-backed (no database) and runs in daemon threads inside the
Django process.  A job can be paused, resumed, cancelled or retried.  When a
download is interrupted/restarted, resume uses the server's ``Range`` support
with the stored ``ETag``/``Last-Modified`` validator; if the server ignores the
range the partial file is discarded and the download restarts safely.

For multi-process production deployments the queue should be owned by one
process (or moved to a management-command worker); the local Studio uses a
single runserver process.
"""

from __future__ import annotations

import re
import threading
import time
import uuid
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from django.conf import settings

from .assets import register_existing_file, update_asset
from .hardware import low_memory_active
from .hub import (
    _filename_from_response,
    _open_download,
    _validate_download_url,
    provider_for_url,
)
from .settings_store import load_settings
from .storage import ASSET_TYPES, ensure_dirs, read_json, utc_now, write_json

QUEUE_VERSION = 1
TERMINAL_STATUSES = {"done", "error", "canceled", "interrupted"}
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
        "bytes_total": 0,
        "bytes_done": 0,
        "progress": None,
        "speed_bps": None,
        "filename": "",
        "content_type": "",
        "etag": "",
        "last_modified": "",
        "final_url": "",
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
    def __init__(self, data_dir: str):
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
        self._last_progress_persist = 0.0
        self._desired_cache = (0.0, 1)
        self._load_jobs()
        self._start_queued_jobs()

    # ------------------------------------------------------------------
    # Persistence / lifecycle
    # ------------------------------------------------------------------

    def _load_jobs(self) -> None:
        raw = read_json(self.queue_path, {"jobs": []})
        items = raw.get("jobs", []) if isinstance(raw, dict) else (raw if isinstance(raw, list) else [])
        if not isinstance(items, list):
            items = []
        changed = False
        for item in items:
            if not isinstance(item, dict) or not item.get("id"):
                continue
            job = dict(item)
            for key, value in _base_job(
                job["id"], str(job.get("url") or ""), asset_type=str(job.get("asset_type") or "other"),
                display_name=str(job.get("display_name") or ""), license=str(job.get("license") or ""),
                adult=bool(job.get("adult")),
            ).items():
                job.setdefault(key, value)
            if job.get("status") == "downloading":
                job["status"] = "interrupted"
                job["error"] = "La descarga se interrumpió al reiniciar el servidor; se puede reintentar."
                shifted = True
            elif job.get("status") in {"canceling", "cancelling"}:
                job["status"] = "canceled"
                shifted = True
            else:
                shifted = False
            if shifted:
                changed = True
                job["updated_at"] = _now()
            self.jobs[job["id"]] = job
        if changed:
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

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def list_jobs(self) -> list[dict]:
        with self.cv:
            jobs = [self._public_locked(job) for job in self.jobs.values()]
        return sorted(jobs, key=lambda item: item.get("created_at", ""), reverse=True)

    def get_job(self, job_id: str) -> dict:
        with self.cv:
            return self._public_locked(self._require_job_locked(job_id))

    def enqueue(self, url: str, *, asset_type: str = "checkpoint", display_name: str = "", license: str = "", adult: bool = False) -> dict:
        url = str(url or "").strip()
        if asset_type not in ASSET_TYPES:
            raise ValueError("Tipo de asset inválido.")
        _validate_download_url(url)
        job_id = "dl_" + uuid.uuid4().hex[:12]
        with self.cv:
            job = _base_job(job_id, url, asset_type=asset_type, display_name=display_name, license=license, adult=adult)
            self.jobs[job_id] = job
            self._persist_locked(force=True)
            self._start_worker_locked(job_id)
            return self._public_locked(job)

    def pause(self, job_id: str) -> dict:
        with self.cv:
            job = self._require_job_locked(job_id)
            status = job.get("status")
            if status in {"paused"}:
                return self._public_locked(job)
            if status == "queued":
                job["status"] = "paused"
                job["updated_at"] = _now()
                self._persist_locked(force=True)
                self.cv.notify_all()
                return self._public_locked(job)
            if status == "downloading":
                self._pause.add(job_id)
                return self._public_locked(job)
            raise ValueError(f"No se puede pausar un trabajo en estado '{status}'.")

    def resume(self, job_id: str) -> dict:
        with self.cv:
            job = self._require_job_locked(job_id)
            if job.get("status") != "paused":
                raise ValueError("Solo se puede reanudar una descarga pausada.")
            self._wait_previous_thread_locked(job_id)
            self._pause.discard(job_id)
            self._cancel.discard(job_id)
            job["status"] = "queued"
            job["error"] = ""
            job["updated_at"] = _now()
            self._persist_locked(force=True)
            self._start_worker_locked(job_id)
            self.cv.notify_all()
            return self._public_locked(job)

    def cancel(self, job_id: str) -> dict:
        part_path = self._part_path(job_id)
        with self.cv:
            job = self._require_job_locked(job_id)
            status = job.get("status")
            if status == "done":
                raise ValueError("La descarga ya está completada.")
            if status in {"canceled", "canceling", "cancelling"}:
                return self._public_locked(job)
            self._pause.discard(job_id)
            if status in {"downloading"}:
                self._cancel.add(job_id)
                job["status"] = "cancelling"
                job["updated_at"] = _now()
                self._persist_locked(force=True)
                self.cv.notify_all()
                return self._public_locked(job)
            # queued, paused, error or interrupted: no active worker owns the part.
            job["status"] = "canceled"
            job["error"] = ""
            job["bytes_done"] = 0
            job["bytes_total"] = 0
            job["progress"] = None
            job["speed_bps"] = None
            job["completed_at"] = _now()
            job["updated_at"] = _now()
            self._cancel.discard(job_id)
            self._persist_locked(force=True)
            self.cv.notify_all()
        try:
            part_path.unlink()
        except OSError:
            pass
        return self.get_job(job_id)

    def retry(self, job_id: str) -> dict:
        with self.cv:
            job = self._require_job_locked(job_id)
            if job.get("status") not in {"error", "interrupted", "canceled"}:
                raise ValueError("Solo se puede reintentar una descarga con error, interrumpida o cancelada.")
            self._wait_previous_thread_locked(job_id)
            self._pause.discard(job_id)
            self._cancel.discard(job_id)
            job["status"] = "queued"
            job["error"] = ""
            job["completed_at"] = ""
            job["updated_at"] = _now()
            self._persist_locked(force=True)
            self._start_worker_locked(job_id)
            self.cv.notify_all()
            return self._public_locked(job)

    def wait_for_job(self, job_id: str, timeout: float = 15.0, outcome_statuses: set[str] | None = None) -> dict | None:
        deadline = time.monotonic() + timeout
        terminal = outcome_statuses or TERMINAL_STATUSES
        with self.cv:
            while time.monotonic() < deadline:
                job = self.jobs.get(job_id)
                if job is None:
                    return None
                if job.get("status") in terminal:
                    return self._public_locked(job)
                self.cv.wait(timeout=0.05)
            job = self.jobs.get(job_id)
            return self._public_locked(job) if job else None

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _part_path(self, job_id: str) -> Path:
        return self.parts_dir / f"{job_id}.part"

    def _require_job_locked(self, job_id: str) -> dict:
        job = self.jobs.get(job_id)
        if not job:
            raise FileNotFoundError(f"Trabajo de descarga no encontrado: {job_id}")
        return job

    def _public_locked(self, job: dict) -> dict:
        public = {
            key: value
            for key, value in job.items()
            if not key.startswith("_") and key not in {"url", "etag", "last_modified", "final_url"}
        }
        public["url"] = _sanitize_display_url(job.get("url", ""))
        public["can_pause"] = job.get("status") in {"queued", "downloading"}
        public["can_resume"] = job.get("status") == "paused"
        public["can_cancel"] = job.get("status") in {"queued", "downloading", "paused"}
        public["can_retry"] = job.get("status") in {"error", "interrupted", "canceled"}
        return public

    def _persist_locked(self, *, force: bool = False) -> None:
        now = time.monotonic()
        if not force and self._last_progress_persist and now - self._last_progress_persist < 0.5:
            return
        self.queue_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {"version": QUEUE_VERSION, "jobs": list(self.jobs.values())}
        write_json(self.queue_path, payload)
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
            return job_id in self._pause

    def _is_cancel_requested(self, job_id: str) -> bool:
        with self.cv:
            return job_id in self._cancel or self._stop

    def _acquire_slot(self, job_id: str) -> bool:
        with self.cv:
            while True:
                job = self.jobs.get(job_id)
                if job is None or self._stop or job_id in self._cancel:
                    return False
                if job.get("status") != "queued":
                    return False
                if self._active < self._desired_concurrency():
                    self._active += 1
                    job["status"] = "downloading"
                    job["error"] = ""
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
            job["updated_at"] = _now()
            self._persist_locked(force=True)
            self.cv.notify_all()

    def _mark_canceled(self, job_id: str) -> None:
        try:
            self._part_path(job_id).unlink()
        except OSError:
            pass
        with self.cv:
            job = self.jobs.get(job_id)
            if not job:
                return
            job["status"] = "canceled"
            job["error"] = ""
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
        try:
            part_path.unlink()
        except OSError:
            pass
        with self.cv:
            job = self.jobs.get(job_id)
            if not job:
                return
            job["status"] = "done"
            job["error"] = ""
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

    def _stream_to_part(self, job_id: str, part_path: Path) -> tuple[str, str | None]:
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
            try:
                part_path.unlink()
            except OSError:
                pass
            bytes_done = 0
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
                        try:
                            part_path.unlink()
                        except OSError:
                            pass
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


def get_download_manager() -> DownloadManager:
    global _manager
    ensure_dirs()
    current_data_dir = str(settings.STUDIO_DATA_DIR)
    with _manager_lock:
        if _manager is None or _manager.data_dir != current_data_dir:
            if _manager is not None:
                _manager.shutdown()
            _manager = DownloadManager(current_data_dir)
        return _manager


def reset_download_manager() -> None:
    global _manager
    with _manager_lock:
        manager = _manager
        _manager = None
    if manager is not None:
        manager.shutdown()
