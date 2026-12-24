"""Transactional storage for Usable TIM sessions and their immutable attempts."""

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4


_APPLICATION_ID = 0x54494D53
_SCHEMA_VERSION = 1
_COMMITTABLE_STATUSES = {'accepted', 'complete', 'partial', 'ready', 'unknown', 'incomplete_optional'}
_SCHEMA = (
    """CREATE TABLE sessions (
        session_id TEXT PRIMARY KEY, query TEXT NOT NULL,
        initial_version TEXT REFERENCES versions(version_id),
        current_version TEXT REFERENCES versions(version_id)
    )""",
    """CREATE TABLE candidates (
        candidate_id TEXT PRIMARY KEY, session_id TEXT NOT NULL REFERENCES sessions(session_id),
        kind TEXT NOT NULL, input TEXT NOT NULL, base_version TEXT REFERENCES versions(version_id),
        result TEXT NOT NULL, status TEXT NOT NULL, complete INTEGER NOT NULL,
        confirmed_conflict INTEGER NOT NULL, source_candidate TEXT REFERENCES candidates(candidate_id),
        recorded_at TEXT NOT NULL
    )""",
    """CREATE TABLE versions (
        version_id TEXT PRIMARY KEY, session_id TEXT NOT NULL REFERENCES sessions(session_id),
        parent_version TEXT REFERENCES versions(version_id),
        candidate_id TEXT NOT NULL UNIQUE REFERENCES candidates(candidate_id), created_at TEXT NOT NULL
    )""",
    'CREATE INDEX candidates_by_session ON candidates(session_id)',
    'CREATE INDEX versions_by_session ON versions(session_id)',
)
_VERSION_QUERY = """SELECT v.version_id, v.parent_version, v.candidate_id, v.created_at, c.result
    FROM versions v JOIN candidates c ON c.candidate_id = v.candidate_id"""


class SessionStoreError(RuntimeError):
    def __init__(self, code, message, **details):
        super().__init__(message)
        self.code = code
        self.details = details


def _now():
    return datetime.now(timezone.utc).isoformat()


def _json(value):
    try:
        return json.dumps(value, ensure_ascii=True, allow_nan=False)
    except (TypeError, ValueError, RecursionError) as exc:
        raise SessionStoreError('invalid_artifact', f'Attempt must contain serializable JSON: {exc}') from exc


def _candidate_data(row):
    data = dict(row)
    data['input'] = json.loads(data['input'])
    data['result'] = json.loads(data['result'])
    data['complete'] = bool(data['complete'])
    data['confirmed_conflict'] = bool(data['confirmed_conflict'])
    return data


def _version_data(row):
    data = dict(row)
    data['result'] = json.loads(data['result'])
    return data


