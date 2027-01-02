"""
Django settings for rescue_jah project.
"""

from pathlib import Path
import os

BASE_DIR = Path(__file__).resolve().parent.parent

OWNER_SETUP_KEY = os.getenv("OWNER_SETUP_KEY", "")
# =====================================================
# 🔐 SECURITY SETTINGS
# =====================================================
SECRET_KEY = os.getenv(
    "SECRET_KEY",
    "django-insecure-local-dev-key"
)

# ⚠️ CHANGE THIS IN PRODUCTION
DEBUG = os.getenv("DEBUG", "False") == "True"

# Refuse to start in production with the public default key.
# Add a long random SECRET_KEY in Render > Environment before deploying.
if not DEBUG and SECRET_KEY == "django-insecure-local-dev-key":
    from django.core.exceptions import ImproperlyConfigured
    raise ImproperlyConfigured(
        "SECRET_KEY is not set. Add a long random SECRET_KEY in Render > Environment."
    )

ALLOWED_HOSTS = [
    "127.0.0.1",
    "localhost",
    #".onrender.com",
   # "rescuejah.com",
   # "www.rescuejah.com",
]

# =====================================================
# 📦 INSTALLED APPS
# =====================================================
INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'savings',
    'cloudinary',
    'cloudinary_storage',
]
import cloudinary
import cloudinary.uploader
import cloudinary.api

cloudinary.config(
    cloud_name=os.getenv("CLOUDINARY_CLOUD_NAME"),
    api_key=os.getenv("CLOUDINARY_API_KEY"),
    api_secret=os.getenv("CLOUDINARY_API_SECRET"),
    secure=True
)

# 👇 IMPORTANT: modern Django 4+ way
STORAGES = {
    "default": {
        "BACKEND": "cloudinary_storage.storage.MediaCloudinaryStorage",
    },
    "staticfiles": {
        # Compressed files load faster on phones
        "BACKEND": "whitenoise.storage.CompressedStaticFilesStorage",
    },
}

DATA_UPLOAD_MAX_MEMORY_SIZE = 10 * 1024 * 1024
FILE_UPLOAD_MAX_MEMORY_SIZE = 10 * 1024 * 1024
# =====================================================
# ⚙️ MIDDLEWARE
# =====================================================
MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    'whitenoise.middleware.WhiteNoiseMiddleware',

    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
    'savings.middleware.AutoLogoutMiddleware',

]

# =====================================================
# 🌐 URL CONFIG
# =====================================================
ROOT_URLCONF = 'rescue_jah.urls'


# =====================================================
# 🎨 TEMPLATES
# =====================================================
TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [BASE_DIR / "templates"],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.debug',
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
            ],
        },
    },
]


# =====================================================
# 🚀 WSGI
# =====================================================
WSGI_APPLICATION = 'rescue_jah.wsgi.application'


# =====================================================
# 🗄 DATABASE
# =====================================================
DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": os.getenv("DB_NAME"),
        "USER": os.getenv("DB_USER"),
        "PASSWORD": os.getenv("DB_PASSWORD"),
        "HOST": os.getenv("DB_HOST"),
        "PORT": os.getenv("DB_PORT"),
    }
}

# ---- Supabase-friendly connection settings ----
_db_host = os.getenv("DB_HOST", "") or ""
_db_port = os.getenv("DB_PORT", "") or ""

if _db_port == "6543":
    # Supabase "transaction" pooler: no persistent connections, no server-side cursors
    DATABASES["default"]["CONN_MAX_AGE"] = 0
    DATABASES["default"]["DISABLE_SERVER_SIDE_CURSORS"] = True
else:
    # Direct / "session" pooler: reuse connections (faster, handles more users)
    DATABASES["default"]["CONN_MAX_AGE"] = 60

if "supabase" in _db_host:
    DATABASES["default"]["OPTIONS"] = {"sslmode": "require"}


# =====================================================
# 🔐 PASSWORD VALIDATION
# =====================================================
AUTH_PASSWORD_VALIDATORS = [
    {'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator'},
    {'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator'},
    {'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator'},
    {'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator'},
]


# =====================================================
# 🌍 INTERNATIONALIZATION
# =====================================================
LANGUAGE_CODE = 'en-us'
TIME_ZONE = 'Africa/Lagos'
USE_I18N = True
USE_TZ = False


