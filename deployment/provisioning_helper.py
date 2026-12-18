"""
Librya privileged provisioning helper.

- Listens on a Unix domain socket.
- Enforces a strict operation allowlist.
- Never uses shell=True.
- Never interpolates untrusted input into shell strings.
- Refuses to touch the pilot database or any ACTIVE tenant's live DB
  outside the explicitly-approved restore cutover sequence.

Run as root behind the restricted Unix socket. Database commands explicitly
drop to `postgres`; filesystem and systemd operations require root privileges.
"""

import json
import hashlib
import os
import re
import secrets
import socket
import subprocess
import threading
import time
import uuid

SOCKET_PATH = os.environ.get("PROVISIONER_SOCKET", "/run/librya-provisioner/socket")
SHARED_TOKEN = os.environ.get("PROVISIONER_SHARED_TOKEN", "")

SLUG_RE = re.compile(r"^[a-z][a-z0-9\-]{1,62}$")
RESERVED_SLUGS = {"admin", "www", "api", "mail", "smtp", "ftp", "pilot"}
DB_RE = re.compile(r"^librya_[a-z0-9_]{1,50}_db$")
USER_RE = re.compile(r"^librya_[a-z0-9_]{1,50}_user$")
SERVICE_RE = re.compile(r"^librya-[a-z0-9\-]{1,62}$")
RESTORE_DB_RE = re.compile(r"^librya_[a-z0-9_]{1,50}_db_restore_\d{8}_\d{6}_[a-f0-9]{8}$")
DOMAIN_RE = re.compile(
    r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
    r"(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+$"
)

PORT_MIN, PORT_MAX = 8020, 8199
TENANT_BASE = "/var/lib/librya/tenants"
ENV_BASE = "/etc/librya/tenants"
NGINX_AVAIL = "/etc/nginx/sites-available"
NGINX_EN = "/etc/nginx/sites-enabled"
CODEBASE = "/var/www/Librya_Library_Management_System"
BACKUP_DIR = "/var/backups/librya"
PILOT_DB = "librya_db"
PILOT_USER = "librya_user"

TENANT_SETTINGS_MODULE_DEFAULT = "librya.settings"
TENANT_WSGI_APP_DEFAULT = "librya.wsgi:application"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def run(cmd, *, timeout=120, env=None, user=None, cwd=None, input_text=None):
    """Run a fixed-argument command. Never uses shell=True."""
    if user is not None:
        # Use sudo -u <user> with a pre-approved binary.
        cmd = ["sudo", "-n", "-u", user] + cmd
    return subprocess.run(
        cmd, shell=False, timeout=timeout, capture_output=True, text=True,
        env=env, cwd=cwd, input=input_text,
    )


def psql_owner(args, *, timeout=120, env=None, input_text=None):
    return run(args, timeout=timeout, env=env, user="postgres", input_text=input_text)


def _check(cond, msg):
    if not cond:
        raise ValueError(msg)


def _assert_slug(slug):
    _check(isinstance(slug, str) and SLUG_RE.fullmatch(slug), "bad slug")
    _check(slug not in RESERVED_SLUGS, "reserved tenant slug")


def _tenant_db_names(slug):
    _assert_slug(slug)
    component = slug.replace("-", "_")
    if len(component) > 50:
        component = f"{component[:41]}_{hashlib.sha256(slug.encode()).hexdigest()[:8]}"
    return f"librya_{component}_db", f"librya_{component}_user"


def _assert_tenant_db(db):
    _check(DB_RE.match(db), "bad db name")
    _check(db != PILOT_DB, "refusing to touch pilot database")


def _assert_tenant_db_for_slug(db, slug):
    _assert_slug(slug)
    _assert_tenant_db(db)
    expected = _tenant_db_names(slug)[0]
    _check(db == expected, "database name does not match tenant slug")


def _verify_registered_tenant_db(db, slug):
    _assert_tenant_db_for_slug(db, slug)
    expected_user = _tenant_db_names(slug)[1]
    expected_marker = f"librya-tenant:{slug}"
    query = (
        "SELECT r.rolname || '|' || COALESCE(shobj_description(d.oid, 'pg_database'), '') "
        "FROM pg_database d JOIN pg_roles r ON r.oid=d.datdba "
        f"WHERE d.datname='{db}'"
    )
    result = psql_owner(["psql", "-tAc", query], timeout=15)
    _check(result.returncode == 0, "tenant database verification query failed")
    _check(result.stdout.strip() == f"{expected_user}|{expected_marker}",
           "tenant database owner or identity marker does not match")


def _assert_tenant_user(u):
    _check(USER_RE.match(u), "bad user name")
    _check(u != PILOT_USER, "refusing to touch pilot user")


def _assert_tenant_domain(domain, slug):
    _check(isinstance(domain, str) and DOMAIN_RE.fullmatch(domain), "bad domain")
    _check(domain.split(".", 1)[0] == slug, "domain does not match tenant slug")


def _scrub_secrets(text, secrets_list):
    for s in secrets_list:
        if s:
            text = text.replace(s, "***REDACTED***")
    return text


def _atomic_write(path, content, mode=0o640):
    tmp = f"{path}.tmp.{os.getpid()}"
    with open(tmp, "w") as fh:
        fh.write(content)
    os.chmod(tmp, mode)
    os.replace(tmp, path)


_MANAGED_MARKER = "# Managed by Librya Provisioning Helper"


