from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect, render
from core.mixins import require_permission
from .models import TenantService
from .services import ALLOWED_ACTIONS, check_health, perform_action


@require_permission("schools.manage_school_operations")
def service_list(request):
    services = TenantService.objects.select_related("school").order_by("service_name")
    return render(request, "services/list.html", {"services": services})


@require_permission("schools.manage_school_operations")
def service_detail(request, pk):
    svc = get_object_or_404(TenantService.objects.select_related("school"), pk=pk)
    return render(request, "services/detail.html", {"service": svc})


@require_permission("schools.manage_school_operations")
def service_action(request, pk, action):
    if action not in ALLOWED_ACTIONS:
        messages.error(request, "Invalid service action.")
        return redirect("services:list")

    svc = get_object_or_404(TenantService, pk=pk)
    if request.method != "POST":
        return render(request, "services/confirm_action.html", {
            "service": svc, "action": action,
        })
    result = perform_action(svc, action, initiated_by=request.user)
    if result.get("ok"):
        messages.success(request, f"Service {action} succeeded.")
    else:
        messages.error(request, f"Service {action} failed: {result.get('error', '')}")
    return redirect("services:detail", pk=svc.pk)


@require_permission("schools.manage_school_operations")
def service_health(request, pk):
    svc = get_object_or_404(TenantService, pk=pk)
    result = check_health(svc)
    if result.get("unknown"):
        messages.warning(request, f"Health status unknown: {result.get('detail', '')}")
    elif result["healthy"]:
        messages.success(request, "Service is healthy.")
    else:
        messages.warning(request, f"Service unhealthy: {result.get('detail', '')}")
    return redirect("services:detail", pk=svc.pk)
