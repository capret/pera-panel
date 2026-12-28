"""Exercise the root maintenance workflow using temporary files and stubbed host commands."""
import importlib.util
import json
from pathlib import Path
import subprocess
from unittest.mock import Mock

import pytest

ROOT = Path(__file__).parents[1]
spec = importlib.util.spec_from_file_location("panel_https", ROOT / "deploy/https.py")
https = importlib.util.module_from_spec(spec)
spec.loader.exec_module(https)


@pytest.fixture
def host(tmp_path, monkeypatch):
    for key, name in (("SITE", "panel.conf"), ("CHALLENGE", "challenge.conf"), ("ACME", "acme"),
                      ("WEBROOT", "www"), ("CONFIG", "config.json"), ("UNITS", "units")):
        monkeypatch.setattr(https, key, tmp_path / name)
    https.UNITS.mkdir()
    config = {"host": "0.0.0.0", "port": 18080, "secure_cookie": False, "password_hash": "existing",
              "secret_key": "unchanged", "data_dir": "/worlds"}
    https.CONFIG.write_text(json.dumps(config))
    monkeypatch.setattr(https.os, "chown", Mock(), raising=False)
    monkeypatch.setattr(https.shutil, "which", lambda tool: tool)
    monkeypatch.setattr(https.time, "sleep", lambda _: None)
    state = {"calls": [], "timer": False, "bad_probe": None}

    def run(*args, **kwargs):
        state["calls"].append(args)
        output = ""
        code = 0
        if args[0] == "systemctl" and args[-1] == https.TIMER:
            if args[1] in ("is-active", "is-enabled"):
                code = int(not state["timer"])
            elif args[1] in ("enable", "disable"):
                state["timer"] = args[1] == "enable"
        if args[0] == "curl":
            url = args[-1]
            assert "--noproxy" in args and "--resolve" in args and "--insecure" not in args
            if "/.well-known/" in url:
                output = (https.WEBROOT / ".well-known/acme-challenge" / url.rsplit("/", 1)[-1]).read_text()
            elif url.startswith("https://"):
                assert https.SITE.exists() and not https.CHALLENGE.exists()
                output = '{"status":"ok"}'
            else:
                output = '{"status":"ok"}'
            if state["bad_probe"] and state["bad_probe"] in url:
                code = 1
        if args[0] == "certbot" and state.get("reject"):
            raise subprocess.CalledProcessError(1, "certbot")
        return subprocess.CompletedProcess(args, code, output, "")

    monkeypatch.setattr(https, "run", run)
    return state


def config():
    return json.loads(https.CONFIG.read_text())


@pytest.mark.parametrize("value", ["", "127.0.0.1", "localhost", "*.test.com", "https://panel.test.com",
                                   "panel.test.com:443", "x.test.com/path", "-x.com", "a..com", "a.com;\ninclude x",
                                   "$host.com", "x" * 64 + ".com", "x.internal", "例子.com"])
def test_invalid_domain_never_runs_commands(host, value):
    with pytest.raises(ValueError):
        https.configure(config(), value, "", "auto")
    assert not host["calls"]


def test_setup_then_switch_domain_and_restore_without_changing_secrets(host):
    original = config()
    https.configure(original, " Panel.Example.COM ", "", "manual")
    saved = config()
    assert saved["host"] == "127.0.0.1" and saved["secure_cookie"] is True
    assert saved["https"]["domain"] == "panel.example.com"
    assert saved["password_hash"] == original["password_hash"] and saved["port"] == 18080
    site = https.SITE.read_text()
    for text in ("server_name panel.example.com;", "return 301 https://panel.example.com$request_uri;",
                 "proxy_pass http://127.0.0.1:18080;", "client_max_body_size 257m;", "client_body_timeout 120s;",
                 "location ^~ /.well-known/acme-challenge/", "ssl_certificate_key", "if ($host != panel.example.com)"):
        assert text in site
    assert host["timer"] and not https.CHALLENGE.exists()
    assert not any(c[0] == "ufw" for c in host["calls"])
    assert any(c[0] == "certbot" and "--webroot" in c and "--keep-until-expiring" in c for c in host["calls"])
    assert (https.UNITS / https.TIMER).read_bytes() == (ROOT / "deploy" / https.TIMER).read_bytes()
    calls = host["calls"]
    assert next(i for i, c in enumerate(calls) if c[-1] == "https://panel.example.com/healthz") < calls.index(
        ("systemctl", "restart", "pera-panel.service"))
    calls.clear()
    https.configure(saved, "next.example.com", "admin@example.com", "auto")
    assert not any(c[1:2] == ("restart",) for c in calls)
    assert {c[2] for c in calls if c[0] == "ufw"} == {"80/tcp", "443/tcp"}
    assert config()["https"]["domain"] == "next.example.com"
    assert "panel.example.com" not in https.SITE.read_text()
    https.disable(config())
    assert config() == original and not host["timer"]
    assert not https.SITE.exists()


