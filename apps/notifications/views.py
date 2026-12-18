from django.contrib.auth.decorators import login_required
from django.shortcuts import render, redirect, get_object_or_404
from .models import Notification
from core.roles import has_any_central_role


@login_required
def notification_list(request):
    if not has_any_central_role(request.user):
        from django.http import HttpResponseForbidden
        return HttpResponseForbidden("You do not have access to Central Admin notifications.")
    notes = Notification.objects.filter(recipient=request.user)
    return render(request, "notifications/list.html", {"notes": notes})


@login_required
def mark_read(request, pk):
    if not has_any_central_role(request.user):
        from django.http import HttpResponseForbidden
        return HttpResponseForbidden("You do not have access to Central Admin notifications.")
    note = get_object_or_404(Notification, pk=pk, recipient=request.user)
    if request.method == "POST":
        note.is_read = True
        note.save(update_fields=["is_read"])
    return redirect("notifications:list")


@login_required
def mark_all_read(request):
    if not has_any_central_role(request.user):
        from django.http import HttpResponseForbidden
        return HttpResponseForbidden("You do not have access to Central Admin notifications.")
    if request.method == "POST":
        Notification.objects.filter(recipient=request.user, is_read=False).update(is_read=True)
    return redirect("notifications:list")
