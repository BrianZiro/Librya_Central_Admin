from django.contrib import admin
from django.urls import path, include
from django.views.generic import RedirectView

urlpatterns = [
    path("admin/", admin.site.urls),
    path("", include("apps.accounts.urls")),
    path("dashboard/", include("apps.schools.urls_dashboard")),
    path("schools/", include("apps.schools.urls")),
    path("provisioning/", include("apps.provisioning.urls")),
    path("databases/", include("apps.databases.urls")),
    path("services/", include("apps.services.urls")),
    path("demo/", include("apps.demo.urls")),
    path("subscriptions/", include("apps.subscriptions.urls")),
    path("payments/", include("apps.payments.urls")),
    path("monitoring/", include("apps.monitoring.urls")),
    path("audit/", include("apps.audit.urls")),
    path("notifications/", include("apps.notifications.urls")),
    path("settings/", include("apps.settings_app.urls")),
    path("reports/", include("apps.reports.urls")),
    path("support/", include("apps.support.urls")),
]
