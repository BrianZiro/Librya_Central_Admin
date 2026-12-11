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

from django.conf import settings
from django.core.cache import cache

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


def _cached(key, seconds, fn):
    entry = cache.get(key)
    if entry is not None:
        return entry
    value = {"data": _safe_call(fn, {"status": "unknown"}), "checked_at": time.time()}
    try:
        cache.set(key, value, seconds)
    except Exception:
        logger.exception("Cache set failed for %s", key)
    return value


def get_system_snapshot(force_refresh: bool = False) -> dict:
    ttl = settings.MONITORING_CACHE_SECONDS
    if force_refresh:
        cache.delete_many(["mon:disk", "mon:cpu", "mon:memory", "mon:pg", "mon:nginx"])

    return {
        "checked_at": time.time(),
        "ttl": ttl,
        "disk": _cached("mon:disk", ttl, _disk),
        "cpu": _cached("mon:cpu", ttl, _cpu),
        "memory": _cached("mon:memory", ttl, _memory),
        "postgres": _cached("mon:pg", ttl, _postgres),
        "nginx": _cached("mon:nginx", ttl, _nginx),
    }