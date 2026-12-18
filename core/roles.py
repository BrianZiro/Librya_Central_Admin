"""Central Admin role definitions backed by Django Groups and permissions."""

from django.urls import reverse


ROLE_PLATFORM_ADMIN = "Platform Administrator"
ROLE_OPERATIONS = "Operations Manager"
ROLE_SUPPORT = "Support Agent"
ROLE_AUDITOR = "Read-only Auditor"

# Platform Administrator is the existing Django superuser identity, not a
# assignable group. Group permissions are synchronized by setup_central_roles.
MANAGED_ROLE_NAMES = (ROLE_OPERATIONS, ROLE_SUPPORT, ROLE_AUDITOR)
ROLE_PERMISSIONS = {
    ROLE_OPERATIONS: {
        "schools.manage_school_operations",
    },
    ROLE_SUPPORT: {
        "support.manage_support_cases",
        "schools.view_safe_school_information",
    },
    ROLE_AUDITOR: {
        "schools.view_operational_reports",
        "audit.view_operational_history",
    },
}

CENTRAL_ROLE_PERMISSIONS = frozenset().union(*ROLE_PERMISSIONS.values())


def has_any_central_role(user):
    return bool(
        user.is_authenticated and user.is_active
        and (user.is_superuser or any(user.has_perm(p) for p in CENTRAL_ROLE_PERMISSIONS))
    )


def can_access(user, *permissions):
    return bool(
        user.is_authenticated and user.is_active
        and (user.is_superuser or any(user.has_perm(p) for p in permissions))
    )


def role_home(user):
    if user.is_superuser or user.has_perm("schools.manage_school_operations"):
        return reverse("dashboard:home")
    if user.has_perm("support.manage_support_cases"):
        return reverse("support:list")
    if user.has_perm("schools.view_operational_reports"):
        return reverse("reports:index")
    if user.has_perm("schools.view_safe_school_information"):
        return reverse("schools:directory")
    return reverse("login")
