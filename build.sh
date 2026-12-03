#!/usr/bin/env bash
# Render build step: install, collect static files, migrate, load demo data once.
set -o errexit

pip install -r requirements.txt
python manage.py collectstatic --no-input
python manage.py compilemessages --ignore=.venv || true
python manage.py migrate --no-input
python manage.py seed_demo
