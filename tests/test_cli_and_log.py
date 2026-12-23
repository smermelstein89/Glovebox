import json
import os

from glovebox import changelog, cli
from glovebox.version import __version__


def test_log_md_has_an_entry_for_this_version():
    versions = [c["version"] for c in changelog.changes()]
    assert versions and versions[0] == __version__  # newest first
    notes = changelog.changes()[0]["notes"]
    assert notes[0].startswith("Data migration:")  # every version says whether there's a migration
    assert changelog.notes_for(__version__) and not changelog.notes_for(__version__)[0].startswith("Data migration")


def test_parse_changes():
    text = "## Changes\n### v1.1.0 — 2027-01-02\n- Data migration: none.\n- New thing\n### v1.0.0\n- First\n## Suggestions\n- not a change\n"
    out = changelog.parse_changes(text)
    assert [c["version"] for c in out] == ["1.1.0", "1.0.0"] and out[0]["notes"][1] == "New thing"
    assert out[1]["notes"] == ["First"]


def test_migrate_check_is_a_dry_run(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "d"))
    assert cli.main(["migrate", "--check"]) == 0
    assert "No data yet" in capsys.readouterr().out and not (tmp_path / "d" / "glovebox.db").exists()
    cli.main(["migrate"])
    capsys.readouterr()
    assert cli.main(["migrate", "--check"]) == 0
    assert "up to date" in capsys.readouterr().out


def test_set_env_replaces_value(tmp_path):
    env = tmp_path / "e"
    env.write_text("A=1\nLOGIN_PASSWORD_HASH=\n")
    cli._set_env(env, "LOGIN_PASSWORD_HASH", "scrypt:1$x$y")
    assert "LOGIN_PASSWORD_HASH='scrypt:1$x$y'" in env.read_text() and "A=1" in env.read_text()


def test_cli_backup_list_restore_and_import(tmp_path, monkeypatch, capsys, client, car):
    data_dir = client.c.application.config["GLOVEBOX"].data_dir
    monkeypatch.setenv("DATA_DIR", str(data_dir))
    assert cli.main(["check"]) == 0
    assert '"status": "ok"' in capsys.readouterr().out
    cli.main(["backup", "manual"])
    name = os.path.basename(capsys.readouterr().out.strip())
    cli.main(["backups"])
    assert name in capsys.readouterr().out
    cli.main(["restore", name])
    assert "Restored" in capsys.readouterr().out
    export = tmp_path / "export.json"
    export.write_bytes(client.get("/export/json").data)
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "fresh"))
    cli.main(["import", str(export)])
    assert "Imported" in capsys.readouterr().out
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "fresh"))
    cli.main(["check"])
    assert json.loads(capsys.readouterr().out)["counts"]["cars"] == 1
