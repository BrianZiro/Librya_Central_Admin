"""
Librya privileged provisioning helper.

- Listens on a Unix domain socket.
- Enforces a strict operation allowlist.
- Never uses shell=True.
- Never interpolates untrusted input into shell strings.
- Refuses to touch the pilot database or any ACTIVE tenant's live DB
  outside the explicitly-approved restore cutover sequence.

Run as the `postgres` user (or root that drops to postgres for DB ops).
"""

import json
import os
import pwd
import re
import secrets
import socket
import subprocess
import threading
import time

SOCKET_PATH = os.environ.get("PROVISIONER_SOCKET", "/run/librya-provisioner/socket")
SHARED_TOKEN = os.environ.get("PROVISIONER_SHARED_TOKEN", "")

SLUG_RE = re.compile(r"^[a-z][a-z0-9\-]{1,62}$")
DB_RE = re.compile(r"^librya_[a-z0-9_]{1,50}_db$")
USER_RE = re.compile(r"^librya_[a-z0-9_]{1,50}_user$")
SERVICE_RE = re.compile(r"^librya-[a-z0-9\-]{1,62}$")
RESTORE_DB_RE = re.compile(r"^librya_[a-z0-9_]{1,50}_db_restore_\d{8}_\d{6}$")

PORT_MIN, PORT_MAX = 8020, 8199
TENANT_BASE = "/var/lib/librya/tenants"
ENV_BASE = "/etc/librya/tenants"
NGINX_AVAIL = "/etc/nginx/sites-available"
NGINX_EN = "/etc/nginx/sites-enabled"
DOMAIN = "librya.co.ke"
CODEBASE = "/var/www/Librya_Library_Management_System"
BACKUP_DIR = "/var/backups/librya"
PILOT_DB = "librya_db"
PILOT_USER = "librya_user"

TENANT_SETTINGS_MODULE_DEFAULT = "librya.settings"
TENANT_WSGI_APP_DEFAULT = "librya.wsgi:application"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def run(cmd, *, timeout=120, env=None, user=None):
    """Run a fixed-argument command. Never uses shell=True."""
    if user is not None:
        # Use sudo -u <user> with a pre-approved binary.
        cmd = ["sudo", "-n", "-u", user] + cmd
    return subprocess.run(
        cmd, shell=False, timeout=timeout, capture_output=True, text=True, env=env,
    )


def psql_owner(args, *, timeout=120, env=None):
    return run(args, timeout=timeout, env=env, user="postgres")


def _check(cond, msg):
    if not cond:
        raise ValueError(msg)


def _assert_tenant_db(db):
    _check(DB_RE.match(db), "bad db name")
    _check(db != PILOT_DB, "refusing to touch pilot database")


def _assert_tenant_user(u):
    _check(USER_RE.match(u), "bad user name")
    _check(u != PILOT_USER, "refusing to touch pilot user")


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


# ---------------------------------------------------------------------------
# Operations
# ---------------------------------------------------------------------------

def op_ping(_):
    return {"pong": True}


def op_allocate_port(params):
    _check(params.get("min_port") == PORT_MIN, "min_port mismatch")
    _check(params.get("max_port") == PORT_MAX, "max_port mismatch")
    _check(SLUG_RE.match(params["slug"]), "bad slug")
    out = run(["ss", "-ltn"])
    used = set()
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
    _assert_tenant_db(db)
    res = psql_owner(["psql", "-tAc", f"SELECT 1 FROM pg_database WHERE datname='{db}'"])
    _check(res.returncode == 0, res.stderr)
    if res.stdout.strip() == "1":
        return {"created": False, "db_name": db}
    res = psql_owner(["createdb", db])
    _check(res.returncode == 0, res.stderr)
    return {"created": True, "db_name": db}


