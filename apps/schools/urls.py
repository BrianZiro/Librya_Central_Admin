from django.urls import path
from . import views

app_name = "schools"
urlpatterns = [
    path("directory/", views.school_directory, name="directory"),
    path("", views.school_list, name="list"),
    path("create/", views.school_create, name="create"),
    path("<uuid:pk>/", views.school_detail, name="detail"),
    path("<uuid:pk>/edit/", views.school_update, name="edit"),
    path("<uuid:pk>/suspend/", views.school_suspend, name="suspend"),
    path("<uuid:pk>/reactivate/", views.school_reactivate, name="reactivate"),
    path("<uuid:pk>/archive/", views.school_archive, name="archive"),
]
