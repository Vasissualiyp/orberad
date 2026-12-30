"""The timeline index of this machine: an SQLite file made from the journal.

One process writes at a time, under `index.lock`, and only for one pass or one rebuild; readers
take no lock. The file is disposable: a rebuild empties and refills it in place, with the same
answers after.
"""

from __future__ import annotations

import contextlib
import json
import sqlite3
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from agentctl_core.kernel import log
from agentctl_core.kernel.clock import parse
from agentctl_core.kernel.errors import Refused
from agentctl_core.kernel.journal import Journal
from agentctl_core.model.types import TimelineEvent
from agentctl_core.timeline.dbfile import POLL, SCHEMA, DbFile, id_key, wal_ok
from agentctl_core.timeline.derive import DeriveCtx, derive, retention_of
from agentctl_core.timeline.journal import Cursor, complete_end, read_new, replaced
from agentctl_core.timeline.lanes import word

__all__ = ["BATCH", "Index", "id_key", "wal_ok"]

BATCH = 2000  # events per transaction


# `ORDER BY t, length(id), id` below is write order: events of one moment are of one day, so their
# ids differ only in the offset. SQLite does it much faster than a collation.
def _where(
    start: float,
    end: float,
    ref: str | None,
    refs: Sequence[str] | None,
    host: str | None,
) -> tuple[list[str], list[Any]]:
    sql, args = ["t >= ?", "t < ?"], [start, end]
    if ref is not None:
        sql.append("ref = ?")
        args.append(ref)
    if refs is not None:  # an empty list matches nothing
        sql.append("ref IN (SELECT value FROM json_each(?))")
        args.append(json.dumps(list(refs)))
    if host is not None:
        sql.append("host = ?")
        args.append(host)
    return sql, args


