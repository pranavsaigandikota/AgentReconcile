"""SQLite state, idempotency and append-only audit records."""

import json
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from time import monotonic, time
from uuid import uuid4

from . import receipts
from .graph import Graph
from .model import Conflict, Principal, canonical


@dataclass(frozen=True)
class Resource:
    value: str
    version: str


class Store:
    def __init__(self, path: str | Path):
        self.path = Path(path).resolve()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connection() as connection:
            connection.executescript("""
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS resources(
                    tenant TEXT, resource TEXT, version INTEGER NOT NULL, value TEXT NOT NULL,
                    PRIMARY KEY(tenant, resource)
                );
                CREATE TABLE IF NOT EXISTS runs(
                    id TEXT PRIMARY KEY, tenant TEXT NOT NULL, actor TEXT NOT NULL,
                    graph TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1
                );
                CREATE TABLE IF NOT EXISTS audit(
                    sequence INTEGER PRIMARY KEY AUTOINCREMENT, run TEXT NOT NULL,
                    kind TEXT NOT NULL, at REAL NOT NULL, content TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS audit_run ON audit(run, sequence);
                CREATE TABLE IF NOT EXISTS cursors(
                    run TEXT, resource TEXT, cursor INTEGER NOT NULL, PRIMARY KEY(run, resource)
                );
                CREATE TABLE IF NOT EXISTS attempts(
                    tenant TEXT, actor TEXT, key TEXT, run TEXT NOT NULL, digest TEXT NOT NULL,
                    state TEXT NOT NULL, content TEXT, PRIMARY KEY(tenant, actor, key)
                );
                CREATE TABLE IF NOT EXISTS approvals(
                    run TEXT, digest TEXT, provider TEXT NOT NULL, expires REAL NOT NULL, PRIMARY KEY(run, digest)
                );
                CREATE TABLE IF NOT EXISTS receipts(
                    tenant TEXT, sequence INTEGER, hash TEXT NOT NULL, content TEXT NOT NULL,
                    PRIMARY KEY(tenant, sequence)
                );
            """)

    @contextmanager
    def connection(self, *, write: bool = False) -> Iterator[sqlite3.Connection]:
        connection = sqlite3.connect(self.path, timeout=1, isolation_level=None)
        connection.row_factory = sqlite3.Row
        try:
            if write:
                connection.execute("BEGIN IMMEDIATE")
            yield connection
            if write:
                connection.commit()
        except BaseException:
            if write:
                connection.rollback()
            raise
        finally:
            connection.close()

    @staticmethod
    def record(connection: sqlite3.Connection, run: str, kind: str, content: dict) -> None:
        connection.execute("INSERT INTO audit(run, kind, at, content) VALUES(?, ?, ?, ?)",
                           (run, kind, time(), canonical(content).decode()))

    @staticmethod
    def require_run(connection: sqlite3.Connection, principal: Principal, run: str, *, active: bool = True) -> sqlite3.Row:
        row = connection.execute("SELECT graph, active FROM runs WHERE id=? AND tenant=? AND actor=?",
                                 (run, principal.tenant, principal.actor)).fetchone()
        if row is None or (active and not row["active"]):
            raise KeyError("Run unavailable")
        return row

    def open(self, principal: Principal, graph: Graph, *, replaces: str | None = None) -> str:
        run = str(uuid4())
        with self.connection(write=True) as connection:
            if replaces:
                self.require_run(connection, principal, replaces)
                busy = connection.execute("SELECT 1 FROM attempts WHERE run=? AND state IN ('PENDING','UNKNOWN')", (replaces,)).fetchone()
                if busy:
                    raise Conflict("Run has an in-flight effect")
                connection.execute("UPDATE runs SET active=0 WHERE id=?", (replaces,))
            connection.execute("INSERT INTO runs(id, tenant, actor, graph) VALUES(?,?,?,?)",
                               (run, principal.tenant, principal.actor, canonical(graph.wire()).decode()))
            self.record(connection, run, "run_opened", {"graph": graph.wire(), "replaces": replaces})
        return run

    def graph(self, principal: Principal, run: str) -> Graph:
        with self.connection() as connection:
            row = self.require_run(connection, principal, run)
            return Graph.from_wire(json.loads(row["graph"]))

    def append(self, principal: Principal, run: str, kind: str, content: dict, *,
               receipt: dict | None = None, key: bytes | None = None) -> dict | None:
        with self.connection(write=True) as connection:
            self.require_run(connection, principal, run, active=False)
            self.record(connection, run, kind, content)
            return self.seal(connection, principal.tenant, receipt, key) if receipt is not None else None

    def chain(self, tenant: str, receipt: dict, key: bytes | None) -> dict:
        with self.connection(write=True) as connection:
            return self.seal(connection, tenant, receipt, key)

    @staticmethod
    def seal(connection: sqlite3.Connection, tenant: str, body: dict, key: bytes | None) -> dict:
        last = connection.execute("SELECT sequence, hash FROM receipts WHERE tenant=? ORDER BY sequence DESC LIMIT 1",
                                  (tenant,)).fetchone()
        sealed = receipts.seal({
            **body, "schema": receipts.SCHEMA, "tenant": tenant, "at": time(),
            "sequence": last["sequence"] + 1 if last else 1, "prev_hash": last["hash"] if last else receipts.GENESIS,
        }, key)
        connection.execute("INSERT INTO receipts VALUES(?,?,?,?)",
                           (tenant, sealed["sequence"], sealed["hash"], canonical(sealed).decode()))
        return sealed

    def receipts(self, tenant: str) -> list[dict]:
        with self.connection() as connection:
            rows = connection.execute("SELECT content FROM receipts WHERE tenant=? ORDER BY sequence", (tenant,))
            return [json.loads(row["content"]) for row in rows]

    def events(self, principal: Principal, run: str) -> list[dict]:
        with self.connection() as connection:
            self.require_run(connection, principal, run, active=False)
            rows = connection.execute("SELECT kind, at, content FROM audit WHERE run=? ORDER BY sequence", (run,))
            return [{"kind": row["kind"], "at": row["at"], "data": json.loads(row["content"])} for row in rows]

    def advisory(self, principal: Principal, run: str, resource: str, sequence: int) -> str:
        with self.connection(write=True) as connection:
            self.require_run(connection, principal, run)
            current = connection.execute("SELECT cursor FROM cursors WHERE run=? AND resource=?",
                                         (run, resource)).fetchone()
            disposition = "observed"
            if current is not None and sequence <= current["cursor"]:
                disposition = "duplicate" if sequence == current["cursor"] else "out_of_order"
            else:
                connection.execute("""INSERT INTO cursors VALUES(?,?,?)
                                   ON CONFLICT(run,resource) DO UPDATE SET cursor=excluded.cursor""",
                                   (run, resource, sequence))
            self.record(connection, run, "source_event", {"resource": resource, "sequence": sequence,
                                                         "disposition": disposition})
            return disposition

    @staticmethod
    def put(connection: sqlite3.Connection, tenant: str, key: str, value: str) -> str:
        row = connection.execute("""INSERT INTO resources VALUES(?,?,1,?)
                                 ON CONFLICT(tenant,resource) DO UPDATE SET
                                 version=resources.version+1,value=excluded.value RETURNING version""",
                                 (tenant, key, value)).fetchone()
        return str(row["version"])

    def write_resource(self, tenant: str, key: str, value: str) -> str:
        with self.connection(write=True) as connection:
            return self.put(connection, tenant, key, value)

    def read_resource(self, tenant: str, key: str) -> Resource | None:
        with self.connection() as connection:
            row = connection.execute("SELECT value,version FROM resources WHERE tenant=? AND resource=?",
                                     (tenant, key)).fetchone()
            return Resource(row["value"], str(row["version"])) if row else None

    def count_effects(self, tenant: str) -> int:
        with self.connection() as connection:
            return int(connection.execute("""SELECT count(*) FROM audit JOIN runs ON runs.id=audit.run
                                          WHERE runs.tenant=? AND audit.kind='effect'""", (tenant,)).fetchone()[0])

    @staticmethod
    def attempt(connection: sqlite3.Connection, principal: Principal, key: str) -> sqlite3.Row | None:
        return connection.execute("SELECT * FROM attempts WHERE tenant=? AND actor=? AND key=?",
                                  (principal.tenant, principal.actor, key)).fetchone()

    def existing(self, principal: Principal, run: str, key: str, digest: str) -> tuple[str, dict | None]:
        with self.connection() as connection:
            self.require_run(connection, principal, run, active=False)
            return self._existing(self.attempt(connection, principal, key), run, digest)

    @staticmethod
    def _existing(row: sqlite3.Row | None, run: str, digest: str) -> tuple[str, dict | None]:
        if row is None:
            return "NEW", None
        if row["digest"] != digest or row["run"] != run:
            return "MISMATCH", None
        return row["state"], json.loads(row["content"]) if row["content"] else None

    def claim(self, principal: Principal, run: str, key: str, digest: str) -> tuple[str, dict | None]:
        with self.connection(write=True) as connection:
            self.require_run(connection, principal, run)
            state, receipt = self._existing(self.attempt(connection, principal, key), run, digest)
            if state == "NEW":
                connection.execute("INSERT INTO attempts VALUES(?,?,?,?,?,'PENDING',NULL)",
                                   (principal.tenant, principal.actor, key, run, digest))
            return state, receipt

    def finish(self, principal: Principal, run: str, key: str, state: str, receipt: dict | None = None) -> None:
        with self.connection(write=True) as connection:
            args = (principal.tenant, principal.actor, key, run)
            if state == "RELEASE":
                connection.execute("DELETE FROM attempts WHERE tenant=? AND actor=? AND key=? AND run=? AND state='PENDING'", args)
            else:
                updated = connection.execute("""UPDATE attempts SET state=?,content=?
                                             WHERE tenant=? AND actor=? AND key=? AND run=? AND state='PENDING'""",
                                             (state, canonical(receipt).decode() if receipt else None, *args))
                if state == "APPLIED" and updated.rowcount:
                    self.record(connection, run, "effect", {"receipt": receipt, "remote": True})

    def approve(self, approver: Principal, principal: Principal, run: str, digest: str, ttl_seconds: float) -> None:
        if approver.tenant != principal.tenant or approver.actor == principal.actor or not 0 < ttl_seconds <= 3600:
            raise ValueError("Approval requires a separate same-tenant approver and bounded expiration")
        with self.connection(write=True) as connection:
            self.require_run(connection, principal, run)
            expires = time() + ttl_seconds
            connection.execute("""INSERT INTO approvals VALUES(?,?,?,?)
                               ON CONFLICT(run,digest) DO UPDATE SET provider=excluded.provider,expires=excluded.expires""",
                               (run, digest, approver.actor, expires))
            self.record(connection, run, "approval", {"digest": digest, "approver": approver.actor, "expires": expires})

    @staticmethod
    def has_approval(connection: sqlite3.Connection, run: str, digest: str) -> bool:
        return connection.execute("SELECT 1 FROM approvals WHERE run=? AND digest=? AND expires>?",
                                  (run, digest, time())).fetchone() is not None

    def approved(self, run: str, digest: str) -> bool:
        with self.connection() as connection:
            return self.has_approval(connection, run, digest)

    def apply_local(self, principal: Principal, run: str, args: dict, versions: dict[str, str], key: str,
                    deadline: float, approval: str | None, *, shadow: bool = False) -> dict:
        with self.connection(write=True) as connection:
            self.require_run(connection, principal, run)
            pending = self.attempt(connection, principal, key)
            if pending is None or pending["state"] != "PENDING" or pending["run"] != run:
                raise Conflict("Missing active commit reservation")
            if monotonic() >= deadline:
                raise Conflict("Deadline reached before effect")
            if approval is not None and not self.has_approval(connection, run, approval):
                raise Conflict("Approval expired before effect")
            for dependency, expected in versions.items():
                row = connection.execute("SELECT version FROM resources WHERE tenant=? AND resource=?",
                                         (principal.tenant, dependency)).fetchone()
                if row is None or str(row["version"]) != expected:
                    raise Conflict("A transactional version precondition failed")
            target = args["target"]
            revision = self.put(connection, principal.tenant, target, args["value"])
            receipt = {"id": str(uuid4()), "target": target, "version": revision}
            self.record(connection, run, "effect", {"receipt": receipt, "key_digest": pending["digest"],
                                                    "shadow": shadow, "versions": versions})
            connection.execute("""UPDATE attempts SET state='APPLIED',content=?
                               WHERE tenant=? AND actor=? AND key=?""",
                               (canonical(receipt).decode(), principal.tenant, principal.actor, key))
            return receipt
