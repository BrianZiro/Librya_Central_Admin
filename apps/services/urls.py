from django.urls import path
from . import views

app_name = "services"
urlpatterns = [
    path("", views.service_list, name="list"),
    path("<uuid:pk>/", views.service_detail, name="detail"),
    path("<uuid:pk>/<str:action>/", views.service_action, name="action"),
    path("<uuid:pk>/health/", views.service_health, name="health"),
]