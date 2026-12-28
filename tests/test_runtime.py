import configparser
import subprocess
import sys
import time
from threading import Thread
from unittest.mock import MagicMock

import pytest

from pera_panel.runtime import Runtime
from pera_panel.storage import PanelError, Store, atomic_write, validate_world


@pytest.fixture
def runtime(tmp_path):
    store = Store(tmp_path / "data", tmp_path / "game")
    fake = tmp_path / "fake_dst.py"
    atomic_write(fake, '''import pathlib, re, sys, time
if "-only_update_server_mods" in sys.argv:
    print("Workshop update complete", flush=True)
    while pathlib.Path(sys.argv[1]).with_suffix(".mods-block").exists():
        time.sleep(.02)
    if pathlib.Path(sys.argv[1]).with_suffix(".mods-fail").exists():
        print("Mod update failed", flush=True)
        sys.exit(7)
    if pathlib.Path(sys.argv[1]).with_suffix(".mods-wait-eof").exists():
        print("Shutting down", flush=True)
        sys.stdin.read()
        print("Updater EOF received; exiting", flush=True)
    sys.exit(0)
print("Booted fake DST; token private-test-token", flush=True)
pause_setting = pathlib.Path(sys.argv[1]).with_suffix(".pause-setting")
if pause_setting.exists():
    print("[00:00:01]:   PauseWhenEmpty: " + pause_setting.read_text(), flush=True)
if pathlib.Path(sys.argv[1]).with_suffix(".sim-paused").exists():
    print("[00:00:28]: Sim paused", flush=True)
for line in sys.stdin:
    print(line.strip(), flush=True)
    marker = re.search("PERA_IDLE_[0-9a-f]+:", line)
    if marker:
        state = "occupied" if pathlib.Path(sys.argv[1]).with_suffix(".player").exists() else "empty"
        print("[00:01:00]: " + marker[0] + state, flush=True)
    if line.startswith("TheNet:SetServerPaused"):
        print("[00:00:02]: Server " + ("Paused" if "true" in line else "Unpaused"), flush=True)
    if line.startswith("c_shutdown"):
        print("Shutting down", flush=True)
        if pathlib.Path(sys.argv[1]).with_suffix(".wait-eof").exists():
            sys.stdin.read()
            print("Console EOF received; exiting", flush=True)
        pathlib.Path(sys.argv[1]).write_text("saved")
        break
''')

    class FakeBinaryRuntime(Runtime):
        def binary(self):
            return fake

        def arguments(self, world, shard):
            return [sys.executable, "-u", str(fake), str(tmp_path / (shard + ".saved"))]

    instance = FakeBinaryRuntime(store)
    yield instance
    instance.shutdown()


def test_automatic_update_guard_uses_live_replies_from_both_processes(runtime, tmp_path):
    world = validate_world({"name": "Update test", "token": "abc", "caves": True})
    runtime.start(world)
    player = tmp_path / "Caves.player"
    player.touch()
    assert runtime.stop_if_empty(world["id"]) == "occupied"
    assert runtime.active()
    player.unlink()
    assert runtime.stop_if_empty(world["id"]) == "empty"
    assert not runtime.active()
    for name in ("Master", "Caves"):
        assert (tmp_path / (name + ".saved")).read_text() == "saved"


def test_real_pipes_paired_start_save_announce_and_graceful_stop(runtime, tmp_path):
    world = validate_world({"name": "Fake", "token": "private-test-token", "caves": True})
    runtime.store.write_world(world)
    runtime.start(world)
    assert runtime.status(world["id"])["state"] == "running"
    assert len(runtime.status(world["id"])["shards"]) == 2
    runtime.command(world["id"], "save")
    runtime.command(world["id"], "announce", 'Hello "survivors"!')
    with pytest.raises(PanelError, match="Stop the active"):
        runtime.start(world)
    runtime.stop()
    for shard in ("Master", "Caves"):
        assert (tmp_path / f"{shard}.saved").read_text() == "saved"
        log = runtime.log(world["id"], shard)
        assert "c_save()" in log
        assert "private-test-token" not in log
        assert "[redacted]" in log
    assert "c_announce" in runtime.log(world["id"], "Master")
    assert not runtime.active()


