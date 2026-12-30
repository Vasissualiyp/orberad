"""The `core.plugins` service of the web page: what is installed, and the changes it may ask for.

A change that takes long (git, a trial boot, another machine) is a job in one daemon thread that
the page polls; only one change runs at a time. A notice stays here: the browser gets its text
and sends back only its `notice_id`, so what is installed is what this server showed.
"""

from __future__ import annotations

import logging
import os
import secrets
import threading
import time
from collections.abc import Callable, Collection, Iterator, Sequence
from contextlib import contextmanager
from typing import Any

from agentctl_core.kernel.clock import iso
from agentctl_core.kernel.config import Config
from agentctl_core.kernel.contrib import BootEntry
from agentctl_core.kernel.errors import ActlError, NotFound, Refused
from agentctl_core.kernel.paths import Paths
from agentctl_core.plugins import gitsafe, index, install, loader, manifest, notice, ops, status
from agentctl_core.plugins import trial as trials

NOTICE_TTL_S = 600.0
JOB_TTL_S = 600.0  # after it ended
MAX_KEPT = 20  # notices, and ended jobs
RESTART_DELAY_S = 0.5  # the answer to the request that asked for it leaves first
MAX_LISTED = 200  # plugins of another machine
FIXED_SOURCES = ("git", "pushed")  # the code of these was agreed to and cannot change
READING = frozenset({"fetch", "check_update", "indexes", "hosts"})  # jobs that change nothing
# What a viewer may see of a row: no source, commit, reason, path or URL.
_VIEWER = (
    "id",
    "name",
    "version",
    "description",
    "license",
    "state",
    "enabled",
    "installed",
    "requires",
    "dependants",
    "has_settings",
    "settings_note",
    "restart",
)
Work = Callable[[dict], dict]  # the job, whose "step" it may change -> its result


