import uuid
from django.db import models
from django.core.validators import MinLengthValidator
from core.infrastructure.validators import validate_slug


class County(models.TextChoices):
    NAIROBI = "nairobi", "Nairobi"
    MOMBASA = "mombasa", "Mombasa"
    KISUMU = "kisumu", "Kisumu"
    NAKURU = "nakuru", "Nakuru"
    KIAMBU = "kiambu", "Kiambu"
    MACHAKOS = "machakos", "Machakos"
    UASIN_GISHU = "uasin_gishu", "Uasin Gishu"
    OTHER = "other", "Other"


class SchoolCategory(models.TextChoices):
    PRIMARY = "primary", "Primary"
    SECONDARY = "secondary", "Secondary"
    TERTIARY = "tertiary", "Tertiary"
    VOCATIONAL = "vocational", "Vocational"
    OTHER = "other", "Other"


class TenantStatus(models.TextChoices):
    PENDING = "pending", "Pending Provisioning"
    PROVISIONING = "provisioning", "Provisioning"
    ACTIVE = "active", "Active"
    SUSPENDED = "suspended", "Suspended"
    FAILED = "failed", "Provisioning Failed"
    ARCHIVED = "archived", "Archived"


class School(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=200)
    slug = models.SlugField(max_length=64, unique=True, validators=[validate_slug])
    email = models.EmailField(unique=True)
    phone = models.CharField(max_length=30, blank=True)
    physical_address = models.TextField(blank=True)
    county = models.CharField(max_length=32, choices=County.choices, default=County.NAIROBI)
    category = models.CharField(
        max_length=32, choices=SchoolCategory.choices, default=SchoolCategory.PRIMARY
    )
    subdomain = models.CharField(max_length=100, unique=True, blank=True)
    registration_date = models.DateField(null=True, blank=True)

    tenant_status = models.CharField(
        max_length=20, choices=TenantStatus.choices, default=TenantStatus.PENDING
    )
    is_demo = models.BooleanField(default=False)

    db_name = models.CharField(max_length=100, blank=True)
    db_user = models.CharField(max_length=100, blank=True)
    db_password_enc = models.CharField(max_length=255, blank=True)  # encrypted at rest
    app_port = models.PositiveIntegerField(null=True, blank=True)
    service_name = models.CharField(max_length=100, blank=True)
    env_path = models.CharField(max_length=255, blank=True)
    media_path = models.CharField(max_length=255, blank=True)
    application_version = models.CharField(max_length=50, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["tenant_status"]),
            models.Index(fields=["county"]),
        ]

    def __str__(self):
        return self.name

    @property
    def expected_subdomain(self):
        return f"{self.slug}.librya.co.ke"