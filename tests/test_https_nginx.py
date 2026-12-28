"""Optional Linux integration test using local ports and a temporary test certificate."""
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from functools import partial
import os
import shutil
import socket
import subprocess
import sys
import threading
import time

import pytest

from test_https import https


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@pytest.mark.skipif(sys.platform != "linux" or not all(shutil.which(cmd) for cmd in ("openssl", "nginx", "curl")),
                    reason="Requires Linux with Nginx, OpenSSL and curl")
def test_real_proxy_redirect_challenge_and_health(tmp_path, monkeypatch):
    if os.getuid() == 0:
        pytest.skip("Run the local proxy test as an unprivileged user")
    name = "panel.example.com"
    monkeypatch.setattr(https, "ACME", tmp_path / "acme")
    monkeypatch.setattr(https, "WEBROOT", tmp_path / "webroot")
    live = https.ACME / "live" / name
    live.mkdir(parents=True)
    cert = live / "fullchain.pem"
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
                    "-keyout", str(live / "privkey.pem"), "-out", str(cert), "-subj", f"/CN={name}",
                    "-addext", f"subjectAltName=DNS:{name}"], check=True, capture_output=True)
    challenge = https.WEBROOT / ".well-known/acme-challenge/test"
    challenge.parent.mkdir(parents=True)
    challenge.write_text("token")
    panel = tmp_path / "panel"
    panel.mkdir()
    (panel / "healthz").write_text('{"status":"ok"}')
    with ThreadingHTTPServer(("127.0.0.1", 0), partial(SimpleHTTPRequestHandler, directory=panel)) as backend:
        thread = threading.Thread(target=backend.serve_forever, daemon=True)
        thread.start()
        http, tls = free_port(), free_port()
        while tls == http:
            tls = free_port()
        site = https.tls_site(name, f"127.0.0.1:{backend.server_port}")
        site = site.replace("listen 80;", f"listen 127.0.0.1:{http};")
        site = site.replace("listen 443 ssl;", f"listen 127.0.0.1:{tls} ssl;")
        site = "\n".join(line for line in site.splitlines() if "listen [::]" not in line)
        # No system configuration, system logs, public listeners, or privileged ports.
        conf = tmp_path / "nginx.conf"
        conf.write_text("""pid nginx.pid;
error_log stderr;
events {}
http {
    access_log off;
    client_body_temp_path body;
    proxy_temp_path proxy;
    fastcgi_temp_path fastcgi;
    uwsgi_temp_path uwsgi;
    scgi_temp_path scgi;
""" + site + "\n}\n")
        cmd = ["nginx", "-p", f"{tmp_path}/", "-c", str(conf), "-e", "stderr"]
        subprocess.run([*cmd, "-t"], check=True)
        process = subprocess.Popen([*cmd, "-g", "daemon off;"])
        try:
            for _ in range(50):
                try:
                    with socket.create_connection(("127.0.0.1", http), timeout=.2):
                        break
                except OSError:
                    time.sleep(.05)
            curl = ["curl", "-q", "--silent", "--show-error", "--max-time", "3", "--noproxy", "*",
                    "--resolve", f"{name}:{http}:127.0.0.1", "--resolve", f"{name}:{tls}:127.0.0.1"]
            assert subprocess.check_output([*curl, "-f", f"http://{name}:{http}/.well-known/acme-challenge/test"]) == b"token"
            assert subprocess.check_output([*curl, "-o", os.devnull, "-w", "%{redirect_url}",
                                            f"http://{name}:{http}/overview"]) == b"https://panel.example.com/overview"
            assert subprocess.check_output([*curl, "-f", "--cacert", str(cert),
                                            f"https://{name}:{tls}/healthz"]) == b'{"status":"ok"}'
        finally:
            process.terminate()
            process.wait(timeout=5)
            backend.shutdown()
            thread.join(timeout=2)
