from django.urls import path
from . import views

app_name = "demo"
urlpatterns = [
    path("", views.demo_index, name="index"),
    path("create/", views.demo_create, name="create"),
    path("<uuid:pk>/reset/", views.demo_reset, name="reset"),
]