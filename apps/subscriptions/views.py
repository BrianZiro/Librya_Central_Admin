from django import forms
from django.contrib import messages
from django.core.paginator import Paginator
from django.shortcuts import render, redirect, get_object_or_404
from django.utils import timezone
from apps.audit.services import record_audit
from .models import Subscription, SubscriptionPlan
from apps.schools.models import School


class PlanForm(forms.ModelForm):
    class Meta:
        model = SubscriptionPlan
        fields = ["name", "description", "monthly_price", "annual_price",
                  "max_users", "storage_allowance_mb", "duration_days", "is_active"]


class SubscriptionForm(forms.ModelForm):
    class Meta:
        model = Subscription
        fields = ["school", "plan", "start_date", "expiry_date",
                  "status", "payment_status", "renewal_date", "notes"]
        widgets = {
            "start_date": forms.DateInput(attrs={"type": "date"}),
            "expiry_date": forms.DateInput(attrs={"type": "date"}),
            "renewal_date": forms.DateInput(attrs={"type": "date"}),
        }


def plan_list(request):
    return render(request, "subscriptions/plans.html", {
        "plans": SubscriptionPlan.objects.all().order_by("name"),
    })


def plan_create(request):
    if request.method == "POST":
        form = PlanForm(request.POST)
        if form.is_valid():
            obj = form.save()
            record_audit(admin=request.user, action="subscription_plan.create",
                         object_type="SubscriptionPlan", object_id=str(obj.pk),
                         success=True, details={"name": obj.name})
            messages.success(request, "Plan created.")
            return redirect("subscriptions:plans")
    else:
        form = PlanForm()
    return render(request, "subscriptions/plan_form.html", {"form": form})


def plan_edit(request, pk):
    plan = get_object_or_404(SubscriptionPlan, pk=pk)
    if request.method == "POST":
        form = PlanForm(request.POST, instance=plan)
        if form.is_valid():
            form.save()
            record_audit(admin=request.user, action="subscription_plan.update",
                         object_type="SubscriptionPlan", object_id=str(plan.pk),
                         success=True)
            return redirect("subscriptions:plans")
    else:
        form = PlanForm(instance=plan)
    return render(request, "subscriptions/plan_form.html", {"form": form, "plan": plan})


def subscription_list(request):
    qs = Subscription.objects.select_related("school", "plan").order_by("-created_at")
    status = request.GET.get("status", "").strip()
    if status:
        qs = qs.filter(status=status)
    paginator = Paginator(qs, 25)
    return render(request, "subscriptions/list.html", {
        "page": paginator.get_page(request.GET.get("page")),
        "status": status, "statuses": Subscription.Status.choices,
    })


def subscription_create(request):
    if request.method == "POST":
        form = SubscriptionForm(request.POST)
        if form.is_valid():
            sub = form.save()
            record_audit(admin=request.user, action="subscription.create",
                         object_type="Subscription", object_id=str(sub.pk),
                         success=True, details={"school": sub.school.name})
            messages.success(request, "Subscription created.")
            return redirect("subscriptions:detail", pk=sub.pk)
    else:
        form = SubscriptionForm()
    return render(request, "subscriptions/form.html", {"form": form})


def subscription_detail(request, pk):
    sub = get_object_or_404(Subscription.objects.select_related("school", "plan"), pk=pk)
    if request.method == "POST" and request.POST.get("action") == "renew":
        sub.start_date = timezone.now().date()
        sub.expiry_date = sub.start_date + timezone.timedelta(days=sub.plan.duration_days)
        sub.status = Subscription.Status.ACTIVE
        sub.save()
        record_audit(admin=request.user, action="subscription.renew",
                     object_type="Subscription", object_id=str(sub.pk),
                     success=True, details={"new_expiry": sub.expiry_date.isoformat()})
        messages.success(request, "Subscription renewed.")
        return redirect("subscriptions:detail", pk=sub.pk)
    return render(request, "subscriptions/detail.html", {"subscription": sub})