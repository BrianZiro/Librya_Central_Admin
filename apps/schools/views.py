import logging
from django.contrib import messages
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from core.mixins import require_superuser
from core.services.audit import audit
from .models import School
from .forms import SchoolCreateForm, SchoolUpdateForm

logger = logging.getLogger("apps.schools")


@require_superuser
def school_list(request):
    qs = School.objects.all().order_by("-created_at")
    q = request.GET.get("q", "").strip()
    status = request.GET.get("status", "").strip()
    county = request.GET.get("county", "").strip()
    is_demo = request.GET.get("is_demo", "").strip()

    if q:
        qs = qs.filter(Q(name__icontains=q) | Q(slug__icontains=q) | Q(email__icontains=q))
    if status:
        qs = qs.filter(tenant_status=status)
    if county:
        qs = qs.filter(county=county)
    if is_demo in {"0", "1"}:
        qs = qs.filter(is_demo=(is_demo == "1"))

    paginator = Paginator(qs, 25)
    page = paginator.get_page(request.GET.get("page"))
    return render(request, "schools/list.html", {
        "page": page, "q": q, "status": status, "county": county,
        "is_demo": is_demo,
        "statuses": School._meta.get_field("tenant_status").choices,
        "counties": School._meta.get_field("county").choices,
    })


@require_superuser
def school_detail(request, pk):
    school = get_object_or_404(School, pk=pk)
    jobs = school.provisioning_jobs.all().order_by("-created_at")[:10]
    return render(request, "schools/detail.html", {"school": school, "jobs": jobs})


@require_superuser
def school_create(request):
    if request.method == "POST":
        form = SchoolCreateForm(request.POST)
        if form.is_valid():
            try:
                with transaction.atomic():
                    school = form.save(commit=False)
                    school.tenant_status = "pending"
                    school.subdomain = f"{school.slug}.librya.co.ke"
                    school.save()

                    audit(
                        admin=request.user, action="school.create",
                        object_type="School", object_id=str(school.pk),
                        success=True,
                        details={"name": school.name, "slug": school.slug},
                        request=request,
                    )

                    # Defer job creation until after commit (Problem 6).
                    admin_name = form.cleaned_data["initial_admin_full_name"]
                    admin_email = form.cleaned_data["initial_admin_email"]
                    admin_password = form.cleaned_data["initial_admin_password"]
                    school_id = school.pk

                    def _kick_off():
                        from apps.provisioning.services import start_provisioning_job
                        start_provisioning_job(
                            school=School.objects.get(pk=school_id),
                            initiator=request.user,
                            admin_full_name=admin_name,
                            admin_email=admin_email,
                            admin_password=admin_password,
                        )

                    transaction.on_commit(_kick_off)

                messages.success(
                    request,
                    f"School '{school.name}' created. Provisioning queued.",
                )
                return redirect("schools:detail", pk=school.pk)
            except Exception:
                logger.exception("School creation failed")
                messages.error(request, "Could not register school. See logs.")
    else:
        form = SchoolCreateForm()
    return render(request, "schools/create.html", {"form": form})


@require_superuser
def school_update(request, pk):
    school = get_object_or_404(School, pk=pk)
    if request.method == "POST":
        form = SchoolUpdateForm(request.POST, instance=school)
        if form.is_valid():
            form.save()
            audit(admin=request.user, action="school.update", object_type="School",
                  object_id=str(school.pk), success=True,
                  details={"name": school.name}, request=request)
            messages.success(request, "School updated.")
            return redirect("schools:detail", pk=school.pk)
    else:
        form = SchoolUpdateForm(instance=school)
    return render(request, "schools/edit.html", {"school": school, "form": form})


@require_superuser
def school_suspend(request, pk):
    school = get_object_or_404(School, pk=pk)
    if request.method != "POST":
        return render(request, "schools/confirm_suspend.html", {"school": school})
    school.tenant_status = "suspended"
    school.save(update_fields=["tenant_status", "updated_at"])
    audit(admin=request.user, action="school.suspend", object_type="School",
          object_id=str(school.pk), success=True, request=request)
    messages.success(request, "School suspended.")
    return redirect("schools:detail", pk=school.pk)


@require_superuser
def school_reactivate(request, pk):
    school = get_object_or_404(School, pk=pk)
    if request.method != "POST":
        return render(request, "schools/confirm_reactivate.html", {"school": school})
    school.tenant_status = "active"
    school.save(update_fields=["tenant_status", "updated_at"])
    audit(admin=request.user, action="school.reactivate", object_type="School",
          object_id=str(school.pk), success=True, request=request)
    messages.success(request, "School reactivated.")
    return redirect("schools:detail", pk=school.pk)


@require_superuser
def school_archive(request, pk):
    school = get_object_or_404(School, pk=pk)
    if request.method != "POST":
        return render(request, "schools/confirm_archive.html", {"school": school})
    school.tenant_status = "archived"
    school.save(update_fields=["tenant_status", "updated_at"])
    audit(admin=request.user, action="school.archive", object_type="School",
          object_id=str(school.pk), success=True, request=request)
    messages.success(request, "School archived.")
    return redirect("schools:detail", pk=school.pk)