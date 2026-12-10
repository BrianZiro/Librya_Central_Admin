from django.urls import path
from . import views

app_name = "subscriptions"
urlpatterns = [
    path("plans/", views.plan_list, name="plans"),
    path("plans/new/", views.plan_create, name="plan_create"),
    path("plans/<uuid:pk>/edit/", views.plan_edit, name="plan_edit"),
    path("list/", views.subscription_list, name="list"),
    path("new/", views.subscription_create, name="create"),
    path("<uuid:pk>/", views.subscription_detail, name="detail"),
]