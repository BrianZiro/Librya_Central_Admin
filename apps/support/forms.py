from django import forms
from django.contrib.auth import get_user_model

from apps.schools.models import School
from .models import SupportCase, SupportNote


class SupportCaseForm(forms.ModelForm):
    class Meta:
        model = SupportCase
        fields = ["school", "title", "description", "category", "priority", "assigned_to"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["school"].queryset = School.objects.order_by("name")
        self.fields["assigned_to"].queryset = get_user_model().objects.filter(
            is_active=True, is_superuser=True,
        ).order_by("username")
        self.fields["assigned_to"].required = False


class SupportNoteForm(forms.ModelForm):
    class Meta:
        model = SupportNote
        fields = ["body"]
        widgets = {"body": forms.Textarea(attrs={"rows": 4})}


class SupportUpdateForm(forms.ModelForm):
    class Meta:
        model = SupportCase
        fields = ["status", "priority", "assigned_to", "resolution"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["assigned_to"].queryset = get_user_model().objects.filter(
            is_active=True, is_superuser=True,
        ).order_by("username")
