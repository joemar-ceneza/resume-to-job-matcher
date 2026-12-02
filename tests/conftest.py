"""
Shared test setup: every test runs against a throwaway output folder.

Without this, any test that reaches db_handler without patching the path
itself reads — and could write — the real output/jobs.db. That was not
hypothetical: the explain tests queried skill demand from the real corpus, so
they failed on a fresh checkout ("no such table: job_skills") and passed only
after the app had happened to create those tables, i.e. their result depended
on months of personal data.

Tests that need a specific path still patch it themselves; this only makes
"forgot to" safe instead of silently touching real data.
"""
import os
import shutil
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config
import db_handler


def _point_output_at(output_dir, monkeypatch) -> None:
    """Redirects every output path config exposes into output_dir."""
    monkeypatch.setattr(config, "OUTPUT_DIR", str(output_dir))
    monkeypatch.setattr(config, "DB_PATH", str(output_dir / "jobs.db"))
    monkeypatch.setattr(config, "BACKUP_DIR", str(output_dir / "backups"))
    monkeypatch.setattr(config, "DOCUMENTS_DIR", str(output_dir / "documents"))


@pytest.fixture(scope="session")
def empty_database(tmp_path_factory):
    """An empty database with the full schema, built once per test run."""
    output_dir = tmp_path_factory.mktemp("schema")
    with pytest.MonkeyPatch.context() as monkeypatch:
        _point_output_at(output_dir, monkeypatch)
        db_handler.init_db()
    return output_dir / "jobs.db"


@pytest.fixture(autouse=True)
def isolated_output(tmp_path, monkeypatch, empty_database):
    """
    Points the database, backups and generated documents at tmp_path, with a
    copy of the empty schema in place — so code that queries the database sees
    an empty corpus, not a missing table. Copying is much faster than running
    init_db() for each of 500+ tests.
    """
    output_dir = tmp_path / "output"
    output_dir.mkdir()
    shutil.copyfile(empty_database, output_dir / "jobs.db")
    _point_output_at(output_dir, monkeypatch)
    yield output_dir
