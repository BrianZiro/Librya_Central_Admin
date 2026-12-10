from django.conf import settings
from django.utils import timezone
from datetime import timedelta
from apps.schools.models import School
from apps.provisioning.services import start_provisioning_job
from apps.audit.services import record_audit
from core.infrastructure.runner import call_provisioner, ProvisionerError


def create_demo(*, admin_user, admin_full_name, admin_email, admin_password, days=None):
    days = days or settings.DEFAULT_DEMO_DURATION_DAYS
    existing = School.objects.filter(is_demo=True, tenant_status="active").exists()
    demo_count = School.objects.filter(is_demo=True).count()
    slug = f"demo{demo_count + 1}" if existing else "demo"
    school = School.objects.create(
        name="Librya Demo",
        slug=slug,
        email=admin_email,
        subdomain=f"{slug}.{settings.DEFAULT_TENANT_DOMAIN}",
        tenant_status="pending",
        is_demo=True,
    )
    start_provisioning_job(
        school=school, initiator=admin_user,
        admin_full_name=admin_full_name,
        admin_email=admin_email, admin_password=admin_password,
    )
    record_audit(admin=admin_user, action="demo.create",
                 object_type="School", object_id=str(school.pk), success=True)
    return school


def reset_demo(*, school, admin_user):
    if not school.is_demo:
        raise ValueError("Not a demo school — refusing to reset.")
    try:
        call_provisioner("delete_temp_database", {"db_name": school.db_name})
        call_provisioner("create_tenant_database", {"db_name": school.db_name})
        call_provisioner("create_tenant_role", {
            "db_user": school.db_user,
            "password": school.db_password_enc,
            "db_name": school.db_name,
        })
        call_provisioner("tenant_migrate", {
            "slug": school.slug, "service_name": school.service_name,
        })
        call_provisioner("systemctl_tenant_action", {
            "service_name": school.service_name, "action": "restart",
        })
        record_audit(admin=admin_user, action="demo.reset",
                     object_type="School", object_id=str(school.pk), success=True)
        return {"ok": True}
    except ProvisionerError as exc:
        record_audit(admin=admin_user, action="demo.reset",
                     object_type="School", object_id=str(school.pk),
                     success=False, details={"error": str(exc)[:500]})
        return {"ok": False, "error": str(exc)}