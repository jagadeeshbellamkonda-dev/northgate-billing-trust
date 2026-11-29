"""Ask for the MySQL settings and write them to .env. The password is never printed."""

import getpass
import sys

from db import ENV_PATH


def quote(value):
    """Single-quote a value so python-dotenv reads it back exactly."""
    escaped = value.replace("\\", "\\\\").replace("'", "\\'")
    return f"'{escaped}'"


def ask(label, default):
    return input(f"{label} [{default}]: ").strip() or default


def main():
    if ENV_PATH.exists():
        if input(".env already exists. Overwrite it? [y/N]: ").strip().lower() != "y":
            print("Nothing changed.")
            return 0

    host = ask("MySQL host", "localhost")
    port = ask("MySQL port", "3306")
    if not (port.isdecimal() and 0 < int(port) < 65536):
        print("ERROR: the port must be a number from 1 to 65535. Nothing changed.")
        return 1
    user = ask("MySQL user", "root")
    database = ask("MySQL database", "northgate_billing")
    password = getpass.getpass("MySQL password (hidden): ")

    settings = {
        "MYSQL_HOST": host,
        "MYSQL_PORT": port,
        "MYSQL_USER": user,
        "MYSQL_PASSWORD": password,
        "MYSQL_DATABASE": database,
    }
    text = "".join(f"{key}={quote(value)}\n" for key, value in settings.items())
    ENV_PATH.write_text(text, encoding="utf-8")
    print(f"Wrote {ENV_PATH}. The password was not displayed. Do not commit this file.")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (KeyboardInterrupt, EOFError):
        print("\nCancelled. Nothing changed.")
        sys.exit(1)
