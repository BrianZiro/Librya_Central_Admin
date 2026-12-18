import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.management import call_command
from django.urls import reverse

from apps.audit.models import AuditLog
from core.roles import ROLE_AUDITOR, ROLE_OPERATIONS, ROLE_SUPPORT


@pytest.fixture
def role_user_factory(db):
    call_command("setup_central_roles", verbosity=0)
    User = get_user_model()

    def create(role_name):
        username = role_name.lower().replace(" ", "-")
        user = User.objects.create_user(username=username, password="TestPassword123!")
        user.groups.add(Group.objects.get(name=role_name))
        return user

    return create


def test_operations_manager_can_operate_but_not_change_platform_settings(
    client, role_user_factory,
):
    user = role_user_factory(ROLE_OPERATIONS)
    client.force_login(user)
    assert client.get(reverse("schools:list")).status_code == 200
    assert client.get(reverse("databases:list")).status_code == 200
    assert client.get(reverse("settings_app:index")).status_code == 403
    assert client.get(reverse("admin:auth_user_changelist")).status_code == 403


def test_support_agent_has_safe_school_directory_and_case_access_only(
    client, role_user_factory,
):
    from apps.schools.models import School

    School.objects.create(
        name="Support Fixture", slug="supportfixture", email="support@example.com",
        subdomain="supportfixture.librya.co.ke", db_name="librya_supportfixture_db",
        db_user="librya_supportfixture_user", app_port=8022,
        service_name="librya-supportfixture", env_path="/private/env",
    )
    user = role_user_factory(ROLE_SUPPORT)
    client.force_login(user)
    response = client.get(reverse("schools:directory"))
    assert response.status_code == 200
    assert b"/private/env" not in response.content
    assert client.get(reverse("support:list")).status_code == 200
    assert client.get(reverse("schools:list")).status_code == 403
    assert client.get(reverse("databases:list")).status_code == 403


def test_auditor_is_read_only_for_reports_and_audit(client, role_user_factory):
    user = role_user_factory(ROLE_AUDITOR)
    client.force_login(user)
    assert client.get(reverse("reports:index")).status_code == 200
    assert client.get(reverse("audit:list")).status_code == 200
    assert client.get(reverse("schools:list")).status_code == 403
    assert client.get(reverse("support:list")).status_code == 403


def test_role_assignment_via_superuser_admin_is_audited(
    client_logged, role_user_factory,
):
    from django.contrib.auth import get_user_model

    call_command("setup_central_roles", verbosity=0)
    role = Group.objects.get(name=ROLE_SUPPORT)
    response = client_logged.post(reverse("admin:auth_user_add"), {
        "username": "new-support-user", "password1": "TestPassword123!",
        "password2": "TestPassword123!", "first_name": "Support",
        "last_name": "Agent", "email": "support-agent@example.com",
        "is_active": "on", "is_staff": "", "is_superuser": "",
        "groups": [str(role.pk)],
    })
    assert response.status_code == 302
    user = get_user_model().objects.get(username="new-support-user")
    assert user.groups.filter(pk=role.pk).exists()
    assert AuditLog.objects.filter(
        action="admin.user.roles_changed", object_id=str(user.pk),
    ).exists()


def test_unassigned_staff_user_cannot_login(client, plain_user):
    plain_user.is_staff = True
    plain_user.save(update_fields=["is_staff"])
    response = client.post(reverse("login"), {
        "username": plain_user.username, "password": "x",
    })
    assert response.status_code == 200
    assert not response.wsgi_request.user.is_authenticated


def test_role_user_password_change_is_audited(client, role_user_factory):
    user = role_user_factory(ROLE_SUPPORT)
    client.force_login(user)
    response = client.post(reverse("password_change"), {
        "old_password": "TestPassword123!",
        "new_password1": "AnotherStrongPassword987!",
        "new_password2": "AnotherStrongPassword987!",
    })
    assert response.status_code == 302
    assert AuditLog.objects.filter(
        action="admin.user.password_changed", object_id=str(user.pk),
    ).exists()
