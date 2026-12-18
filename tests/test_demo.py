from unittest.mock import patch
import pytest
from apps.demo.services import create_demo, reset_demo
from apps.databases.models import TenantDatabase
from apps.services.models import TenantService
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


@pytest.mark.django_db
def test_reset_fails_closed_without_configured_cutover(school, superuser):
    school.is_demo = True
    school.db_name = f"librya_{school.slug}_db"
    school.save(update_fields=["is_demo", "db_name", "updated_at"])
    TenantDatabase.objects.create(
        school=school, db_name=school.db_name,
        db_user=f"librya_{school.slug}_user",
    )

    result = reset_demo(school=school, admin_user=superuser)

    assert result["ok"] is False
    assert "unavailable" in result["error"].lower()


@pytest.mark.django_db
def test_expired_demo_cannot_be_reactivated(school, superuser):
    from django.utils import timezone
    from apps.demo.services import reactivate_demo

    school.is_demo = True
    school.demo_expires_at = timezone.now() - timezone.timedelta(days=1)
    with pytest.raises(ValueError, match="extended"):
        reactivate_demo(school=school, admin_user=superuser)

    school.refresh_from_db()
    assert school.tenant_status != "active"


@pytest.mark.django_db
def test_demo_reactivation_checks_database_and_service(school, superuser):
    from unittest.mock import patch
    from django.utils import timezone
    from apps.demo.services import reactivate_demo

    school.is_demo = True
    school.demo_expires_at = timezone.now() + timezone.timedelta(days=3)
    school.db_name = f"librya_{school.slug}_db"
    school.app_port = 8123
    school.save(update_fields=[
        "is_demo", "demo_expires_at", "db_name", "app_port", "updated_at",
    ])
    database = TenantDatabase.objects.create(
        school=school, db_name=school.db_name,
        db_user=f"librya_{school.slug}_user",
    )
    service = TenantService.objects.create(
        school=school, service_name=f"librya-{school.slug}", port=8123,
    )

    with patch("apps.demo.services.check_connectivity", return_value={"ok": True}), \
            patch("apps.demo.services.perform_action", return_value={"ok": True}) as action, \
            patch("apps.demo.services.check_hostname", return_value={"configured": True}), \
            patch("apps.demo.services.check_health", return_value={"healthy": True}):
        reactivate_demo(school=school, admin_user=superuser)

    school.refresh_from_db()
    assert school.tenant_status == "active"
    assert action.call_count == 1
    assert action.call_args.args == (service, "start")
