"""Scheduled DST updates use live shard evidence and the fixed maintenance command."""
import io
import json
from pathlib import Path
import re
import shutil
import subprocess
import threading
import time
from unittest.mock import Mock

import pytest

from pera_panel import game_updates
from pera_panel.game_updates import GameUpdates, installed_version, latest_version
from pera_panel.runtime import Runtime
from pera_panel.service import Service
from pera_panel.storage import PanelError, write_json
from test_web import wait_job


@pytest.mark.skipif(not shutil.which("node"), reason="Node is needed for frontend logic checks")
def test_dashboard_version_controls():
    result = subprocess.run([shutil.which("node"), "--test", str(Path(__file__).with_name("game-updates.test.cjs"))],
                            capture_output=True, text=True, encoding="utf-8")
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.fixture
def versions(service, monkeypatch):
    service.store.game.mkdir(parents=True, exist_ok=True)
    path = service.store.game / "version.txt"
    path.write_text("768736\n")
    monkeypatch.setattr(game_updates, "latest_version", lambda: 768999)
    return path


def test_stable_release_only_and_fallback(monkeypatch):
    primary = b'{"release":["768736","768999"],"updatebeta":["999999"]}'
    fallback = b"""<a href='/game-updates/dst/999999-r123/'>Test</a>
    <a href='https://kleiforums.com/game-updates/dst/768999-r2867/' class='cRelease' data-currentRelease><span>Release</span></a>
    <a href='/game-updates/dst/768736-r2866/' class='cRelease' data-currentRelease>"""
    fetch = Mock(side_effect=[io.BytesIO(primary), OSError(), io.BytesIO(fallback),
                             io.BytesIO(b'{"release":["bad"]}'), io.BytesIO(b'Access denied')])
    monkeypatch.setattr(game_updates, "urlopen", fetch)
    assert latest_version() == 768999
    assert latest_version() == 768999
    with pytest.raises(ValueError):
        latest_version()
    assert fetch.call_args_list[0].args[0].full_url == game_updates.BUILDS
    assert fetch.call_args_list[2].args[0].full_url == game_updates.RELEASES


@pytest.mark.parametrize("raw", [b"", b"1.2.3", b"0", b"768999\n123", b"\xff", b"1" * 65])
def test_missing_or_invalid_version(tmp_path, raw):
    assert installed_version(tmp_path) is None
    (tmp_path / "version.txt").write_bytes(raw)
    assert installed_version(tmp_path) is None


def test_schedule_api_and_persistence(client, auth, service, versions):
    path = "/api/game-updates"
    settings = {"interval_minutes": 30, "auto_update": False}
    assert client.put(path, json=settings).status_code == 403
    assert client.post(path + "/check").status_code == 403
    for bad in ({}, {**settings, "command": "update"}, {**settings, "interval_minutes": 5},
                {**settings, "auto_update": "false"}, {**settings, "interval_minutes": 30.0}):
        assert client.put(path, json=bad, headers=auth).status_code == 400
    result = client.put(path, json=settings, headers=auth)
    assert result.status_code == 200
    assert GameUpdates(service).settings == settings
    assert json.loads(service.game_updates.path.read_text()) == settings
    service.game_updates.check(scheduled=True)
    status = client.get("/api/status").json["game_updates"]
    assert status["current"] == 768736 and status["latest"] == 768999 and status["available"]
    assert status["last_checked"] and status["next_check"]
    assert not service.jobs
    assert client.post(path + "/check", headers=auth).status_code == 202
    assert client.get("/api/status").json["game_updates"]["checking"]
    client.post("/api/logout", headers=auth)
    assert client.put(path, json=settings).status_code == 401
    assert client.post(path + "/check").status_code == 401


def test_schedule_clock_repeats_without_an_open_dashboard(service, versions, monkeypatch):
    scheduler = service.game_updates
    scheduler.configure({"interval_minutes": 30, "auto_update": False})
    clock = [scheduler.next_check - 120]
    monkeypatch.setattr(game_updates, "time", Mock(time=lambda: clock[0]))
    checks = []

    def check_release():
        checks.append(clock[0])
        if len(checks) == 2:
            service.closing = True
        return 768999

    def advance(seconds):
        clock[0] += seconds
        assert clock[0] <= limit

    first = scheduler.next_check
    limit = first + 1800
    monkeypatch.setattr(game_updates, "latest_version", check_release)
    monkeypatch.setattr(scheduler.wake, "wait", advance)
    scheduler._loop()
    assert checks == [first, first + 1800]
    assert not service.jobs


