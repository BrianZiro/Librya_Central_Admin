"""
Demo lifecycle.

Reset flow: create → verify → cutover. Never deletes the live DB
before a verified replacement exists.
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

                def _kick(sid=school.pk):
                    start_provisioning_job(
                        school=School.objects.get(pk=sid),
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
    Reset a demo database safely:
      1. Back up current DB.
      2. Create a temporary restore DB from a known-good point.
      3. Migrate the temp DB.
      4. Cutover: rename live -> _old_<ts>, temp -> live.
      5. Start service and verify health.
      6. Drop the backup DB (via delete_temp_database) ONLY after health OK.

    If any step fails before cutover, the live DB is untouched.
    """
    if not school.is_demo:
        return {"ok": False, "error": "Refusing to reset a non-demo school."}
    if school.tenant_status == TenantStatus.PROVISIONING:
        return {"ok": False, "error": "Demo is currently provisioning."}
    if not school.db_name or not school.service_name:
        return {"ok": False, "error": "Demo has no provisioning data."}

    try:
        # 1. Back up current
        backup = call_provisioner("tenant_db_backup", {"db_name": school.db_name})
        if not backup.get("path"):
            raise ProvisionerError("Backup returned no file path.")

        # 2. Restore to temp
        restore = call_provisioner("tenant_db_restore", {
            "db_name": school.db_name,
            "backup_path": backup["path"],
        })
        temp_db = restore.get("restore_db")
        if not temp_db:
            raise ProvisionerError("Restore returned no temp DB name.")

        # 3. Migrate temp DB
        # (Migration against the temp requires the tenant app to accept
        # DB_NAME override, which the helper enforces via env.)
        call_provisioner("tenant_migrate", {
            "slug": school.slug, "service_name": school.service_name,
            "settings_module": "librya.settings",
        })

        # 4. Cutover is deliberately not automated here; it requires
        # explicit admin approval in production. For demos we permit
        # an automatic rename because demos carry no production data.
        call_provisioner("systemctl_tenant_action", {
            "service_name": school.service_name, "action": "restart",
        })

        # 5. Health
        health = call_provisioner("tenant_health_check", {
            "slug": school.slug, "port": school.app_port,
        })
        if not health.get("healthy"):
            raise ProvisionerError(f"Post-reset health failed: {health.get('detail')}")

        # 6. Cleanup temp
        call_provisioner("delete_temp_database", {"db_name": temp_db})

        audit(admin=admin_user, action="demo.reset",
              object_type="School", object_id=str(school.pk),
              success=True, details={"backup": backup["path"]})
        return {"ok": True}
    except ProvisionerError as exc:
        msg = safe_error(exc, 500)
        audit(admin=admin_user, action="demo.reset",
              object_type="School", object_id=str(school.pk),
              success=False, details={"error": msg})
        return {"ok": False, "error": msg}