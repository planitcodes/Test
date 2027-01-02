"""Maintenance: ``python -m apply_app.cli <command>``."""

import argparse
import getpass
import sys

from .audit import audit
from .auth import set_password
from .crypto import rotate_master_key, vnc_password
from .db import migrate, session


def main() -> None:
    p = argparse.ArgumentParser(prog="apply")
    p.add_argument("command", choices=["migrate", "backup", "reset-password", "rotate-key", "vnc-password"])
    cmd = p.parse_args().command
    if cmd == "migrate":
        migrate()
        print("database is up to date")
    elif cmd == "backup":
        from .tasks import backup

        print(backup()["file"])
    elif cmd == "reset-password":
        pw = getpass.getpass("New dashboard password: ") if sys.stdin.isatty() else sys.stdin.readline().strip()
        with session() as db:
            set_password(db, pw)
            audit(db, "auth.password_reset", actor="cli")
        print("password changed; all sessions signed out")
    elif cmd == "rotate-key":
        with session() as db:
            n = rotate_master_key(db)
            audit(db, "security.key_rotated", actor="cli", records=n)
        print(f"re-encrypted {n} item(s). Restart APPLY, check that it works, then delete master.key.previous")
    elif cmd == "vnc-password":
        print(vnc_password())


if __name__ == "__main__":
    main()
