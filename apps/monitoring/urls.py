from django.urls import path
from . import views
app_name = "monitoring"
urlpatterns = [
    path("", views.monitoring_index, name="index"),
    path("tenant/<uuid:pk>/refresh/", views.tenant_monitoring_refresh, name="tenant_refresh"),
]