def test_checks_run_off_request_thread_without_browser_or_duplicate_probes(service, client, auth, versions, monkeypatch):
    started, release = threading.Event(), threading.Event()

    def slow_release():
        started.set()
        assert release.wait(3)
        return 768999

    fetch = Mock(side_effect=slow_release)
    monkeypatch.setattr(game_updates, "latest_version", fetch)
    scheduler = service.game_updates
    scheduler.start()
    try:
        assert started.wait(2)
        assert client.get("/api/status").json["game_updates"]["checking"]
        client.post("/api/game-updates/check", headers=auth)
        assert not scheduler.requested
    finally:
        release.set()
    deadline = time.monotonic() + 2
    while scheduler.status()["checking"] and time.monotonic() < deadline:
        time.sleep(.01)
    assert scheduler.latest == 768999
    assert scheduler.next_check > time.time()
    fetch.assert_called_once()


@pytest.fixture
def updater(service, versions, monkeypatch):
    state = {"job": None, "outcome": "completed", "write": True, "starts": 0}

    def request(data):
        if data["operation"] == "start":
            assert data["target"] == "game"
            assert not service.runtime.active()
            state["starts"] += 1
            state["job"] = {"state": "running", "target": "game", "id": f"auto-{state['starts']}"}
        elif state["job"] and state["job"]["state"] == "running":
            state["job"]["state"] = state["outcome"]
            if state["write"]:
                versions.write_text("768999")
        return {"job": state["job"]}

    monkeypatch.setattr(service.maintenance, "_request", request)
    monkeypatch.setattr(service.shutdown_event, "wait", lambda _: service.closing)
    return state


def test_manual_check_and_stale_version_never_trigger_update(service, updater, monkeypatch):
    scheduler = service.game_updates
    scheduler.check(scheduled=False)
    assert scheduler.status()["available"]
    monkeypatch.setattr(game_updates, "latest_version", Mock(side_effect=OSError("timeout")))
    scheduler.check(scheduled=True)
    assert scheduler.status()["failed"] and scheduler.latest == 768999
    assert not service.jobs and updater["job"] is None


@pytest.mark.parametrize("local", ["768999", "769000", "unknown"])
def test_only_newer_releases_trigger_installs(service, updater, versions, local):
    versions.write_text(local)
    service.game_updates.check(scheduled=True)
    assert not service.game_updates.status()["available"]
    assert not service.jobs and updater["job"] is None


def test_defers_during_mutation_upload_or_missing_helper(service, updater, monkeypatch):
    scheduler = service.game_updates
    with service.upload_lock:
        scheduler.check(scheduled=True)
        assert scheduler.reason == "busy"
    service.busy = "world-job"
    scheduler.check(scheduled=True)
    service.busy = None
    assert scheduler.reason == "busy"
    monkeypatch.setattr(service.maintenance, "_request", Mock(side_effect=OSError()))
    scheduler.check(scheduled=True)
    assert scheduler.reason == "updater"
    assert not service.jobs and updater["job"] is None


def test_stopped_world_stays_stopped_even_if_autostart(service, updater):
    service.create({"name": "Camp", "autostart": True})
    service.game_updates.check(scheduled=True)
    assert wait_job(service)["state"] == "completed"
    assert updater["job"]["state"] == "completed"
    assert not service.runtime.events and not service.game_updates.status()["available"]
    assert service.game_updates.status()["recovery_world_ids"] == []


def test_failed_update_without_a_running_world_needs_no_recovery(service, updater):
    service.create({"name": "Camp", "autostart": True})
    updater.update(outcome="failed", write=False)
    service.game_updates.check(scheduled=True)
    assert wait_job(service)["state"] == "failed"
    assert service.game_updates.status()["recovery_world_ids"] == []


@pytest.fixture
def active(service, updater, monkeypatch):
    identifier = service.create({"name": "Running camp"})["world_id"]
    service.create({"name": "Other", "autostart": True})
    service.start(identifier)

    def empty(world_id):
        assert world_id == identifier
        service.runtime.stop()
        return "empty"

    monkeypatch.setattr(service.runtime, "stop_if_empty", empty, raising=False)
    return identifier


