from pathlib import Path
from decouple import config, Csv
import dj_database_url

BASE_DIR = Path(__file__).resolve().parent.parent

SECRET_KEY = config("SECRET_KEY")
DEBUG = config("DEBUG", default=False, cast=bool)
ALLOWED_HOSTS = config("ALLOWED_HOSTS", default="localhost", cast=Csv())
# Orígenes HTTPS desde los que se acepta el login (p. ej. Tailscale serve:
# https://jupiter-1.tail990e3b.ts.net:8443). Separados por comas.
CSRF_TRUSTED_ORIGINS = config("CSRF_TRUSTED_ORIGINS", default="", cast=Csv())

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django.contrib.humanize",
    "core",
    "finanzas",
    "ui",
    "asistente_ia",
    "exportador",
    "integraciones",
    "extractos",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    # Comprime las páginas: Extractos pasaba de 1 MB a unos 100 KB. Va antes de
    # todo lo que lee o cambia la respuesta (orden que pide Django).
    "django.middleware.gzip.GZipMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    # El rol «Solo lectura» mira pero no toca (ver core/middleware.py).
    "core.middleware.SoloLecturaMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "core.context_processors.tema_context",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"

DATABASE_URL = config("DATABASE_URL")
DATABASES = {
    "default": dj_database_url.parse(DATABASE_URL, conn_max_age=600)
}

# Clave de cifrado (Fernet) para las claves API de los proveedores de IA
# guardadas en ConfiguracionIA. Perderla hace irrecuperables las claves ya
# guardadas (habría que volver a introducirlas). Generar con:
#   python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
IA_FERNET_KEY = config("IA_FERNET_KEY")

# Copia automática de la base de datos a Google Drive (Ajustes > Copias de
# seguridad). Credenciales de un cliente OAuth de tipo "TV y dispositivos de
# entrada limitada"; también se pueden poner desde la propia pantalla.
GOOGLE_DRIVE_CLIENT_ID = config("GOOGLE_DRIVE_CLIENT_ID", default="")
GOOGLE_DRIVE_CLIENT_SECRET = config("GOOGLE_DRIVE_CLIENT_SECRET", default="")


AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "es-es"
TIME_ZONE = "Europe/Madrid"
USE_I18N = True
USE_TZ = True

STATIC_URL = "/static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
STATICFILES_DIRS = [BASE_DIR / "static"]
# `STATICFILES_STORAGE` dejó de existir en Django 5.1: con él la app servía el
# CSS y el JS sin comprimir y sin caché. Ahora se declara en STORAGES. En
# producción, nombres con huella (main.3f2a….css) que el navegador guarda un
# año y versiones comprimidas; en desarrollo y en las pruebas, los ficheros tal
# cual (el manifiesto exige haber hecho collectstatic).
import sys as _sys
_PRUEBAS = len(_sys.argv) > 1 and _sys.argv[1] == "test"
if _PRUEBAS:
    # Los tests crean cientos de usuarios y el cifrado de verdad es lento a
    # propósito: aquí solo se gastaría tiempo. Nunca se usa fuera de los tests.
    PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {
        "BACKEND": (
            "django.contrib.staticfiles.storage.StaticFilesStorage"
            if DEBUG or _PRUEBAS
            else "whitenoise.storage.CompressedManifestStaticFilesStorage"
        ),
    },
}

MEDIA_URL = "/media/"
MEDIA_ROOT = BASE_DIR / "media"

if not DEBUG:
    SECURE_BROWSER_XSS_FILTER = True
    X_FRAME_OPTIONS = "DENY"
    SECURE_CONTENT_TYPE_NOSNIFF = True
    SESSION_COOKIE_SECURE = False
    CSRF_COOKIE_SECURE = False

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
LOGIN_URL = "/ui/login/"
LOGIN_REDIRECT_URL = "/ui/dashboard/"
