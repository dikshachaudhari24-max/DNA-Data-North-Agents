"""Persistent local dashboard history with conversation-owned artifacts."""

import hashlib
import json
import os
import re
import shutil
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from dna.core.config import Settings


def dashboard_settings(settings: Settings, *, production: bool = False) -> Settings:
    """Resolve relative dashboard storage outside whichever target project is open."""
    if os.name == "nt":
        base = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData/Local")) / "DNA"
    else:
        base = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share")) / "dna"
    updates: dict[str, Path] = {}
    if production or not settings.workspace_dir.is_absolute():
        updates["workspace_dir"] = base / "workspaces"
    if production or not settings.report_dir.is_absolute():
        updates["report_dir"] = base / "reports"
    return settings.model_copy(update=updates) if updates else settings


def dashboard_data_root(settings: Settings) -> Path:
    """Return DNA's private data directory, outside the checked-out repository."""
    if settings.workspace_dir.is_absolute() and settings.report_dir.is_absolute():
        return settings.workspace_dir.resolve().parent / "data"
    if os.name == "nt":
        return Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData/Local")) / "DNA" / "data"
    return Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share")) / "dna" / "data"


def _now() -> str:
    return datetime.now(UTC).isoformat()


class DashboardLibrary:
    """Small SQLite store for projects, chats, run links, and retained PDFs."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.data_root = dashboard_data_root(settings).resolve()
        self.root = self.data_root / "dashboard"
        self.root.mkdir(parents=True, exist_ok=True)
        self.database = self.root / "library.sqlite3"
        self.legacy_database = (settings.workspace_dir / "dashboard" / "library.sqlite3").resolve()
        self._copy_legacy_database()
        self._initialize()
        self._migrate_legacy_reports()
        self._import_legacy_runs()

    def _copy_legacy_database(self) -> None:
        if self.database.exists() or not self.legacy_database.is_file():
            return
        if self.legacy_database == self.database:
            return
        with sqlite3.connect(self.legacy_database, timeout=10) as source:
            with sqlite3.connect(self.database, timeout=10) as target:
                source.backup(target)

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.database, timeout=10)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA journal_mode = WAL")
        return connection

    def _initialize(self) -> None:
        with self._connect() as db:
            db.executescript(
                """
                CREATE TABLE IF NOT EXISTS meta (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS projects (
                    project_id TEXT PRIMARY KEY,
                    display_name TEXT NOT NULL,
                    source_path TEXT NOT NULL,
                    compatibility_json TEXT NOT NULL DEFAULT '{}',
                    removed_at TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE UNIQUE INDEX IF NOT EXISTS active_project_path
                    ON projects(source_path) WHERE removed_at IS NULL;
                CREATE TABLE IF NOT EXISTS chats (
                    chat_id TEXT PRIMARY KEY,
                    project_id TEXT NOT NULL,
                    title TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS messages (
                    message_id TEXT PRIMARY KEY,
                    chat_id TEXT NOT NULL,
                    role TEXT NOT NULL CHECK(role IN ('user', 'assistant', 'system')),
                    content TEXT NOT NULL,
                    attachment TEXT,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS runs (
                    session_id TEXT PRIMARY KEY,
                    project_id TEXT,
                    project_name TEXT NOT NULL,
                    source_path TEXT NOT NULL,
                    chat_id TEXT,
                    prompt TEXT NOT NULL,
                    requirements_path TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    status TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS run_history_order
                    ON runs(project_id, created_at ASC);
                CREATE TABLE IF NOT EXISTS reports (
                    report_id TEXT PRIMARY KEY,
                    session_id TEXT NOT NULL UNIQUE,
                    project_id TEXT,
                    project_name TEXT NOT NULL,
                    source_path TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    pdf_path TEXT NOT NULL,
                    sha256 TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS attachments (
                    attachment_id TEXT PRIMARY KEY,
                    chat_id TEXT NOT NULL,
                    kind TEXT NOT NULL CHECK(kind IN ('requirements_csv','report_pdf')),
                    original_name TEXT NOT NULL,
                    stored_path TEXT NOT NULL,
                    source_path TEXT,
                    sha256 TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS schema_migrations (
                    version INTEGER PRIMARY KEY,
                    applied_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS report_history_order
                    ON reports(created_at ASC);
                """
            )
            report_columns = {str(row[1]) for row in db.execute("PRAGMA table_info(reports)")}
            if "chat_id" not in report_columns:
                db.execute("ALTER TABLE reports ADD COLUMN chat_id TEXT")
            if "attachment_id" not in report_columns:
                db.execute("ALTER TABLE reports ADD COLUMN attachment_id TEXT")
            version = int(db.execute("PRAGMA user_version").fetchone()[0])
            if version > 3:
                raise RuntimeError(
                    f"Dashboard database schema {version} is newer than this DNA version supports"
                )
            if version < 1:
                db.execute("INSERT OR IGNORE INTO schema_migrations VALUES(1, ?)", (_now(),))
            if version < 2:
                db.execute("INSERT OR IGNORE INTO schema_migrations VALUES(2, ?)", (_now(),))
            db.execute(
                "CREATE TABLE IF NOT EXISTS summaries "
                "(session_id TEXT PRIMARY KEY, payload TEXT NOT NULL)"
            )
            db.execute("PRAGMA user_version = 3")

    def chat_root(self, chat_id: str) -> Path:
        if not re.fullmatch(r"[0-9a-f]{32}", chat_id):
            raise ValueError("Invalid chat identifier")
        root = self.data_root / "chats"
        target = root / chat_id
        if target.resolve() != target:
            raise ValueError("Chat storage path is outside DNA's data directory")
        return target

    def owned_dir(self, chat_id: str, name: str) -> Path:
        path = self.chat_root(chat_id) / name
        if name not in {"attachments", "reports"} or path.resolve() != path:
            raise ValueError("Unsafe attachment directory")
        return path

    def _migrate_legacy_reports(self) -> None:
        with self._connect() as db:
            rows = [dict(row) for row in db.execute("SELECT * FROM reports ORDER BY created_at")]
        for report in rows:
            chat_id = report.get("chat_id")
            if not chat_id:
                try:
                    chat_id = self.run(str(report["session_id"])).get("chat_id")
                except ValueError:
                    chat_id = None
            if not chat_id:
                project_id = report.get("project_id")
                if not project_id:
                    continue
                chat_id = uuid4().hex
                now = _now()
                with self._connect() as db:
                    if not db.execute(
                        "SELECT 1 FROM projects WHERE project_id=?", (project_id,)
                    ).fetchone():
                        continue
                    db.execute(
                        "INSERT INTO chats VALUES(?,?,?,?,?)",
                        (chat_id, project_id, "Imported reports", now, now),
                    )
                    db.execute(
                        "UPDATE runs SET chat_id=? WHERE session_id=? AND chat_id IS NULL",
                        (chat_id, report["session_id"]),
                    )
            try:
                chat_root = self.chat_root(str(chat_id))
                reports_dir = chat_root / "reports"
                reports_dir.mkdir(parents=True, exist_ok=True)
                target = (reports_dir / f"{report['report_id']}.pdf").resolve()
                if reports_dir.resolve() not in target.parents:
                    continue
                source = Path(str(report["pdf_path"])).resolve(strict=True)
                if source.suffix.lower() != ".pdf" or not source.is_file():
                    continue
                legacy_report_root = (self.settings.report_dir / "dashboard").resolve()
                if legacy_report_root not in source.parents:
                    continue
                if source != target and not target.exists():
                    shutil.copy2(source, target)
                digest = hashlib.sha256(target.read_bytes()).hexdigest()
                existing_attachment = None
                try:
                    existing_attachment = self.attachment(str(report["report_id"]))
                except ValueError:
                    pass
                if existing_attachment is None:
                    self.add_attachment(
                        attachment_id=str(report["report_id"]),
                        chat_id=str(chat_id),
                        kind="report_pdf",
                        original_name=source.name,
                        stored_path=target,
                    )
                with self._connect() as db:
                    db.execute(
                        "UPDATE reports SET chat_id=?,attachment_id=?,pdf_path=?,sha256=? "
                        "WHERE report_id=?",
                        (chat_id, report["report_id"], str(target), digest, report["report_id"]),
                    )
            except (OSError, ValueError):
                continue

    def _import_legacy_runs(self) -> None:
        run_root = (self.settings.workspace_dir / "agent_requests").resolve()
        if not run_root.is_dir():
            return
        for path in sorted(run_root.glob("*.json")):
            try:
                if path.stat().st_size > 50_000_000:
                    continue
                record = json.loads(path.read_text(encoding="utf-8"))
                if not isinstance(record, dict):
                    continue
                session_id = str(record.get("session_id", ""))
                source = str(
                    record.get("analysis", {}).get("root")
                    or record.get("project")
                    or record.get("application")
                    or ""
                )
                source_path = Path(source)
                if (
                    not re.fullmatch(r"[A-Za-z0-9_.-]{1,160}", session_id)
                    or path.stem != session_id
                    or not source_path.is_absolute()
                ):
                    continue
                source_path = source_path.resolve()
                now = _now()
                created_at = str(record.get("created_at") or now)
                status = str(record.get("status") or "UNKNOWN_OUTCOME")
                if status in {"RUNNING", "PENDING", "NOT_RUN"}:
                    status = "UNKNOWN_OUTCOME"
                with self._connect() as db:
                    if db.execute(
                        "SELECT 1 FROM runs WHERE session_id=?", (session_id,)
                    ).fetchone():
                        continue
                    project = db.execute(
                        "SELECT project_id FROM projects WHERE source_path=? "
                        "ORDER BY removed_at IS NULL DESC LIMIT 1",
                        (str(source_path),),
                    ).fetchone()
                    project_id = str(project[0]) if project else uuid4().hex
                    if not project:
                        db.execute(
                            "INSERT INTO projects VALUES(?,?,?,?,NULL,?,?)",
                            (
                                project_id,
                                source_path.name or "Legacy Qt project",
                                str(source_path),
                                json.dumps({"supported": False, "legacy": True}),
                                created_at,
                                now,
                            ),
                        )
                    chat = db.execute(
                        "SELECT chat_id FROM chats WHERE project_id=? ORDER BY created_at LIMIT 1",
                        (project_id,),
                    ).fetchone()
                    chat_id = str(chat[0]) if chat else uuid4().hex
                    if not chat:
                        db.execute(
                            "INSERT INTO chats VALUES(?,?,?,?,?)",
                            (chat_id, project_id, "Imported run history", created_at, now),
                        )
                    functional = record.get("functional_report") or {}
                    requirements_path = str(
                        record.get("requirements_path")
                        or functional.get("requirement_source")
                        or ""
                    )
                    project_name = str(record.get("project_name") or source_path.name)
                    db.execute(
                        "INSERT OR IGNORE INTO runs VALUES(?,?,?,?,?,?,?,?,?,?)",
                        (
                            session_id,
                            project_id,
                            project_name,
                            str(source_path),
                            chat_id,
                            "Imported legacy run",
                            requirements_path,
                            created_at,
                            now,
                            status,
                        ),
                    )
                    summary = self._legacy_run_summary(record)
                    db.execute(
                        "INSERT INTO messages VALUES(?,?,?,?,?,?)",
                        (uuid4().hex, chat_id, "assistant", summary, None, now),
                    )
            except (OSError, ValueError, TypeError, json.JSONDecodeError, sqlite3.Error):
                continue

    @staticmethod
    def _legacy_run_summary(record: dict[str, Any]) -> str:
        functional = record.get("functional_report") or {}
        tests = functional.get("functional_tests") or {}
        status = str(record.get("status") or "UNKNOWN_OUTCOME")
        return (
            f"Imported legacy run: {status}. "
            f"{int(tests.get('passed', 0) or 0)} passed, "
            f"{int(tests.get('failed', 0) or 0)} failed, "
            f"{int(tests.get('blocked', 0) or 0)} blocked."
        )

    def get_selected_project(self) -> str | None:
        with self._connect() as db:
            row = db.execute("SELECT value FROM meta WHERE key='selected_project'").fetchone()
            return str(row[0]) if row else None

    def select_project(self, project_id: str) -> None:
        with self._connect() as db:
            exists = db.execute(
                "SELECT 1 FROM projects WHERE project_id=? AND removed_at IS NULL", (project_id,)
            ).fetchone()
            if not exists:
                raise ValueError("Project is not in the active library")
            db.execute(
                "INSERT INTO meta(key,value) VALUES('selected_project',?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (project_id,),
            )

    def add_project(self, source_path: Path, compatibility: dict[str, Any]) -> dict[str, Any]:
        path = str(source_path.resolve(strict=True))
        name = source_path.resolve().name or str(source_path)
        now = _now()
        with self._connect() as db:
            row = db.execute(
                "SELECT project_id FROM projects WHERE source_path=? AND removed_at IS NULL",
                (path,),
            ).fetchone()
            if row:
                project_id = str(row[0])
                db.execute(
                    "UPDATE projects SET compatibility_json=?, updated_at=? WHERE project_id=?",
                    (json.dumps(compatibility), now, project_id),
                )
            else:
                removed = db.execute(
                    "SELECT project_id FROM projects WHERE source_path=? "
                    "AND removed_at IS NOT NULL ORDER BY updated_at DESC LIMIT 1",
                    (path,),
                ).fetchone()
                project_id = str(removed[0]) if removed else uuid4().hex
                if removed:
                    db.execute(
                        "UPDATE projects SET display_name=?, compatibility_json=?, "
                        "removed_at=NULL, updated_at=? WHERE project_id=?",
                        (name, json.dumps(compatibility), now, project_id),
                    )
                else:
                    db.execute(
                        "INSERT INTO projects VALUES(?,?,?,?,NULL,?,?)",
                        (project_id, name, path, json.dumps(compatibility), now, now),
                    )
            db.execute(
                "INSERT INTO meta(key,value) VALUES('selected_project',?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (project_id,),
            )
        return self.project(project_id)

    def project(self, project_id: str) -> dict[str, Any]:
        with self._connect() as db:
            row = db.execute(
                "SELECT * FROM projects WHERE project_id=? AND removed_at IS NULL", (project_id,)
            ).fetchone()
        if row is None:
            raise ValueError("Project is not in the active library")
        return self._project_dict(row)

    @staticmethod
    def _project_dict(row: sqlite3.Row) -> dict[str, Any]:
        value = dict(row)
        value["compatibility"] = json.loads(value.pop("compatibility_json"))
        return value

    def projects(self) -> list[dict[str, Any]]:
        with self._connect() as db:
            rows = db.execute(
                "SELECT * FROM projects WHERE removed_at IS NULL ORDER BY created_at ASC"
            ).fetchall()
            projects = [self._project_dict(row) for row in rows]
            for project in projects:
                project["chats"] = [
                    dict(row)
                    for row in db.execute(
                        "SELECT chat_id, title, created_at, updated_at FROM chats "
                        "WHERE project_id=? ORDER BY created_at ASC",
                        (project["project_id"],),
                    )
                ]
                project["runs"] = [
                    dict(row)
                    for row in db.execute(
                        "SELECT session_id, chat_id, prompt, requirements_path, "
                        "created_at, updated_at, status "
                        "FROM runs WHERE project_id=? ORDER BY created_at ASC",
                        (project["project_id"],),
                    )
                ]
        return projects

    def rename_project(self, project_id: str, name: str) -> None:
        with self._connect() as db:
            result = db.execute(
                "UPDATE projects SET display_name=?, updated_at=? "
                "WHERE project_id=? AND removed_at IS NULL",
                (name, _now(), project_id),
            )
            if result.rowcount != 1:
                raise ValueError("Project is not in the active library")

    def remove_project(self, project_id: str) -> None:
        with self._connect() as db:
            result = db.execute(
                "UPDATE projects SET removed_at=?, updated_at=? "
                "WHERE project_id=? AND removed_at IS NULL",
                (_now(), _now(), project_id),
            )
            if result.rowcount != 1:
                raise ValueError("Project is not in the active library")
            db.execute("DELETE FROM meta WHERE key='selected_project' AND value=?", (project_id,))

    def create_chat(self, project_id: str, title: str = "New chat") -> dict[str, Any]:
        now = _now()
        chat_id = uuid4().hex
        with self._connect() as db:
            if not db.execute(
                "SELECT 1 FROM projects WHERE project_id=? AND removed_at IS NULL", (project_id,)
            ).fetchone():
                raise ValueError("Project is not in the active library")
            db.execute(
                "INSERT INTO chats VALUES(?,?,?,?,?)", (chat_id, project_id, title, now, now)
            )
        return {
            "chat_id": chat_id,
            "project_id": project_id,
            "title": title,
            "created_at": now,
            "updated_at": now,
            "messages": [],
        }

    def ensure_default_chat(self, project_id: str) -> dict[str, Any]:
        with self._connect() as db:
            row = db.execute(
                "SELECT chat_id FROM chats WHERE project_id=? ORDER BY created_at ASC LIMIT 1",
                (project_id,),
            ).fetchone()
        return self.chat(str(row[0])) if row else self.create_chat(project_id)

    def chat(self, chat_id: str) -> dict[str, Any]:
        with self._connect() as db:
            row = db.execute("SELECT * FROM chats WHERE chat_id=?", (chat_id,)).fetchone()
            if row is None:
                raise ValueError("Chat was not found")
            value = dict(row)
            value["messages"] = [
                dict(message)
                for message in db.execute(
                    "SELECT message_id, role, content, attachment, created_at FROM messages "
                    "WHERE chat_id=? ORDER BY created_at ASC, rowid ASC",
                    (chat_id,),
                )
            ]
            attachment_rows = db.execute(
                "SELECT * FROM attachments WHERE chat_id=? ORDER BY created_at ASC",
                (chat_id,),
            ).fetchall()
            value["attachments"] = [dict(item) for item in attachment_rows]
            attachments_by_id = {str(item["attachment_id"]): dict(item) for item in attachment_rows}
            for message in value["messages"]:
                message["attachment_detail"] = attachments_by_id.get(str(message.get("attachment")))
        return value

    def rename_chat(self, chat_id: str, title: str) -> None:
        with self._connect() as db:
            result = db.execute(
                "UPDATE chats SET title=?, updated_at=? WHERE chat_id=?", (title, _now(), chat_id)
            )
            if result.rowcount != 1:
                raise ValueError("Chat was not found")

    def chat_resources(self, chat_id: str) -> dict[str, Any]:
        with self._connect() as db:
            chat = db.execute("SELECT * FROM chats WHERE chat_id=?", (chat_id,)).fetchone()
            if chat is None:
                raise ValueError("Chat was not found")
            return {
                "chat": dict(chat),
                "runs": [
                    dict(row)
                    for row in db.execute("SELECT * FROM runs WHERE chat_id=?", (chat_id,))
                ],
                "reports": [
                    dict(row)
                    for row in db.execute("SELECT * FROM reports WHERE chat_id=?", (chat_id,))
                ],
                "attachments": [
                    dict(row)
                    for row in db.execute("SELECT * FROM attachments WHERE chat_id=?", (chat_id,))
                ],
            }

    def delete_chat(self, chat_id: str) -> dict[str, Any]:
        resources = self.chat_resources(chat_id)
        with self._connect() as db:
            db.execute("DELETE FROM messages WHERE chat_id=?", (chat_id,))
            db.execute("DELETE FROM reports WHERE chat_id=?", (chat_id,))
            db.execute(
                "DELETE FROM summaries WHERE session_id IN "
                "(SELECT session_id FROM runs WHERE chat_id=?)",
                (chat_id,),
            )
            db.execute("DELETE FROM runs WHERE chat_id=?", (chat_id,))
            db.execute("DELETE FROM attachments WHERE chat_id=?", (chat_id,))
            db.execute("DELETE FROM chats WHERE chat_id=?", (chat_id,))
        return resources

    def add_attachment(
        self,
        *,
        chat_id: str,
        kind: str,
        original_name: str,
        stored_path: Path,
        source_path: Path | None = None,
        attachment_id: str | None = None,
    ) -> dict[str, Any]:
        if kind not in {"requirements_csv", "report_pdf"}:
            raise ValueError("Unsupported attachment kind")
        attachment_id = attachment_id or uuid4().hex
        payload = {
            "attachment_id": attachment_id,
            "chat_id": chat_id,
            "kind": kind,
            "original_name": Path(original_name).name[:255],
            "stored_path": str(stored_path.resolve(strict=True)),
            "source_path": str(source_path.resolve(strict=True)) if source_path else None,
            "sha256": hashlib.sha256(stored_path.read_bytes()).hexdigest(),
            "created_at": _now(),
        }
        with self._connect() as db:
            if not db.execute("SELECT 1 FROM chats WHERE chat_id=?", (chat_id,)).fetchone():
                raise ValueError("Chat was not found")
            db.execute(
                "INSERT INTO attachments VALUES(?,?,?,?,?,?,?,?)",
                tuple(
                    payload[key]
                    for key in (
                        "attachment_id",
                        "chat_id",
                        "kind",
                        "original_name",
                        "stored_path",
                        "source_path",
                        "sha256",
                        "created_at",
                    )
                ),
            )
        return payload

    def attachment(self, attachment_id: str) -> dict[str, Any]:
        with self._connect() as db:
            row = db.execute(
                "SELECT * FROM attachments WHERE attachment_id=?", (attachment_id,)
            ).fetchone()
        if row is None:
            raise ValueError("Attachment was not found")
        return dict(row)

    def add_message(
        self, chat_id: str, role: str, content: str, attachment: str | None = None
    ) -> dict[str, Any]:
        message = {
            "message_id": uuid4().hex,
            "chat_id": chat_id,
            "role": role,
            "content": content,
            "attachment": attachment,
            "created_at": _now(),
        }
        with self._connect() as db:
            result = db.execute(
                "UPDATE chats SET updated_at=? WHERE chat_id=?", (message["created_at"], chat_id)
            )
            if result.rowcount != 1:
                raise ValueError("Chat was not found")
            db.execute("INSERT INTO messages VALUES(?,?,?,?,?,?)", tuple(message.values()))
        return message

    def add_message_once(
        self, chat_id: str, role: str, content: str, attachment: str | None = None
    ) -> dict[str, Any]:
        with self._connect() as db:
            row = db.execute(
                "SELECT message_id,chat_id,role,content,attachment,created_at FROM messages "
                "WHERE chat_id=? AND role=? AND attachment=? ORDER BY created_at LIMIT 1",
                (chat_id, role, attachment),
            ).fetchone()
        return dict(row) if row else self.add_message(chat_id, role, content, attachment)

    def record_run(
        self,
        *,
        session_id: str,
        project_id: str,
        chat_id: str,
        prompt: str,
        requirements_path: Path | str,
        created_at: str,
    ) -> None:
        project = self.project(project_id)
        if self.chat(chat_id)["project_id"] != project_id:
            raise ValueError("Chat does not belong to the selected project")
        with self._connect() as db:
            db.execute(
                "INSERT INTO runs VALUES(?,?,?,?,?,?,?,?,?,?)",
                (
                    session_id,
                    project_id,
                    project["display_name"],
                    project["source_path"],
                    chat_id,
                    prompt,
                    str(requirements_path),
                    created_at,
                    created_at,
                    "RUNNING",
                ),
            )

    def save_summary(self, record: dict[str, Any]) -> None:
        with self._connect() as db:
            db.execute(
                "INSERT INTO summaries VALUES(?,?)", (record["session_id"], json.dumps(record))
            )
            db.execute(
                "UPDATE runs SET status=?, updated_at=? WHERE session_id=?",
                (record["status"], _now(), record["session_id"]),
            )

    def summary(self, session_id: str) -> dict[str, Any] | None:
        with self._connect() as db:
            row = db.execute(
                "SELECT payload FROM summaries WHERE session_id=?", (session_id,)
            ).fetchone()
        if row:
            return dict(json.loads(row[0]))
        run = self.run(session_id)
        if run["status"] in {"PENDING", "RUNNING", "NOT_RUN"}:
            return {
                **run,
                "status": "UNKNOWN_OUTCOME",
                "diagnostics": ["No reconciled result. Do not replay."],
            }
        return None

    def update_run(self, session_id: str, status: str) -> None:
        with self._connect() as db:
            db.execute(
                "UPDATE runs SET status=?, updated_at=? WHERE session_id=?",
                (status, _now(), session_id),
            )

    def run(self, session_id: str) -> dict[str, Any]:
        with self._connect() as db:
            row = db.execute("SELECT * FROM runs WHERE session_id=?", (session_id,)).fetchone()
        if row is None:
            raise ValueError("Run was not found in the dashboard library")
        return dict(row)

    def reports(self) -> list[dict[str, Any]]:
        with self._connect() as db:
            rows = db.execute("SELECT * FROM reports ORDER BY created_at ASC").fetchall()
        return [dict(row) for row in rows]

    def report(self, report_id: str) -> dict[str, Any]:
        with self._connect() as db:
            row = db.execute("SELECT * FROM reports WHERE report_id=?", (report_id,)).fetchone()
        if row is None:
            raise ValueError("Report was not found")
        return dict(row)

    def report_for_run(self, session_id: str) -> dict[str, Any] | None:
        with self._connect() as db:
            row = db.execute("SELECT * FROM reports WHERE session_id=?", (session_id,)).fetchone()
        return dict(row) if row else None

    def add_report(
        self,
        *,
        session_id: str,
        pdf_path: Path,
        sha256: str,
        chat_id: str,
        report_id: str | None = None,
    ) -> dict[str, Any]:
        run = self.run(session_id)
        report_id = report_id or uuid4().hex
        with self._connect() as db:
            existing = db.execute(
                "SELECT * FROM reports WHERE session_id=?", (session_id,)
            ).fetchone()
        if existing:
            return dict(existing)
        attachment = self.add_attachment(
            attachment_id=report_id,
            chat_id=chat_id,
            kind="report_pdf",
            original_name=pdf_path.name,
            stored_path=pdf_path,
        )
        with self._connect() as db:
            existing = db.execute(
                "SELECT * FROM reports WHERE session_id=?", (session_id,)
            ).fetchone()
            if existing:
                db.execute("DELETE FROM attachments WHERE attachment_id=?", (report_id,))
                return dict(existing)
            created_at = _now()
            db.execute(
                "INSERT INTO reports(report_id,session_id,project_id,project_name,source_path,"
                "created_at,pdf_path,sha256,chat_id,attachment_id) VALUES(?,?,?,?,?,?,?,?,?,?)",
                (
                    report_id,
                    session_id,
                    run["project_id"],
                    run["project_name"],
                    run["source_path"],
                    created_at,
                    str(pdf_path),
                    sha256,
                    chat_id,
                    attachment["attachment_id"],
                ),
            )
            row = db.execute("SELECT * FROM reports WHERE report_id=?", (report_id,)).fetchone()
        return dict(row)

    def delete_report(self, report_id: str) -> None:
        with self._connect() as db:
            result = db.execute("DELETE FROM reports WHERE report_id=?", (report_id,))
            if result.rowcount != 1:
                raise ValueError("Report was not found")
            db.execute("DELETE FROM attachments WHERE attachment_id=?", (report_id,))

    def delete_project_runs(self, project_id: str) -> list[str]:
        with self._connect() as db:
            rows = db.execute(
                "SELECT session_id FROM runs WHERE project_id=? AND status NOT IN "
                "('RUNNING','PENDING')",
                (project_id,),
            ).fetchall()
            sessions = [str(row[0]) for row in rows]
            db.executemany(
                "DELETE FROM runs WHERE session_id=?", ((session,) for session in sessions)
            )
        return sessions