@pytest.mark.parametrize("reason", ["occupied", "unknown"])
def test_waits_for_empty_then_restarts_only_active_world(service, active, updater, reason, monkeypatch):
    scheduler = service.game_updates
    with monkeypatch.context() as patch:
        patch.setattr(service.runtime, "stop_if_empty", lambda _: reason)
        scheduler.check(scheduled=True)
        assert wait_job(service)["state"] == "deferred"
        assert scheduler.status()["reason"] == reason
        assert scheduler.status()["recovery_world_ids"] == []
        assert updater["job"] is None and service.runtime.events == ["start"]
    scheduler.check(scheduled=True)
    assert wait_job(service)["state"] == "completed"
    assert service.runtime.events == ["start", "stop", "start"]
    assert service.runtime.world_id == active
    assert scheduler.status()["current"] == scheduler.status()["latest"]
    assert scheduler.status()["recovery_world_ids"] == []


@pytest.mark.parametrize("outcome", ["completed", "failed"])
def test_successful_retry_keeps_offline_world_notice_until_manual_start(service, active, updater, outcome, client, auth):
    updater.update(outcome=outcome, write=False)
    service.game_updates.check(scheduled=True)
    assert wait_job(service)["state"] == "failed"
    assert service.runtime.events == ["start", "stop"]
    assert service.game_updates.status()["reason"] == "failed"
    assert service.game_updates.status()["recovery_world_ids"] == [active]

    updater.update(outcome="completed", write=True)
    service.game_updates.check(scheduled=True)
    assert wait_job(service)["state"] == "completed"
    assert updater["starts"] == 2
    assert not service.runtime.active() and service.runtime.events == ["start", "stop"]
    status = client.get("/api/status").json["game_updates"]
    assert status["current"] == status["latest"] == 768999
    assert not status["available"] and status["reason"] is None
    assert status["recovery_world_ids"] == [active]

    service.game_updates = GameUpdates(service)
    service.game_updates.configure({"interval_minutes": 30, "auto_update": False})
    service.game_updates.check(scheduled=False)
    assert service.game_updates.status()["recovery_world_ids"] == [active]
    assert client.post(f"/api/worlds/{active}/actions/start", json={}, headers=auth).status_code == 202
    assert wait_job(service)["state"] == "completed" and service.runtime.active(active)
    assert client.get("/api/status").json["game_updates"]["recovery_world_ids"] == []
    assert GameUpdates(service).status()["recovery_world_ids"] == []


def test_recovery_survives_panel_boot_and_blocks_automatic_resume(service, active, updater):
    updater.update(outcome="failed", write=False)
    service.game_updates.check(scheduled=True)
    assert wait_job(service)["state"] == "failed"
    other = next(w["id"] for w in service.store.all() if w["id"] != active)
    service.configure(other, {"autostart": False})
    service.configure(active, {"autostart": True})
    service.close()
    write_json(service.store.root / "resume.json", {"world_id": active})
    restarted = Service(service.store.root, service.store.game, type(service.runtime))
    try:
        restarted.autostart()
        assert not restarted.busy and not restarted.runtime.events
        assert restarted.game_updates.status()["recovery_world_ids"] == [active]
        restarted.start(active)
        assert restarted.game_updates.status()["recovery_world_ids"] == []
    finally:
        restarted.close()


def test_other_world_and_failed_manual_start_do_not_clear_recovery(service, active, updater):
    updater.update(outcome="failed", write=False)
    service.game_updates.check(scheduled=True)
    assert wait_job(service)["state"] == "failed"
    other = next(w["id"] for w in service.store.all() if w["id"] != active)
    service.start(other)
    with pytest.raises(PanelError, match="Stop the active world first"):
        service.start(active)
    assert service.game_updates.status()["recovery_world_ids"] == [active]
    service.delete(active, "Running camp")
    assert GameUpdates(service).status()["recovery_world_ids"] == []