def _managed_write(path, content, mode):
    if os.path.exists(path):
        with open(path) as existing_file:
            existing = existing_file.read()
        if existing == content:
            return
        if not existing.startswith(_MANAGED_MARKER):
            raise ValueError("Refusing to overwrite an unrecognized existing resource.")
        raise ValueError("Managed resource differs; manual reconciliation is required.")
    _atomic_write(path, content, mode=mode)


def _read_env_file(path):
    values = {}
    with open(path) as env_file:
        for line in env_file:
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                key, _, value = line.partition("=")
                values[key] = value
    return values


# ---------------------------------------------------------------------------
# Operations
# ---------------------------------------------------------------------------

def op_ping(_):
    return {"pong": True}


def op_allocate_port(params):
    _check(params.get("min_port") == PORT_MIN, "min_port mismatch")
    _check(params.get("max_port") == PORT_MAX, "max_port mismatch")
    _assert_slug(params["slug"])
    reserved = params.get("used_ports", [])
    _check(isinstance(reserved, list) and all(
        isinstance(port, int) and PORT_MIN <= port <= PORT_MAX for port in reserved
    ), "bad reserved port list")
    out = run(["ss", "-ltn"])
    used = set(reserved)
    for line in out.stdout.splitlines():
        parts = line.split()
        if len(parts) >= 4 and ":" in parts[3]:
            try:
                used.add(int(parts[3].rsplit(":", 1)[1]))
            except ValueError:
                pass
    for p in range(PORT_MIN, PORT_MAX + 1):
        if p not in used:
            return {"port": p}
    raise RuntimeError("No free port in range.")


def op_create_tenant_database(params):
    db = params["db_name"]
    slug = params["slug"]
    _assert_tenant_db_for_slug(db, slug)
    expected_user = db[:-3] + "_user"
    marker = f"librya-tenant:{slug}"
    query = (
        "SELECT r.rolname || '|' || COALESCE(shobj_description(d.oid, 'pg_database'), '') "
        "FROM pg_database d "
        "JOIN pg_roles r ON r.oid=d.datdba "
        f"WHERE d.datname='{db}'"
    )
    res = psql_owner(["psql", "-tAc", query])
    _check(res.returncode == 0, res.stderr)
    if res.stdout.strip():
        try:
            owner, existing_marker = res.stdout.strip().split("|", 1)
        except ValueError as exc:
            raise ValueError("Existing tenant database could not be identified safely.") from exc
        _check(owner in {"postgres", expected_user} and existing_marker == marker,
               "existing tenant database conflicts with this school's allocation")
        return {"created": False, "db_name": db, "verified": True}
    res = psql_owner(["createdb", db])
    if res.returncode != 0:
        # A concurrent request may have created the same database. Accept it
        # only after checking that it is owned by an expected role.
        verify = psql_owner(["psql", "-tAc", query])
        _check(verify.returncode == 0 and verify.stdout.strip() == f"postgres|{marker}",
               "tenant database creation failed or conflicted")
        return {"created": False, "db_name": db, "verified": True}
    marked = psql_owner([
        "psql", "-v", "ON_ERROR_STOP=1", "-c",
        f"COMMENT ON DATABASE {db} IS '{marker}'",
    ])
    _check(marked.returncode == 0, marked.stderr)
    verify = psql_owner(["psql", "-tAc", query])
    _check(verify.returncode == 0 and verify.stdout.strip() == f"postgres|{marker}",
           "created tenant database could not be verified")
    return {"created": True, "db_name": db, "verified": True}