class SessionStore:
    """Keep attempts append-only and commit candidates against their recorded parent."""

    def __init__(self, path):
        self.path = Path(path).resolve()
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise SessionStoreError('storage_error', str(exc), path=str(self.path)) from exc

        with self._transaction() as db:
            if self._initialized(db):
                return
        with self._transaction(write=True) as db:
            if not self._initialized(db):
                for statement in _SCHEMA:
                    db.execute(statement)
                db.execute(f'PRAGMA application_id = {_APPLICATION_ID}')
                db.execute(f'PRAGMA user_version = {_SCHEMA_VERSION}')

    def _initialized(self, db):
        application = db.execute('PRAGMA application_id').fetchone()[0]
        version = db.execute('PRAGMA user_version').fetchone()[0]
        if application == _APPLICATION_ID and version == _SCHEMA_VERSION:
            return True
        objects = db.execute("SELECT 1 FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'").fetchone()
        if application or version or objects is not None:
            raise SessionStoreError(
                'storage_incompatible', 'File is not a supported TIM session database.',
                path=str(self.path), application_id=application, schema_version=version,
            )
        return False

    @contextmanager
    def _transaction(self, *, write=False):
        db = None
        try:
            db = sqlite3.connect(self.path, timeout=5, isolation_level=None)
            db.row_factory = sqlite3.Row
            db.execute('PRAGMA foreign_keys = ON')
            with db:
                db.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
                yield db
        except sqlite3.Error as exc:
            name = getattr(exc, 'sqlite_errorname', '')
            message = str(exc).lower()
            if name.startswith(('SQLITE_BUSY', 'SQLITE_LOCKED')) or 'locked' in message:
                error = 'storage_busy'
            elif (name.startswith(('SQLITE_CORRUPT', 'SQLITE_NOTADB'))
                  or 'not a database' in message or 'malformed' in message):
                error = 'storage_corrupt'
            else:
                error = 'storage_error'
            raise SessionStoreError(error, str(exc), path=str(self.path)) from exc
        except json.JSONDecodeError as exc:
            raise SessionStoreError('storage_corrupt', str(exc), path=str(self.path)) from exc
        finally:
            if db is not None:
                db.close()

    @staticmethod
    def _session(db, session_id):
        row = db.execute('SELECT * FROM sessions WHERE session_id = ?', (session_id,)).fetchone()
        if row is None:
            raise SessionStoreError('session_not_found', 'TIM session does not exist.', session_id=session_id)
        return dict(row)

    @staticmethod
    def _candidate(db, session_id, candidate_id):
        row = db.execute(
            'SELECT * FROM candidates WHERE session_id = ? AND candidate_id = ?', (session_id, candidate_id),
        ).fetchone()
        if row is None:
            raise SessionStoreError(
                'candidate_not_found', 'Candidate does not exist in this session.',
                session_id=session_id, candidate_id=candidate_id,
            )
        return _candidate_data(row)

    @staticmethod
    def _version(db, session_id, version_id):
        row = db.execute(
            _VERSION_QUERY + ' WHERE v.session_id = ? AND v.version_id = ?', (session_id, version_id),
        ).fetchone()
        if row is None:
            raise SessionStoreError(
                'version_not_found', 'Version does not exist in this session.',
                session_id=session_id, version_id=version_id,
            )
        return _version_data(row)

    def create(self, query):
        session_id = uuid4().hex
        with self._transaction(write=True) as db:
            db.execute('INSERT INTO sessions (session_id, query) VALUES (?, ?)', (session_id, query))
        return session_id

    def get(self, session_id):
        with self._transaction() as db:
            session = self._session(db, session_id)
            current = session['current_version']
            session['current'] = None if current is None else self._version(db, session_id, current)
            return session

    def record(self, session_id, *, kind, input, base_version, result, status, complete=False,
               confirmed_conflict=False, source_candidate=None):
        if not isinstance(status, str) or type(complete) is not bool or type(confirmed_conflict) is not bool:
            raise SessionStoreError('invalid_attempt', 'Expected a status string and two boolean gate flags.')
        candidate_id = uuid4().hex
        attempt = (
            candidate_id, session_id, kind, _json(input), base_version, _json(result), status,
            complete, confirmed_conflict, source_candidate, _now(),
        )
        with self._transaction(write=True) as db:
            self._session(db, session_id)
            if base_version is not None:
                self._version(db, session_id, base_version)
            if source_candidate is not None:
                self._candidate(db, session_id, source_candidate)
            db.execute(
                """INSERT INTO candidates (
                    candidate_id, session_id, kind, input, base_version, result, status,
                    complete, confirmed_conflict, source_candidate, recorded_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                attempt,
            )
        return candidate_id

    def commit(self, session_id, candidate_id):
        with self._transaction(write=True) as db:
            session = self._session(db, session_id)
            candidate = self._candidate(db, session_id, candidate_id)
            existing = db.execute(_VERSION_QUERY + ' WHERE v.candidate_id = ?', (candidate_id,)).fetchone()
            if existing is not None:
                return _version_data(existing)
            if (candidate['status'].casefold() not in _COMMITTABLE_STATUSES or not candidate['complete']
                    or candidate['confirmed_conflict'] or candidate['result'] is None):
                raise SessionStoreError(
                    'candidate_not_committable', 'Candidate has no complete, conflict-free result.',
                    candidate_id=candidate_id, status=candidate['status'], complete=candidate['complete'],
                    confirmed_conflict=candidate['confirmed_conflict'],
                )

            base = candidate['base_version']
            current = session['current_version']
            if current != base:
                raise SessionStoreError(
                    'stale_candidate', 'Candidate base differs from the committed current version.',
                    candidate_id=candidate_id, base_version=base, current_version=current,
                )
            version_id = uuid4().hex
            db.execute(
                'INSERT INTO versions (version_id, session_id, parent_version, candidate_id, created_at)'
                ' VALUES (?, ?, ?, ?, ?)',
                (version_id, session_id, base, candidate_id, _now()),
            )
            updated = db.execute(
                'UPDATE sessions SET initial_version = coalesce(initial_version, ?), current_version = ?'
                ' WHERE session_id = ? AND current_version IS ?',
                (version_id, version_id, session_id, base),
            )
            if updated.rowcount != 1:
                raise SessionStoreError('stale_candidate', 'Current version changed before commit.',
                                        candidate_id=candidate_id, base_version=base)
            return self._version(db, session_id, version_id)

    def candidate(self, session_id, candidate_id):
        with self._transaction() as db:
            self._session(db, session_id)
            return self._candidate(db, session_id, candidate_id)

    def history(self, session_id):
        with self._transaction() as db:
            session = self._session(db, session_id)
            session['candidates'] = [
                _candidate_data(row) for row in db.execute(
                    'SELECT * FROM candidates WHERE session_id = ? ORDER BY rowid', (session_id,),
                )
            ]
            session['versions'] = [
                _version_data(row) for row in db.execute(
                    _VERSION_QUERY + ' WHERE v.session_id = ? ORDER BY v.rowid', (session_id,),
                )
            ]
            return session
