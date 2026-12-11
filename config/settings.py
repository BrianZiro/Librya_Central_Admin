import os
from pathlib import Path
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")


def env(key, default=None, required=False):
    value = os.environ.get(key, default)
    if required and not value:
        raise RuntimeError(f"Missing required environment variable: {key}")
    return value


def env_bool(key, default=False):
    return str(env(key, str(default))).lower() in {"1", "true", "yes", "on"}


def env_int(key, default=0):
    return int(env(key, default))


SECRET_KEY = env("DJANGO_SECRET_KEY", required=True)
DEBUG = env_bool("DJANGO_DEBUG", False)
ALLOWED_HOSTS = [h.strip() for h in env("DJANGO_ALLOWED_HOSTS", "").split(",") if h.strip()]

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django.contrib.humanize",
    "apps.accounts",
    "apps.schools",
    "apps.provisioning",
    "apps.databases",
    "apps.services",
    "apps.demo",
    "apps.subscriptions",
    "apps.payments",
    "apps.monitoring",
    "apps.audit",
    "apps.notifications",
    "apps.settings_app",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "core.middleware.AdminOnlyMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "apps.notifications.context_processors.notifications_processor",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": env("DB_NAME", required=True),
        "USER": env("DB_USER", required=True),
        "PASSWORD": env("DB_PASSWORD", required=True),
        "HOST": env("DB_HOST", "127.0.0.1"),
        "PORT": env("DB_PORT", "5432"),
        "CONN_MAX_AGE": 60,
    }
}

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
     "OPTIONS": {"min_length": 12}},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "en-us"
TIME_ZONE = "Africa/Nairobi"
USE_I18N = True
USE_TZ = True

STATIC_URL = "/static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
STATICFILES_DIRS = [BASE_DIR / "static"]

MEDIA_URL = "/media/"
MEDIA_ROOT = BASE_DIR / "media"  # This is admin-only media; not tenant media

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

LOGIN_URL = "/login/"
LOGIN_REDIRECT_URL = "/"
LOGOUT_REDIRECT_URL = "/login/"

SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
SESSION_EXPIRE_AT_BROWSER_CLOSE = False
SESSION_COOKIE_AGE = 60 * 60 * 8  # 8 hours
CSRF_COOKIE_HTTPONLY = False
CSRF_COOKIE_SAMESITE = "Lax"

if not DEBUG:
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    SECURE_SSL_REDIRECT = True
    SECURE_HSTS_SECONDS = 31536000
    SECURE_HSTS_INCLUDE_SUBDOMAINS = True
    SECURE_HSTS_PRELOAD = True
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    SECURE_CONTENT_TYPE_NOSNIFF = True
    X_FRAME_OPTIONS = "DENY"

# Rate limiting
RATELIMIT_ENABLE = True
RATELIMIT_USE_CACHE = "default"

CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
        "LOCATION": "librya-central",
    }
}

# Logging
LOGS_DIR = BASE_DIR / "logs"
LOGS_DIR.mkdir(exist_ok=True)

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "verbose": {
            "format": "[{asctime}] {levelname} {name}: {message}",
            "style": "{",
        },
    },
    "handlers": {
        "console": {"class": "logging.StreamHandler", "formatter": "verbose"},
        "file": {
            "class": "logging.handlers.RotatingFileHandler",
            "filename": LOGS_DIR / "central.log",
            "maxBytes": 10 * 1024 * 1024,
            "backupCount": 10,
            "formatter": "verbose",
        },
    },
    "root": {"handlers": ["console", "file"], "level": "INFO"},
    "loggers": {
        "django.security": {"handlers": ["console", "file"], "level": "WARNING"},
        "apps.provisioning": {"handlers": ["console", "file"], "level": "INFO"},
        "core.infrastructure": {"handlers": ["console", "file"], "level": "INFO"},
    },
}

# Platform settings (fallbacks; stored/overridable in Settings model)
PLATFORM_NAME = env("PLATFORM_NAME", "Librya Central Administration")
DEFAULT_TENANT_DOMAIN = env("DEFAULT_TENANT_DOMAIN", "librya.co.ke")
ADMIN_DOMAIN = env("ADMIN_DOMAIN", "admin.librya.co.ke")
SUPPORT_EMAIL = env("SUPPORT_EMAIL", "")
SUPPORT_PHONE = env("SUPPORT_PHONE", "")

TENANT_BASE_DIR = env("TENANT_BASE_DIR", "/var/lib/librya/tenants")
TENANT_APP_CODEBASE = env("TENANT_APP_CODEBASE", "/var/www/Librya_Library_Management_System")
TENANT_ENV_BASE = env("TENANT_ENV_BASE", "/etc/librya/tenants")
TENANT_SERVICE_BASE = env("TENANT_SERVICE_BASE", "/etc/systemd/system")
NGINX_SITES_AVAILABLE = env("NGINX_SITES_AVAILABLE", "/etc/nginx/sites-available")
NGINX_SITES_ENABLED = env("NGINX_SITES_ENABLED", "/etc/nginx/sites-enabled")
TENANT_PYTHON_BIN = env("TENANT_PYTHON_BIN",
                        "/var/www/Librya_Library_Management_System/venv/bin/python")

PROVISIONER_SOCKET = env("PROVISIONER_SOCKET", "/run/librya-provisioner/socket")
PROVISIONER_SHARED_TOKEN = env("PROVISIONER_SHARED_TOKEN", "")
PROVISIONER_TIMEOUT = 300

TENANT_PORT_MIN = env_int("TENANT_PORT_MIN", 8020)
TENANT_PORT_MAX = env_int("TENANT_PORT_MAX", 8199)

DEFAULT_DEMO_DURATION_DAYS = env_int("DEFAULT_DEMO_DURATION_DAYS", 14)

MONITORING_CACHE_SECONDS = env_int("MONITORING_CACHE_SECONDS", 60)

DEFAULT_FROM_EMAIL = env("DEFAULT_FROM_EMAIL", "no-reply@librya.co.ke")
EMAIL_HOST = env("EMAIL_HOST", "")
EMAIL_PORT = env_int("EMAIL_PORT", 587)
EMAIL_HOST_USER = env("EMAIL_HOST_USER", "")
EMAIL_HOST_PASSWORD = env("EMAIL_HOST_PASSWORD", "")
EMAIL_USE_TLS = env_bool("EMAIL_USE_TLS", True)
EMAIL_BACKEND = (
    "django.core.mail.backends.smtp.EmailBackend"
    if EMAIL_HOST else "django.core.mail.backends.console.EmailBackend"
)