def test_pause_and_resume_wait_for_real_pipe_events_and_reset_on_restart(runtime):
    world = validate_world({"name": "Pause controls", "token": "abc", "caves": True})
    runtime.store.write_world(world)
    runtime.start(world)
    assert runtime.status(world["id"])["pause_state"] == "unknown"
    assert "paused" in runtime.command(world["id"], "pause")["message"]
    assert runtime.status(world["id"])["pause_state"] == "paused"
    assert all(s["pause_state"] == "paused" for s in runtime.status(world["id"])["shards"])
    assert "unpaused" in runtime.command(world["id"], "resume")["message"]
    assert runtime.status(world["id"])["pause_state"] == "unpaused"
    for shard in ("Master", "Caves"):
        assert "TheNet:SetServerPaused(true)" in runtime.log(world["id"], shard)
        assert "TheNet:SetServerPaused(false)" in runtime.log(world["id"], shard)
    old_master = runtime.processes["Master"]
    runtime.stop()
    assert runtime.pause_states == {}
    assert runtime.status(world["id"])["pause_state"] == "stopped"
    runtime.start(world)
    runtime._record_pause_state(old_master, world["id"], "Master", "[00:00:01]: Server Paused")
    assert runtime.status(world["id"])["pause_state"] == "unknown"


def test_native_sim_pause_on_startup_and_reset_after_restart(runtime, tmp_path):
    world = validate_world({"name": "Empty world", "token": "abc", "caves": False})
    marker = tmp_path / "Master.sim-paused"
    marker.touch()
    runtime.start(world)
    old = runtime.processes["Master"]
    assert runtime.status(world["id"])["pause_state"] == "sim_paused"
    runtime.stop()
    marker.unlink()
    runtime.start(world)
    runtime._record_pause_state(old, world["id"], "Master", "[00:00:28]: Sim paused")
    assert runtime.status(world["id"])["pause_state"] == "unknown"


@pytest.mark.parametrize("pause_when_empty", [True, False])
def test_start_applies_saved_empty_world_pause_setting(runtime, pause_when_empty):
    world = validate_world({"name": "Pause", "token": "abc", "pause_when_empty": pause_when_empty})
    runtime.store.write_world({**world, "pause_when_empty": not pause_when_empty})
    runtime.start(world)
    cluster = configparser.ConfigParser()
    cluster.read(runtime.store.world_path(world["id"]) / "cluster.ini")
    assert cluster.getboolean("GAMEPLAY", "pause_when_empty") is pause_when_empty


def test_loaded_pause_settings_come_from_current_processes_and_reset_on_restart(runtime, tmp_path):
    world = validate_world({"name": "Pause", "token": "abc", "pause_when_empty": True})
    for shard, value in (("Master", "false"), ("Caves", "true")):
        (tmp_path / f"{shard}.pause-setting").write_text(value)
    runtime.start(world)
    # Report what each child actually loaded, even if the generated file differs.
    shards = runtime.status(world["id"])["shards"]
    assert {s["name"]: s["loaded_pause_when_empty"] for s in shards} == {"Master": False, "Caves": True}
    old_master = runtime.processes["Master"]
    runtime.stop()
    for shard in ("Master", "Caves"):
        (tmp_path / f"{shard}.pause-setting").unlink()
    runtime.start(world)
    runtime._record_pause_setting(old_master, world["id"], "Master", "[00:00:01]: PauseWhenEmpty: true")
    assert all(s["loaded_pause_when_empty"] is None for s in runtime.status(world["id"])["shards"])
    assert runtime.status("other-world")["shards"] == []
    runtime.stop()
    assert runtime.loaded_pause_settings == {}


