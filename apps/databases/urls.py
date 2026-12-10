from django.urls import path
from . import views

app_name = "databases"
urlpatterns = [
    path("", views.database_list, name="list"),
    path("<uuid:pk>/", views.database_detail, name="detail"),
    path("<uuid:pk>/backup/", views.backup_create, name="backup"),
]