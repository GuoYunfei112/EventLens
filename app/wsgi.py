"""WSGI entry point for the EventLens production service."""

from app_dash import app

application = app.server
