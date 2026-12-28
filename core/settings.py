from pathlib import Path
from decouple import config
import os
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent

# Load environment variables from .env file into os.environ
load_dotenv(BASE_DIR / '.env')

SECRET_KEY = config('SECRET_KEY', default='django-insecure-naresh-anna-local-dev-fallback-key')
DEBUG = config('DEBUG', default=False, cast=bool)
ALLOWED_HOSTS = config('ALLOWED_HOSTS', default='*').split(',') + ['.onrender.com', 'localhost', '127.0.0.1', '*']

# To profile production traffic for a short debugging session:
#   1. Set ENABLE_PROFILING=True as an env var on Render, redeploy.
#   2. Run `python manage.py migrate silk` once via Render's shell.
#   3. Visit /silk/ while logged in as a superuser — shows every request's 
#      timing, SQL query count, and slowest queries, ranked.
#   4. Once you've found the slow spots, set ENABLE_PROFILING=False again and 
#      redeploy — this removes the middleware and its overhead entirely.
# Never leave this on permanently in production — it adds per-request overhead 
# and stores request/response bodies.
ENABLE_PROFILING = config('ENABLE_PROFILING', default=False, cast=bool)

INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'whitenoise.runserver_nostatic',
    'django.contrib.staticfiles',
    'core',
    'axes',
    'accounts',
    'students',
    'attendance',
    'marks',
    'fees.apps.FeesConfig',
    'faculty',
    'reports',
    'whatsapp',
    'sai',
    'misc',
    'captcha',
    'chatbot',
    'exams',
]

if ENABLE_PROFILING:
    INSTALLED_APPS.append('silk')

MIDDLEWARE = [
    'core.middleware.IPWhitelistMiddleware',
    'django.middleware.security.SecurityMiddleware',
    'whitenoise.middleware.WhiteNoiseMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'accounts.middleware.SessionExpiryMiddleware',
    'axes.middleware.AxesMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
    'accounts.middleware.FacultyAccessMiddleware',
    'accounts.middleware.StudentAccessMiddleware',
    'accounts.middleware.ActivityLogMiddleware',
]

if ENABLE_PROFILING:
    MIDDLEWARE.insert(1, 'silk.middleware.SilkyMiddleware')

ROOT_URLCONF = 'core.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [BASE_DIR / 'templates'],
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

WSGI_APPLICATION = 'core.wsgi.application'

# --- Database Configuration (PostgreSQL / Supabase with SQLite fallback for local dev) ---
DB_ENGINE = config('DB_ENGINE', default='')
DB_HOST = config('DB_HOST', default='')
DB_NAME = config('DB_NAME', default='')
DB_USER = config('DB_USER', default='')
DB_PASSWORD = config('DB_PASSWORD', default='')
DB_PORT = config('DB_PORT', default='5432')
DATABASE_URL = config('DATABASE_URL', default='')

if DATABASE_URL:
    import dj_database_url
    DATABASES = {
        'default': dj_database_url.parse(DATABASE_URL, conn_max_age=600)
    }
elif DB_HOST and DB_NAME:
    DATABASES = {
        'default': {
            'ENGINE': DB_ENGINE or 'django.db.backends.postgresql',
            'NAME': DB_NAME,
            'USER': DB_USER,
            'PASSWORD': DB_PASSWORD,
            'HOST': DB_HOST,
            'PORT': DB_PORT,
            'CONN_MAX_AGE': 600,
        }
    }
else:
    DATABASES = {
        'default': {
            'ENGINE': 'django.db.backends.sqlite3',
            'NAME': BASE_DIR / 'db.sqlite3',
        }
    }

if 'postgresql' in DATABASES['default'].get('ENGINE', ''):
    DATABASES['default']['DISABLE_SERVER_SIDE_CURSORS'] = True
    options = DATABASES['default'].setdefault('OPTIONS', {})
    if isinstance(options, dict):
        options['options'] = '-c default_transaction_read_only=off'





AUTH_USER_MODEL = 'accounts.User'
LOGIN_URL = '/login/'
LOGIN_REDIRECT_URL = '/dashboard/'

AUTH_PASSWORD_VALIDATORS = [
    {'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator'},
]

