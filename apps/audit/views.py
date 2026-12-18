from django.core.paginator import Paginator
from django.shortcuts import render
from core.mixins import require_any_permission
from .models import AuditLog


@require_any_permission(
    "schools.manage_school_operations", "audit.view_operational_history",
)
def audit_list(request):
    qs = AuditLog.objects.select_related("admin").order_by("-created_at")
    action = request.GET.get("action", "").strip()
    obj_type = request.GET.get("object_type", "").strip()
    success = request.GET.get("success", "").strip()
    if action:
        qs = qs.filter(action=action)
    if obj_type:
        qs = qs.filter(object_type=obj_type)
    if success == "1":
        qs = qs.filter(success=True)
    elif success == "0":
        qs = qs.filter(success=False)
    paginator = Paginator(qs, 50)
    actions = AuditLog.objects.values_list("action", flat=True).distinct().order_by("action")
    object_types = AuditLog.objects.values_list("object_type", flat=True).distinct().order_by("object_type")
    return render(request, "audit/list.html", {
        "page": paginator.get_page(request.GET.get("page")),
        "action": action, "obj_type": obj_type, "success": success,
        "actions": actions,
        "object_types": [t for t in object_types if t],
    })
