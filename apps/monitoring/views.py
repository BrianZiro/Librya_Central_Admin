from django.shortcuts import render, redirect
from django.core.cache import cache
from .services import get_system_snapshot


def monitoring_index(request):
    if request.GET.get("refresh"):
        cache.delete_many(["mon:disk", "mon:cpu", "mon:memory", "mon:pg", "mon:nginx"])
        return redirect("monitoring:index")
    return render(request, "monitoring/index.html", {"snapshot": get_system_snapshot()})