def op_create_tenant_role(params):
    db = params["db_name"]
    user = params["db_user"]
    pw = params["password"]
    _assert_tenant_db(db)
    _assert_tenant_user(user)
    _check(isinstance(pw, str) and len(pw) >= 16, "password too short")

    sql = (
        f"DO $$ BEGIN "
        f"IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname='{user}') THEN "
        f"CREATE ROLE {user} LOGIN PASSWORD '{pw}'; "
        f"ELSE ALTER ROLE {user} WITH PASSWORD '{pw}'; "
        f"END IF; "
        f"END $$;"
    )
    res = psql_owner(["psql", "-v", "ON_ERROR_STOP=1", "-c", sql])
    _check(res.returncode == 0, _scrub_secrets(res.stderr, [pw]))

    # Tenant owns its own DB; the central role must NOT.
    for stmt in [
        f"GRANT ALL PRIVILEGES ON DATABASE {db} TO {user};",
        f"ALTER DATABASE {db} OWNER TO {user};",
    ]:
        res = psql_owner(["psql", "-v", "ON_ERROR_STOP=1", "-c", stmt])
        _check(res.returncode == 0, res.stderr)
    return {"ok": True}


def op_write_tenant_env(params):
    slug = params["slug"]
    _check(SLUG_RE.match(slug), "bad slug")
    path = params["env_path"]
    _check(path.startswith(ENV_BASE), "env path out of tenant base")

    settings_module = params.get("settings_module", TENANT_SETTINGS_MODULE_DEFAULT)
    wsgi_app = params.get("wsgi_app", TENANT_WSGI_APP_DEFAULT)
    version = params.get("env_contract_version", "2")
    domain = params["domain"]
    _check(domain.endswith("." + DOMAIN), "bad domain")

    # Bare names the tenant app expects (see deployment/tenant_env_contract.py).
    secret = secrets.token_hex(48)
    content = (
        f"# env_contract_version={version}\n"
        f"SECRET_KEY={secret}\n"
        f"DEBUG=False\n"
        f"ALLOWED_HOSTS={domain},127.0.0.1,localhost\n"
        f"CSRF_TRUSTED_ORIGINS=https://{domain}\n"
        f"DB_NAME={params['db_name']}\n"
        f"DB_USER={params['db_user']}\n"
        f"DB_PASSWORD={params['db_password']}\n"
        f"DB_HOST=127.0.0.1\n"
        f"DB_PORT=5432\n"
        f"MEDIA_ROOT={params['media_dir']}\n"
        f"# Tenant runtime (not read by settings module):\n"
        f"LIBRYA_SETTINGS_MODULE={settings_module}\n"
        f"LIBRYA_WSGI_APP={wsgi_app}\n"
        f"LIBRYA_PORT={params['port']}\n"
    )

    os.makedirs(os.path.dirname(path), exist_ok=True)
    _atomic_write(path, content, mode=0o600)
    return {"path": path, "env_contract_version": version}


def op_create_tenant_directory(params):
    path = params["path"]
    _check(path.startswith(TENANT_BASE), "directory outside tenant base")
    os.makedirs(path, exist_ok=True)
    subprocess.run(
        ["/bin/chown", "-R", "www-data:www-data", path],
        shell=False, timeout=30, check=True,
    )
    return {"path": path}


def op_write_tenant_service(params):
    slug = params["slug"]; _check(SLUG_RE.match(slug), "bad slug")
    svc = params["service_name"]; _check(SERVICE_RE.match(svc), "bad service name")

    settings_module = params.get("settings_module", TENANT_SETTINGS_MODULE_DEFAULT)
    wsgi_app = params.get("wsgi_app", TENANT_WSGI_APP_DEFAULT)

    content = f"""[Unit]
Description=Librya tenant {slug}
After=network.target postgresql.service

[Service]
User=www-data
Group=www-data
WorkingDirectory={params['workdir']}
EnvironmentFile={params['env_path']}
Environment=DJANGO_SETTINGS_MODULE={settings_module}
ExecStart={params['python_bin']} -m gunicorn {wsgi_app} --bind 127.0.0.1:{params['port']} --workers 2 --timeout 60
Restart=always
NoNewPrivileges=true
PrivateTmp=true

[Install]
WantedBy=multi-user.target
"""
    svc_path = f"/etc/systemd/system/{svc}.service"
    _atomic_write(svc_path, content, mode=0o644)
    run(["/usr/bin/systemctl", "daemon-reload"])
    return {"service": svc}


