"""Command line helpers, run as `glovebox <command>` on the container.

  glovebox version                 show app and data versions
  glovebox check                   check the data file and print record counts
  glovebox migrate [--check]       upgrade the data file (backup first); --check only reports
  glovebox backup [reason]         make a backup now
  glovebox backups                 list backups, newest first
  glovebox restore NAME|PATH       restore a backup (current data is backed up first)
  glovebox import FILE             import a Glovebox JSON or zip export (skips duplicates)
  glovebox set-password [ENVFILE]  turn on sign-in, or change the password
"""
from __future__ import annotations

import getpass
import io
import json
import os
import shutil
import sys
import zipfile
from pathlib import Path

from .config import DEFAULTS, Config
from .storage import DataError, Store
from .version import SCHEMA_VERSION, __version__


def _store():
    return Store(Config())


def cmd_version(args):
    print(f"Glovebox v{__version__} (data schema {SCHEMA_VERSION})")


def cmd_check(args):
    st = _store()
    try:
        st.check()
        print(json.dumps({"status": "ok", "version": __version__, "schema_version": st.schema_version(),
                          "counts": st.counts()}))
    except DataError as e:
        print(json.dumps({"status": "error", "error": str(e)}))
        return 1


def cmd_migrate(args):
    """Upgrade the data file (backup first). --check only says what would run (used by glovebox-update --check)."""
    st = _store()
    if not st.path.exists():
        print("No data yet: it is created on first start." if "--check" in args else "No data yet; creating it.")
        if "--check" in args:
            return 0
    st.check()
    current = st.schema_version()
    if "--check" in args:
        if current > SCHEMA_VERSION:
            print(f"Data schema {current} is newer than this version understands ({SCHEMA_VERSION}).")
            return 1
        pending = list(range(current + 1, SCHEMA_VERSION + 1))
        print(f"Data schema {current} -> {SCHEMA_VERSION}: will run migration(s) {pending}" if pending
              else f"Data schema {current}: up to date")
        return 0
    done = st.migrate()
    print(f"Data schema now {st.schema_version()}" + (f" (ran migrations {done})" if done else " (already up to date)"))


def cmd_backup(args):
    p = _store().backup(args[0] if args else "manual")
    print(p)


def cmd_backups(args):
    for b in _store().list_backups():
        print(f"{b['when']:%Y-%m-%d %H:%M}  {b['bytes'] // 1024:>6} KB  {b['name']}")


def cmd_restore(args):
    if not args:
        print("Usage: glovebox restore NAME-OF-BACKUP.db")
        return 2
    cfg = Config()
    src = Path(args[0])
    if src.exists() and src.parent.resolve() != cfg.backup_dir.resolve():
        dest = cfg.backup_dir / src.name
        shutil.copy2(src, dest)
        src = dest
    st = Store(cfg)
    st.restore_backup(src.name)
    print(f"Restored {src.name}. The previous data was backed up first. Restart: systemctl restart glovebox")


def cmd_import(args):
    if not args:
        print("Usage: glovebox import FILE.json|FILE.zip")
        return 2
    from . import create_app, imports, web
    path = Path(args[0])
    data = path.read_bytes()
    photos = {}
    app = create_app()
    cfg = app.config["GLOVEBOX"]
    if data[:2] == b"PK":
        z = zipfile.ZipFile(io.BytesIO(data))
        text = z.read("data.json").decode("utf-8")
        stage = cfg.data_dir / "import-photos"
        stage.mkdir(exist_ok=True)
        for n in z.namelist():
            if n.startswith("photos/") and not n.endswith("/"):
                (stage / Path(n).name).write_bytes(z.read(n))
                photos[Path(n).name] = str(stage / Path(n).name)
    else:
        text = data.decode("utf-8-sig")
    payload = json.loads(text)
    errs = imports.validate_export(payload)
    if errs:
        print("\n".join(errs))
        return 1
    job = {"kind": "json", "data": imports.migrate_export(payload), "photos": photos, "mode": "skip"}
    with app.test_request_context():
        st = web.st()
        st.backup("pre-import")
        n = {"add": 0, "update": 0, "skip": 0}
        with st.write("Import from command line") as w:
            web._apply_json(web.garage(), job, w, n, st.categories())
    for p in photos.values():
        Path(p).unlink(missing_ok=True)
    print(f"Imported {n['add']} records, skipped {n['skip']} already present.")


def cmd_set_password(args):
    from werkzeug.security import generate_password_hash
    env = Path(args[0] if args else "/opt/glovebox/.env")
    pw = getpass.getpass("New password (blank turns sign-in off): ")
    if pw and pw != getpass.getpass("Type it again: "):
        print("They didn't match. Nothing changed.")
        return 1
    value = generate_password_hash(pw) if pw else ""
    _set_env(env, "LOGIN_PASSWORD_HASH", value)
    print(("Sign-in is on." if pw else "Sign-in is off.") + " Restart to apply: systemctl restart glovebox")


def _set_env(env: Path, key: str, value: str):
    lines = env.read_text().splitlines() if env.exists() else []
    out, found = [], False
    for line in lines:
        if line.split("=", 1)[0].strip() == key:
            out.append(f"{key}='{value}'")
            found = True
        else:
            out.append(line)
    if not found:
        out.append(f"{key}='{value}'")
    tmp = env.with_suffix(".tmp")
    tmp.write_text("\n".join(out) + "\n")
    if env.exists():
        shutil.copymode(env, tmp)
        st = env.stat()
        try:
            os.chown(tmp, st.st_uid, st.st_gid)
        except PermissionError:
            pass
    os.replace(tmp, env)


COMMANDS = {"version": cmd_version, "check": cmd_check, "migrate": cmd_migrate, "backup": cmd_backup,
            "backups": cmd_backups, "restore": cmd_restore, "import": cmd_import,
            "set-password": cmd_set_password}


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0] not in COMMANDS:
        print(__doc__)
        return 0 if not argv else 2
    return COMMANDS[argv[0]](argv[1:]) or 0


if __name__ == "__main__":
    sys.exit(main())