def op_create_tenant_role(params):
    db = params["db_name"]
    user = params["db_user"]
    slug = params["slug"]
    pw = params["password"]
    _assert_tenant_db_for_slug(db, slug)
    _assert_tenant_user(user)
    _check(user == _tenant_db_names(slug)[1],
           "database user does not match tenant slug")
    _check(isinstance(pw, str) and len(pw) >= 16, "password too short")
    db_check = psql_owner([
        "psql", "-tAc",
        "SELECT r.rolname || '|' || COALESCE(shobj_description(d.oid, 'pg_database'), '') "
        "FROM pg_database d JOIN pg_roles r ON r.oid=d.datdba "
        f"WHERE d.datname='{db}'",
    ])
    _check(db_check.returncode == 0 and db_check.stdout.strip() in {
        f"postgres|librya-tenant:{slug}",
        f"{user}|librya-tenant:{slug}",
    }, "tenant database identity does not match the requested school")

    # Role names are restricted to an identifier-safe alphabet above. Pass
    # the password as a psql value and quote it as a SQL literal; never splice
    # an administrator-supplied password into SQL source.
    marker = f"librya-tenant:{slug}"
    exists = psql_owner([
        "psql", "-tAc",
        "SELECT rolsuper::text||'|'||rolcreatedb::text||'|'||rolcreaterole::text "
        "||'|'||(SELECT count(*) FROM pg_auth_members m "
        "WHERE m.member=pg_roles.oid)::text "
        "||'|'||COALESCE(shobj_description(oid, 'pg_authid'), '') "
        f"FROM pg_roles WHERE rolname='{user}'",
    ])
    _check(exists.returncode == 0, exists.stderr)
    if exists.stdout.strip():
        _check(exists.stdout.strip() == f"false|false|false|0|{marker}",
               "existing tenant role has elevated PostgreSQL privileges")
    quote_tag = "librya_pw_" + secrets.token_hex(16)
    while f"${quote_tag}$" in pw:
        quote_tag = "librya_pw_" + secrets.token_hex(16)
    quoted_password = f"${quote_tag}${pw}${quote_tag}$"
    role_sql = (
        f"ALTER ROLE {user} WITH PASSWORD {quoted_password};"
        if exists.stdout.strip()
        else f"CREATE ROLE {user} LOGIN PASSWORD {quoted_password};"
    )
    res = psql_owner(
        ["psql", "-v", "ON_ERROR_STOP=1"], input_text=role_sql,
    )
    _check(res.returncode == 0, _scrub_secrets(res.stderr, [pw]))
    marked = psql_owner([
        "psql", "-v", "ON_ERROR_STOP=1", "-c",
        f"COMMENT ON ROLE {user} IS '{marker}'",
    ])
    _check(marked.returncode == 0, marked.stderr)

    # Tenant owns its own DB; the central role must NOT.
    for stmt in [
        f"GRANT ALL PRIVILEGES ON DATABASE {db} TO {user};",
        f"REVOKE ALL PRIVILEGES ON DATABASE {db} FROM PUBLIC;",
        f"GRANT CONNECT, TEMP ON DATABASE {db} TO {user};",
        f"ALTER DATABASE {db} OWNER TO {user};",
    ]:
        res = psql_owner(["psql", "-v", "ON_ERROR_STOP=1", "-c", stmt])
        _check(res.returncode == 0, res.stderr)
    schema_res = psql_owner([
        "psql", "-d", db, "-v", "ON_ERROR_STOP=1", "-c",
        f"REVOKE ALL ON SCHEMA public FROM PUBLIC; "
        f"GRANT ALL ON SCHEMA public TO {user};",
    ])
    _check(schema_res.returncode == 0, schema_res.stderr)
    verify = psql_owner([
        "psql", "-tAc",
        "SELECT r.rolname || '|' || COALESCE(shobj_description(d.oid, 'pg_database'), '') "
        "FROM pg_database d "
        "JOIN pg_roles r ON r.oid=d.datdba "
        f"WHERE d.datname='{db}'",
    ])
    _check(verify.returncode == 0 and
           verify.stdout.strip() == f"{user}|librya-tenant:{slug}",
           "tenant database ownership verification failed")
    return {"ok": True, "verified": True, "db_name": db, "db_user": user}


def op_write_tenant_env(params):
    slug = params["slug"]
    _assert_slug(slug)
    path = params["env_path"]
    expected_path = os.path.join(ENV_BASE, f"{slug}.env")
    _check(path == expected_path, "env path does not match tenant")

    settings_module = params.get("settings_module", TENANT_SETTINGS_MODULE_DEFAULT)
    wsgi_app = params.get("wsgi_app", TENANT_WSGI_APP_DEFAULT)
    _check(settings_module == TENANT_SETTINGS_MODULE_DEFAULT, "unexpected settings module")
    _check(wsgi_app == TENANT_WSGI_APP_DEFAULT, "unexpected WSGI application")
    version = params.get("env_contract_version", "2")
    domain = params["domain"]
    _assert_tenant_domain(domain, slug)
    db_name = params["db_name"]
    db_user = params["db_user"]
    db_password = params["db_password"]
    _assert_tenant_db_for_slug(db_name, slug)
    _assert_tenant_user(db_user)
    _check(db_user == _tenant_db_names(slug)[1],
           "database user does not match tenant slug")
    _check(isinstance(db_password, str) and len(db_password) >= 16,
           "tenant database password is invalid")
    port = int(params["port"])
    _check(PORT_MIN <= port <= PORT_MAX, "bad port")
    media_dir = os.path.join(TENANT_BASE, slug, "media")
    _check(params["media_dir"] == media_dir, "media path does not match tenant")

    secret = secrets.token_hex(48)
    if os.path.exists(path):
        existing = _read_env_file(path)
        with open(path) as existing_file:
            marker = existing_file.readline().strip()
        _check(marker == _MANAGED_MARKER,
               "refusing to overwrite an unrecognized tenant environment")
        expected = {
            "DB_NAME": db_name, "DB_USER": db_user, "DB_PASSWORD": db_password,
            "ALLOWED_HOSTS": f"{domain},127.0.0.1,localhost",
            "CSRF_TRUSTED_ORIGINS": f"https://{domain}",
            "MEDIA_ROOT": media_dir, "LIBRYA_PORT": str(port),
        }
        _check(all(existing.get(key) == value for key, value in expected.items()),
               "existing tenant environment conflicts with requested configuration")
        secret = existing.get("SECRET_KEY", "")
        _check(bool(secret), "existing tenant environment has no secret key")

    content = (
        f"{_MANAGED_MARKER}\n"
        f"# env_contract_version={version}\n"
        f"SECRET_KEY={secret}\n"
        f"DEBUG=False\n"
        f"ALLOWED_HOSTS={domain},127.0.0.1,localhost\n"
        f"CSRF_TRUSTED_ORIGINS=https://{domain}\n"
        f"DB_NAME={db_name}\n"
        f"DB_USER={db_user}\n"
        f"DB_PASSWORD={db_password}\n"
        f"DB_HOST=127.0.0.1\n"
        f"DB_PORT=5432\n"
        f"MEDIA_ROOT={media_dir}\n"
        f"# Tenant runtime (not read by settings module):\n"
        f"LIBRYA_SETTINGS_MODULE={settings_module}\n"
        f"LIBRYA_WSGI_APP={wsgi_app}\n"
        f"LIBRYA_PORT={port}\n"
    )

    os.makedirs(os.path.dirname(path), exist_ok=True)
    _managed_write(path, content, mode=0o600)
    return {"path": path, "env_contract_version": version}


