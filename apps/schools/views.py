from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.core.paginator import Paginator
from django.db.models import Q
from core.mixins import SuperuserRequiredMixin
from apps.audit.services import record_audit
from .models import School
from .forms import SchoolCreateForm, SchoolUpdateForm


class SchoolListView(SuperuserRequiredMixin, object):
    pass  # implemented as function below for brevity


def school_list(request):
    qs = School.objects.all().order_by("-created_at")
    q = request.GET.get("q", "").strip()
    status = request.GET.get("status", "").strip()
    county = request.GET.get("county", "").strip()

    if q:
        qs = qs.filter(Q(name__icontains=q) | Q(slug__icontains=q) | Q(email__icontains=q))
    if status:
        qs = qs.filter(tenant_status=status)
    if county:
        qs = qs.filter(county=county)

    paginator = Paginator(qs, 25)
    page = paginator.get_page(request.GET.get("page"))
    return render(request, "schools/list.html", {
        "page": page, "q": q, "status": status, "county": county,
        "statuses": School._meta.get_field("tenant_status").choices,
        "counties": School._meta.get_field("county").choices,
    })


def school_detail(request, pk):
    school = get_object_or_404(School, pk=pk)
    return render(request, "schools/detail.html", {"school": school})


def school_create(request):
    if request.method == "POST":
        form = SchoolCreateForm(request.POST)
        if form.is_valid():
            school = form.save(commit=False)
            school.tenant_status = "pending"
            school.subdomain = f"{school.slug}.librya.co.ke"
            school.save()

            record_audit(
                admin=request.user, action="school.create", object_type="School",
                object_id=str(school.pk), success=True,
                details={"name": school.name, "slug": school.slug},
                request=request,
            )

            # Kick off provisioning job (implemented in provisioning app)
            from apps.provisioning.services import start_provisioning_job
            start_provisioning_job(
                school=school,
                initiator=request.user,
                admin_full_name=form.cleaned_data["initial_admin_full_name"],
                admin_email=form.cleaned_data["initial_admin_email"],
                admin_password=form.cleaned_data["initial_admin_password"],
            )
            messages.success(request, f"School '{school.name}' created. Provisioning started.")
            return redirect(reverse("schools:detail", args=[school.pk]))
    else:
        form = SchoolCreateForm()
    return render(request, "schools/create.html", {"form": form})


def school_update(request, pk):
    school = get_object_or_404(School, pk=pk)
    if request.method == "POST":
        form = SchoolUpdateForm(request.POST, instance=school)
        if form.is_valid():
            form.save()
            record_audit(admin=request.user, action="school.update", object_type="School",
                         object_id=str(school.pk), success=True,
                         details={"name": school.name}, request=request)
            messages.success(request, "School updated.")
            return redirect(reverse("schools:detail", args=[school.pk]))
    else:
        form = SchoolUpdateForm(instance=school)
    return render(request, "schools/edit.html", {"school": school, "form": form})


def school_suspend(request, pk):
    school = get_object_or_404(School, pk=pk)
    if request.method != "POST":
        return render(request, "schools/confirm_suspend.html", {"school": school})
    school.tenant_status = "suspended"
    school.save(update_fields=["tenant_status", "updated_at"])
    record_audit(admin=request.user, action="school.suspend", object_type="School",
                 object_id=str(school.pk), success=True, request=request)
    messages.success(request, "School suspended.")
    return redirect("schools:detail", pk=school.pk)


def school_reactivate(request, pk):
    school = get_object_or_404(School, pk=pk)
    if request.method != "POST":
        return render(request, "schools/confirm_reactivate.html", {"school": school})
    school.tenant_status = "active"
    school.save(update_fields=["tenant_status", "updated_at"])
    record_audit(admin=request.user, action="school.reactivate", object_type="School",
                 object_id=str(school.pk), success=True, request=request)
    messages.success(request, "School reactivated.")
    return redirect("schools:detail", pk=school.pk)


def school_archive(request, pk):
    school = get_object_or_404(School, pk=pk)
    if request.method != "POST":
        return render(request, "schools/confirm_archive.html", {"school": school})
    school.tenant_status = "archived"
    school.save(update_fields=["tenant_status", "updated_at"])
    record_audit(admin=request.user, action="school.archive", object_type="School",
                 object_id=str(school.pk), success=True, request=request)
    messages.success(request, "School archived.")
    return redirect("schools:detail", pk=school.pk)