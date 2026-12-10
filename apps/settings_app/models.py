from django.db import models


class PlatformSettings(models.Model):
    platform_name = models.CharField(max_length=200, default="Librya Central Administration")
    default_tenant_domain = models.CharField(max_length=200, default="librya.co.ke")
    support_email = models.EmailField(blank=True)
    support_phone = models.CharField(max_length=40, blank=True)
    default_demo_duration_days = models.PositiveIntegerField(default=14)
    monitoring_interval_seconds = models.PositiveIntegerField(default=60)
    updated_at = models.DateTimeField(auto_now=True)

    @classmethod
    def load(cls):
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj