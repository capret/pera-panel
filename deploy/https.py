"""Root-only HTTPS maintenance for the installed panel. Run under the installer lock."""
import argparse
from contextlib import contextmanager
import ipaddress
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
import time


CONFIG = Path("/etc/pera-panel/config.json")
ACME = CONFIG.parent / "acme"
WEBROOT = Path("/var/www/pera-panel-acme")
SITE = Path("/etc/nginx/conf.d/pera-panel.conf")
CHALLENGE = SITE.with_name("pera-panel-challenge.conf")
MARKER = "# Managed by Pera Panel\n"
UNITS = Path("/etc/systemd/system")
TIMER = "pera-panel-cert.timer"
LANGUAGE = "en"


def tr(en, zh):
    return zh if LANGUAGE == "zh-CN" else en


def domain_name(value):
    name = value.strip().lower()
    label = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
    if (not value.isascii() or len(name) > 253 or not re.fullmatch(fr"(?:{label}\.)+[a-z]{{2,63}}", name)
            or name.endswith((".local", ".localhost", ".internal", ".invalid"))):
        raise ValueError(tr("Enter a public hostname such as panel.example.com, without a URL or port.",
                            "请输入公网域名，例如 panel.example.com，不要包含协议、端口或路径。"))
    return name


def backend(config):
    host = ipaddress.IPv4Address(config["host"])
    port = config["port"]
    if type(port) is not int or not 1024 <= port <= 65535:
        raise ValueError("Invalid panel TCP port")
    return f"{'127.0.0.1' if host.is_unspecified else host}:{port}"


def run(*args, capture=False, check=True):
    return subprocess.run(args, check=check, text=True, capture_output=capture, stdin=subprocess.DEVNULL)


def active(unit):
    return run("systemctl", "is-active", "--quiet", unit, check=False).returncode == 0


def write(path, data, mode=0o644, owner=None):
    stream = tempfile.NamedTemporaryFile(dir=path.parent, delete=False)
    tmp = Path(stream.name)
    try:
        with stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        if owner:
            os.chown(tmp, owner.st_uid, owner.st_gid)
        tmp.chmod(mode)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def save(config):
    write(CONFIG, (json.dumps(config, ensure_ascii=False, indent=2) + "\n").encode(), 0o640, CONFIG.stat())


def site_bytes(path):
    if path.is_symlink():
        raise ValueError(f"Refusing to replace a symbolic link at {path}")
    if not path.exists():
        return None
    data = path.read_bytes()
    if not data.startswith(MARKER.encode()):
        raise ValueError(f"An unmanaged Nginx configuration already exists at {path}")
    return data


def http_site(name, redirect):
    ipv6 = "    listen [::]:80;\n" if Path("/proc/net/if_inet6").exists() else ""
    fallback = f"return 301 https://{name}$request_uri;" if redirect else "return 404;"
    return MARKER + f"""server {{
    listen 80;
{ipv6}    server_name {name};
    if ($host != {name}) {{ return 404; }}
    location ^~ /.well-known/acme-challenge/ {{
        root {WEBROOT};
        try_files $uri =404;
    }}
    location / {{ {fallback} }}
}}
"""


def tls_site(name, upstream):
    live = ACME / "live" / name
    ipv6 = "    listen [::]:443 ssl;\n" if Path("/proc/net/if_inet6").exists() else ""
    return http_site(name, True) + f"""server {{
    listen 443 ssl;
{ipv6}    server_name {name};
    if ($host != {name}) {{ return 404; }}
    ssl_certificate {live}/fullchain.pem;
    ssl_certificate_key {live}/privkey.pem;
    ssl_protocols TLSv1.2 TLSv1.3;
    client_max_body_size 257m;
    client_body_timeout 120s;
    location / {{
        proxy_pass http://{upstream};
        proxy_set_header Host {name};
        proxy_set_header X-Forwarded-Proto https;
        proxy_read_timeout 120s;
    }}
}}
"""


def reload_nginx():
    result = run("nginx", "-t", capture=True, check=False)
    if result.returncode or "conflicting server name" in result.stderr:
        raise RuntimeError(result.stderr)
    run("systemctl", "reload", "nginx.service")


def probe(url, name, port, expected):
    # Bypass outbound proxies and split DNS. Curl still checks the real hostname and CA.
    for _ in range(10):
        result = run("curl", "-q", "--fail", "--silent", "--show-error", "--max-time", "3",
                     "--noproxy", "*", "--resolve", f"{name}:{port}:127.0.0.1", url, capture=True, check=False)
        if result.returncode == 0 and result.stdout.strip() == expected:
            return
        time.sleep(1)
    raise RuntimeError(f"Panel check failed at {url}. {result.stderr}")


def verify_https(name):
    probe(f"https://{name}/healthz", name, 443, '{"status":"ok"}')


def certificate(name, *, email=None, force=False):
    # Keep Pera's certificates and renewal policy independent of other Certbot sites.
    args = ["certbot", "certonly", "--config", "/dev/null", "--non-interactive",
            "--server", "https://acme-v02.api.letsencrypt.org/directory", "--webroot", "--webroot-path", str(WEBROOT),
            "--config-dir", str(ACME), "--work-dir", "/var/lib/pera-panel-acme",
            "--logs-dir", "/var/log/pera-panel-acme", "--cert-name", name, "--domain", name,
            "--force-renewal" if force else "--keep-until-expiring"]
    if email is not None:
        args.extend(["--agree-tos", "--email", email] if email else ["--agree-tos", "--register-unsafely-without-email"])
    run(*args)


def ensure_tools():
    missing = [tool for tool in ("nginx", "certbot", "openssl") if not shutil.which(tool)]
    if missing:
        os.environ.update(DEBIAN_FRONTEND="noninteractive", NEEDRESTART_MODE="l")
        run("apt-get", "update")
        run("apt-get", "install", "-y", *missing)
    WEBROOT.mkdir(parents=True, exist_ok=True)
    ACME.mkdir(mode=0o700, exist_ok=True)
    run("systemctl", "enable", "--now", "nginx.service")


def install_timer():
    for suffix in ("timer", "service"):
        unit = Path(__file__).with_name(f"pera-panel-cert.{suffix}")
        write(UNITS / unit.name, unit.read_bytes())
    run("systemctl", "daemon-reload")
    run("systemctl", "enable", "--now", TIMER)
    if not active(TIMER):
        raise RuntimeError("Automatic renewal timer did not start")


def serving_certificate(name):
    expected = ssl.PEM_cert_to_DER_cert((ACME / "live" / name / "cert.pem").read_text())
    try:
        with socket.create_connection(("127.0.0.1", 443), timeout=4) as sock:
            with ssl.create_default_context().wrap_socket(sock, server_hostname=name) as tls:
                return tls.getpeercert(binary_form=True) == expected
    except OSError:
        return False


def renew(name, force=False):
    certificate(name, force=force)
    # Also repair a missed reload after a prior successful renewal.
    if not serving_certificate(name):
        reload_nginx()
        for _ in range(10):
            if serving_certificate(name):
                return
            time.sleep(1)
        raise RuntimeError("Nginx is not serving the renewed Pera certificate")


def restart_panel(config):
    run("systemctl", "restart", "pera-panel.service")
    host, port = backend(config).split(":")
    probe(f"http://{host}:{port}/healthz", host, port, '{"status":"ok"}')


@contextmanager
def changing_site(config):
    previous = site_bytes(SITE)
    timer_running = active(TIMER)
    try:
        yield
    except BaseException:
        print(tr("Restoring previous panel access…", "正在恢复之前的面板访问设置…"), file=sys.stderr)
        CHALLENGE.unlink(missing_ok=True)
        if previous is None:
            SITE.unlink(missing_ok=True)
        else:
            write(SITE, previous)
        current = json.loads(CONFIG.read_text())
        if current != config:
            save(config)
            if (current["host"], current.get("secure_cookie")) != (config["host"], config.get("secure_cookie")):
                run("systemctl", "restart", "pera-panel.service", check=False)
        if timer_running != active(TIMER):
            run("systemctl", "enable" if timer_running else "disable", "--now", TIMER, check=False)
        reload_nginx()
        raise


