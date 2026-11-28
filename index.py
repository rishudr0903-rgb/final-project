import os
import sys
from urllib.parse import parse_qsl, urlencode

# Ensure project root is on sys.path so `app` and `db` import cleanly on Vercel.
ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from app import app as flask_app  # noqa: E402


class VercelPathMiddleware:
    """Restore original PATH_INFO when Vercel rewrites requests to /api/index."""

    def __init__(self, wsgi_app):
        self.wsgi_app = wsgi_app

    def __call__(self, environ, start_response):
        raw_qs = environ.get("QUERY_STRING", "")
        if "__vpath=" in raw_qs:
            pairs = parse_qsl(raw_qs, keep_blank_values=True)
            vpath = None
            kept = []
            for key, val in pairs:
                if key == "__vpath" and vpath is None:
                    vpath = val
                else:
                    kept.append((key, val))
            environ["QUERY_STRING"] = urlencode(kept)
            path_info = environ.get("PATH_INFO", "/")
            if vpath and (path_info == "/api/index" or path_info.startswith("/api/index/")):
                environ["PATH_INFO"] = vpath if vpath.startswith("/") else f"/{vpath}"
        return self.wsgi_app(environ, start_response)


flask_app.wsgi_app = VercelPathMiddleware(flask_app.wsgi_app)
app = flask_app
