from django import forms
from django.contrib import messages
from django.core.paginator import Paginator
from django.shortcuts import render, redirect
from apps.audit.services import record_audit
from .models import Payment


class PaymentForm(forms.ModelForm):
    class Meta:
        model = Payment
        fields = ["school", "amount", "currency", "method", "reference",
                  "payment_date", "status", "notes"]
        widgets = {"payment_date": forms.DateInput(attrs={"type": "date"})}


def payment_list(request):
    qs = Payment.objects.select_related("school", "recorded_by").order_by("-created_at")
    status = request.GET.get("status", "").strip()
    school = request.GET.get("school", "").strip()
    if status:
        qs = qs.filter(status=status)
    if school:
        qs = qs.filter(school_id=school)
    paginator = Paginator(qs, 25)
    return render(request, "payments/list.html", {
        "page": paginator.get_page(request.GET.get("page")),
        "status": status, "school": school,
        "statuses": Payment.Status.choices,
    })


def payment_create(request):
    if request.method == "POST":
        form = PaymentForm(request.POST)
        if form.is_valid():
            p = form.save(commit=False)
            p.recorded_by = request.user
            p.save()
            record_audit(admin=request.user, action="payment.create",
                         object_type="Payment", object_id=str(p.pk),
                         success=True,
                         details={"amount": str(p.amount), "school": p.school.name})
            messages.success(request, "Payment recorded.")
            return redirect("payments:list")
    else:
        form = PaymentForm()
    return render(request, "payments/form.html", {"form": form})


def payment_receipt(request, pk):
    from django.shortcuts import get_object_or_404
    payment = get_object_or_404(Payment.objects.select_related("school"), pk=pk)
    return render(request, "payments/receipt.html", {"payment": payment})