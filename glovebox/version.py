"""Single source of truth for the app and data versions."""

__version__ = "1.1.0"

# Bump when the database layout changes, and add a migration in storage.MIGRATIONS.
SCHEMA_VERSION = 2

# Minimum container resources for this version (checked by glovebox-update).
MIN_RAM_MB = 384
MIN_FREE_DISK_MB = 300
