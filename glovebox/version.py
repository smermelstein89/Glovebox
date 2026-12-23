"""App and data versions. The app version lives in the VERSION file at the top of the repo."""
from pathlib import Path

__version__ = (Path(__file__).resolve().parent.parent / "VERSION").read_text().strip()

# Bump when the database layout changes, and add a migration in storage.MIGRATIONS.
SCHEMA_VERSION = 2