def configure(config, name, email, firewall):
    name = domain_name(name)
    old = config.get("https")
    current = backend(config)
    if not active("pera-panel.service"):
        raise RuntimeError(tr("Start the panel before configuring HTTPS.", "请先启动面板再配置 HTTPS。"))
    site_bytes(SITE)
    site_bytes(CHALLENGE)
    ensure_tools()
    if firewall == "auto":
        for port in ("80/tcp", "443/tcp"):
            run("ufw", "allow", port, "comment", "Pera Panel HTTPS")
    with changing_site(config):
        # When switching domains the old site stays online during validation.
        if not old or old["domain"] != name or not SITE.exists():
            write(CHALLENGE, http_site(name, False).encode())
            reload_nginx()
        # Confirm the challenge path reaches our own webroot before contacting the CA.
        challenge_dir = WEBROOT / ".well-known/acme-challenge"
        challenge_dir.mkdir(parents=True, exist_ok=True)
        token = secrets.token_hex(16)
        test = challenge_dir / token
        try:
            write(test, token.encode())
            probe(f"http://{name}/.well-known/acme-challenge/{token}", name, 80, token)
        finally:
            test.unlink(missing_ok=True)
        try:
            certificate(name, email=email)
        except subprocess.CalledProcessError as exc:
            raise RuntimeError(tr(
                "Certificate request failed. Check the DNS A/AAAA records, inbound TCP 80 and the Certbot output above.",
                "证书申请失败。请检查域名 A/AAAA 记录、TCP 80 入站规则和上方的 Certbot 输出。")) from exc
        CHALLENGE.unlink(missing_ok=True)
        write(SITE, tls_site(name, current).encode())
        reload_nginx()
        verify_https(name)
        install_timer()
        access = old or {"previous_host": config["host"], "previous_secure_cookie": config.get("secure_cookie", False)}
        updated = {**config, "host": "127.0.0.1", "secure_cookie": True, "https": {**access, "domain": name}}
        save(updated)
        if config["host"] != updated["host"] or not config.get("secure_cookie"):
            restart_panel(updated)
        if current != backend(updated):
            write(SITE, tls_site(name, backend(updated)).encode())
            reload_nginx()
        verify_https(name)
    print(tr("Panel ready", "面板已就绪"), f"https://{name}")


def disable(config, uninstall=False):
    if not config.get("https"):
        return
    site_bytes(CHALLENGE)
    updated = dict(config)
    previous = updated.pop("https")
    updated.update(host=previous["previous_host"], secure_cookie=previous["previous_secure_cookie"])
    backend(updated)
    with changing_site(config):
        SITE.unlink(missing_ok=True)
        CHALLENGE.unlink(missing_ok=True)
        if active("nginx.service"):
            reload_nginx()
        run("systemctl", "disable", "--now", TIMER)
        save(updated)
        if not uninstall:
            restart_panel(updated)
    print(tr("Managed HTTPS disabled. Certificates are retained.", "已关闭托管 HTTPS，证书文件已保留。"))


def status(name):
    if not name:
        print(tr("Managed HTTPS is off.", "托管 HTTPS 未启用。"))
        return
    print(f"https://{name}")
    run("openssl", "x509", "-in", str(ACME / "live" / name / "cert.pem"), "-noout", "-enddate", check=False)
    scheduled = active(TIMER) and run("systemctl", "is-enabled", "--quiet", TIMER, check=False).returncode == 0
    print(tr("Automatic renewal", "自动续期"), tr("enabled", "已启用") if scheduled else tr("inactive", "未启用"))
    if scheduled:
        run("systemctl", "list-timers", "--no-pager", TIMER, check=False)
        if run("systemctl", "is-failed", "--quiet", "pera-panel-cert.service", check=False).returncode == 0:
            print(tr("The last renewal check failed. See the log below.",
                     "上次自动续期检查失败，请使用以下命令查看日志。"))
            print("sudo journalctl -u pera-panel-cert.service -n 50")
    else:
        print(tr("Choose option 1 with the current domain to restore automatic renewal.",
                 "请选择 1 并填写当前域名，重新启用自动续期。"))


