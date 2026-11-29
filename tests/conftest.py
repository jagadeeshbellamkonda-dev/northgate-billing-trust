import re
import shutil
from pathlib import Path

import pytest

import db

ROOT = Path(__file__).resolve().parent.parent
# Integration tests only ever drop and create this database.
TEST_DATABASE = "northgate_billing_test"


def pytest_collection_modifyitems(items):
    if db.ENV_PATH.is_file():
        return
    skip = pytest.mark.skip(reason=".env not found; run python setup_env.py")
    for item in items:
        if "integration" in item.keywords:
            item.add_marker(skip)


@pytest.fixture(autouse=True)
def from_project_root(monkeypatch):
    """Source paths such as data/raw/accounts.csv are relative to the project root."""
    monkeypatch.chdir(ROOT)


def sql_statements(path):
    """Read a .sql file, retarget it at the test database and split it."""
    text = Path(path).read_text(encoding="utf-8")
    text = re.sub(r"\bnorthgate_billing\b", TEST_DATABASE, text)
    assert not re.search(r"\bnorthgate_billing\b", text)
    code = "\n".join(l for l in text.splitlines() if not l.lstrip().startswith("--"))
    return [s.strip() for s in code.split(";") if s.strip()]


def _run(statements):
    connection = db.get_connection(select_database=False)
    try:
        with connection.cursor() as cursor:
            for statement in statements:
                cursor.execute(statement)
        connection.commit()
    finally:
        connection.close()


@pytest.fixture
def connection():
    """A connection to a freshly built, empty test database."""
    _run(sql_statements(ROOT / "sql" / "schema.sql"))
    test_connection = db.get_connection(database=TEST_DATABASE)
    try:
        yield test_connection
    finally:
        test_connection.close()
        _run([f"DROP DATABASE IF EXISTS {TEST_DATABASE}"])


@pytest.fixture
def delivery_copy(tmp_path):
    """A writable copy of data/raw."""
    target = tmp_path / "raw"
    shutil.copytree(ROOT / "data" / "raw", target)
    return target
