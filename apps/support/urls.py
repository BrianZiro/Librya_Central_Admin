from django.urls import path
from . import views

app_name = "support"
urlpatterns = [
    path("", views.case_list, name="list"),
    path("create/", views.case_create, name="create"),
    path("<uuid:pk>/", views.case_detail, name="detail"),
]
