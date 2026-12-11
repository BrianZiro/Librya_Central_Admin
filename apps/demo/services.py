"""
Demo lifecycle. Every operation is scoped to a verified demo School
and concurrency is protected by DB-level uniqueness.
"""

import logging
from datetime import timedelta
from django.conf import settings
from django.db import IntegrityError, transaction
from django.utils import timezone
from apps.schools.models import School, TenantStatus
from apps.provisioning.services import start_provisioning_job
from apps.audit.services import audit
from core.infrastructure.runner import call_provisioner, ProvisionerError

logger = logging.getLogger("apps.demo")


def _next_demo_slug() -> str:
    """Deterministic, collision-free slug: demo, demo2, demo3, ..."""
    base = "demo"
    if not School.objects.filter(slug=base).exists():
        return base
    i = 2
    while True:
        candidate = f"{base}{i}"
        if not School.objects.filter(slug=candidate).exists():
            return candidate
        i += 1


def create_demo(*, admin_user, admin_full_name, admin_email,
                admin_password, days: int | None = None) -> School:
    days = days or settings.DEFAULT_DEMO_DURATION_DAYS
    expires_at = timezone.now() + timedelta(days=days)

    for _attempt in range(5):
        slug = _next_demo_slug()
        try:
            with transaction.atomic():
                school = School.objects.create(
                    name=f"Librya Demo ({slug})",
                    slug=slug,
                    email=admin_email,
                    subdomain=f"{slug}.{settings.DEFAULT_TENANT_DOMAIN}",
                    tenant_status=TenantStatus.PENDING,
                    is_demo=True,
                    demo_expires_at=expires_at,
                )
                audit(admin=admin_user, action="demo.create",
                      object_type="School", object_id=str(school.pk),
                      success=True,
                      details={"slug": slug, "expires_at": expires_at.isoformat()})

                def _kick():
                    start_provisioning_job(
                        school=School.objects.get(pk=school.pk),
                        initiator=admin_user,
                        admin_full_name=admin_full_name,
                        admin_email=admin_email,
                        admin_password=admin_password,
                    )
                transaction.on_commit(_kick)
                return school
        except IntegrityError:
            logger.info("Demo slug collision on %s; retrying", slug)
            continue

    raise RuntimeError("Could not allocate a unique demo slug after 5 attempts.")


def extend_demo(*, school: School, days: int, admin_user) -> School:
    if not school.is_demo:
        raise ValueError("Not a demo school.")
    if days < 1 or days > 90:
        raise ValueError("Extension must be between 1 and 90 days.")
    base = school.demo_expires_at or timezone.now()
    if base < timezone.now():
        base = timezone.now()
    school.demo_expires_at = base + timedelta(days=days)
    school.save(update_fields=["demo_expires_at", "updated_at"])
    audit(admin=admin_user, action="demo.extend", object_type="School",
          object_id=str(school.pk), success=True,
          details={"new_expiry": school.demo_expires_at.isoformat()})
    return school


def suspend_demo(*, school: School, admin_user) -> None:
    if not school.is_demo:
        raise ValueError("Not a demo school.")
    school.tenant_status = TenantStatus.SUSPENDED
    school.save(update_fields=["tenant_status", "updated_at"])
    audit(admin=admin_user, action="demo.suspend", object_type="School",
          object_id=str(school.pk), success=True)


def reactivate_demo(*, school: School, admin_user) -> None:
    if not school.is_demo:
        raise ValueError("Not a demo school.")
    school.tenant_status = TenantStatus.ACTIVE
    school.save(update_fields=["tenant_status", "updated_at"])
    audit(admin=admin_user, action="demo.reactivate", object_type="School",
          object_id=str(school.pk), success=True)


def reset_demo(*, school: School, admin_user) -> dict:
    """
    Reset a demo tenant. Explicitly refuses to touch real schools
    and refuses to proceed while the demo is actively provisioning.
    """
    if not school.is_demo:
        return {"ok": False, "error": "Refusing to reset a non-demo school."}
    if school.tenant_status == TenantStatus.PROVISIONING:
        return {"ok": False, "error": "Demo is currently provisioning."}

    try:
        call_provisioner("delete_temp_database", {"db_name": school.db_name})
        call_provisioner("create_tenant_database", {"db_name": school.db_name})
        call_provisioner("create_tenant_role", {
            "db_user": school.db_user,
            "password": school.db_password,
            "db_name": school.db_name,
        })
        call_provisioner("tenant_migrate", {
            "slug": school.slug, "service_name": school.service_name,
        })
        call_provisioner("systemctl_tenant_action", {
            "service_name": school.service_name, "action": "restart",
        })
        audit(admin=admin_user, action="demo.reset",
              object_type="School", object_id=str(school.pk), success=True)
        return {"ok": True}
    except ProvisionerError as exc:
        from core.redaction import safe_error
        msg = safe_error(exc, 500)
        audit(admin=admin_user, action="demo.reset",
              object_type="School", object_id=str(school.pk),
              success=False, details={"error": msg})
        return {"ok": False, "error": msg}