@pytest.mark.parametrize("failure", ["/.well-known/", "certbot", "https://", "http://127.0.0.1:18080"])
def test_first_setup_failure_restores_previous_access(host, failure):
    original = config()
    host.update(bad_probe=failure, reject=failure == "certbot")
    with pytest.raises((RuntimeError, subprocess.CalledProcessError)):
        https.configure(original, "panel.example.com", "", "manual")
    assert config() == original and not https.SITE.exists() and not https.CHALLENGE.exists()
    assert not host["timer"]
    if failure != "http://127.0.0.1:18080":
        assert ("systemctl", "restart", "pera-panel.service") not in host["calls"]


def test_failed_domain_change_preserves_existing_https_and_timer(host):
    https.configure(config(), "first.example.com", "", "manual")
    previous, site = config(), https.SITE.read_bytes()
    host["reject"] = True
    with pytest.raises(RuntimeError, match="Certificate request failed"):
        https.configure(previous, "second.example.com", "", "manual")
    assert config() == previous and https.SITE.read_bytes() == site
    assert host["timer"] and not https.CHALLENGE.exists()


def test_refuses_to_replace_an_existing_site(host):
    https.SITE.write_text("other site")
    with pytest.raises(ValueError, match="unmanaged"):
        https.configure(config(), "panel.example.com", "", "auto")
    assert https.SITE.read_text() == "other site"
    assert not any(c[0] in ("certbot", "ufw") for c in host["calls"])


def test_menu_requires_confirmation_and_reports_timer_status(host, monkeypatch, capsys):
    original = config()
    answers = iter(["1", "panel.example.com", "", "n"])
    monkeypatch.setattr("builtins.input", lambda _: next(answers))
    https.menu(original, "manual")
    assert not host["calls"] and config() == original
    answers = iter(["1", "panel.example.com", "", "y"])
    monkeypatch.setattr(https, "LANGUAGE", "zh-CN")
    https.menu(original, "manual")
    output = capsys.readouterr().out
    assert "https://panel.example.com" in output and "自动续期 已启用" in output
    assert "sudo journalctl -u pera-panel-cert.service" in output
    assert any(c[0] == "openssl" and "-enddate" in c for c in host["calls"])
    answers = iter(["3", "n"])
    host["calls"].clear()
    https.menu(config(), "manual")
    assert not any(c[0] == "certbot" for c in host["calls"])


@pytest.mark.parametrize("changed", [True, False])
def test_renewal_targets_only_this_domain_and_only_reloads_nginx_if_needed(host, changed, monkeypatch):
    monkeypatch.setattr(https, "serving_certificate", Mock(side_effect=[not changed, True]))
    https.renew("panel.example.com")
    request = host["calls"][0]
    assert request[0] == "certbot" and request[request.index("--cert-name") + 1] == "panel.example.com"
    assert request[request.index("--config-dir") + 1] == str(https.ACME)
    assert "--force-renewal" not in request
    assert (("systemctl", "reload", "nginx.service") in host["calls"]) == changed
    assert not any("pera-panel.service" in c for c in host["calls"])


def test_automatic_timer_and_menu_are_installed_separately_from_web_updates():
    timer = (ROOT / "deploy" / https.TIMER).read_text()
    assert "OnCalendar=*-*-* 00,12:00:00" in timer and "Persistent=true" in timer
    service = (ROOT / "deploy/pera-panel-cert.service").read_text()
    assert "pera-panel-maintenance.lock" in service and "/deploy/https.py renew" in service
    assert "restart" not in service and "force" not in service
    assert "14) COMMAND=https" in (ROOT / "install.sh").read_text(encoding="utf-8")