class Index(DbFile):
    def __init__(self, path: Path, *, wal: bool | None = None) -> None:
        super().__init__(path, wal=wal)
        self.last_lines = 0  # journal events read by the last pass

    # -- filling

    @staticmethod
    def _cursors(db: sqlite3.Connection) -> dict[str, Cursor]:
        rows = db.execute("SELECT day, off, inode, size FROM cursor")
        return {row[0]: Cursor(*row) for row in rows}

    def _apply(
        self,
        db: sqlite3.Connection,
        ctx: DeriveCtx,
        journal_dir: Path,
        cursors: dict[str, Cursor],
        since_day: str | None = None,
    ) -> tuple[int, int] | None:
        """One batch inside an open transaction: (rows added, events read), None at the end."""
        events, moved, dropped = read_new(
            journal_dir, cursors, max_lines=BATCH, since_day=since_day
        )
        if not (events or moved or dropped):
            return None
        for day in dropped:
            low = f"{ctx.host}:{day}:"
            db.execute("DELETE FROM ev WHERE id >= ? AND id < ?", (low, low[:-1] + ";"))
        rows = []
        for event in events:
            found = derive(event, ctx)
            if found is None or not (stamp := parse(found.ts)):
                continue
            rows.append(
                (
                    found.id,
                    stamp,
                    found.ts,
                    found.kind,
                    found.ref,
                    found.host,
                    retention_of(found.kind, ctx),
                    json.dumps(found.data, separators=(",", ":")),
                    word(found.kind, found.data.get("to")) if found.ref else None,
                )
            )
        added = db.executemany("INSERT OR IGNORE INTO ev VALUES (?,?,?,?,?,?,?,?,?)", rows).rowcount
        db.executemany(
            "INSERT OR REPLACE INTO cursor VALUES (?,?,?,?)",
            [(c.day, c.offset, c.inode, c.size) for c in moved.values()],
        )
        cursors.update(moved)
        return max(added, 0), len(events)

    def catch_up(
        self,
        journal_dir: Path,
        ctx: DeriveCtx,
        *,
        budget_s: float = 0.5,
        wait: bool = False,
    ) -> int:
        """One pass of at most `budget_s`; the number of rows added."""
        deadline = time.monotonic() + budget_s
        self.last_lines = 0

        def work(db: sqlite3.Connection) -> int:
            if self.meta_of(db, "host") != ctx.host:  # the ids carry the name: start again
                db.execute("BEGIN IMMEDIATE")
                db.execute("DELETE FROM ev")
                db.execute("DELETE FROM cursor")
                self.put_meta(db, "host", ctx.host)
                db.execute("COMMIT")
            cursors = self._cursors(db)
            gone = [(day,) for day in set(cursors) - set(Journal(journal_dir).days())]
            if gone:
                db.executemany("DELETE FROM cursor WHERE day = ?", gone)
            added = 0
            while True:
                db.execute("BEGIN IMMEDIATE")
                done = self._apply(db, ctx, journal_dir, cursors)
                db.execute("COMMIT")
                if done is None:
                    return added
                added += done[0]
                self.last_lines += done[1]
                if time.monotonic() >= deadline:
                    return added

        with self.lock(budget_s if wait else 0.0) as held:
            if not held:
                return 0
            try:
                return self.write(ctx.host, work)
            except sqlite3.OperationalError as error:
                log.get("timeline").warning("the index was not written: %s", error)
                return 0

    def _journal_state(self, journal_dir: Path) -> tuple[list[tuple[Path, int]], bool]:
        """((day file, offset read) of each day with unread lines, whether anything differs)."""

        def work(db: sqlite3.Connection) -> dict[str, Cursor]:
            return self._cursors(db) if self.meta_of(db, "schema") == SCHEMA else {}

        cursors = self.read(work, {})
        unread, differs = [], False
        for day in Journal(journal_dir).days():
            path = Path(journal_dir) / f"{day}.jsonl"
            cursor = cursors.get(day)
            try:
                info = path.stat()
                if cursor is None or replaced(cursor, info.st_ino, info.st_size):
                    unread.append((path, 0))
                    differs = True
                elif complete_end(path, cursor.offset, info.st_size) > cursor.offset:
                    unread.append((path, cursor.offset))
                    differs = True
            except FileNotFoundError:
                continue
            except OSError:
                differs = True
        return unread, differs

    def behind(self, journal_dir: Path) -> bool:
        try:
            return self._journal_state(journal_dir)[1]
        except Refused:
            return True

    def _remaining(self, journal_dir: Path) -> int:
        count = 0
        for path, offset in self._journal_state(journal_dir)[0]:
            with contextlib.suppress(OSError), open(path, "rb") as handle:
                handle.seek(offset)
                while chunk := handle.read(1 << 20):
                    count += chunk.count(b"\n")
        return count

    def catch_up_to_end(
        self,
        journal_dir: Path,
        ctx: DeriveCtx,
        *,
        budget_s: float,
        progress: Callable[[int, int], None] | None = None,
    ) -> bool:
        """Read until the journal's end or until the budget is spent; True at the end."""
        started = time.monotonic()
        done, report = 0, 2.0
        while self.behind(journal_dir):
            left = budget_s - (time.monotonic() - started)
            if left <= 0:
                return False
            self.catch_up(journal_dir, ctx, budget_s=min(left, 0.5), wait=True)
            done += self.last_lines
            if not self.last_lines:
                time.sleep(min(POLL, left))
            elapsed = time.monotonic() - started
            if progress and elapsed >= report:
                progress(done, done + self._remaining(journal_dir))
                report = elapsed + 0.5
        return True

    def rebuild(
        self,
        journal_dir: Path,
        ctx: DeriveCtx,
        *,
        wait: float = 30.0,
        since_day: str | None = None,
    ) -> int:
        """Empty and refill in one transaction; the number of rows."""
        busy = Refused("busy", "the index is being written; try again")

        def work(db: sqlite3.Connection) -> int:
            db.execute("BEGIN IMMEDIATE")
            db.execute("DELETE FROM ev")
            db.execute("DELETE FROM cursor")
            self.put_meta(db, "host", ctx.host)
            self.put_meta(db, "built_at", str(time.time()))
            cursors: dict[str, Cursor] = {}
            added = 0
            while (done := self._apply(db, ctx, journal_dir, cursors, since_day)) is not None:
                added += done[0]
            db.execute("COMMIT")
            return added

        with self.lock(wait) as held:
            if not held:
                raise busy
            try:
                return self.write(ctx.host, work)
            except sqlite3.OperationalError as error:
                raise busy from error

    # -- reading

    def events(
        self,
        *,
        start: float,
        end: float,
        ref: str | None = None,
        refs: Sequence[str] | None = None,
        host: str | None = None,
        kinds: Sequence[str] | None = None,
        before: tuple[float, str] | None = None,
        limit: int = 200,
    ) -> list[TimelineEvent]:
        """Newest first; `before` is the (time, id) of the last event already given."""
        sql, args = _where(start, end, ref, refs, host)
        if kinds:
            sql.append("kind IN (SELECT value FROM json_each(?))")
            args.append(json.dumps(list(kinds)))
        if before:
            sql.append("t <= ? AND (t < ? OR id < ? COLLATE evid)")
            args += [before[0], before[0], before[1]]
        query = (
            f"SELECT ts, kind, ref, host, data, id FROM ev WHERE {' AND '.join(sql)} "  # noqa: S608
            "ORDER BY t DESC, id COLLATE evid DESC LIMIT ?"
        )
        rows = self.read(lambda db: db.execute(query, [*args, limit]).fetchall(), [])
        return [
            TimelineEvent(ts=ts, kind=kind, ref=r, host=h, data=json.loads(data), id=ident)
            for ts, kind, r, h, data, ident in rows
        ]

    def states(
        self,
        *,
        start: float,
        end: float,
        ref: str | None = None,
        refs: Sequence[str] | None = None,
        host: str | None = None,
    ) -> tuple[list[tuple[float, str, str, str]], dict[str, str]]:
        """(the state changes of each ref in the window, in time order per ref; the state of each
        ref at `start`). An agent's start gives its first state, its removal or deletion ends it
        (lanes.word). Rows are (t, ref, seq, word), `seq` the write order. Both read only the
        index ev_lane, a machine as the refs it starts."""
        sql, args = _where(start, end, ref, refs, None)
        if host is not None:
            sql.append("ref >= ? AND ref < ?")  # "0" follows "/"
            args += [f"{host}/", f"{host}0"]
        only = " AND ".join(["w IS NOT NULL", *sql[2:]])
        rows_query = (
            "SELECT t, ref, rowid, w FROM ev INDEXED BY ev_lane "  # noqa: S608
            f"WHERE {only} AND t >= ? AND t < ? ORDER BY ref, t"
        )
        # With max(t), SQLite takes the other columns from the newest row of each group.
        before_query = f"SELECT ref, w, max(t) FROM ev WHERE {only} AND t < ? GROUP BY ref"  # noqa: S608

        def work(db: sqlite3.Connection) -> tuple[list, dict]:
            rows = db.execute(rows_query, [*args[2:], start, end]).fetchall()
            found = db.execute(before_query, [*args[2:], start])
            return rows, {r: word for r, word, _t in found}

        return self.read(work, ([], {}))

    def oldest(
        self,
        *,
        ref: str | None = None,
        refs: Sequence[str] | None = None,
        host: str | None = None,
    ) -> float | None:
        """When the oldest event of the scope happened; None when it has none."""
        sql, args = _where(0, float("inf"), ref, refs, host)
        query = f"SELECT min(t) FROM ev WHERE {' AND '.join(sql)}"  # noqa: S608
        row = self.read(lambda db: db.execute(query, args).fetchone(), None)
        return row[0] if row else None

    def marks(
        self,
        *,
        start: float,
        end: float,
        ref: str | None = None,
        refs: Sequence[str] | None = None,
        host: str | None = None,
    ) -> list[tuple[float, str, str, str]]:
        """(time, ref, kind, id) of every event of an agent but its state changes, oldest first."""
        sql, args = _where(start, end, ref, refs, host)
        sql += ["ref IS NOT NULL", "kind != 'agent.state'"]
        query = (
            f"SELECT t, ref, kind, id FROM ev WHERE {' AND '.join(sql)} ORDER BY t, length(id), id"  # noqa: S608
        )
        return self.read(lambda db: db.execute(query, args).fetchall(), [])

    def named(
        self, refs: Sequence[str]
    ) -> tuple[dict[tuple[str, str], dict[str, Any]], dict[str, str]]:
        """What says who an agent is: the data of the newest start, removal and rename of each
        ref, and the text of the first thing sent to it."""
        wanted = "ref IN (SELECT value FROM json_each(?))"
        # With max(t) and min(t), SQLite takes the other columns from that row of the group.
        newest = (
            f"SELECT ref, kind, data, max(t) FROM ev WHERE {wanted} AND kind IN "  # noqa: S608
            "('agent.started', 'agent.removed', 'agent.renamed') GROUP BY ref, kind"
        )
        first = (
            f"SELECT ref, data, min(t) FROM ev WHERE {wanted} AND kind = 'agent.sent' "  # noqa: S608
            "GROUP BY ref"
        )
        args = [json.dumps(list(refs))]

        def work(db: sqlite3.Connection) -> tuple[dict, dict]:
            named = {(r, k): json.loads(d) for r, k, d, _t in db.execute(newest, args)}
            sent = {r: json.loads(d).get("text", "") for r, d, _t in db.execute(first, args)}
            return named, sent

        return self.read(work, ({}, {}))

    def prune(self, cutoffs: Mapping[str, float]) -> int:
        """Delete the rows of each retention class that are older than its cutoff."""

        def work(db: sqlite3.Connection) -> int:
            db.execute("BEGIN IMMEDIATE")
            removed = sum(
                db.execute("DELETE FROM ev WHERE ret = ? AND t < ?", pair).rowcount
                for pair in cutoffs.items()
            )
            db.execute("COMMIT")
            return removed

        return self._maintain(work)
