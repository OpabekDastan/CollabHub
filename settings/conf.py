"""Secrets from .env and settings of third-party libraries."""

from datetime import timedelta

from celery.schedules import crontab
from decouple import Csv, config

SECRET_KEY: str = config("COLLAB_SECRET_KEY", cast=str)
ENV_ID: str = config("COLLAB_ENV_ID", default="local", cast=str)
ADMIN_URL: str = config("COLLAB_ADMIN_URL", default="admin/", cast=str)
REDIS_URL: str = config("COLLAB_REDIS_URL", default="redis://localhost:6379/0")

# In-process fake Redis: for running without a Redis server (local demo,
# a single-instance free deploy). The cache, OTP codes and the JWT blacklist
# then live in the memory of one process.
USE_FAKE_REDIS: bool = config("COLLAB_FAKE_REDIS", default=False, cast=bool)

# Show the OTP code in the API answer. Only for demos without an email server.
EXPOSE_OTP: bool = config("COLLAB_EXPOSE_OTP", default=False, cast=bool)

# --------Django REST FRAMEWORK--------------------

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": (
        "rest_framework_simplejwt.authentication.JWTAuthentication",
    ),
    "DEFAULT_PERMISSION_CLASSES": ("rest_framework.permissions.IsAuthenticated",),
    "DEFAULT_PAGINATION_CLASS": "apps.abstracts.pagination.FlexiblePagination",
    "PAGE_SIZE": 10,
}

# --------SIMPLE JWT--------------------

SIMPLE_JWT = {
    "ACCESS_TOKEN_LIFETIME": timedelta(minutes=30),
    "REFRESH_TOKEN_LIFETIME": timedelta(days=7),
    "SIGNING_KEY": SECRET_KEY,
    "AUTH_HEADER_TYPES": ("JWT", "Bearer"),
}

# --------Redis cache--------------------

CACHE_OPTIONS: dict = {"CLIENT_CLASS": "django_redis.client.DefaultClient"}
if USE_FAKE_REDIS:
    from fakeredis import FakeConnection

    CACHE_OPTIONS["CONNECTION_POOL_KWARGS"] = {"connection_class": FakeConnection}

CACHES = {
    "default": {
        "BACKEND": "django_redis.cache.RedisCache",
        "LOCATION": REDIS_URL,
        "OPTIONS": CACHE_OPTIONS,
    }
}

# -------- Celery --------------------
CELERY_BROKER_URL = REDIS_URL
CELERY_RESULT_BACKEND = REDIS_URL
CELERY_ACCEPT_CONTENT = ["json"]
CELERY_TASK_SERIALIZER = "json"
CELERY_RESULT_SERIALIZER = "json"
# True: tasks run at once inside the request, no worker is needed.
CELERY_TASK_ALWAYS_EAGER: bool = config(
    "COLLAB_CELERY_EAGER", default=USE_FAKE_REDIS, cast=bool
)
CELERY_TASK_EAGER_PROPAGATES = False
CELERY_BEAT_SCHEDULE = {
    "users-cleanup-unverified-users": {
        "task": "users.cleanup_unverified_users",
        "schedule": crontab(hour=3, minute=0),
    },
    "collaborations-expire-stale": {
        "task": "collaborations.expire_stale_collaborations",
        "schedule": crontab(hour=2, minute=0),
    },
    "campaigns-close-expired": {
        "task": "campaigns.close_expired_campaigns",
        "schedule": crontab(hour=1, minute=0),
    },
    "contracts-remind-deadlines": {
        "task": "contracts.remind_contract_deadlines",
        "schedule": crontab(hour=9, minute=0),
    },
    "deliverables-snapshot-stats": {
        "task": "deliverables.snapshot_deliverable_stats",
        "schedule": crontab(hour=4, minute=0),
    },
}

# ------------CORS (React frontend)-----------------

CORS_ALLOWED_ORIGINS: list[str] = config(
    "COLLAB_CORS_ORIGINS",
    default="http://localhost:5173,http://127.0.0.1:5173,http://localhost:4173",
    cast=Csv(),
)
CORS_ALLOWED_ORIGIN_REGEXES: list[str] = config(
    "COLLAB_CORS_ORIGIN_REGEXES", default="", cast=Csv()
)

# ------------EMAIL-----------------

EMAIL_HOST: str = config("COLLAB_EMAIL_HOST", default="")
EMAIL_BACKEND = (
    "django.core.mail.backends.smtp.EmailBackend"
    if EMAIL_HOST
    else "django.core.mail.backends.console.EmailBackend"
)
EMAIL_PORT: int = config("COLLAB_EMAIL_PORT", default=587, cast=int)
EMAIL_HOST_USER: str = config("COLLAB_EMAIL_USER", default="")
EMAIL_HOST_PASSWORD: str = config("COLLAB_EMAIL_PASSWORD", default="")
EMAIL_USE_TLS: bool = config("COLLAB_EMAIL_USE_TLS", default=True, cast=bool)
EMAIL_TIMEOUT = 15
DEFAULT_FROM_EMAIL: str = config(
    "COLLAB_FROM_EMAIL", default=EMAIL_HOST_USER or "noreply@collabhub.local"
)
