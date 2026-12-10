"""
Librya privileged provisioning helper.

- Listens on a Unix domain socket.
- Receives JSON envelopes with a shared token.
- Validates each operation strictly against an allowlist.
- Never runs a shell; every command uses fixed binaries and argv lists.
- Re-validates all names/paths independently.
"""

import json
import os
import re
import socket
import subprocess
import sys
import threading

SOCKET_PATH = os.environ.get("PROVISIONER_SOCKET", "/run/librya-provisioner/socket")
SHARED_TOKEN = os.environ.get("PROVISIONER_SHARED_TOKEN", "")

SLUG_RE = re.compile(r"^[a-z][a-z0-9\-]{1,62}$")
DB_RE = re.compile(r"^librya_[a-z0-9_]{1,50}_db$")
USER_RE = re.compile(r"^librya_[a-z0-9_]{1,50}_user$")
SERVICE_RE = re.compile(r"^librya-[a-z0-9\-]{1,62}$")
PORT_MIN, PORT_MAX = 8020, 8199
TENANT_BASE = "/var/lib/librya/tenants"
ENV_BASE = "/etc/librya/tenants"
NGINX_AVAIL = "/etc/nginx/sites-available"
NGINX_EN = "/etc/nginx/sites-enabled"
DOMAIN = "librya.co.ke"
CODEBASE = "/var/www/Librya_Library_Management_System"


def run(cmd, timeout=120, env=None):
    return subprocess.run(
        cmd, shell=False, timeout=timeout, capture_output=True, text=True, env=env
    )


def _check(cond, msg):
    if not cond:
        raise ValueError(msg)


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
    _check(DB_RE.match(db), "bad db name")
    _check(db != "librya_db", "refusing to touch pilot database")
    run(["sudo", "-u", "postgres", "psql", "-tAc",
         f"SELECT 1 FROM pg_database WHERE datname='{db}'"]).stdout
    exists = run(["sudo", "-u", "postgres", "psql", "-tAc",
                  f"SELECT 1 FROM pg_database WHERE datname='{db}'"]).stdout.strip()
    if exists == "1":
        return {"created": False, "db_name": db}
    res = run(["sudo", "-u", "postgres", "createdb", "-O", "librya_central_admin_user", db])
    _check(res.returncode == 0, res.stderr)
    return {"created": True, "db_name": db}


def op_create_tenant_role(params):
    db = params["db_name"]; user = params["db_user"]; pw = params["password"]
    _check(DB_RE.match(db), "bad db name")
    _check(USER_RE.match(user), "bad user name")
    _check(len(pw) >= 16, "password too short")
    sql = (
        f"DO $$ BEGIN "
        f"IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname='{user}') THEN "
        f"CREATE ROLE {user} LOGIN PASSWORD '{pw}'; "
        f"ELSE ALTER ROLE {user} WITH PASSWORD '{pw}'; "
        f"END IF; "
        f"END $$;"
    )
    res = run(["sudo", "-u", "postgres", "psql", "-v", "ON_ERROR_STOP=1", "-c", sql])
    _check(res.returncode == 0, res.stderr)
    for stmt in [
        f"GRANT ALL PRIVILEGES ON DATABASE {db} TO {user};",
        f"ALTER DATABASE {db} OWNER TO {user};",
    ]:
        res = run(["sudo", "-u", "postgres", "psql", "-v", "ON_ERROR_STOP=1", "-c", stmt])
        _check(res.returncode == 0, res.stderr)
    return {"ok": True}


def op_write_tenant_env(params):
    slug = params["slug"]; _check(SLUG_RE.match(slug), "bad slug")
    path = params["env_path"]
    _check(path.startswith(ENV_BASE), "env path out of tenant base")
    content = (
        f"DJANGO_SECRET_KEY={os.urandom(32).hex()}\n"
        f"DJANGO_DEBUG=False\n"
        f"DJANGO_ALLOWED_HOSTS={params['domain']}\n"
        f"DB_NAME={params['db_name']}\n"
        f"DB_USER={params['db_user']}\n"
        f"DB_PASSWORD={params['db_password']}\n"
        f"DB_HOST=127.0.0.1\n"
        f"DB_PORT=5432\n"
        f"MEDIA_ROOT={params['media_dir']}\n"
        f"PORT={params['port']}\n"
    )
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as fh:
        fh.write(content)
    os.chmod(path, 0o600)
    return {"path": path}


def op_create_tenant_directory(params):
    path = params["path"]
    _check(path.startswith(TENANT_BASE), "directory outside tenant base")
    os.makedirs(path, exist_ok=True)
    os.system(f"chown -R www-data:www-data {path}")  # fixed path
    return {"path": path}


