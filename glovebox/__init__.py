"""Glovebox: a self-hosted service log for your cars."""
from __future__ import annotations

from datetime import timedelta

from flask import Flask

from .config import Config
from .storage import DataError, Store
from .version import __version__


def create_app(cfg: Config | None = None) -> Flask:
    cfg = cfg or Config()
    app = Flask(__name__)
    app.config.update(
        GLOVEBOX=cfg,
        SECRET_KEY=cfg.secret_key,
        MAX_CONTENT_LENGTH=cfg.max_upload_mb * 1024 * 1024,
        SESSION_COOKIE_NAME="glovebox_session",
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=cfg.secure_cookies,
        PERMANENT_SESSION_LIFETIME=timedelta(days=60),
        DB_ERROR=None,
    )
    for d in (cfg.data_dir, cfg.photo_dir, cfg.backup_dir):
        d.mkdir(parents=True, exist_ok=True)

    # Open the data file once at start-up: check it and run migrations.
    # If it's damaged, the app still starts but only shows an error page and never writes.
    st = Store(cfg)
    try:
        st.check()
        st.migrate()
        st.purge()
    except DataError as e:
        app.config["DB_ERROR"] = str(e)
    finally:
        st.close()

    from . import web
    app.register_blueprint(web.bp)
    web.install(app)
    if not app.config["DB_ERROR"]:
        from . import scanning
        scanning.resume(app)  # finish reading any receipts interrupted by a restart
    return app


__all__ = ["create_app", "__version__"]
