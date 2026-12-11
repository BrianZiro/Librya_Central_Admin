import pytest
from django.contrib.auth import get_user_model

User = get_user_model()


@pytest.mark.django_db
def test_anonymous_redirected(client):
    response = client.get("/schools/")
    assert response.status_code == 302
    assert "/login/" in response.url


@pytest.mark.django_db
def test_non_superuser_forbidden(client, plain_user):
    client.force_login(plain_user)
    response = client.get("/schools/")
    assert response.status_code == 403


@pytest.mark.django_db
def test_superuser_ok(client_logged):
    response = client_logged.get("/schools/")
    assert response.status_code == 200