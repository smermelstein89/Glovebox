"""Entry point: `gunicorn wsgi:app` in production, `python wsgi.py` for local development."""
from glovebox import create_app
from glovebox.config import Config

app = create_app()

if __name__ == "__main__":
    cfg = Config()
    app.run(host="127.0.0.1", port=cfg.port, debug=True)
