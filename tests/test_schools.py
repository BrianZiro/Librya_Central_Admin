import pytest
from django.contrib.auth import get_user_model
from apps.schools.models import School
from apps.provisioning.models import ProvisioningJob

User = get_user_model()


@pytest.fixture
def superuser(db):
    return User.objects.create_superuser(
        username="admin@librya.co.ke", email="admin@librya.co.ke",
        password="StrongPassword123!",
    )


@pytest.fixture
def client_logged(client, superuser):
    client.force_login(superuser)
    return client


def test_unauthenticated_redirect(client, db):
    response = client.get("/schools/")
    assert response.status_code == 302
    assert "/login/" in response.url


def test_slug_unique(client_logged, db):
    response = client_logged.post("/schools/create/", {
        "name": "Test A", "slug": "testa", "email": "a@example.com",
        "county": "nairobi", "category": "primary",
        "initial_admin_full_name": "A", "initial_admin_email": "a@example.com",
        "initial_admin_password": "VeryStrongPassw0rd!",
    })
    assert response.status_code in (302, 200)

    response2 = client_logged.post("/schools/create/", {
        "name": "Test B", "slug": "testa", "email": "b@example.com",
        "county": "nairobi", "category": "primary",
        "initial_admin_full_name": "B", "initial_admin_email": "b@example.com",
        "initial_admin_password": "VeryStrongPassw0rd!",
    })
    assert response2.status_code == 200
    assert b"already in use" in response2.content


def test_non_superuser_blocked(client, db):
    u = User.objects.create_user(username="plain", password="x")
    client.force_login(u)
    response = client.get("/schools/")
    assert response.status_code == 403


@pytest.mark.django_db
def test_school_creation_and_provisioning_job_are_atomic(client_logged):
    response = client_logged.post("/schools/create/", {
        "name": "Atomic School", "slug": "atomicschool",
        "email": "atomic@example.com", "county": "nairobi",
        "category": "secondary", "initial_admin_full_name": "First Admin",
        "initial_admin_email": "admin@atomic.example",
        "initial_admin_password": "VeryStrongPassw0rd!",
    })

    school = School.objects.get(slug="atomicschool")
    assert response.status_code == 302
    assert ProvisioningJob.objects.filter(school=school).count() == 1
