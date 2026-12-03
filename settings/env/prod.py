"""Settings for production: DEBUG off, PostgreSQL database."""

import dj_database_url
from decouple import Csv, config

from settings.base import *  # noqa: F403

DEBUG = False

ALLOWED_HOSTS: list[str] = config("COLLAB_ALLOWED_HOSTS", default="*", cast=Csv())
CSRF_TRUSTED_ORIGINS: list[str] = config(
    "COLLAB_CSRF_TRUSTED_ORIGINS", default="", cast=Csv()
)
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")

DATABASE_URL: str = config("DATABASE_URL", default="")
if DATABASE_URL:
    DATABASES = {
        "default": dj_database_url.parse(DATABASE_URL, conn_max_age=600),
    }
else:
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": config("COLLAB_POSTGRES_DB", cast=str),
            "USER": config("COLLAB_POSTGRES_USER", cast=str),
            "PASSWORD": config("COLLAB_POSTGRES_PASSWORD", cast=str),
            "HOST": config("COLLAB_POSTGRES_HOST", cast=str),
            "PORT": config("COLLAB_POSTGRES_PORT", cast=int),
        }
    }

STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {
        "BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage",
    },
}