def op_create_tenant_directory(params):
    path = params["path"]
    match = re.fullmatch(
        re.escape(TENANT_BASE) + r"/([a-z][a-z0-9-]{1,62})/media", path,
    )
    _check(bool(match), "directory path does not match tenant media layout")
    _check(os.path.realpath(path) == os.path.normpath(path),
           "tenant media path resolves outside its configured location")
    os.makedirs(path, exist_ok=True)
    subprocess.run(
        ["/bin/chown", "-R", "www-data:www-data", path],
        shell=False, timeout=30, check=True,
    )
    return {"path": path}


def op_write_tenant_service(params):
    slug = params["slug"]; _assert_slug(slug)
    svc = params["service_name"]; _check(SERVICE_RE.fullmatch(svc), "bad service name")

    settings_module = params.get("settings_module", TENANT_SETTINGS_MODULE_DEFAULT)
    wsgi_app = params.get("wsgi_app", TENANT_WSGI_APP_DEFAULT)
    _check(svc == f"librya-{slug}", "service name does not match tenant slug")
    _check(settings_module == TENANT_SETTINGS_MODULE_DEFAULT, "unexpected settings module")
    _check(wsgi_app == TENANT_WSGI_APP_DEFAULT, "unexpected WSGI application")
    port = int(params["port"])
    _check(PORT_MIN <= port <= PORT_MAX, "bad port")
    env_path = os.path.join(ENV_BASE, f"{slug}.env")
    _check(params["env_path"] == env_path, "environment path does not match tenant")
    _check(params["workdir"] == CODEBASE, "tenant codebase path is not approved")
    _check(params["python_bin"] == f"{CODEBASE}/venv/bin/python",
           "tenant Python path is not approved")

    content = f"""{_MANAGED_MARKER}
[Unit]
Description=Librya tenant {slug}
After=network.target postgresql.service

[Service]
User=www-data
Group=www-data
WorkingDirectory={CODEBASE}
EnvironmentFile={env_path}
Environment=DJANGO_SETTINGS_MODULE={settings_module}
ExecStart={CODEBASE}/venv/bin/python -m gunicorn {wsgi_app} --bind 127.0.0.1:{port} --workers 2 --timeout 60
Restart=always
NoNewPrivileges=true
PrivateTmp=true

[Install]
WantedBy=multi-user.target
"""
    svc_path = f"/etc/systemd/system/{svc}.service"
    _managed_write(svc_path, content, mode=0o644)
    result = run(["/usr/bin/systemctl", "daemon-reload"])
    _check(result.returncode == 0, "systemd daemon-reload failed")
    result = run(["/usr/bin/systemctl", "enable", svc])
    _check(result.returncode == 0, "tenant service could not be enabled")
    return {"service": svc}


def op_write_nginx_site(params):
    slug = params["slug"]; _assert_slug(slug)
    domain = params["domain"]; _assert_tenant_domain(domain, slug)
    svc = params["service_name"]; _check(SERVICE_RE.match(svc), "bad service name")
    port = int(params["port"]); _check(PORT_MIN <= port <= PORT_MAX, "bad port")

    conf = f"""{_MANAGED_MARKER}
server {{
  listen 80;
  server_name {domain};
  location / {{
    proxy_set_header Host $host;
    proxy_set_header X-Real-IP $remote_addr;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Proto $scheme;
    proxy_pass http://127.0.0.1:{port};
  }}
}}
"""
    avail = f"{NGINX_AVAIL}/librya-{slug}.conf"
    _managed_write(avail, conf, mode=0o644)
    enabled = f"{NGINX_EN}/librya-{slug}.conf"
    if os.path.lexists(enabled):
        _check(os.path.islink(enabled), "tenant Nginx enable path is not a symlink")
        _check(os.path.realpath(enabled) == os.path.realpath(avail),
               "tenant Nginx enable path points to another resource")
    else:
        os.symlink(avail, enabled)
    return {"site": avail}


def op_nginx_test(_):
    res = run(["/usr/sbin/nginx", "-t"])
    _check(res.returncode == 0, res.stderr[-500:])
    return {"ok": True}


def op_nginx_reload(_):
    res = run(["/usr/bin/systemctl", "reload", "nginx"])
    _check(res.returncode == 0, res.stderr)
    return {"ok": True}


def op_systemctl_tenant_action(params):
    svc = params["service_name"]; _check(SERVICE_RE.match(svc), "bad service name")
    action = params["action"]
    _check(action in {"start", "stop", "restart", "status"}, "bad action")
    action_result = None
    if action != "status":
        action_result = run(["/usr/bin/systemctl", action, svc])
    status_result = run(["/usr/bin/systemctl", "is-active", svc])
    state = status_result.stdout.strip() or "unknown"
    expected = "inactive" if action == "stop" else "active"
    state_verified = state == expected and (
        status_result.returncode == 0 or
        (action == "stop" and status_result.returncode == 3)
    )
    ok = (
        action_result.returncode == 0 and state_verified
        if action != "status"
        else status_result.returncode == 0 and state == "active"
    )
    output = (status_result.stdout + status_result.stderr)
    if action_result is not None:
        output = (action_result.stdout + action_result.stderr + output)
    return {"ok": ok, "active": state == "active", "state": state,
            "output": output[-500:]}


