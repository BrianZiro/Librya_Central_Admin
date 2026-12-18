from django.urls import path
from . import views

app_name = "databases"
urlpatterns = [
    path("", views.database_list, name="list"),
    path("<uuid:pk>/", views.database_detail, name="detail"),
    path("<uuid:pk>/size/", views.database_refresh_size, name="refresh_size"),
    path("<uuid:pk>/backup/", views.backup_create, name="backup"),
    path("<uuid:pk>/backup/<uuid:backup_pk>/retry/", views.backup_retry, name="backup_retry"),
    path("<uuid:pk>/backup/<uuid:backup_pk>/restore/", views.backup_restore, name="restore"),
]
