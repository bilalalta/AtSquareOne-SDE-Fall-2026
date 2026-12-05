import os
from pathlib import Path
from datetime import timedelta

from django.core.exceptions import ImproperlyConfigured

BASE_DIR = Path(__file__).resolve().parent.parent

# SECURITY WARNING: keep the secret key used in production secret!
SECRET_KEY = os.environ.get('SECRET_KEY', 'django-insecure-dev-key-change-this')

# SECURITY WARNING: don't run with debug turned on in production!
DEBUG = os.environ.get('DEBUG', 'False') == 'True'

ALLOWED_HOSTS = os.environ.get('ALLOWED_HOSTS', 'localhost,127.0.0.1').split(',')

# Application definition
INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    
    # Third-party apps
    'rest_framework',
    'rest_framework_simplejwt',
    'rest_framework_simplejwt.token_blacklist',
    'corsheaders',
    'drf_yasg',
    
    # Local apps
    'api',
]

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    'corsheaders.middleware.CorsMiddleware',  # Add CORS middleware
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
]

ROOT_URLCONF = 'config.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [],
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

WSGI_APPLICATION = 'config.wsgi.application'

# Database
DATABASES = {
    'default': {
        'ENGINE': 'django.db.backends.postgresql',
        'NAME': os.environ.get('DATABASE_NAME', 'jobtracker'),
        'USER': os.environ.get('DATABASE_USER', 'jobtracker'),
        'PASSWORD': os.environ.get('DATABASE_PASSWORD', 'jobtracker_password'),
        'HOST': os.environ.get('DATABASE_HOST', 'db'),
        'PORT': os.environ.get('DATABASE_PORT', '5432'),
    }
}

# Password validation
AUTH_PASSWORD_VALIDATORS = [
    {'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator'},
    {'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator'},
    {'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator'},
    {'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator'},
]
PASSWORD_RESET_TIMEOUT = 3600

# Internationalization
LANGUAGE_CODE = 'en-us'
TIME_ZONE = 'UTC'
USE_I18N = True
USE_TZ = True

# Static files
STATIC_URL = 'static/'
STATIC_ROOT = BASE_DIR / 'staticfiles'

# Default primary key field type
DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

# REST Framework settings
REST_FRAMEWORK = {
    'DEFAULT_AUTHENTICATION_CLASSES': [
        'rest_framework_simplejwt.authentication.JWTAuthentication',
    ],
    'DEFAULT_PERMISSION_CLASSES': [
        'rest_framework.permissions.IsAuthenticated',
    ],
    'DEFAULT_PAGINATION_CLASS': 'rest_framework.pagination.PageNumberPagination',
    'PAGE_SIZE': 10,
    'DEFAULT_THROTTLE_RATES': {
        'auth_login': '20/minute',
        'auth_register': '10/hour',
    },
}

# JWT Settings
SIMPLE_JWT = {
    'ACCESS_TOKEN_LIFETIME': timedelta(minutes=10),
    'REFRESH_TOKEN_LIFETIME': timedelta(days=7),
    'ROTATE_REFRESH_TOKENS': True,
    'BLACKLIST_AFTER_ROTATION': True,
    'CHECK_REVOKE_TOKEN': True,
    'ALGORITHM': 'HS256',
    'SIGNING_KEY': SECRET_KEY,
    'AUTH_HEADER_TYPES': ('Bearer',),
}

# Browser security settings
FRONTEND_ORIGINS = [
    origin.strip()
    for origin in os.environ.get(
        'FRONTEND_ORIGINS',
        'http://localhost:5173,http://127.0.0.1:5173',
    ).split(',')
    if origin.strip()
]

CORS_ALLOWED_ORIGINS = FRONTEND_ORIGINS
CORS_ALLOW_CREDENTIALS = True
CSRF_TRUSTED_ORIGINS = FRONTEND_ORIGINS
CSRF_COOKIE_HTTPONLY = False
CSRF_COOKIE_SAMESITE = 'Lax'

AUTH_REFRESH_COOKIE_NAME = 'squareone_refresh'
AUTH_REFRESH_COOKIE_PATH = '/api/auth/'
AUTH_REFRESH_COOKIE_SAMESITE = 'Lax'
AUTH_COOKIE_SECURE = os.environ.get(
    'AUTH_COOKIE_SECURE',
    'False' if DEBUG else 'True',
).lower() == 'true'
CSRF_COOKIE_SECURE = AUTH_COOKIE_SECURE

# External sending requires explicit selection. Django's test runner
# overrides the backend with in-memory delivery, independently of DEBUG.
_DISABLED_EMAIL_BACKEND = 'api.email_service.DisabledEmailBackend'
_SES_EMAIL_BACKEND = 'api.email_backends.SESV2EmailBackend'
_CONSOLE_EMAIL_BACKEND = 'django.core.mail.backends.console.EmailBackend'
_LOCAL_EMAIL_BACKENDS = {
    _CONSOLE_EMAIL_BACKEND,
    'django.core.mail.backends.locmem.EmailBackend',
}
EMAIL_BACKEND = os.environ.get('EMAIL_BACKEND') or (
    _CONSOLE_EMAIL_BACKEND if DEBUG else _DISABLED_EMAIL_BACKEND
)
if EMAIL_BACKEND not in {_DISABLED_EMAIL_BACKEND, _SES_EMAIL_BACKEND} and not (
    DEBUG and EMAIL_BACKEND in _LOCAL_EMAIL_BACKENDS
):
    raise ImproperlyConfigured('EMAIL_BACKEND is unavailable in this environment.')

EMAIL_FROM_ADDRESS = os.environ.get('EMAIL_FROM_ADDRESS') or (
    '' if EMAIL_BACKEND == _SES_EMAIL_BACKEND else 'no-reply@squareone.example'
)
EMAIL_FROM_NAME = os.environ.get('EMAIL_FROM_NAME') or 'SquareOne'
AWS_SES_REGION = os.environ.get('AWS_SES_REGION', '')
AWS_SES_ACCESS_KEY_ID = os.environ.get('AWS_SES_ACCESS_KEY_ID', '')
AWS_SES_SECRET_ACCESS_KEY = os.environ.get('AWS_SES_SECRET_ACCESS_KEY', '')
AWS_SES_DEMO_RECIPIENT_ONLY = os.environ.get('AWS_SES_DEMO_RECIPIENT_ONLY', 'true')
FRONTEND_BASE_URL = os.environ.get('FRONTEND_BASE_URL') or (
    'http://localhost:5173' if DEBUG else ''
)

LOGGING = {
    'version': 1,
    'disable_existing_loggers': False,
    'handlers': {'ses_events': {'class': 'logging.StreamHandler'}},
    'loggers': {
        'api.email_backends': {'handlers': ['ses_events'], 'level': 'INFO', 'propagate': False},
    },
}

# Reminder delivery requires explicit activation in addition to a sending backend.
REMINDER_WORKER_ENABLED = os.environ.get('REMINDER_WORKER_ENABLED', 'false')
REMINDER_WORKER_POLL_SECONDS = os.environ.get('REMINDER_WORKER_POLL_SECONDS', '60')
REMINDER_WORKER_CATCHUP_DAYS = os.environ.get('REMINDER_WORKER_CATCHUP_DAYS', '7')
REMINDER_ACTUAL_EMAIL_BACKENDS = frozenset({_SES_EMAIL_BACKEND})
# Enabled only by isolated Django tests, never by environment variables.
REMINDER_WORKER_ALLOW_SIMULATION = False