def _load_tenant_env(slug):
    env_path = f"{ENV_BASE}/{slug}.env"
    _check(os.path.isfile(env_path), "tenant env file missing")
    env = {**os.environ}
    with open(env_path) as fh:
        for line in fh:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, _, v = line.partition("=")
            env[k] = v
    return env


def op_tenant_migrate(params):
    slug = params["slug"]; _assert_slug(slug)
    settings_module = params.get("settings_module", TENANT_SETTINGS_MODULE_DEFAULT)

    env = _load_tenant_env(slug)
    env["DJANGO_SETTINGS_MODULE"] = settings_module

    res = run(
        [f"{CODEBASE}/venv/bin/python", "manage.py", "migrate", "--noinput"],
        timeout=900, env=env, user="www-data", cwd=CODEBASE,
    )
    _check(res.returncode == 0, (res.stderr or "")[-800:])
    return {"ok": True}


def op_tenant_create_superuser(params):
    slug = params["slug"]; _assert_slug(slug)
    settings_module = params.get("settings_module", TENANT_SETTINGS_MODULE_DEFAULT)
    email = params["email"]
    password = params["password"]
    full_name = params.get("full_name", "")

    env = _load_tenant_env(slug)
    env["DJANGO_SETTINGS_MODULE"] = settings_module
    env["LIBRYA_INITIAL_ADMIN_PASSWORD"] = password

    script = (
        "import os; "
        "from django.contrib.auth import get_user_model; "
        "U = get_user_model(); "
        f"u = U.objects.filter(email={email!r}).first(); "
        "pw = os.environ.pop('LIBRYA_INITIAL_ADMIN_PASSWORD'); "
        f"u = (u if u is not None else U.objects.create_superuser(username={email!r}, "
        f"email={email!r}, password=pw)); "
        "assert u.is_superuser, 'existing account is not a superuser'; "
        f"u.first_name = {full_name!r}; "
        "u.save(); "
        "u.refresh_from_db(); "
        "assert u.is_superuser, 'superuser verification failed'"
    )
    res = run(
        [f"{CODEBASE}/venv/bin/python", "manage.py", "shell", "-c", script],
        timeout=120, env=env, user="www-data", cwd=CODEBASE,
    )
    _check(res.returncode == 0, _scrub_secrets((res.stderr or "")[-500:], [password]))
    return {"ok": True, "verified": True, "email": email}


def op_tenant_health_check(params):
    port = int(params["port"]); _check(PORT_MIN <= port <= PORT_MAX, "bad port")
    res = run(
        ["/usr/bin/curl", "-s", "-o", "/dev/null", "-w", "%{http_code}",
         "-m", "10", f"http://127.0.0.1:{port}/"],
        timeout=15,
    )
    healthy = res.returncode == 0 and res.stdout.strip() in {"200", "301", "302"}
    return {"healthy": healthy, "detail": res.stdout.strip()}


def op_tenant_hostname_check(params):
    slug = params["slug"]
    _assert_slug(slug)
    domain = params["domain"]
    _assert_tenant_domain(domain, slug)
    port = int(params["port"])
    _check(PORT_MIN <= port <= PORT_MAX, "bad port")

    available = f"{NGINX_AVAIL}/librya-{slug}.conf"
    enabled = f"{NGINX_EN}/librya-{slug}.conf"
    _check(os.path.islink(enabled), "tenant hostname is not enabled")
    _check(os.path.realpath(enabled) == os.path.realpath(available),
           "tenant hostname points to an unexpected configuration")
    _check(os.path.isfile(available), "tenant hostname configuration is missing")
    with open(available) as config_file:
        config = config_file.read()
    _check(f"server_name {domain};" in config,
           "tenant hostname configuration does not match")
    _check(f"proxy_pass http://127.0.0.1:{port};" in config,
           "tenant hostname points to an unexpected service port")
    return {"configured": True}


def op_tenant_db_size(params):
    db = params["db_name"]; _verify_registered_tenant_db(db, params["slug"])
    res = psql_owner([
        "psql", "-tAc", f"SELECT pg_database_size('{db}')",
    ])
    _check(res.returncode == 0, res.stderr)
    raw = res.stdout.strip()
    _check(raw.isdigit(), "unexpected pg_database_size output")
    return {"size_mb": round(int(raw) / (1024 * 1024), 2)}


def op_tenant_db_connectivity(params):
    db = params["db_name"]; _verify_registered_tenant_db(db, params["slug"])
    user = params["db_user"]; _assert_tenant_user(user)
    _check(user == _tenant_db_names(params["slug"])[1],
           "database user does not match tenant slug")
    password = params["db_password"]
    _check(isinstance(password, str) and len(password) >= 16,
           "tenant database password is invalid")
    env = os.environ.copy()
    env["PGPASSWORD"] = password
    res = run([
        "/usr/bin/psql", "-h", "127.0.0.1", "-U", user,
        "-d", db, "-tAc", "SELECT 1",
    ], timeout=5, env=env)
    return {"connected": res.returncode == 0 and res.stdout.strip() == "1"}