# =====================================================
# 📦 STATIC FILES
# =====================================================
STATIC_URL = "/static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
STATIC_ROOT = BASE_DIR / "staticfiles"



# =====================================================
# 👤 CUSTOM USER MODEL
# =====================================================
AUTH_USER_MODEL = "savings.User"


# =====================================================
# 🔁 LOGIN / LOGOUT REDIRECTS (FIXED)
# =====================================================
LOGIN_URL = "login"
LOGIN_REDIRECT_URL = "dashboard"
LOGOUT_REDIRECT_URL = "login"


# =====================================================
# 💳 PAYMENT PLACEHOLDER
# =====================================================
PAYMENT_GATEWAY = {
    "provider": "paystack",
    "public_key": "pk_test_xxx",
    "secret_key": "sk_test_xxx",
    "company_account": "COMPANY_ACCOUNT_ID"
}


# =====================================================
# 🍪 SECURITY (SESSION / CSRF)
# =====================================================
SESSION_COOKIE_SECURE = True   # set True in production (HTTPS)
CSRF_COOKIE_SECURE = True     # set True in production (HTTPS)

SESSION_COOKIE_HTTPONLY = True
CSRF_COOKIE_HTTPONLY = False

CSRF_TRUSTED_ORIGINS = [
    "https://rescuejah.com",
    "https://www.rescuejah.com",
    "https://rescue-jah.onrender.com",
]

# Allow this Render service's own address (Render sets RENDER_EXTERNAL_URL
# automatically) plus any extra origins listed in EXTRA_CSRF_ORIGINS.
_render_url = os.getenv("RENDER_EXTERNAL_URL", "").strip()
if _render_url:
    CSRF_TRUSTED_ORIGINS.append(_render_url)
CSRF_TRUSTED_ORIGINS += [
    o.strip() for o in os.getenv("EXTRA_CSRF_ORIGINS", "").split(",") if o.strip()
]

SESSION_COOKIE_SAMESITE = "Lax"
CSRF_COOKIE_SAMESITE = "Lax"

SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")

# Force HTTPS and tell browsers to always use it (production only)
SECURE_SSL_REDIRECT = not DEBUG
SECURE_HSTS_SECONDS = 0 if DEBUG else 2592000   # 30 days
SECURE_HSTS_INCLUDE_SUBDOMAINS = False
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "same-origin"


# =====================================================
# 📧 EMAIL (RESEND)
# =====================================================
EMAIL_BACKEND = "savings.email_backend.ResendEmailBackend"

RESEND_API_KEY = os.getenv("RESEND_API_KEY", "").strip()
DEFAULT_FROM_EMAIL = "Rescue Jah Venture <noreply@rescuejah.com>"
SERVER_EMAIL = DEFAULT_FROM_EMAIL



# ===============================
# AUTO LOGOUT SECURITY SETTINGS
# ===============================

# 30 minutes inactivity
SESSION_COOKIE_AGE = 1800


# Refresh timeout on every action
SESSION_SAVE_EVERY_REQUEST = True


# Logout when browser closes
SESSION_EXPIRE_AT_BROWSER_CLOSE = True
# =====================================================
# 🔑 DEFAULT PRIMARY KEY
# =====================================================
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# ============================================================
# DJANGO ERROR LOGGING
# ============================================================

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,

    "formatters": {
        "verbose": {
            "format": (
                "{asctime} | {levelname} | "
                "{name} | {message}"
            ),
            "style": "{",
        },
    },

    "handlers": {
        "console": {
            "class": "logging.StreamHandler",
            "formatter": "verbose",
        },
    },

    "loggers": {

        # Django errors
        "django": {
            "handlers": ["console"],
            "level": "INFO",
            "propagate": False,
        },

        # Django request errors
        "django.request": {
            "handlers": ["console"],
            "level": "ERROR",
            "propagate": False,
        },

        # Django server errors
        "django.server": {
            "handlers": ["console"],
            "level": "ERROR",
            "propagate": False,
        },

        # Database errors
        "django.db.backends": {
            "handlers": ["console"],
            "level": "ERROR",
            "propagate": False,
        },

        # Your application
        "savings": {
            "handlers": ["console"],
            "level": "DEBUG",
            "propagate": False,
        },
    },
}