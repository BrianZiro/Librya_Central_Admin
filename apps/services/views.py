from django.shortcuts import render, get_object_or_404, redirect
from django.contrib import messages
from .models import TenantService
from .services import perform_action, check_health


def service_list(request):
    services = TenantService.objects.select_related("school").order_by("service_name")
    return render(request, "services/list.html", {"services": services})


def service_detail(request, pk):
    svc = get_object_or_404(TenantService.objects.select_related("school"), pk=pk)
    return render(request, "services/detail.html", {"service": svc})


def service_action(request, pk, action):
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


def service_health(request, pk):
    svc = get_object_or_404(TenantService, pk=pk)
    result = check_health(svc)
    if result.get("healthy"):
        messages.success(request, "Service is healthy.")
    else:
        messages.warning(request, f"Service unhealthy: {result.get('detail', '')}")
    return redirect("services:detail", pk=svc.pk)