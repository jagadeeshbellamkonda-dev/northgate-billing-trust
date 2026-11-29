"""One place that opens a MySQL connection. Settings come from .env."""

from pathlib import Path

import pymysql
from dotenv import dotenv_values

ENV_PATH = Path(__file__).resolve().parent / ".env"
SETTINGS = ("MYSQL_HOST", "MYSQL_PORT", "MYSQL_USER", "MYSQL_PASSWORD", "MYSQL_DATABASE")
# Strict mode: MySQL must refuse a bad value instead of silently changing it.
SQL_MODE = (
    "STRICT_ALL_TABLES,NO_ZERO_IN_DATE,NO_ZERO_DATE,"
    "ERROR_FOR_DIVISION_BY_ZERO,NO_ENGINE_SUBSTITUTION,ONLY_FULL_GROUP_BY"
)


class ConfigError(Exception):
    """.env is missing or incomplete."""


def get_connection(database=None, *, select_database=True):
    """Return a PyMySQL connection with autocommit off.

    database overrides MYSQL_DATABASE. select_database=False connects to the
    server only, which is needed to create a database.
    """
    if not ENV_PATH.is_file():
        raise ConfigError(".env not found. Run: python setup_env.py")
    settings = dotenv_values(ENV_PATH, interpolate=False, encoding="utf-8")

    # An empty password is allowed; every other setting needs a value.
    missing = [
        key for key in SETTINGS
        if settings.get(key) is None or (key != "MYSQL_PASSWORD" and not settings[key])
    ]
    if missing:
        raise ConfigError(f".env is missing {', '.join(missing)}. Run: python setup_env.py")
    try:
        port = int(settings["MYSQL_PORT"])
    except ValueError:
        raise ConfigError("MYSQL_PORT in .env is not a number.") from None

    return pymysql.connect(
        host=settings["MYSQL_HOST"],
        port=port,
        user=settings["MYSQL_USER"],
        password=settings["MYSQL_PASSWORD"],
        database=(database or settings["MYSQL_DATABASE"]) if select_database else None,
        charset="utf8mb4",
        autocommit=False,
        connect_timeout=5,
        init_command=f"SET SESSION sql_mode = '{SQL_MODE}'",
    )