def test_pause_setting_rejects_embedded_text_updaters_and_other_worlds(service):
    runtime = Runtime(service.store)
    identifier = service.create({"name": "Camp"})["world_id"]
    process = MagicMock()
    runtime.world_id = identifier
    runtime.processes = {"Master": process}
    runtime._record_pause_setting(process, identifier, "Master", "[00:00:01]:   PauseWhenEmpty: true\r\n")
    for output in (
        "[00:00:02]: [Say] (KU_abcdefgh) Player: PauseWhenEmpty: false",
        '[00:00:02]: RemoteCommandInput: "print(\"PauseWhenEmpty: false\")"',
        "PauseWhenEmpty: false",
        "[00:00:02]: PauseWhenEmpty: false extra",
        "[00:00:02]: Server Unpaused",
    ):
        runtime._record_pause_setting(process, identifier, "Master", output)
    runtime._record_pause_setting(process, identifier, "Mods", "[00:00:02]: PauseWhenEmpty: false")
    runtime._record_pause_setting(process, "other-world", "Master", "[00:00:02]: PauseWhenEmpty: false")
    assert runtime.loaded_pause_settings == {"Master": True}
    process.stdin.write.assert_not_called()


def test_mod_update_finishes_before_shards_start(runtime):
    world = validate_world({"name": "Mods", "token": "abc", "mods": [{"id":"378160973"}]})
    runtime.store.write_world(world)
    runtime.start(world)
    assert "Workshop update complete" in runtime.log(world["id"], "Mods")
    assert runtime.updater is None
    assert runtime.active()


def test_start_after_stop_and_adding_mod_does_not_wait_for_updater_console(runtime, tmp_path, monkeypatch):
    world = validate_world({"name": "Restart with mods", "token": "abc", "caves": True})
    runtime.store.write_world(world)
    runtime.start(world)
    original_pids = {p.pid for p in runtime.processes.values()}
    runtime.stop()
    world = validate_world({"mods": [{"id": "378160973"}]}, world)
    runtime.store.write_world(world)
    for shard in ("Master", "Caves"):
        (tmp_path / f"{shard}.mods-wait-eof").touch()

    # Use real children and pipes, with a short deadline instead of waiting 15 minutes.
    spawn = runtime._spawn
    updaters = []

    def bounded_spawn(args, world, shard, **kwargs):
        process = spawn(args, world, shard, **kwargs)
        if "-only_update_server_mods" in args:
            updaters.append(process)
            wait = process.wait
            monkeypatch.setattr(process, "wait", lambda timeout=None: wait(timeout=min(timeout or 3, 3)))
        return process

    monkeypatch.setattr(runtime, "_spawn", bounded_spawn)
    runtime.start(world)
    assert len(updaters) == 2
    assert all(p.returncode == 0 for p in updaters)
    assert all(p.stdin is None for p in updaters)
    assert "Updater EOF received; exiting" in runtime.log(world["id"], "Mods")
    assert runtime.active(world["id"])
    assert not original_pids.intersection(p.pid for p in runtime.processes.values())
    # Game shards must still have interactive consoles after the updater exits.
    assert all(p.stdin and not p.stdin.closed for p in runtime.processes.values())
    runtime.command(world["id"], "save")
    runtime.stop()
    assert "c_save()" in runtime.log(world["id"], "Master")
    master_log = runtime.log(world["id"], "Master")
    assert master_log.count("Master process started (PID") == 2
    assert master_log.rfind("Master process started (PID") > master_log.find("Shutting down")


def test_mod_update_status_is_scoped_and_clears_before_game_start(runtime, tmp_path):
    world = validate_world({"name": "Downloading", "token": "abc", "caves": False,
                            "mods": [{"id": "378160973"}]})
    runtime.store.write_world(world)
    gate = tmp_path / "Master.mods-block"
    gate.touch()
    errors = []

    def start():
        try:
            runtime.start(world)
        except Exception as exc:
            errors.append(exc)

    worker = Thread(target=start)
    worker.start()
    try:
        deadline = time.monotonic() + 5
        while not runtime.status(world["id"])["mod_update"] and time.monotonic() < deadline:
            time.sleep(.02)
        status = runtime.status(world["id"])
        assert status["state"] == "stopped"  # No game shard is running yet.
        assert status["mod_update"] == {"shard": "Master"}
        assert runtime.status("abcdef123456")["mod_update"] is None
        assert not runtime.active()
    finally:
        gate.unlink()
        worker.join(timeout=8)
    assert not worker.is_alive() and not errors
    assert runtime.status(world["id"])["mod_update"] is None
    assert runtime.active(world["id"])