def test_failed_restart_after_verified_update_needs_recovery(service, active, updater, monkeypatch):
    monkeypatch.setattr(service.runtime, "start", Mock(side_effect=OSError("start failed")))
    service.game_updates.check(scheduled=True)
    assert wait_job(service)["state"] == "failed"
    assert not service.game_updates.status()["available"]
    assert service.game_updates.status()["recovery_world_ids"] == [active]


def test_graceful_stop_failure_prevents_install(service, active, updater):
    service.runtime.fail_stop = True
    service.game_updates.check(scheduled=True)
    assert wait_job(service)["state"] == "failed"
    assert updater["job"] is None
    assert service.game_updates.status()["reason"] == "stop_failed"
    assert service.game_updates.status()["recovery_world_ids"] == []


def test_rejected_update_resumes_original_world(service, active, updater, monkeypatch):
    def reject(data):
        if data["operation"] == "start":
            return {"job": None, "error": "lock unavailable"}
        return {"job": None}

    monkeypatch.setattr(service.maintenance, "_request", reject)
    service.game_updates.check(scheduled=True)
    assert wait_job(service)["state"] == "failed"
    assert service.runtime.active(active)
    assert service.runtime.events == ["start", "stop", "start"]
    assert service.game_updates.status()["recovery_world_ids"] == []


@pytest.fixture
def shards(service, monkeypatch):
    identifier = service.create({"name": "Test", "caves": True})["world_id"]
    runtime = Runtime(service.store)
    runtime.world_id = identifier
    monkeypatch.setattr("pera_panel.runtime.CLIENT_TIMEOUT", .03)
    runtime.stop = Mock()
    for name in ("Master", "Caves"):
        process = Mock()
        process.poll.return_value = None
        process.stdin.closed = False
        process.responses = ["empty"] * 3
        runtime.processes[name] = process

        def respond(command, process=process, name=name):
            match = re.search(r"PERA_IDLE_([0-9a-f]+):", command)
            if not match:
                return
            token = match[1]
            reply = f"[00:05:00]: PERA_IDLE_{token}:"
            runtime._record_clients(process, identifier, name, reply + process.responses.pop(0))

        process.stdin.write.side_effect = respond
    return runtime, identifier


def test_all_shards_confirm_empty_before_shutdown(shards):
    runtime, identifier = shards
    assert runtime.stop_if_empty(identifier) == "empty"
    runtime.stop.assert_called_once_with()
    for process in runtime.processes.values():
        commands = [call.args[0] for call in process.stdin.write.call_args_list]
        assert len(commands) == 3
        assert all("GetClientTable" in cmd and "v.performance==nil" in cmd for cmd in commands)
        assert "SetAllowIncomingConnections(false)" in commands[1]


@pytest.mark.parametrize("shard,round_number", [("Master", 0), ("Caves", 0), ("Master", 1), ("Caves", 2)])
def test_never_stops_if_a_player_joins_during_check(shards, shard, round_number):
    runtime, identifier = shards
    runtime.processes[shard].responses[round_number] = "occupied"
    assert runtime.stop_if_empty(identifier) == "occupied"
    runtime.stop.assert_not_called()
    for process in runtime.processes.values():
        if round_number:
            assert "SetAllowIncomingConnections(true)" in process.stdin.write.call_args.args[0]
        else:
            assert "SetAllowIncomingConnections" not in process.stdin.write.call_args.args[0]


def test_no_shard_answer_or_incomplete_world_is_never_empty(shards):
    runtime, identifier = shards
    caves = runtime.processes["Caves"]

    def fake(command):
        token = re.search(r"PERA_IDLE_([0-9a-f]+):", command)[1]
        line = f"[00:00:33]: PERA_IDLE_{token}:empty"
        runtime._record_clients(Mock(), identifier, "Caves", line)
        runtime._record_clients(caves, identifier, "Caves", line.replace(token, "0" * 32))
        runtime._record_clients(caves, identifier, "Caves", "[00:00:33]: [Say] " + line)
        runtime._record_clients(caves, identifier, "Caves", "[00:00:33]: RemoteCommandInput: " + command)

    caves.stdin.write.side_effect = fake
    assert runtime.stop_if_empty(identifier) == "unknown"
    caves.poll.return_value = 1
    assert runtime.stop_if_empty(identifier) == "unknown"
    del runtime.processes["Caves"]
    assert runtime.stop_if_empty(identifier) == "unknown"
    runtime.stop.assert_not_called()
