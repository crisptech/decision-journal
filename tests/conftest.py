"""Shared test setup.

Every test runs with DECISION_JOURNAL_DIR pointing at a pytest temp folder. If any code
path resolves the real default folder (%LOCALAPPDATA%\\DecisionJournal) anyway, the test
fails instead of touching a real journal.
"""

from __future__ import annotations

import sqlite3

import pytest

from journal import db


@pytest.fixture(autouse=True)
def scratch_journal_dir(tmp_path, monkeypatch):
    folder = tmp_path / "journal"
    monkeypatch.setenv(db.ENV_VAR, str(folder))

    def refuse_default_folder() -> None:
        pytest.fail(
            "a test reached the real default journal folder (%LOCALAPPDATA%\\DecisionJournal); "
            "set DECISION_JOURNAL_DIR to a temp folder"
        )

    monkeypatch.setattr(db, "default_journal_dir", refuse_default_folder)
    return folder


@pytest.fixture
def conn(scratch_journal_dir) -> sqlite3.Connection:
    connection = db.connect()
    yield connection
    connection.close()
