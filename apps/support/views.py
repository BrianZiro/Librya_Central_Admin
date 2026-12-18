from django.contrib import messages
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone

from apps.audit.services import audit
from apps.schools.models import School
from core.mixins import require_permission
from .forms import SupportCaseForm, SupportNoteForm, SupportUpdateForm
from .models import SupportCase


@require_permission("support.manage_support_cases")
def case_list(request):
    cases = SupportCase.objects.select_related("school", "assigned_to", "created_by")
    status = request.GET.get("status", "").strip()
    priority = request.GET.get("priority", "").strip()
    school = request.GET.get("school", "").strip()
    if school:
        try:
            School._meta.pk.to_python(school)
        except (ValidationError, ValueError, TypeError):
            school = ""
    query = request.GET.get("q", "").strip()
    if status in SupportCase.Status.values:
        cases = cases.filter(status=status)
    if priority in SupportCase.Priority.values:
        cases = cases.filter(priority=priority)
    if school:
        cases = cases.filter(school_id=school)
    if query:
        cases = cases.filter(Q(title__icontains=query) | Q(school__name__icontains=query)
                             | Q(school__slug__icontains=query))
    return render(request, "support/list.html", {
        "page": Paginator(cases, 30).get_page(request.GET.get("page")),
        "status": status, "priority": priority, "school": school, "q": query,
        "statuses": SupportCase.Status.choices,
        "priorities": SupportCase.Priority.choices,
    })


@require_permission("support.manage_support_cases")
def case_create(request):
    if request.method == "POST":
        form = SupportCaseForm(request.POST)
        if form.is_valid():
            case = form.save(commit=False)
            case.created_by = request.user
            case.save()
            audit(admin=request.user, action="support.case.created",
                  object_type="SupportCase", object_id=str(case.pk), success=True,
                  details={"school": case.school.slug, "priority": case.priority}, request=request)
            from apps.notifications.services import notify_admins
            notify_admins(
                title="Support case opened",
                message=f"Support case {case.pk} opened for {case.school.slug}.",
                level="info", event_key=f"support-case:{case.pk}:created",
            )
            messages.success(request, "Support case created.")
            return redirect("support:detail", pk=case.pk)
    else:
        form = SupportCaseForm(initial={"school": request.GET.get("school")})
    return render(request, "support/form.html", {"form": form})


@require_permission("support.manage_support_cases")
def case_detail(request, pk):
    case = get_object_or_404(
        SupportCase.objects.select_related("school", "created_by", "assigned_to"), pk=pk,
    )
    update_form = SupportUpdateForm(instance=case)
    note_form = SupportNoteForm()
    if request.method == "POST":
        action = request.POST.get("action")
        if action == "note":
            note_form = SupportNoteForm(request.POST)
            if note_form.is_valid():
                note = note_form.save(commit=False)
                note.case = case
                note.author = request.user
                note.save()
                audit(admin=request.user, action="support.case.note",
                      object_type="SupportCase", object_id=str(case.pk), success=True,
                      details={"note_id": note.pk}, request=request)
                messages.success(request, "Internal note added.")
                return redirect("support:detail", pk=case.pk)
        elif action == "update":
            update_form = SupportUpdateForm(request.POST, instance=case)
            if update_form.is_valid():
                with transaction.atomic():
                    locked = SupportCase.objects.select_for_update().get(pk=case.pk)
                    previous_status = locked.status
                    cleaned = update_form.cleaned_data
                    locked.status = cleaned["status"]
                    locked.priority = cleaned["priority"]
                    locked.assigned_to = cleaned["assigned_to"]
                    locked.resolution = cleaned["resolution"]
                    if locked.status == SupportCase.Status.RESOLVED:
                        if previous_status != SupportCase.Status.RESOLVED:
                            locked.resolved_at = timezone.now()
                    elif (previous_status == SupportCase.Status.RESOLVED
                          and locked.status != SupportCase.Status.CLOSED):
                        locked.resolved_at = None
                    locked.save(update_fields=[
                        "status", "priority", "assigned_to", "resolution",
                        "resolved_at", "updated_at",
                    ])
                    updated = locked
                audit(admin=request.user, action="support.case.updated",
                      object_type="SupportCase", object_id=str(case.pk), success=True,
                      details={"previous_status": previous_status, "status": updated.status},
                      request=request)
                messages.success(request, "Support case updated.")
                return redirect("support:detail", pk=case.pk)
        else:
            messages.error(request, "Unknown support case action.")
    return render(request, "support/detail.html", {
        "case": case, "update_form": update_form, "note_form": note_form,
        "notes": case.notes.select_related("author"),
    })
