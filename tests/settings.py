import os

os.environ["DJANGO_DEBUG"] = "1"

from config.settings import *  # noqa: E402, F403
from config.settings import DATABASES

# One database per test process, so parallel runs do not collide.
DATABASES["owner"]["TEST"] = {"NAME": f"test_vinreview_{os.getpid()}"}
ALLOWED_EMAIL_DOMAINS = ["vinuni.edu.vn"]
PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
