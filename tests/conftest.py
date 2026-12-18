import os

import pytest
from django.contrib.auth import get_user_model

if os.environ.get("DJANGO_TESTING") != "1":
    raise RuntimeError(
        "Set DJANGO_TESTING=1 and TEST_DB_NAME to an isolated test database before running tests."
    )

User = get_user_model()


@pytest.fixture
def superuser(db):
    return User.objects.create_superuser(
        username="admin@librya.co.ke",
        email="admin@librya.co.ke",
        password="StrongPassword123!",
    )


@pytest.fixture
def client_logged(client, superuser):
    client.force_login(superuser)
    return client


@pytest.fixture
def plain_user(db):
    return User.objects.create_user(username="plain", password="x")


@pytest.fixture
def school(db):
    from apps.schools.models import School
    return School.objects.create(
        name="Test School", slug="testschool",
        email="test@example.com",
        subdomain="testschool.librya.co.ke",
    )