LANGUAGE_CODE = 'en-in'
TIME_ZONE = 'Asia/Kolkata'
USE_I18N = True
USE_TZ = True

STATIC_URL = '/static/'
STATIC_ROOT = BASE_DIR / 'staticfiles'
STATICFILES_DIRS = [BASE_DIR / 'static']
WHITENOISE_MANIFEST_STRICT = config('WHITENOISE_MANIFEST_STRICT', default=False, cast=bool)

# --- Cloud Storage (AWS S3) Configuration for Media Files ---
AWS_ACCESS_KEY_ID = config('AWS_ACCESS_KEY_ID', default='')
AWS_SECRET_ACCESS_KEY = config('AWS_SECRET_ACCESS_KEY', default='')
AWS_STORAGE_BUCKET_NAME = config('AWS_STORAGE_BUCKET_NAME', default='')
AWS_S3_REGION_NAME = config('AWS_S3_REGION_NAME', default='ap-south-1')
AWS_S3_CUSTOM_DOMAIN = config('AWS_S3_CUSTOM_DOMAIN', default='')
AWS_LOCATION = config('AWS_LOCATION', default='media')

HAS_STORAGES = False
try:
    import storages  # noqa: F401
    HAS_STORAGES = True
except ImportError:
    HAS_STORAGES = False

if HAS_STORAGES and AWS_ACCESS_KEY_ID and AWS_SECRET_ACCESS_KEY and AWS_STORAGE_BUCKET_NAME:
    if 'storages' not in INSTALLED_APPS:
        INSTALLED_APPS.append('storages')
    AWS_S3_OBJECT_PARAMETERS = {
        'CacheControl': 'max-age=86400',
    }
    AWS_QUERYSTRING_AUTH = True
    
    STORAGES = {
        "default": {
            "BACKEND": "storages.backends.s3.S3Storage",
            "OPTIONS": {
                "access_key": AWS_ACCESS_KEY_ID,
                "secret_key": AWS_SECRET_ACCESS_KEY,
                "bucket_name": AWS_STORAGE_BUCKET_NAME,
                "region_name": AWS_S3_REGION_NAME,
                "location": AWS_LOCATION,
                "custom_domain": AWS_S3_CUSTOM_DOMAIN or None,
                "querystring_auth": True,
            },
        },

        "staticfiles": {
            "BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage",
        },
    }
    
    if AWS_S3_CUSTOM_DOMAIN:
        MEDIA_URL = f'https://{AWS_S3_CUSTOM_DOMAIN}/{AWS_LOCATION}/'
    else:
        MEDIA_URL = f'https://{AWS_STORAGE_BUCKET_NAME}.s3.{AWS_S3_REGION_NAME}.amazonaws.com/{AWS_LOCATION}/'
    MEDIA_ROOT = BASE_DIR / 'media'
else:
    MEDIA_URL = '/media/'
    MEDIA_ROOT = BASE_DIR / 'media'
    
    STORAGES = {
        "default": {
            "BACKEND": "django.core.files.storage.FileSystemStorage",
        },
        "staticfiles": {
            "BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage",
        },
    }

DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

# --- Centralized WhatsApp Config ---
WHATSAPP_BATCH_SIZE = config('WHATSAPP_BATCH_SIZE', default=50, cast=int)

# --- Logging Configuration (Persistent File Log & Console) ---
LOGS_DIR = BASE_DIR / 'logs'
os.makedirs(LOGS_DIR, exist_ok=True)

LOGGING = {
    'version': 1,
    'disable_existing_loggers': False,
    'formatters': {
        'verbose': {
            'format': '[%(asctime)s] [%(levelname)s] [%(name)s]: %(message)s',
            'datefmt': '%Y-%m-%d %H:%M:%S',
        },
    },
    'handlers': {
        'console': {
            'class': 'logging.StreamHandler',
            'formatter': 'verbose',
        },
        'whatsapp_file': {
            'level': 'INFO',
            'class': 'logging.handlers.RotatingFileHandler',
            'filename': LOGS_DIR / 'whatsapp_sender.log',
            'maxBytes': 5 * 1024 * 1024,  # 5 MB max
            'backupCount': 3,  # Keep 3 backups
            'formatter': 'verbose',
        },
    },
    'root': {
        'handlers': ['console'],
        'level': 'WARNING',
    },
    'loggers': {
        'django': {
            'handlers': ['console'],
            'level': 'ERROR',
            'propagate': False,
        },
        'whatsapp_sender': {
            'handlers': ['console', 'whatsapp_file'],
            'level': 'INFO',
            'propagate': False,
        },
    },
}