def menu(config, firewall):
    name = domain_name(config["https"]["domain"]) if config.get("https") else None
    print("\n  Domain & HTTPS / 域名与 HTTPS\n")
    status(name)
    print("""
  1) Set or change domain / 设置或更改域名
  2) Check renewal now / 立即检查续期
  3) Force renewal / 强制续期
  4) Disable HTTPS and restore previous access / 关闭 HTTPS 并恢复原访问方式
  0) Exit / 退出
""")
    choice = input("Choose / 请选择: ").strip()
    if choice in ("", "0"):
        return
    if choice == "1":
        print(tr("Point the domain to this server. Allow TCP 80 and 443 in the cloud firewall.",
                 "请将域名解析到本机，并在云防火墙放行 TCP 80 和 443 端口。"))
        if firewall == "manual":
            print(tr("Also allow both ports in the host firewall.", "还需在本机防火墙放行这两个端口。"))
        else:
            print(tr("Pera will allow TCP 80 and 443 in UFW.", "Pera 将在 UFW 放行 TCP 80 和 443 端口。"))
        target = domain_name(input("Domain / 域名: "))
        email = input("Let's Encrypt email (optional) / 邮箱（可选）: ").strip()
        if email and not re.fullmatch(r"[^@\s-][^@\s]*@[^@\s]+", email):
            raise ValueError(tr("Invalid email address.", "邮箱格式错误。"))
        print(tr("First setup installs Nginx and Certbot, restarts the panel and worlds, and replaces public HTTP access.",
                 "首次设置会安装 Nginx 和 Certbot、重启面板和世界，并关闭原公网 HTTP 入口。"))
        print("Let's Encrypt Subscriber Agreement / 用户协议 https://letsencrypt.org/repository/")
        if input("Agree and enable HTTPS? / 同意协议并启用 HTTPS？ [y/N] ").strip().lower() == "y":
            configure(config, target, email, firewall)
            status(target)
    elif not name:
        raise ValueError(tr("Configure a domain first.", "请先配置域名。"))
    elif choice in ("2", "3"):
        if choice == "3" and input("CA rate limits apply. Force renewal? / 有签发频率限制，确认强制续期？ [y/N] ").lower() != "y":
            return
        renew(name, force=choice == "3")
        status(name)
    elif choice == "4":
        print(tr("This restarts the panel and worlds and may expose unencrypted HTTP again.",
                 "面板和世界将重启，可能重新开放未加密的 HTTP 访问。"))
        print(config["https"]["previous_host"], config["port"])
        if input("Restore previous access? / 恢复原访问方式？ [y/N] ").strip().lower() == "y":
            disable(config)
    else:
        raise ValueError(tr("Unknown selection.", "无效选项。"))


def main():
    global LANGUAGE
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("menu", "renew", "uninstall"))
    parser.add_argument("--firewall", choices=("manual", "auto"), default="manual")
    parser.add_argument("--lang", choices=("zh-CN", "en"), default="en")
    args = parser.parse_args()
    LANGUAGE = args.lang
    os.umask(0o022)
    config = json.loads(CONFIG.read_text(encoding="utf-8"))
    if args.action == "menu":
        menu(config, args.firewall)
    elif args.action == "renew" and config.get("https"):
        renew(domain_name(config["https"]["domain"]))
    elif args.action == "uninstall":
        disable(config, uninstall=True)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, RuntimeError, EOFError, subprocess.CalledProcessError) as exc:
        sys.exit(f"HTTPS: {exc}")
    except KeyboardInterrupt:
        sys.exit(130)
