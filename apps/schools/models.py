import uuid
from django.core.validators import MinLengthValidator, MinValueValidator, MaxValueValidator
from django.db import models
from core.crypto import encrypt, decrypt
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


class BackupFrequency(models.TextChoices):
    INHERIT = "inherit", "Use platform default"
    DAILY = "daily", "Daily"
    WEEKLY = "weekly", "Weekly"
    DISABLED = "disabled", "Disabled"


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
    demo_expires_at = models.DateTimeField(null=True, blank=True)  # Problem 8
    backup_frequency = models.CharField(
        max_length=12, choices=BackupFrequency.choices,
        default=BackupFrequency.INHERIT,
    )
    backup_retention_days = models.PositiveIntegerField(
        null=True, blank=True, validators=[MinValueValidator(1), MaxValueValidator(3650)],
    )

    # Tenant infra
    db_name = models.CharField(max_length=100, blank=True)
    db_user = models.CharField(max_length=100, blank=True)
    # Stored as ciphertext; access via .db_password property only.
    db_password_enc = models.TextField(blank=True)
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
            models.Index(fields=["is_demo"]),
            models.Index(fields=["county"]),
        ]
        permissions = [
            ("manage_school_operations", "Can manage tenant operations and infrastructure"),
            ("view_safe_school_information", "Can view non-sensitive school information"),
            ("view_operational_reports", "Can view operational reports"),
        ]
        constraints = [
            models.CheckConstraint(
                check=models.Q(db_name="") | ~models.Q(db_name="librya_db"),
                name="school_not_pilot_db",
            ),
            models.UniqueConstraint(
                fields=["app_port"],
                condition=models.Q(app_port__isnull=False),
                name="school_unique_app_port",
            ),
            models.CheckConstraint(
                check=(models.Q(app_port__isnull=True) |
                       models.Q(app_port__gte=8020, app_port__lte=8199)),
                name="school_tenant_port_range",
            ),
        ]

    def __str__(self):
        return self.name

    @property
    def expected_subdomain(self):
        return f"{self.slug}.librya.co.ke"

    # --- Credential helpers (Problem 3) ---

    @property
    def db_password(self) -> str:
        return decrypt(self.db_password_enc) if self.db_password_enc else ""

    @db_password.setter
    def db_password(self, value: str) -> None:
        self.db_password_enc = encrypt(value) if value else ""

    def clear_db_password(self) -> None:
        self.db_password_enc = ""
        self.save(update_fields=["db_password_enc", "updated_at"])

    @property
    def is_expired_demo(self) -> bool:
        from django.utils import timezone
        if not self.is_demo or not self.demo_expires_at:
            return False
        return self.demo_expires_at <= timezone.now()
