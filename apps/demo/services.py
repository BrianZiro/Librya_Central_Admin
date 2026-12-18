"""
Demo lifecycle.

Reset flow: create → verify → cutover. Never deletes the live DB
before a verified replacement exists.
"""

import logging
from datetime import timedelta
from django.db import IntegrityError, transaction
from django.utils import timezone
from apps.schools.models import School, TenantStatus
from apps.databases.models import TenantDatabase
from apps.services.models import TenantService
from apps.services.services import check_health, check_hostname, perform_action
from apps.databases.services import check_connectivity
from apps.provisioning.services import start_provisioning_job
from apps.audit.services import audit
from core.redaction import safe_error

logger = logging.getLogger("apps.demo")


def _next_demo_slug() -> str:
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
    from apps.settings_app.runtime import get_platform_setting

    days = get_platform_setting("default_demo_duration_days") if days is None else days
    if days < 1 or days > 90:
        raise ValueError("Demo duration must be between 1 and 90 days.")
    tenant_domain = get_platform_setting("default_tenant_domain")
    expires_at = timezone.now() + timedelta(days=days)

    for _attempt in range(5):
        slug = _next_demo_slug()
        try:
            with transaction.atomic():
                school = School.objects.create(
                    name=f"Librya Demo ({slug})",
                    slug=slug,
                    email=admin_email,
                    subdomain=f"{slug}.{tenant_domain}",
                    tenant_status=TenantStatus.PENDING,
                    is_demo=True,
                    demo_expires_at=expires_at,
                )
                audit(admin=admin_user, action="demo.create",
                      object_type="School", object_id=str(school.pk),
                      success=True,
                      details={"slug": slug, "expires_at": expires_at.isoformat()})

                start_provisioning_job(
                    school=school,
                    initiator=admin_user,
                    admin_full_name=admin_full_name,
                    admin_email=admin_email,
                    admin_password=admin_password,
                )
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
    service = TenantService.objects.filter(school=school).first()
    if not service:
        raise ValueError("Demo has no registered tenant service to suspend.")
    result = perform_action(service, "stop", initiated_by=admin_user)
    if not result.get("ok"):
        raise ValueError("Tenant service could not be stopped; demo remains unchanged.")
    school.tenant_status = TenantStatus.SUSPENDED
    school.save(update_fields=["tenant_status", "updated_at"])
    audit(admin=admin_user, action="demo.suspend", object_type="School",
          object_id=str(school.pk), success=True)


def reactivate_demo(*, school: School, admin_user) -> None:
    if not school.is_demo:
        raise ValueError("Not a demo school.")
    try:
        if not school.demo_expires_at or school.demo_expires_at <= timezone.now():
            raise ValueError("Expired demos must be extended before reactivation.")
        database = TenantDatabase.objects.filter(
            school=school, db_name=school.db_name
        ).first()
        if not database or not check_connectivity(database).get("ok"):
            raise ValueError("Demo database is unavailable.")
        service = TenantService.objects.filter(school=school).first()
        if not service or service.port != school.app_port:
            raise ValueError("Demo service registration is missing or inconsistent.")
        if not school.subdomain.startswith(f"{school.slug}."):
            raise ValueError("Demo hostname does not match its registered subdomain.")
        if not check_hostname(school).get("configured"):
            raise ValueError("Demo hostname configuration is unavailable or incorrect.")

        started = perform_action(service, "start", initiated_by=admin_user)
        if not started.get("ok"):
            raise ValueError("Demo service could not be started.")
        health = check_health(service)
        if not health.get("healthy"):
            perform_action(service, "stop", initiated_by=admin_user)
            raise ValueError("Demo health check failed; service was stopped again.")

        school.tenant_status = TenantStatus.ACTIVE
        school.save(update_fields=["tenant_status", "updated_at"])
    except Exception as exc:
        audit(admin=admin_user, action="demo.reactivate", object_type="School",
              object_id=str(school.pk), success=False,
              details={"error": safe_error(exc, 300)})
        raise
    audit(admin=admin_user, action="demo.reactivate", object_type="School",
          object_id=str(school.pk), success=True)


def reset_demo(*, school: School, admin_user) -> dict:
    """Fail closed until a verified baseline and reversible cutover exist.

    The current infrastructure can restore arbitrary backups to a temporary
    database, but it cannot switch the tenant to that database. The old flow
    backed up the live demo, restored that same data, and reported success
    without changing the tenant database. Never repeat those side effects.
    """
    if not school.is_demo:
        reason = "Refusing to reset a non-demo school."
    elif school.tenant_status == TenantStatus.PROVISIONING:
        reason = "Demo is currently provisioning."
    else:
        registered = TenantDatabase.objects.filter(
            school=school, db_name=school.db_name
        ).exists()
        if not school.db_name or not registered:
            reason = "Demo has no matching registered tenant database."
        else:
            reason = (
                "Demo reset is unavailable until a verified baseline backup "
                "and reversible database cutover are configured. No database "
                "or tenant service was changed."
            )

    audit(admin=admin_user, action="demo.reset",
          object_type="School", object_id=str(school.pk),
          success=False, details={"error": reason})
    return {"ok": False, "error": reason}
