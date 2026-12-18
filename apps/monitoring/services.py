"""
Monitoring must not crash the dashboard and must distinguish:
  - healthy (fresh, positive)
  - unhealthy (fresh, negative)
  - unknown (check failed)
  - stale (cached older than allowed)
"""

import logging
import shutil
import subprocess
import time
from datetime import timedelta

from django.conf import settings
from django.core.cache import cache
from django.db import transaction
from django.utils import timezone

logger = logging.getLogger("apps.monitoring")

_CMD_TIMEOUT = settings.MONITORING_COMMAND_TIMEOUT


def _safe_call(fn, fallback):
    try:
        return fn()
    except Exception:
        logger.exception("Monitoring check failed")
        return fallback


def _disk():
    try:
        u = shutil.disk_usage("/")
        return {
            "status": "healthy",
            "total_gb": round(u.total / (1024 ** 3), 1),
            "used_gb": round(u.used / (1024 ** 3), 1),
            "percent": round(u.used / u.total * 100, 1),
        }
    except Exception as exc:
        return {"status": "unknown", "error": type(exc).__name__}


def _cpu():
    try:
        import psutil
        return {"status": "healthy", "percent": psutil.cpu_percent(interval=0.3)}
    except Exception as exc:
        return {"status": "unknown", "error": type(exc).__name__}


def _memory():
    try:
        import psutil
        vm = psutil.virtual_memory()
        return {
            "status": "healthy",
            "total_gb": round(vm.total / (1024 ** 3), 1),
            "used_gb": round(vm.used / (1024 ** 3), 1),
            "percent": vm.percent,
        }
    except Exception as exc:
        return {"status": "unknown", "error": type(exc).__name__}


def _postgres():
    try:
        from django.db import connection
        with connection.cursor() as cur:
            cur.execute("SELECT 1")
            cur.fetchone()
        return {"status": "healthy"}
    except Exception as exc:
        return {"status": "unhealthy", "error": type(exc).__name__}


def _nginx():
    try:
        out = subprocess.run(
            ["/usr/bin/systemctl", "is-active", "nginx"],
            capture_output=True, text=True, timeout=_CMD_TIMEOUT, check=False,
        )
        active = out.stdout.strip() == "active"
        return {"status": "healthy" if active else "unhealthy",
                "state": out.stdout.strip() or "unknown"}
    except Exception as exc:
        return {"status": "unknown", "error": type(exc).__name__}


def _helper():
    from core.infrastructure.runner import call_provisioner
    try:
        response = call_provisioner("ping", {}, timeout=_CMD_TIMEOUT)
        return {"status": "healthy" if response.get("pong") is True else "unhealthy"}
    except Exception as exc:
        return {"status": "unhealthy", "error": type(exc).__name__}


def _worker():
    from apps.provisioning.models import IN_FLIGHT_STATES, ProvisioningJob
    active = ProvisioningJob.objects.filter(status__in=IN_FLIGHT_STATES)
    fresh_after = timezone.now() - timedelta(
        seconds=settings.WORKER_STALE_AFTER_SECONDS,
    )
    fresh = active.filter(heartbeat_at__gte=fresh_after).count()
    stale = active.count() - fresh
    if fresh:
        return {"status": "healthy", "active_leases": fresh}
    if stale:
        return {"status": "unhealthy", "stale_leases": stale}
    return {"status": "unknown", "reason": "no active worker lease to observe"}


def _record_result(*, school, component, status, details, checked_at=None):
    from apps.schools.models import School
    from .models import MonitoringResult
    checked_at = checked_at or timezone.now()
    notification = None
    with transaction.atomic():
        if school:
            school = School.objects.select_for_update().get(pk=school.pk)
            previous = MonitoringResult.objects.filter(
                school=school, component=component,
            ).order_by("-checked_at").first()
        else:
            previous = MonitoringResult.objects.filter(
                school__isnull=True, component=component,
            ).order_by("-checked_at").first()
        result = MonitoringResult.objects.create(
            school=school, component=component, status=status,
            details=details or {}, checked_at=checked_at,
        )
        changed = previous is not None and previous.status != status
        first_failure = previous is None and status == MonitoringResult.Status.UNHEALTHY
        if (changed or first_failure) and status in {
            MonitoringResult.Status.UNHEALTHY, MonitoringResult.Status.HEALTHY,
        }:
            state = "unavailable" if status == MonitoringResult.Status.UNHEALTHY else "recovered"
            tenant = school.slug if school else "Central Admin"
            notification = (tenant, state, result.pk)
    if notification:
        tenant, state, result_id = notification
        try:
            from apps.notifications.services import notify_admins
            notify_admins(
                title=f"Monitoring: {tenant} {component} {state}",
                message=f"{tenant} component {component} is {state}.",
                level="error" if state == "unavailable" else "success",
                event_key=f"monitoring:{school.pk if school else 'platform'}:{component}:{result_id}",
            )
        except Exception:
            logger.exception("Could not queue monitoring alert component=%s", component)
    return result


