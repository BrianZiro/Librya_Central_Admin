from django.contrib import messages
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from core.mixins import require_permission
from core.services.audit import audit
from .models import JobStatus, ProvisioningJob


@require_permission("schools.manage_school_operations")
def job_list(request):
    jobs = ProvisioningJob.objects.select_related("school", "initiator").order_by("-created_at")
    status = request.GET.get("status", "").strip()
    if status:
        jobs = jobs.filter(status=status)
    return render(request, "provisioning/list.html", {
        "jobs": jobs,
        "status": status,
        "statuses": ProvisioningJob._meta.get_field("status").choices,
    })


@require_permission("schools.manage_school_operations")
def job_detail(request, pk):
    job = get_object_or_404(ProvisioningJob.objects.select_related("school"), pk=pk)
    return render(request, "provisioning/detail.html", {"job": job})


@require_permission("schools.manage_school_operations")
def job_retry(request, pk):
    job = get_object_or_404(ProvisioningJob, pk=pk)

    if request.method != "POST":
        if not job.can_retry():
            messages.error(request, "This job cannot be retried in its current state.")
            return redirect("provisioning:detail", pk=job.pk)
        return render(request, "provisioning/confirm_retry.html", {"job": job})

    with transaction.atomic():
        job = ProvisioningJob.objects.select_for_update().get(pk=job.pk)
        if not job.can_retry():
            messages.error(request, "Retry not allowed for this job.")
            return redirect("provisioning:detail", pk=job.pk)

        job.retry_count += 1
        job.transition_to(JobStatus.PENDING)
        job.last_error = ""
        job.worker_id = ""
        job.claimed_at = None
        job.heartbeat_at = None
        job.finished_at = None
        job.save(update_fields=[
            "retry_count", "status", "last_error", "worker_id",
            "claimed_at", "heartbeat_at", "finished_at", "updated_at",
        ])
        from apps.schools.models import School, TenantStatus
        School.objects.filter(pk=job.school_id).update(
            tenant_status=TenantStatus.PROVISIONING, updated_at=timezone.now(),
        )

    audit(admin=request.user, action="provisioning.retry",
          object_type="ProvisioningJob", object_id=str(job.pk),
          success=True, request=request)

    messages.success(request, "Job requeued. The worker will pick it up.")
    return redirect("provisioning:detail", pk=job.pk)
