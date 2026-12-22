"""Vercel entrypoint: Vercel's FastAPI support looks for `app` in this file."""
from leaddesk.api import create_app

app = create_app()
