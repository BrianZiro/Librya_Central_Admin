from django.shortcuts import redirect, render
from core.mixins import require_superuser
from .services import get_system_snapshot


@require_superuser
def monitoring_index(request):
    force = request.GET.get("refresh") == "1"
    if force:
        snapshot = get_system_snapshot(force_refresh=True)
    else:
        snapshot = get_system_snapshot()
    return render(request, "monitoring/index.html", {"snapshot": snapshot})