def op_write_nginx_site(params):
    slug = params["slug"]; _check(SLUG_RE.match(slug), "bad slug")
    domain = params["domain"]; _check(domain.endswith("." + DOMAIN), "bad domain")
    svc = params["service_name"]; _check(SERVICE_RE.match(svc), "bad service name")
    port = int(params["port"]); _check(PORT_MIN <= port <= PORT_MAX, "bad port")

    conf = f"""server {{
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
    _atomic_write(avail, conf, mode=0o644)
    enabled = f"{NGINX_EN}/librya-{slug}.conf"
    if not os.path.islink(enabled):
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
    res = run(["/usr/bin/systemctl", action, svc])
    return {"ok": res.returncode == 0,
            "output": (res.stdout + res.stderr)[-500:]}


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
    slug = params["slug"]; _check(SLUG_RE.match(slug), "bad slug")
    settings_module = params.get("settings_module", TENANT_SETTINGS_MODULE_DEFAULT)

    env = _load_tenant_env(slug)
    env["DJANGO_SETTINGS_MODULE"] = settings_module

    res = run(
        [f"{CODEBASE}/venv/bin/python", "manage.py", "migrate", "--noinput"],
        timeout=900, env=env, user="www-data",
    )
    _check(res.returncode == 0, (res.stderr or "")[-800:])
    return {"ok": True}


def op_tenant_create_superuser(params):
    slug = params["slug"]; _check(SLUG_RE.match(slug), "bad slug")
    settings_module = params.get("settings_module", TENANT_SETTINGS_MODULE_DEFAULT)
    email = params["email"]
    password = params["password"]
    full_name = params.get("full_name", "")

    env = _load_tenant_env(slug)
    env["DJANGO_SETTINGS_MODULE"] = settings_module

    script = (
        "from django.contrib.auth import get_user_model; "
        "U = get_user_model(); "
        f"U.objects.filter(email={email!r}).delete(); "
        f"u = U.objects.create_superuser(username={email!r}, "
        f"email={email!r}, password={password!r}); "
        f"u.first_name = {full_name!r}; "
        "u.save()"
    )
    res = run(
        [f"{CODEBASE}/venv/bin/python", "manage.py", "shell", "-c", script],
        timeout=120, env=env, user="www-data",
    )
    _check(res.returncode == 0, _scrub_secrets((res.stderr or "")[-500:], [password]))
    return {"ok": True}


def op_tenant_health_check(params):
    port = int(params["port"]); _check(PORT_MIN <= port <= PORT_MAX, "bad port")
    res = run(
        ["/usr/bin/curl", "-s", "-o", "/dev/null", "-w", "%{http_code}",
         "-m", "10", f"http://127.0.0.1:{port}/"],
        timeout=15,
    )
    healthy = res.returncode == 0 and res.stdout.strip() in {"200", "301", "302"}
    return {"healthy": healthy, "detail": res.stdout.strip()}


def op_tenant_db_size(params):
    db = params["db_name"]; _assert_tenant_db(db)
    res = psql_owner([
        "psql", "-tAc", f"SELECT pg_database_size('{db}')",
    ])
    _check(res.returncode == 0, res.stderr)
    raw = res.stdout.strip()
    _check(raw.isdigit(), "unexpected pg_database_size output")
    return {"size_mb": round(int(raw) / (1024 * 1024), 2)}


def op_tenant_db_connectivity(params):
    db = params["db_name"]; _assert_tenant_db(db)
    res = psql_owner(["psql", "-tAc", f"SELECT 1 FROM pg_database WHERE datname='{db}'"],
                     timeout=5)
    return {"ok": res.returncode == 0 and res.stdout.strip() == "1"}


def op_tenant_db_backup(params):
    db = params["db_name"]; _assert_tenant_db(db)
    os.makedirs(BACKUP_DIR, exist_ok=True)
    ts = time.strftime("%Y%m%d_%H%M%S")
    path = f"{BACKUP_DIR}/{db}-{ts}.dump"

    res = psql_owner(["pg_dump", "-Fc", "-f", path, db], timeout=900)
    _check(res.returncode == 0, (res.stderr or "")[-800:])
    _check(os.path.isfile(path) and os.path.getsize(path) > 0,
           "backup file not created or empty")
    os.chmod(path, 0o600)
    return {"path": path,
            "size_mb": round(os.path.getsize(path) / (1024 * 1024), 2)}


def op_tenant_db_restore(params):
    """
    Restore to a NEW database (never overwrites live). Caller must
    then invoke tenant_db_cutover to swap.
    """
    src = params["db_name"]; _assert_tenant_db(src)
    backup_path = params["backup_path"]
    _check(backup_path.startswith(BACKUP_DIR), "backup path out of approved dir")
    _check(os.path.isfile(backup_path), "backup file missing")

    base = DB_RE.match(src).string  # already validated
    ts = time.strftime("%Y%m%d_%H%M%S")
    new_db = f"{base}_restore_{ts}"
    _check(RESTORE_DB_RE.match(new_db), "unexpected restore db name")

    res = psql_owner(["createdb", new_db])
    _check(res.returncode == 0, res.stderr)

    res = psql_owner(["pg_restore", "-d", new_db, "--no-owner", backup_path],
                     timeout=1800)
    _check(res.returncode == 0, (res.stderr or "")[-800:])

    return {"restore_db": new_db, "backup_path": backup_path}


def op_delete_temp_database(params):
    db = params["db_name"]
    _check(
        RESTORE_DB_RE.match(db) or db.endswith("_old"),
        "only restore/old databases may be deleted",
    )
    _check(db != PILOT_DB, "refusing to touch pilot database")
    res = psql_owner(["dropdb", "--if-exists", db])
    _check(res.returncode == 0, res.stderr)
    return {"ok": True}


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
    "tenant_db_size": op_tenant_db_size,
    "tenant_db_connectivity": op_tenant_db_connectivity,
    "tenant_db_backup": op_tenant_db_backup,
    "tenant_db_restore": op_tenant_db_restore,
    "delete_temp_database": op_delete_temp_database,
}

# Fields whose values must not appear in error responses.
SECRET_PARAM_KEYS = {"password", "db_password"}


# ---------------------------------------------------------------------------
# Dispatch
# ---------------------------------------------------------------------------

def _handle_client(conn):
    with conn:
        data = b""
        while True:
            chunk = conn.recv(65536)
            if not chunk:
                break
            data += chunk

        secrets_seen = []
        try:
            payload = json.loads(data)
            _check(payload.get("token") == SHARED_TOKEN, "invalid token")
            operation = payload["operation"]
            fn = OPERATIONS.get(operation)
            _check(fn is not None, f"operation not allowed: {operation}")

            params = payload.get("params") or {}
            for k in SECRET_PARAM_KEYS:
                if k in params:
                    secrets_seen.append(str(params[k]))

            result = fn(params)
            conn.sendall(json.dumps({"ok": True, "result": result}).encode())
        except Exception as exc:
            err = _scrub_secrets(str(exc), secrets_seen)[:1000]
            conn.sendall(json.dumps({"ok": False, "error": err}).encode())


def _drop_privileges():
    """Drop to postgres for DB ops; filesystem ops continue as the invoking user."""
    try:
        pw = pwd.getpwnam("postgres")
        os.setgid(pw.pw_gid)
        os.setuid(pw.pw_uid)
        return True
    except (KeyError, PermissionError):
        return False


def main():
    if not SHARED_TOKEN:
        raise SystemExit("PROVISIONER_SHARED_TOKEN is not set.")
    # If we cannot drop privileges, we still operate; the helper
    # uses `sudo -n -u postgres` as a defense-in-depth fallback.
    _drop_privileges()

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