from django.shortcuts import get_object_or_404, render
from apps.schools.models import School
from .models import ProvisioningJob


def job_list(request):
    jobs = ProvisioningJob.objects.select_related("school", "initiator").order_by("-created_at")
    return render(request, "provisioning/list.html", {"jobs": jobs})


def job_detail(request, pk):
    job = get_object_or_404(ProvisioningJob.objects.select_related("school"), pk=pk)
    return render(request, "provisioning/detail.html", {"job": job})


def job_retry(request, pk):
    from .services import enqueue_job
    job = get_object_or_404(ProvisioningJob, pk=pk)
    if request.method == "POST" and not job.is_terminal():
        return render(request, "provisioning/detail.html", {
            "job": job, "error": "Cannot retry a job that is still running.",
        })
    if request.method == "POST":
        job.retry_count += 1
        job.status = "pending"
        job.last_error = ""
        job.save()
        enqueue_job(job.pk)
        return render(request, "provisioning/detail.html", {"job": job})
    return render(request, "provisioning/confirm_retry.html", {"job": job})