def _cached(key, seconds, fn, component):
    entry = cache.get(key)
    if entry is not None:
        return entry
    checked_at = timezone.now()
    data = _safe_call(fn, {"status": "unknown"})
    value = {"data": data, "checked_at": checked_at.timestamp()}
    try:
        status = data.get("status", "unknown")
        if status not in {"healthy", "unhealthy"}:
            status = "unknown"
        _record_result(school=None, component=component, status=status,
                       details=data, checked_at=checked_at)
    except Exception:
        logger.exception("Could not persist monitoring result component=%s", component)
    try:
        cache.set(key, value, seconds)
    except Exception:
        logger.exception("Cache set failed for %s", key)
    return value


def get_system_snapshot(force_refresh: bool = False) -> dict:
    from apps.settings_app.runtime import get_platform_setting

    ttl = get_platform_setting("monitoring_interval_seconds")
    if force_refresh:
        cache.delete_many([
            "mon:disk", "mon:cpu", "mon:memory", "mon:pg", "mon:nginx",
            "mon:helper", "mon:worker",
        ])

    return {
        "checked_at": time.time(),
        "ttl": ttl,
        "disk": _cached("mon:disk", ttl, _disk, "disk"),
        "cpu": _cached("mon:cpu", ttl, _cpu, "cpu"),
        "memory": _cached("mon:memory", ttl, _memory, "memory"),
        "postgres": _cached("mon:pg", ttl, _postgres, "postgres"),
        "nginx": _cached("mon:nginx", ttl, _nginx, "nginx"),
        "helper": _cached("mon:helper", ttl, _helper, "helper"),
        "worker": _cached("mon:worker", ttl, _worker, "worker"),
    }


def monitor_school(school):
    """Run independent service, HTTP, database and hostname probes."""
    from apps.databases.models import TenantDatabase
    from apps.databases.services import check_connectivity
    from apps.schools.models import TenantStatus
    from apps.services.models import TenantService
    from apps.services.services import check_health, check_hostname, perform_action
    from .models import MonitoringResult

    report = {}

    def persist(component, status, details):
        _record_result(school=school, component=component, status=status, details=details)
        report[component] = {"status": status, "details": details}

    service = TenantService.objects.filter(school=school).first()
    if not service:
        persist("service", MonitoringResult.Status.UNKNOWN, {"reason": "not registered"})
    else:
        try:
            result = perform_action(service, "status")
            state = result.get("state", "unknown")
            if state == "active" and result.get("ok"):
                service_status = MonitoringResult.Status.HEALTHY
            elif state == "inactive" and school.tenant_status == TenantStatus.SUSPENDED:
                service_status = MonitoringResult.Status.HEALTHY
            elif state in {"active", "inactive", "failed"}:
                service_status = MonitoringResult.Status.UNHEALTHY
            else:
                service_status = MonitoringResult.Status.UNKNOWN
            persist("service", service_status, {"state": state})
        except Exception as exc:
            persist("service", MonitoringResult.Status.UNKNOWN,
                    {"error": type(exc).__name__})

    if school.tenant_status == TenantStatus.SUSPENDED:
        persist("http", MonitoringResult.Status.UNKNOWN,
                {"reason": "suspended tenant endpoint intentionally stopped"})
    elif service:
        try:
            health = check_health(service)
            status = (MonitoringResult.Status.HEALTHY if health.get("healthy") else
                      MonitoringResult.Status.UNKNOWN if health.get("unknown") else
                      MonitoringResult.Status.UNHEALTHY)
            persist("http", status, {"detail": str(health.get("detail", ""))[:200]})
        except Exception as exc:
            persist("http", MonitoringResult.Status.UNKNOWN,
                    {"error": type(exc).__name__})

    database = TenantDatabase.objects.filter(school=school, db_name=school.db_name).first()
    if not database:
        persist("database", MonitoringResult.Status.UNKNOWN,
                {"reason": "database is not registered"})
    else:
        try:
            checked = check_connectivity(database)
            status = (MonitoringResult.Status.HEALTHY if checked.get("ok") else
                      MonitoringResult.Status.UNKNOWN if checked.get("error") else
                      MonitoringResult.Status.UNHEALTHY)
            persist("database", status, {"connected": bool(checked.get("ok"))})
        except Exception as exc:
            persist("database", MonitoringResult.Status.UNKNOWN,
                    {"error": type(exc).__name__})

    try:
        hostname = check_hostname(school)
        status = (MonitoringResult.Status.HEALTHY if hostname.get("configured") else
                  MonitoringResult.Status.UNKNOWN if hostname.get("error") else
                  MonitoringResult.Status.UNHEALTHY)
        persist("hostname", status, {"configured": bool(hostname.get("configured"))})
    except Exception as exc:
        persist("hostname", MonitoringResult.Status.UNKNOWN,
                {"error": type(exc).__name__})
    return report


def monitor_tenants(limit=100):
    from apps.schools.models import School, TenantStatus
    checked = 0
    for school in School.objects.filter(
        tenant_status__in=[TenantStatus.ACTIVE, TenantStatus.SUSPENDED],
    ).order_by("slug")[:limit]:
        try:
            monitor_school(school)
            checked += 1
        except Exception:
            logger.exception("Tenant monitoring failed school=%s", school.slug)
    return checked
