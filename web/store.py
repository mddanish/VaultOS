"""
App Store downloads for VaultOS Web: a queue that downloads images one at a time
in a background thread and keeps each job's percentage for the page to poll.
"""
import itertools
import threading
import time

MAX_JOBS = 50          # Finished jobs kept for the page
UPDATE_CACHE_SECONDS = 600


class PullJobs:
    def __init__(self, manager, on_finish=None, clock=time.time, autostart=True):
        """
        on_finish(job) is called after each job (for the history log).
        With autostart=False nothing runs until run_pending() is called (tests).
        """
        self.manager = manager
        self.on_finish = on_finish
        self.clock = clock
        self.autostart = autostart
        self.jobs = []                 # Oldest first
        self.lock = threading.Lock()
        self.wake = threading.Event()
        self.ids = itertools.count(1)
        self.thread = None
        self.updates = {}              # ref -> True / False / None
        self.updates_checked = None    # When check_updates last ran

    # ---------- jobs ----------

    def add(self, ref, user, ip=""):
        """Queues a download. Returns the job (an existing one if ref is already queued or running)."""
        with self.lock:
            for job in self.jobs:
                if job["image"] == ref and job["state"] in ("queued", "running"):
                    return dict(job)
            job = {
                "id": next(self.ids), "image": ref, "user": user, "ip": ip, "state": "queued",
                "percent": 0, "message": "Waiting", "result": None, "error": None,
                "created": self.clock(), "finished": None,
            }
            self.jobs.append(job)
            done = [j for j in self.jobs if j["state"] in ("done", "failed")]
            for old in done[:max(0, len(self.jobs) - MAX_JOBS)]:
                self.jobs.remove(old)
        if self.autostart:
            self._start()
            self.wake.set()
        return dict(job)

    def list(self):
        with self.lock:
            return [dict(j) for j in self.jobs]

    def active(self):
        """Images queued or downloading now."""
        with self.lock:
            return {j["image"] for j in self.jobs if j["state"] in ("queued", "running")}

    def _start(self):
        if self.thread is None or not self.thread.is_alive():
            self.thread = threading.Thread(target=self._loop, name="vaultos-store", daemon=True)
            self.thread.start()

    def _loop(self):
        while True:
            if not self.run_pending():
                self.wake.wait(30)
                self.wake.clear()

    def _next(self):
        with self.lock:
            for job in self.jobs:
                if job["state"] == "queued":
                    job["state"] = "running"
                    job["message"] = "Starting"
                    return job
        return None

    def run_pending(self):
        """Runs queued jobs one after another. Returns True if any ran."""
        ran = False
        while True:
            job = self._next()
            if job is None:
                return ran
            ran = True
            self._run(job)

    def _run(self, job):
        def message(text):
            with self.lock:
                job["message"] = text[:200]

        def percent(value):
            with self.lock:
                job["percent"] = int(value)

        try:
            result = self.manager.pull_image(job["image"], message, percent)
            with self.lock:
                job.update(state="done", percent=100, result=result, message=f"Image {result}")
                self.updates[job["image"]] = False
        except Exception as e:
            with self.lock:
                job.update(state="failed", error=str(e), message=str(e)[:200])
        with self.lock:
            job["finished"] = self.clock()
            snapshot = dict(job)
        if self.on_finish:
            try:
                self.on_finish(snapshot)
            except Exception:
                pass

    # ---------- updates ----------

    def check_updates(self, refs, force=False):
        """Update check for downloaded refs, cached for 10 minutes unless force."""
        now = self.clock()
        fresh = self.updates_checked is not None and now - self.updates_checked < UPDATE_CACHE_SECONDS
        if force or not fresh or any(r not in self.updates for r in refs):
            result = self.manager.check_updates(list(refs))
            with self.lock:
                self.updates = dict(result)
                self.updates_checked = now
        with self.lock:
            return {r: self.updates.get(r) for r in refs}, self.updates_checked
