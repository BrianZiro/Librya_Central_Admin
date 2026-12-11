from unittest.mock import patch
import pytest
from apps.demo.services import create_demo, reset_demo
from apps.schools.models import School


@pytest.mark.django_db
def test_create_demo_unique_slugs(superuser):
    s1 = create_demo(
        admin_user=superuser, admin_full_name="A",
        admin_email="a@example.com", admin_password="SuperStrongPass!1",
    )
    s2 = create_demo(
        admin_user=superuser, admin_full_name="B",
        admin_email="b@example.com", admin_password="SuperStrongPass!1",
    )
    assert s1.slug != s2.slug
    assert School.objects.filter(is_demo=True).count() == 2


@pytest.mark.django_db
def test_reset_refuses_real_school(school, superuser):
    result = reset_demo(school=school, admin_user=superuser)
    assert result["ok"] is False
    assert "non-demo" in result["error"].lower()