class Manager:
    def __init__(
        self,
        paths: Paths,
        config: Config,
        *,
        settings_owners: Callable[[], Collection[str]],
        restart: Callable[[], object] | None = None,
        node_hosts: Callable[[], Sequence[str]] = lambda: (),
        ask_host: Callable[[str], dict] | None = None,
        now: Callable[[], float] = time.monotonic,
    ) -> None:
        """`restart`, `node_hosts` and `ask_host` come from outside: plugins/ knows neither
        the web server nor the other machines."""
        self._paths, self._config, self._settings_owners = paths, config, settings_owners
        self._restart, self._node_hosts, self._ask_host = restart, node_hosts, ask_host
        self._now = now
        self._busy = threading.Lock()  # held by the one change that runs
        self._kind = ""  # of the job that holds it
        self._guard = threading.Lock()  # for the two tables below
        self._notices: dict[str, tuple[float, dict]] = {}
        self._jobs: dict[str, tuple[float | None, dict]] = {}  # (ended at, job)

    # What is there.

    def overview(self, *, owner: bool, report: Sequence[BootEntry] = ()) -> dict:
        running = status.running_state(self._paths)
        rows = self._rows(running, report)
        if running:
            safe, why = bool(running.get("safe")), running.get("safe_reason") or ""
        else:
            safe = os.environ.get("ACTL_SAFE") == "1"
            why = "ACTL_SAFE=1" if safe else ""
        restart = any(row["restart"] for row in rows)
        out = {
            "plugins": rows,
            "safe": safe,
            "safe_reason": why if owner else "",
            "restart": restart,
            "jobs": [],
            "add_allowed": owner,
            "index_configured": bool(self._config.get("plugins.indexes")),
        }
        if not owner:
            # an id that is no plugin id is a path of [plugins] paths that could not be read
            out["plugins"] = [_public(r) for r in rows if manifest.ID_RE.match(r["id"])]
            return out
        out["indexes"] = self._offered()
        with self._guard:
            out["jobs"] = [dict(j) for _, j in self._jobs.values() if j["state"] == "running"]
        return out

    def info(self, plugin_id: str, *, owner: bool, report: Sequence[BootEntry] = ()) -> dict:
        rows = self._rows(status.running_state(self._paths), report)
        row = next((r for r in rows if r["id"] == plugin_id), None)
        if row is None:
            raise NotFound(f"no plugin {plugin_id}")
        if not owner:
            return _public(row)
        found = next((f for f in self._found() if f.id == plugin_id), None)
        declared = found.manifest if found else None
        return {**row, "manifest": manifest.to_dict(declared) if declared else None}

    def needs_proof(self, plugin_id: str) -> bool:
        """Whether enabling it could run code that was never agreed to as it is now: a linked
        or configured directory, itself or one of the disabled plugins it requires."""
        found = {f.id: f for f in self._found()}
        queue, seen = [plugin_id], set()
        while queue:
            ident = queue.pop()
            item = found.get(ident)
            if item is None or ident in seen:
                continue
            seen.add(ident)
            changes = ident == plugin_id or not item.enabled
            if changes and item.source.get("kind") not in FIXED_SOURCES:
                return True
            queue += item.manifest.requires if item.manifest else ()
        return False

    # Changes that answer at once.

    def enable(self, plugin_id: str, *, force: bool, cascade: bool) -> dict:
        with self._alone():
            return ops.enable(
                self._paths,
                self._config,
                [plugin_id],
                force=force,
                cascade=cascade,
                trial=trials.runner(self._paths),
            )

    def disable(self, plugin_id: str, *, cascade: bool) -> dict:
        # Switching off never waits for another server: a fetch may take 120 s.
        with self._alone(unless=READING):
            return ops.disable(self._paths, self._config, [plugin_id], cascade=cascade)

    def remove(self, plugin_id: str, *, purge: bool, cascade: bool) -> dict:
        with self._alone():
            return ops.remove(self._paths, self._config, plugin_id, purge=purge, cascade=cascade)

    # Jobs.

    def start(self, kind: str, args: dict) -> dict:
        """Refuses what can be refused at once, then runs the rest in a thread."""
        if not self._busy.acquire(blocking=False):
            raise Refused("busy", "another plugin task is running")
        try:
            step, work = self._prepare(kind, args)
            job = {
                "id": f"j-{secrets.token_hex(4)}",
                "kind": kind,
                "state": "running",
                "step": step,
                "started": iso(),
                "ended": None,
                "result": None,
                "error": None,
            }
            with self._guard:
                self._forget_old()
                self._jobs[job["id"]] = (None, job)
            answer = dict(job)
            self._kind = kind
            threading.Thread(target=self._run, args=(job, work), daemon=True).start()
        except BaseException:
            self._kind = ""
            self._busy.release()
            raise
        return answer

    def job(self, job_id: str) -> dict:
        with self._guard:
            self._forget_old()
            found = self._jobs.get(job_id)
            if found is None:
                raise NotFound("no such task")
            return dict(found[1])

    @contextmanager  # one change at a time, unless the job that runs is of a kind in `unless`
    def _alone(self, unless: frozenset[str] = frozenset()) -> Iterator[None]:
        claimed = self._busy.acquire(blocking=False)
        if not claimed and self._kind not in unless:
            raise Refused("busy", "another plugin task is running")
        try:
            yield
        finally:
            if claimed:
                self._busy.release()

    def _run(self, job: dict, work: Work) -> None:
        result, error = None, {"code": "internal", "text": "internal error; see the server log"}
        try:
            result, error = work(job), None
        except Refused as refused:
            error = {"code": refused.code, "text": refused.text}
        except ActlError as failed:
            error = {"code": failed.code, "text": str(failed)}
        except BaseException:  # also SystemExit: this thread ends here anyway
            logging.getLogger(__name__).exception("plugin task %s failed", job["kind"])
        finally:
            self._kind = ""
            self._busy.release()  # first: who sees "done" may start the next
            with self._guard:
                state = "failed" if error else "done"
                job.update(state=state, result=result, error=error, ended=iso())
                self._jobs[job["id"]] = (self._now(), job)

    def _forget_old(self) -> None:
        ended = [(at, ident) for ident, (at, _) in self._jobs.items() if at is not None]
        oldest = sorted(ended)[: max(0, len(ended) - MAX_KEPT)]
        limit = self._now() - JOB_TTL_S
        for _, ident in {*oldest, *(e for e in ended if e[0] < limit)}:
            del self._jobs[ident]

    # What each kind of job does; what is wrong with `args` is refused before it starts.

    def _prepare(self, kind: str, args: dict) -> tuple[str, Work]:
        if kind == "fetch":
            return "fetching", self._fetch(args)
        if kind == "check_update":
            return "fetching", self._check(args["id"], args.get("ref") or "")
        if kind == "install":
            return self._apply(args["notice_id"], None)
        if kind == "update":
            return self._apply(args["notice_id"], args["id"])
        if kind == "rollback":
            return "writing", self._rollback(args["id"], args.get("commit") or "")
        if kind == "restart":
            if self._restart is None:
                raise Refused("unsupported", "this server cannot restart itself")
            return "restarting", self._do_restart
        if kind == "indexes":
            return "fetching", self._refresh
        if kind == "sync":
            return "installing Python packages", self._sync
        if kind == "hosts":
            return "fetching", self._hosts
        raise Refused("bad_request", f"no plugin task {kind!r}")

    def _fetch(self, args: dict) -> Work:
        ref, index_id = args.get("ref") or "", args.get("index_id") or ""
        if index_id:
            manifest.check_id(index_id)
            source = None
        else:
            source = gitsafe.parse_source(args.get("url") or "", ref=ref, allow_local=False)

        def work(job: dict) -> dict:
            wanted = source
            if wanted is None:
                index.refresh(self._paths, self._config)
                url = index.url_of(self._paths, self._config, index_id)
                if url is None:
                    raise NotFound(f"no index knows a plugin {index_id!r}")
                wanted = gitsafe.parse_source(url, ref=ref, allow_local=False)
            shown = install.fetch_notice(self._paths, self._config, wanted, index_id=index_id)
            return {"notice": self._keep(shown)}

        return work

    def _check(self, plugin_id: str, ref: str) -> Work:
        notice.git_entry(self._paths, plugin_id)

        def work(job: dict) -> dict:
            found = install.check_updates(self._paths, self._config, [plugin_id], ref=ref)
            return {"notice": self._keep(found[0]) if found else None}

        return work

    def _keep(self, shown: dict) -> dict:
        with self._guard:
            self._notices.pop(shown["notice_id"], None)
            self._notices[shown["notice_id"]] = (self._now() + NOTICE_TTL_S, shown)
            while len(self._notices) > MAX_KEPT:
                del self._notices[next(iter(self._notices))]
        return shown

    def _take(self, notice_id: str, plugin_id: str | None) -> dict:
        """The notice, once: of an installation when `plugin_id` is None, else its update."""
        with self._guard:
            until, shown = self._notices.get(notice_id, (0.0, {}))
            kind = "add" if plugin_id is None else "update"
            fits = shown.get("kind") == kind and plugin_id in (None, shown["id"])
            if not fits or self._now() >= until:
                raise Refused("notice_changed", "show the notice again")
            del self._notices[notice_id]
        return shown

    def _apply(self, notice_id: str, plugin_id: str | None) -> tuple[str, Work]:
        shown = self._take(notice_id, plugin_id)

        def work(job: dict) -> dict:
            how = install.install if plugin_id is None else install.update
            done = how(self._paths, self._config, shown, trial=self._trial(job))
            return {"id": done["id"], "restart": done["restart"]}

        return "installing Python packages" if shown["python"] else "writing", work

    def _rollback(self, plugin_id: str, commit: str) -> Work:
        notice.git_entry(self._paths, plugin_id)

        def work(job: dict) -> dict:
            done = install.rollback(
                self._paths, self._config, plugin_id, to=commit, trial=self._trial(job)
            )
            return {"id": done["id"], "restart": done["restart"]}

        return work

    def _trial(self, job: dict) -> ops.Trial:
        run = trials.runner(self._paths)

        def trial(path: Any, concerns: Any) -> dict:
            job["step"] = "trial start"
            result = run(path, concerns)
            job["step"] = "writing"
            return result

        return trial

    def _do_restart(self, job: dict) -> dict:
        time.sleep(RESTART_DELAY_S)
        self._restart()
        return {}

    def _sync(self, job: dict) -> dict:
        from agentctl_core.plugins import lock, pydeps

        wanted = ops.enabled_manifests(self._found())
        value = pydeps.plan(self._paths, self._config, wanted)
        lock.update(self._paths, lambda data: {**data, "python": value})
        pydeps.prune(self._paths)
        return {"restart": status.running_state(self._paths) is not None}

    def _hosts(self, job: dict) -> dict:
        out = []
        for host in self._node_hosts():
            try:
                out.append({"host": host, "plugins": _listed(self._ask_host(host))})
            except ActlError as error:
                out.append({"host": host, "plugins": [], "error": str(error)})
        return {"hosts": out}

    def _refresh(self, job: dict) -> dict:
        """The person asked: every configured index is fetched again, however new the copy."""
        results = index.refresh(self._paths, self._config, max_age_s=0)
        errors = [f"{r['url']}: {r['error']}" for r in results if r["error"]]
        return {"indexes": self._offered(), "errors": errors}

    def _offered(self) -> list[dict]:
        keys = ("id", "name", "description", "url")
        found = index.entries(self._paths, self._config)
        return [{key: entry[key] for key in keys} for entry in found]

    def _found(self) -> list[loader.Found]:
        return loader.discover(self._paths, self._config)

    def _rows(self, running: dict | None, report: Sequence[BootEntry]) -> list[dict]:
        return status.rows(
            self._paths,
            self._config,
            running=running,
            report=report,
            settings_owners=self._settings_owners(),
        )


def _public(row: dict) -> dict:
    missing = row["missing"]
    out = {key: row[key] for key in _VIEWER}
    out["source"] = {"kind": row["source"].get("kind", "")}
    out["missing"] = {**missing, "plugins": [{"id": p["id"]} for p in missing["plugins"]]}
    return out


def _listed(answer: dict) -> list[dict]:
    """What another machine says it has; its answer is not believed to have the right shape."""
    rows = answer.get("plugins")
    keys = ("id", "version", "commit", "state")
    return [
        {key: str(row.get(key) or "")[:80] for key in keys}
        for row in (rows if isinstance(rows, list) else [])[:MAX_LISTED]
        if isinstance(row, dict)
    ]