def test_failed_mod_update_blocks_game_launch_and_allows_retry(runtime, tmp_path):
    world = validate_world({"name": "Bad mod", "token": "abc", "caves": False,
                            "mods": [{"id": "378160973"}]})
    runtime.store.write_world(world)
    failure = tmp_path / "Master.mods-fail"
    failure.touch()
    with pytest.raises(PanelError, match="Mod download failed"):
        runtime.start(world)
    assert not runtime.active() and not runtime.processes and not runtime.readers
    assert runtime.updater is None and runtime.update_context is None
    assert "Mod update failed" in runtime.log(world["id"], "Mods")
    failure.unlink()
    runtime.start(world)
    assert runtime.active(world["id"])


def test_missing_token_rejected_before_spawn(runtime):
    with pytest.raises(PanelError, match="token"):
        runtime.start(validate_world({"name": "No token"}))
    assert not runtime.processes


def test_native_rollback_sends_only_to_master_and_keeps_processes(runtime):
    world = validate_world({"name": "Native", "token": "abc", "caves": True})
    runtime.store.write_world(world)
    runtime.start(world)
    pids = {shard: process.pid for shard, process in runtime.processes.items()}
    result = runtime.rollback(world["id"], 2)
    assert "requested" in result["message"]
    assert {shard: process.pid for shard, process in runtime.processes.items()} == pids
    assert runtime.active(world["id"])
    assert not list(runtime.store.backups.rglob("backup.json"))
    runtime.stop()
    assert "c_rollback(2)" in runtime.log(world["id"], "Master")
    assert "c_rollback" not in runtime.log(world["id"], "Caves")


@pytest.mark.parametrize("count", [0, -1, 51, True, "1", "1);os.execute('bad')", None])
def test_native_rollback_rejects_invalid_counts(runtime, count):
    world = validate_world({"name": "Native"})
    runtime.store.write_world(world)
    with pytest.raises(PanelError, match="rollback count"):
        runtime.rollback(world["id"], count)


def test_native_rollback_rejects_missing_configured_shards(runtime):
    world = validate_world({"name": "Native", "caves": True})
    runtime.store.write_world(world)
    runtime.world_id = world["id"]
    process = MagicMock()
    process.poll.return_value = None
    runtime.processes = {"Master": process}
    with pytest.raises(PanelError, match="all configured shards"):
        runtime.rollback(world["id"], 1)
    process.stdin.write.assert_not_called()
    runtime.processes = {}


def test_stop_timeout_does_not_force_kill_in_normal_operations(runtime):
    process = MagicMock()
    process.poll.return_value = None
    process.stdin.closed = False
    process.wait.side_effect = subprocess.TimeoutExpired("fake", 60)
    runtime.processes = {"Master": process}
    with pytest.raises(PanelError, match="No backup or restore"):
        runtime.stop()
    process.kill.assert_not_called()
    runtime.processes = {}


def test_stop_delivers_eof_before_waiting_for_console_reader_exit(runtime, tmp_path, monkeypatch):
    world = validate_world({"name": "EOF shutdown", "token": "abc", "caves": True})
    for shard in ("Master", "Caves"):
        (tmp_path / f"{shard}.wait-eof").touch()
    runtime.store.write_world(world)
    runtime.start(world)
    processes = list(runtime.processes.values())
    for process in processes:
        wait = process.wait
        monkeypatch.setattr(process, "wait", lambda timeout=None, wait=wait: wait(timeout=min(timeout or 3, 3)))
    started = time.monotonic()
    runtime.stop()
    assert time.monotonic() - started < 5
    assert not runtime.active()
    for shard in ("Master", "Caves"):
        assert "Console EOF received; exiting" in runtime.log(world["id"], shard)
        assert (tmp_path / f"{shard}.saved").read_text() == "saved"
    assert all(p.stdin.closed and p.returncode == 0 for p in processes)


def test_console_action_rejected_after_shutdown_input_is_closed(runtime):
    world = validate_world({"name": "Exiting", "token": "abc", "caves": False})
    runtime.store.write_world(world)
    process = MagicMock()
    process.poll.return_value = None
    process.stdin.closed = True
    runtime.world_id = world["id"]
    runtime.processes = {"Master": process}
    with pytest.raises(PanelError, match="console disconnected"):
        runtime.command(world["id"], "save")
    process.stdin.write.assert_not_called()
    runtime.processes = {}
