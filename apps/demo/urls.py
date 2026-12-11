from django.urls import path
from . import views

app_name = "demo"
urlpatterns = [
    path("", views.demo_index, name="index"),
    path("create/", views.demo_create, name="create"),
    path("<uuid:pk>/extend/", views.demo_extend, name="extend"),
    path("<uuid:pk>/suspend/", views.demo_suspend, name="suspend"),
    path("<uuid:pk>/reactivate/", views.demo_reactivate, name="reactivate"),
    path("<uuid:pk>/reset/", views.demo_reset, name="reset"),
]