def op_tenant_db_backup(params):
    db = params["db_name"]
    slug = params["slug"]
    backup_id = str(uuid.UUID(params["backup_id"]))
    _verify_registered_tenant_db(db, slug)
    directory, path, manifest_path = _backup_paths(slug, backup_id, create=True)
    if os.path.lexists(path) and os.path.lexists(manifest_path):
        existing = _verify_backup_artifact(params)
        return existing
    _check(not os.path.lexists(path) and not os.path.lexists(manifest_path),
           "incomplete backup artifact requires operator review")
    temporary_path = path + ".partial"
    try:
        res = psql_owner(["pg_dump", "-Fc", "-f", temporary_path, db], timeout=900)
        _check(res.returncode == 0, (res.stderr or "")[-800:])
        _check(os.path.isfile(temporary_path) and not os.path.islink(temporary_path)
               and os.path.getsize(temporary_path) > 0,
               "backup file not created or empty")
        verified = psql_owner(["pg_restore", "--list", temporary_path], timeout=60)
        _check(verified.returncode == 0 and bool(verified.stdout.strip()),
               "backup integrity verification failed")
        size = os.path.getsize(temporary_path)
        checksum = _file_sha256(temporary_path)
        os.chmod(temporary_path, 0o600)
        os.replace(temporary_path, path)
        manifest = {
            "backup_id": backup_id, "slug": slug, "db_name": db,
            "file_size_bytes": size, "sha256": checksum,
            "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        }
        _atomic_write(manifest_path, json.dumps(manifest, sort_keys=True), mode=0o600)
        return {"backup_id": backup_id, "file_size_bytes": size,
                "sha256": checksum, "verified": True,
                "database": db, "slug": slug}
    finally:
        if os.path.lexists(temporary_path):
            os.unlink(temporary_path)


def _file_sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as artifact:
        for chunk in iter(lambda: artifact.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _backup_paths(slug, backup_id, *, create=False):
    _assert_slug(slug)
    backup_id = str(uuid.UUID(backup_id))
    _check(not os.path.islink(BACKUP_DIR), "backup root cannot be a symlink")
    if create:
        root_was_missing = not os.path.lexists(BACKUP_DIR)
        os.makedirs(BACKUP_DIR, mode=0o710, exist_ok=True)
        _check(not os.path.islink(BACKUP_DIR), "backup root cannot be a symlink")
        if root_was_missing:
            root_setup = run(["chown", "root:postgres", BACKUP_DIR])
            _check(root_setup.returncode == 0, "cannot set backup root ownership")
            mode_setup = run(["chmod", "0710", BACKUP_DIR])
            _check(mode_setup.returncode == 0, "cannot set backup root permissions")
    _check(os.path.isdir(BACKUP_DIR), "backup root is unavailable")
    root_identity = run(["stat", "-c", "%U:%G:%a", BACKUP_DIR])
    _check(root_identity.returncode == 0 and root_identity.stdout.strip() == "root:postgres:710",
           "backup root must be owned by root:postgres with mode 0710")
    root = os.path.realpath(BACKUP_DIR)
    directory = os.path.join(root, slug)
    _check(os.path.commonpath([root, os.path.abspath(directory)]) == root,
           "invalid backup directory")
    _check(not os.path.islink(directory), "tenant backup directory cannot be a symlink")
    if create:
        directory_was_missing = not os.path.lexists(directory)
        os.makedirs(directory, mode=0o700, exist_ok=True)
        _check(not os.path.islink(directory), "tenant backup directory cannot be a symlink")
        if directory_was_missing:
            owner_setup = run(["chown", "postgres:postgres", directory])
            _check(owner_setup.returncode == 0, "cannot set tenant backup directory ownership")
            permission_setup = run(["chmod", "0700", directory])
            _check(permission_setup.returncode == 0, "cannot set tenant backup directory permissions")
        else:
            identity = run(["stat", "-c", "%U:%G:%a", directory])
            _check(identity.returncode == 0 and identity.stdout.strip() == "postgres:postgres:700",
                   "existing tenant backup directory ownership or mode is unsafe")
    _check(os.path.isdir(directory) and os.path.realpath(directory) == directory,
           "tenant backup directory is unavailable")
    path = os.path.join(directory, backup_id + ".dump")
    return directory, path, path + ".json"


def _verify_backup_artifact(params, *, allow_deleted=False, include_path=False):
    db, slug = params["db_name"], params["slug"]
    _verify_registered_tenant_db(db, slug)
    backup_id = str(uuid.UUID(params["backup_id"]))
    _, path, manifest_path = _backup_paths(slug, backup_id)
    _check(not os.path.islink(path) and not os.path.islink(manifest_path),
           "backup artifacts cannot be symlinks")
    _check(os.path.isfile(path) and os.path.isfile(manifest_path),
           "backup artifact or identity manifest is missing")
    with open(manifest_path, encoding="utf-8") as f:
        manifest = json.load(f)
    _check(allow_deleted or manifest.get("deleted") is not True,
           "backup artifact has already been deleted")
    _check(manifest.get("backup_id") == backup_id and manifest.get("slug") == slug
           and manifest.get("db_name") == db,
           "backup artifact identity does not match tenant registration")
    size = os.path.getsize(path)
    _check(size > 0 and size == manifest.get("file_size_bytes"),
           "backup artifact size does not match its manifest")
    checksum = _file_sha256(path)
    _check(checksum == manifest.get("sha256"), "backup checksum verification failed")
    expected = params.get("expected_sha256")
    _check(not expected or expected == checksum,
           "backup checksum does not match Central Admin metadata")
    listing = psql_owner(["pg_restore", "--list", path], timeout=60)
    _check(listing.returncode == 0 and bool(listing.stdout.strip()),
           "backup archive verification failed")
    result = {"backup_id": backup_id, "database": db, "slug": slug,
              "file_size_bytes": size, "sha256": checksum, "verified": True}
    if include_path:
        result["path"] = path
    return result


def op_tenant_db_backup_verify(params):
    return _verify_backup_artifact(params)


def op_tenant_db_backup_delete(params):
    db, slug = params["db_name"], params["slug"]
    _verify_registered_tenant_db(db, slug)
    backup_id = str(uuid.UUID(params["backup_id"]))
    _, path, manifest_path = _backup_paths(slug, backup_id)
    _check(not os.path.islink(path) and not os.path.islink(manifest_path),
           "backup artifacts cannot be symlinks")
    expected = params["sha256"]
    if not os.path.lexists(path) and os.path.isfile(manifest_path):
        with open(manifest_path, encoding="utf-8") as f:
            tombstone = json.load(f)
        _check(tombstone.get("deleted") is True
               and tombstone.get("backup_id") == backup_id
               and tombstone.get("slug") == slug
               and tombstone.get("db_name") == db
               and tombstone.get("sha256") == expected,
               "missing backup artifact has no matching deletion record")
        return {"deleted": True, "backup_id": backup_id,
                "database": db, "slug": slug, "already_deleted": True}

    already_marked = False
    if os.path.isfile(manifest_path):
        with open(manifest_path, encoding="utf-8") as f:
            current = json.load(f)
        already_marked = current.get("deleted") is True
    result = _verify_backup_artifact(
        {**params, "expected_sha256": expected}, allow_deleted=already_marked,
    )
    with open(manifest_path, encoding="utf-8") as f:
        manifest = json.load(f)
    if not already_marked:
        manifest["deleted"] = True
        manifest["deleted_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        _atomic_write(manifest_path, json.dumps(manifest, sort_keys=True), mode=0o600)
    os.unlink(path)
    return {"deleted": True, "backup_id": result["backup_id"],
            "database": result["database"], "slug": result["slug"]}


def op_tenant_db_restore(params):
    """
    Restore to a NEW database (never overwrites live). Caller must
    then invoke tenant_db_cutover to swap.
    """
    src = params["db_name"]; _verify_registered_tenant_db(src, params["slug"])
    user = params["db_user"]; _assert_tenant_user(user)
    artifact = _verify_backup_artifact({
        "db_name": src, "slug": params["slug"],
        "backup_id": params["backup_id"],
        "expected_sha256": params["expected_sha256"],
    }, include_path=True)
    backup_path = artifact["path"]

    ts = time.strftime("%Y%m%d_%H%M%S")
    suffix = secrets.token_hex(4)
    component = src[len("librya_"):-len("_db")]
    max_component = 50 - len(f"_db_restore_{ts}_{suffix}")
    if len(component) > max_component:
        digest = hashlib.sha256(src.encode("utf-8")).hexdigest()[:8]
        component = f"{component[:max_component - 9]}_{digest}"
    new_db = f"librya_{component}_db_restore_{ts}_{suffix}"
    _check(RESTORE_DB_RE.match(new_db), "unexpected restore db name")

    res = psql_owner(["createdb", "--owner", user, new_db])
    _check(res.returncode == 0, res.stderr)

    res = psql_owner(["pg_restore", "-d", new_db, "--no-owner", "--role", user, backup_path],
                     timeout=1800)
    _check(res.returncode == 0, (res.stderr or "")[-800:])

    connected = psql_owner(["psql", "-d", new_db, "-tAc", "SELECT 1"], timeout=30)
    _check(connected.returncode == 0 and connected.stdout.strip() == "1",
           "restored database connectivity verification failed")

    owner_check = psql_owner([
        "psql", "-tAc",
        "SELECT r.rolname FROM pg_database d JOIN pg_roles r ON r.oid=d.datdba "
        f"WHERE d.datname='{new_db}'",
    ])
    _check(owner_check.returncode == 0 and owner_check.stdout.strip() == user,
           "restored database owner verification failed")
    return {"restore_db": new_db,
            "verified": True, "owner": user, "source_db": src,
            "slug": params["slug"]}


OPERATIONS = {
    "ping": op_ping,
    "allocate_port": op_allocate_port,
    "create_tenant_database": op_create_tenant_database,
    "create_tenant_role": op_create_tenant_role,
    "write_tenant_env": op_write_tenant_env,
    "create_tenant_directory": op_create_tenant_directory,
    "write_tenant_service": op_write_tenant_service,
    "write_nginx_site": op_write_nginx_site,
    "nginx_test": op_nginx_test,
    "nginx_reload": op_nginx_reload,
    "systemctl_tenant_action": op_systemctl_tenant_action,
    "tenant_migrate": op_tenant_migrate,
    "tenant_create_superuser": op_tenant_create_superuser,
    "tenant_health_check": op_tenant_health_check,
    "tenant_hostname_check": op_tenant_hostname_check,
    "tenant_db_size": op_tenant_db_size,
    "tenant_db_connectivity": op_tenant_db_connectivity,
    "tenant_db_backup": op_tenant_db_backup,
    "tenant_db_backup_verify": op_tenant_db_backup_verify,
    "tenant_db_backup_delete": op_tenant_db_backup_delete,
    "tenant_db_restore": op_tenant_db_restore,
}

PARAM_SCHEMAS = {
    "ping": (set(), set()),
    "allocate_port": ({"min_port", "max_port", "slug", "used_ports"}, set()),
    "create_tenant_database": ({"db_name", "slug"}, set()),
    "create_tenant_role": ({"db_name", "db_user", "slug", "password"}, set()),
    "write_tenant_env": ({"slug", "env_path", "db_name", "db_user",
                           "db_password", "port", "media_dir", "domain"},
                          {"settings_module", "wsgi_app", "env_contract_version"}),
    "create_tenant_directory": ({"path"}, set()),
    "write_tenant_service": ({"slug", "service_name", "port", "env_path",
                               "workdir", "python_bin"},
                              {"settings_module", "wsgi_app"}),
    "write_nginx_site": ({"slug", "service_name", "port", "domain"}, set()),
    "nginx_test": (set(), set()),
    "nginx_reload": (set(), set()),
    "systemctl_tenant_action": ({"service_name", "action"}, set()),
    "tenant_migrate": ({"slug"}, {"service_name", "settings_module"}),
    "tenant_create_superuser": ({"slug", "email", "password"},
                                 {"full_name", "settings_module"}),
    "tenant_health_check": ({"slug", "port"}, set()),
    "tenant_hostname_check": ({"slug", "domain", "port"}, set()),
    "tenant_db_size": ({"db_name", "slug"}, set()),
    "tenant_db_connectivity": ({"db_name", "db_user", "db_password", "slug"}, set()),
    "tenant_db_backup": ({"db_name", "slug", "backup_id"}, set()),
    "tenant_db_backup_verify": (
        {"db_name", "slug", "backup_id"}, {"expected_sha256"}
    ),
    "tenant_db_backup_delete": (
        {"db_name", "slug", "backup_id", "sha256"}, set()
    ),
    "tenant_db_restore": (
        {"db_name", "db_user", "backup_id", "expected_sha256", "slug"}, set()
    ),
}


def _validate_request(operation, params):
    _check(isinstance(params, dict), "params must be an object")
    required, optional = PARAM_SCHEMAS[operation]
    _check(required.issubset(params), "required operation parameter is missing")
    _check(set(params).issubset(required | optional), "unexpected operation parameter")

# Fields whose values must not appear in error responses.
SECRET_PARAM_KEYS = {"password", "db_password"}


# ---------------------------------------------------------------------------
# Dispatch
# ---------------------------------------------------------------------------

def _handle_client(conn):
    with conn:
        started = time.monotonic()
        conn.settimeout(30)
        data = b""
        while True:
            chunk = conn.recv(65536)
            if not chunk:
                break
            data += chunk
            if len(data) > 1024 * 1024:
                conn.sendall(json.dumps({
                    "protocol_version": 2, "operation": "unknown", "ok": False,
                    "error_code": "request_too_large",
                    "error": "Request exceeds the 1 MiB limit.",
                    "duration_ms": int((time.monotonic() - started) * 1000),
                }).encode())
                return
        conn.settimeout(None)

        secrets_seen = []
        operation = "unknown"
        try:
            payload = json.loads(data)
            _check(payload.get("token") == SHARED_TOKEN, "invalid token")
            operation = payload["operation"]
            fn = OPERATIONS.get(operation)
            _check(fn is not None, f"operation not allowed: {operation}")

            params = payload.get("params") or {}
            _validate_request(operation, params)
            for k in SECRET_PARAM_KEYS:
                if k in params:
                    secrets_seen.append(str(params[k]))

            result = fn(params)
            response = {
                "protocol_version": 2, "operation": operation,
                "ok": True, "result": result,
                "error_code": "", "duration_ms": int(
                    (time.monotonic() - started) * 1000
                ),
            }
        except Exception as exc:
            err = _scrub_secrets(str(exc), secrets_seen)[:1000]
            response = {
                "protocol_version": 2, "operation": operation, "ok": False,
                "error_code": type(exc).__name__.lower(), "error": err,
                "duration_ms": int((time.monotonic() - started) * 1000),
            }
        conn.sendall(json.dumps(response).encode())


def main():
    if not SHARED_TOKEN:
        raise SystemExit("PROVISIONER_SHARED_TOKEN is not set.")
    if (os.path.dirname(os.path.abspath(SOCKET_PATH)) != "/run/librya-provisioner"
            or os.path.basename(SOCKET_PATH) != "socket"):
        raise SystemExit("PROVISIONER_SOCKET must be under /run/librya-provisioner.")

    if os.path.exists(SOCKET_PATH):
        os.unlink(SOCKET_PATH)
    os.makedirs(os.path.dirname(SOCKET_PATH), exist_ok=True)
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(SOCKET_PATH)
    os.chmod(SOCKET_PATH, 0o660)
    server.listen(8)
    print(f"Provisioner listening on {SOCKET_PATH}")
    while True:
        conn, _ = server.accept()
        threading.Thread(target=_handle_client, args=(conn,), daemon=True).start()


if __name__ == "__main__":
    main()
