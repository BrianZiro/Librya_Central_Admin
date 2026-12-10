import time
import shutil
import subprocess
import logging
from django.core.cache import cache
from django.conf import settings
import psutil

logger = logging.getLogger("apps.monitoring")


def _cached(key, seconds, fn):
    val = cache.get(key)
    if val is not None:
        return val
    try:
        val = fn()
    except Exception:
        logger.exception("Monitoring check failed: %s", key)
        val = {"error": "check failed"}
    cache.set(key, val, seconds)
    return val


def _disk():
    try:
        usage = shutil.disk_usage("/")
        return {
            "total_gb": round(usage.total / (1024 ** 3), 1),
            "used_gb": round(usage.used / (1024 ** 3), 1),
            "percent": round((usage.used / usage.total) * 100, 1),
        }
    except Exception as exc:
        return {"error": str(exc)}


def _cpu():
    return {"percent": psutil.cpu_percent(interval=0.3)}


def _memory():
    vm = psutil.virtual_memory()
    return {
        "total_gb": round(vm.total / (1024 ** 3), 1),
        "used_gb": round(vm.used / (1024 ** 3), 1),
        "percent": vm.percent,
    }


def _postgres_alive():
    from django.db import connection
    try:
        with connection.cursor() as cur:
            cur.execute("SELECT 1")
            cur.fetchone()
        return {"ok": True}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def _nginx_alive():
    try:
        out = subprocess.run(
            ["/usr/bin/systemctl", "is-active", "nginx"],
            capture_output=True, text=True, timeout=3, check=False,
        )
        return {"ok": out.stdout.strip() == "active", "status": out.stdout.strip()}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def get_system_snapshot():
    ttl = settings.MONITORING_CACHE_SECONDS
    return {
        "checked_at": time.time(),
        "disk": _cached("mon:disk", ttl, _disk),
        "cpu": _cached("mon:cpu", ttl, _cpu),
        "memory": _cached("mon:memory", ttl, _memory),
        "postgres": _cached("mon:pg", ttl, _postgres_alive),
        "nginx": _cached("mon:nginx", ttl, _nginx_alive),
    }