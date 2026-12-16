from __future__ import annotations

import threading
import traceback
import uuid
from datetime import datetime

from . import config as cfgmod
from .util import now_iso


class JobBusyError(RuntimeError):
    pass


class Job:
    def __init__(self, job_id: str, kind: str, label: str):
        self.id = job_id
        self.kind = kind
        self.label = label
        self.state = "queued"
        self.progress = 0
        self.message = "排队中"
        self.logs: list[str] = []
        self.created_at = now_iso()
        self.started_at = None
        self.finished_at = None
        self.error = None
        self.result = None
        self._lock = threading.Lock()
        self._log_file = None

    def log(self, message: str) -> None:
        line = "[%s] %s" % (datetime.now().strftime("%H:%M:%S"), message)
        with self._lock:
            self.logs.append(line)
            if len(self.logs) > 2000:
                self.logs = self.logs[-1500:]
            if self._log_file is not None:
                try:
                    self._log_file.write(line + "\n")
                    self._log_file.flush()
                except OSError:
                    pass

    def set_progress(self, percent, message: str | None = None) -> None:
        with self._lock:
            try:
                self.progress = max(0, min(100, int(percent)))
            except (TypeError, ValueError):
                pass
            if message is not None:
                self.message = message

    def open_log(self):
        if self._log_file is None:
            cfgmod.ensure_dirs()
            path = cfgmod.JOB_LOG_DIR / ("%s.log" % self.id)
            self._log_file = path.open("a", encoding="utf-8")

    def close_log(self):
        if self._log_file is not None:
            try:
                self._log_file.close()
            finally:
                self._log_file = None

    def to_dict(self, tail: int = 300) -> dict:
        with self._lock:
            logs = self.logs[-tail:] if tail else list(self.logs)
            return {
                "id": self.id,
                "kind": self.kind,
                "label": self.label,
                "state": self.state,
                "progress": self.progress,
                "message": self.message,
                "logs": logs,
                "created_at": self.created_at,
                "started_at": self.started_at,
                "finished_at": self.finished_at,
                "error": self.error,
                "result": self.result,
            }


class JobManager:
    def __init__(self):
        self._lock = threading.RLock()
        self._jobs: dict[str, Job] = {}
        self._order: list[str] = []

    def busy(self) -> bool:
        with self._lock:
            return any(j.state in ("queued", "running") for j in self._jobs.values())

    def start(self, kind: str, label: str, target) -> Job:
        with self._lock:
            if self.busy():
                raise JobBusyError("已有任务正在运行，请等待完成")
            job_id = "%s-%s" % (datetime.now().strftime("%Y%m%d-%H%M%S"), uuid.uuid4().hex[:6])
            job = Job(job_id, kind, label)
            self._jobs[job_id] = job
            self._order.append(job_id)
            # 只保留最近 30 条任务记录
            while len(self._order) > 30:
                old = self._order.pop(0)
                self._jobs.pop(old, None)

        def runner():
            job.open_log()
            job.state = "running"
            job.started_at = now_iso()
            job.set_progress(0, "开始")
            job.log("开始：%s" % label)
            try:
                job.result = target(job)
                job.state = "done"
                job.set_progress(100, "完成")
                job.log("完成")
            except Exception as e:
                job.error = str(e)
                job.state = "error"
                job.log("失败：%s" % e)
                job.log(traceback.format_exc())
            finally:
                job.finished_at = now_iso()
                job.close_log()

        t = threading.Thread(target=runner, name="job-%s" % job_id, daemon=True)
        t.start()
        return job

    def get(self, job_id: str):
        with self._lock:
            return self._jobs.get(job_id)

    def latest(self):
        with self._lock:
            if not self._order:
                return None
            return self._jobs.get(self._order[-1])
