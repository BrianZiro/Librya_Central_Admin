from django.urls import path
from django.contrib.auth import views as auth_views
from . import views


class AuditedPasswordResetConfirmView(auth_views.PasswordResetConfirmView):
    def form_valid(self, form):
        response = super().form_valid(form)
        user = form.user
        from core.services.audit import audit
        audit(
            admin=user, action="admin.user.password_reset_completed",
            object_type="User", object_id=str(user.pk), success=True,
            request=self.request,
        )
        return response

urlpatterns = [
    path("login/", views.login_view, name="login"),
    path("logout/", auth_views.LogoutView.as_view(), name="logout"),
    path("password-reset/", auth_views.PasswordResetView.as_view(
        template_name="auth/password_reset.html", email_template_name="auth/password_reset_email.html",
        success_url="/password-reset/done/"), name="password_reset"),
    path("password-reset/done/", auth_views.PasswordResetDoneView.as_view(
        template_name="auth/password_reset_done.html"), name="password_reset_done"),
    path("reset/<uidb64>/<token>/", AuditedPasswordResetConfirmView.as_view(
        template_name="auth/password_reset_confirm.html",
        success_url="/reset/done/"), name="password_reset_confirm"),
    path("reset/done/", auth_views.PasswordResetCompleteView.as_view(
        template_name="auth/password_reset_complete.html"), name="password_reset_complete"),
    path("profile/", views.profile, name="profile"),
    path("profile/password/", views.password_change, name="password_change"),
]