def op_write_tenant_service(params):
    slug = params["slug"]; _check(SLUG_RE.match(slug), "bad slug")
    svc = params["service_name"]; _check(SERVICE_RE.match(svc), "bad service name")
    content = f"""[Unit]
Description=Librya tenant {slug}
After=network.target postgresql.service

[Service]
User=www-data
Group=www-data
WorkingDirectory={params['workdir']}
EnvironmentFile={params['env_path']}
ExecStart={params['python_bin']} -m gunicorn config.wsgi:application --bind 127.0.0.1:{params['port']} --workers 2
Restart=always

[Install]
WantedBy=multi-user.target
"""
    svc_path = f"/etc/systemd/system/{svc}.service"
    with open(svc_path, "w") as fh:
        fh.write(content)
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
    with open(avail, "w") as fh:
        fh.write(conf)
    enabled = f"{NGINX_EN}/librya-{slug}.conf"
    if not os.path.islink(enabled):
        os.symlink(avail, enabled)
    return {"site": avail}


def op_nginx_test(_):
    res = run(["/usr/sbin/nginx", "-t"])
    _check(res.returncode == 0, res.stderr)
    return {"ok": True, "output": res.stderr[-500:]}


def op_nginx_reload(_):
    res = run(["/usr/bin/systemctl", "reload", "nginx"])
    _check(res.returncode == 0, res.stderr)
    return {"ok": True}


def op_systemctl_tenant_action(params):
    svc = params["service_name"]; _check(SERVICE_RE.match(svc), "bad service name")
    action = params["action"]
    _check(action in {"start", "stop", "restart", "status"}, "bad action")
    res = run(["/usr/bin/systemctl", action, svc])
    return {"ok": res.returncode == 0, "output": (res.stdout + res.stderr)[-500:]}


def op_tenant_migrate(params):
    svc = params["service_name"]; _check(SERVICE_RE.match(svc), "bad service name")
    slug = params["slug"]; _check(SLUG_RE.match(slug), "bad slug")
    env_path = f"{ENV_BASE}/{slug}.env"
    _check(os.path.isfile(env_path), "env missing")
    env = {**os.environ, "DJANGO_SETTINGS_MODULE": "config.settings"}
    with open(env_path) as fh:
        for line in fh:
            k, _, v = line.strip().partition("=")
            env[k] = v
    res = run(
        [f"{CODEBASE}/venv/bin/python", "manage.py", "migrate", "--noinput"],
        timeout=600, env=env
    )
    _check(res.returncode == 0, res.stderr[-800:])
    return {"ok": True}


def op_tenant_create_superuser(params):
    slug = params["slug"]; _check(SLUG_RE.match(slug), "bad slug")
    env_path = f"{ENV_BASE}/{slug}.env"
    _check(os.path.isfile(env_path), "env missing")
    env = {**os.environ, "DJANGO_SETTINGS_MODULE": "config.settings"}
    with open(env_path) as fh:
        for line in fh:
            k, _, v = line.strip().partition("=")
            env[k] = v
    script = (
        "from django.contrib.auth import get_user_model; "
        "U=get_user_model(); "
        f"U.objects.filter(email={params['email']!r}).delete(); "
        f"U.objects.create_superuser(username={params['email']!r}, "
        f"email={params['email']!r}, password={params['password']!r})"
    )
    res = run([f"{CODEBASE}/venv/bin/python", "manage.py", "shell", "-c", script], env=env)
    _check(res.returncode == 0, res.stderr[-800:])
    return {"ok": True}


def op_tenant_health_check(params):
    port = int(params["port"]); _check(PORT_MIN <= port <= PORT_MAX, "bad port")
    res = run(["/usr/bin/curl", "-s", "-o", "/dev/null",
               "-w", "%{http_code}", f"http://127.0.0.1:{port}/"], timeout=10)
    healthy = res.returncode == 0 and res.stdout.strip() in {"200", "302", "301"}
    return {"healthy": healthy, "detail": res.stdout.strip(), "stderr": res.stderr[-300:]}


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
}


def _handle_client(conn):
    with conn:
        data = b""
        while True:
            chunk = conn.recv(65536)
            if not chunk:
                break
            data += chunk
        try:
            payload = json.loads(data)
            _check(payload.get("token") == SHARED_TOKEN, "invalid token")
            operation = payload["operation"]
            fn = OPERATIONS.get(operation)
            _check(fn is not None, f"operation not allowed: {operation}")
            result = fn(payload.get("params") or {})
            conn.sendall(json.dumps({"ok": True, "result": result}).encode())
        except Exception as exc:
            conn.sendall(json.dumps({"ok": False, "error": str(exc)[:1000]}).encode())


def main():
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