# --- Meta WhatsApp Cloud API Config ---
META_WHATSAPP_TOKEN = config('META_WHATSAPP_TOKEN', default='')
META_WHATSAPP_PHONE_ID = config('META_WHATSAPP_PHONE_ID', default='')
META_WEBHOOK_VERIFY_TOKEN = config('META_WEBHOOK_VERIFY_TOKEN', default='')
META_APP_SECRET = config('META_APP_SECRET', default='')
WHATSAPP_CRON_SECRET = config('WHATSAPP_CRON_SECRET', default='')
WHATSAPP_TRIGGER_TOKEN = config('WHATSAPP_TRIGGER_TOKEN', default='')
META_TEMPLATE_ABSENCE = config('META_TEMPLATE_ABSENCE', default='absence_alert')
META_TEMPLATE_EXAM_MARKS = config('META_TEMPLATE_EXAM_MARKS', default='marks_template')
MARKS_TEMPLATE_HAS_SUBJECTS = config('MARKS_TEMPLATE_HAS_SUBJECTS', default=False, cast=bool)
META_TEMPLATE_FACULTY_ABSENCE = config('META_TEMPLATE_FACULTY_ABSENCE', default='faculty_absence')
META_TEMPLATE_GENERAL = config('META_TEMPLATE_GENERAL', default='general_notification')
WHATSAPP_DEFAULT_LANGUAGE = config('WHATSAPP_DEFAULT_LANGUAGE', default='en')
WHATSAPP_DAILY_DISPATCH_TIME = config('WHATSAPP_DAILY_DISPATCH_TIME', default='10:30')

# --- Gemini AI Multilingual Config ---
GEMINI_API_KEY = config('GEMINI_API_KEY', default='')


SITE_BASE_URL = config('SITE_BASE_URL', default='http://127.0.0.1:8000')

# Production Configuration Validation (PROD-202 & PROD-203)
from django.core.exceptions import ImproperlyConfigured
IS_PRODUCTION_ENV = os.environ.get('ENVIRONMENT', '').lower() in ('production', 'prod') or config('IS_PRODUCTION', default=False, cast=bool)

if IS_PRODUCTION_ENV and not DEBUG:
    if not (AWS_ACCESS_KEY_ID and AWS_SECRET_ACCESS_KEY and AWS_STORAGE_BUCKET_NAME):
        raise ImproperlyConfigured("Production environment requires AWS S3 cloud storage variables (AWS_ACCESS_KEY_ID, AWS_SECRET_ACCESS_KEY, AWS_STORAGE_BUCKET_NAME).")
    if '127.0.0.1' in SITE_BASE_URL or 'localhost' in SITE_BASE_URL:
        raise ImproperlyConfigured("SITE_BASE_URL must be configured with a valid production domain in production environment.")

# --- IP Whitelisting ---
_raw_ips = os.environ.get('ALLOWED_CLIENT_IPS', '')
ALLOWED_CLIENT_IPS = [ip.strip() for ip in _raw_ips.split(',') if ip.strip()]

# Render edge proxy IPs or trusted CIDR ranges (e.g. '10.0.0.0/8,100.64.0.0/10').
# Render routes incoming traffic through internal reverse proxies. Set TRUSTED_PROXY_IPS env var
# so IPWhitelistMiddleware trusts HTTP_X_FORWARDED_FOR when request originates from these proxies.
_raw_trusted_proxies = config('TRUSTED_PROXY_IPS', default='')
TRUSTED_PROXY_IPS = [ip.strip() for ip in _raw_trusted_proxies.split(',') if ip.strip()]

IP_WHITELIST_EXEMPT_PATHS = ['/healthz', '/whatsapp/webhook/', '/whatsapp/trigger-batch/']

