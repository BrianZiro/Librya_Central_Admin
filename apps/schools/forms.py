from django import forms
from .models import School


class SchoolCreateForm(forms.ModelForm):
    initial_admin_full_name = forms.CharField(max_length=200)
    initial_admin_email = forms.EmailField()
    initial_admin_password = forms.CharField(
        widget=forms.PasswordInput, min_length=12, strip=False
    )

    class Meta:
        model = School
        fields = [
            "name", "slug", "email", "phone", "physical_address",
            "county", "category", "registration_date", "is_demo",
        ]

    def clean_slug(self):
        slug = self.cleaned_data["slug"].lower()
        if School.objects.filter(slug=slug).exists():
            raise forms.ValidationError("This slug is already in use.")
        return slug


class SchoolUpdateForm(forms.ModelForm):
    class Meta:
        model = School
        fields = [
            "name", "email", "phone", "physical_address",
            "county", "category", "registration_date",
        ]

    def clean_email(self):
        email = self.cleaned_data["email"]
        qs = School.objects.filter(email=email)
        if self.instance.pk:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise forms.ValidationError("Email already used by another school.")
        return email