# Render terminates TLS at its proxy
SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')

# --- Security & HTTPS Enforcement ---
X_FRAME_OPTIONS = 'SAMEORIGIN'
SESSION_COOKIE_SECURE = not DEBUG
CSRF_COOKIE_SECURE = not DEBUG
SECURE_SSL_REDIRECT = not DEBUG
SECURE_HSTS_SECONDS = 31536000 if not DEBUG else 0
SECURE_HSTS_INCLUDE_SUBDOMAINS = not DEBUG
SECURE_HSTS_PRELOAD = not DEBUG

# --- Authentication Backends (axes + default) ---
AUTHENTICATION_BACKENDS = [
    'axes.backends.AxesStandaloneBackend',
    'django.contrib.auth.backends.ModelBackend',
]

# --- django-axes: Login Lockout ---
AXES_FAILURE_LIMIT = config('AXES_FAILURE_LIMIT', default=5, cast=int)
AXES_COOLOFF_TIME = config('AXES_COOLOFF_TIME', default=1, cast=float)  # hours
AXES_LOCKOUT_PARAMETERS = [["ip_address", "username"]]
AXES_RESET_ON_SUCCESS = True
AXES_LOCKOUT_TEMPLATE = None  # We handle lockout in the login view
AXES_LOCKOUT_CALLABLE = 'accounts.views.axes_lockout_response'


# --- Email (for lockout alerts) ---
EMAIL_BACKEND = os.environ.get(
    'EMAIL_BACKEND', 'django.core.mail.backends.console.EmailBackend'
)
EMAIL_HOST = os.environ.get('EMAIL_HOST', 'smtp.gmail.com')
EMAIL_PORT = int(os.environ.get('EMAIL_PORT', '587'))
EMAIL_USE_TLS = True
EMAIL_HOST_USER = os.environ.get('EMAIL_HOST_USER', '')
EMAIL_HOST_PASSWORD = os.environ.get('EMAIL_HOST_PASSWORD', '')
DEFAULT_FROM_EMAIL = os.environ.get('DEFAULT_FROM_EMAIL', EMAIL_HOST_USER or 'noreply@srinri.edu')
LOCKOUT_NOTIFY_EMAIL = config('LOCKOUT_NOTIFY_EMAIL', default='')

# --- Attendance Time Lock ---
ATTENDANCE_CUTOFF_HOUR = 18
ATTENDANCE_CUTOFF_MINUTE = 0

# --- Fixed-Duration Session Expiry ---
# Session expires 120 minutes (2 hours) after login_time, regardless of activity.
SESSION_EXPIRY_FACULTY_MINUTES = 120   # Faculty accounts (2 hours)
SESSION_EXPIRY_OTHER_MINUTES = 120     # Admin / accounts / superuser (2 hours)
SESSION_COOKIE_AGE = 7200              # 2 hours (7200 seconds)

# --- WhatsApp Batch Sender ---

# --- Profiling Configuration (django-silk) ---
if ENABLE_PROFILING:
    SILKY_PYTHON_PROFILER = True
    SILKY_AUTHENTICATION = True   # require login
    SILKY_AUTHORISATION = True    # require permission check below
    SILKY_PERMISSIONS = lambda user: user.is_superuser
    SILKY_MAX_RECORDED_REQUESTS = 200  # cap storage, avoid unbounded growth
# --- Groq AI Chatbot (Swecha) ---
GROQ_API_KEY = config('GROQ_API_KEY', default='')
GROQ_MODEL = config('GROQ_MODEL', default='qwen/qwen3.8-27b')
CHATBOT_NAME = 'Swecha'

# --- Google OAuth (Student Sign-In) ---
GOOGLE_OAUTH_CLIENT_ID = config('GOOGLE_OAUTH_CLIENT_ID', default='')
GOOGLE_OAUTH_CLIENT_SECRET = config('GOOGLE_OAUTH_CLIENT_SECRET', default='')

# --- Online Exam Waiting Room ---
MAX_STARTS_PER_MINUTE = config('MAX_STARTS_PER_MINUTE', default=30, cast=int)
