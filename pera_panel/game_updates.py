"""Check the public DST release independently of SteamCMD and browser sessions."""
from datetime import datetime, timezone
from http.client import HTTPException
import json
import logging
import re
import threading
import time
from urllib.request import Request, urlopen

from .storage import PanelError, write_json


BUILDS = "https://s3.amazonaws.com/dstbuilds/builds.json"
RELEASES = "https://kleiforums.com/game-updates/dst/"
MAX_BYTES = 512 * 1024
INTERVALS = (15, 30, 60, 180, 360, 720, 1440)


def version(value):
    if isinstance(value, (int, str)) and re.fullmatch(r"[1-9][0-9]{4,9}", str(value).strip()):
        return int(value)
    raise ValueError("Invalid DST version")


def installed_version(game):
    try:
        with (game / "version.txt").open("rb") as stream:
            data = stream.read(65)
        return version(data.decode("utf-8-sig")) if len(data) <= 64 else None
    except (OSError, ValueError):
        return None


def fetch(url):
    request = Request(url, headers={"User-Agent": "Pera-Panel/0.1"})
    with urlopen(request, timeout=8) as response:
        data = response.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ValueError("Release information too large")
    return data.decode("utf-8")


def latest_version():
    # Steam app build IDs are a different numbering system from DST's version.txt.
    try:
        data = json.loads(fetch(BUILDS))
        releases = data.get("release") if isinstance(data, dict) else None
        if isinstance(releases, list) and releases:
            return version(releases[-1])
    except (HTTPException, OSError, ValueError):
        pass
    # Klei's list contains both release and test entries. Match a marked
    # release with a Release badge, never a Test or beta listing.
    page = fetch(RELEASES)
    match = re.search(r"""<a\s[^>]*href=['"][^'"]*/game-updates/dst/([0-9]+)-r[0-9]+/['"][^>]*\sdata-currentRelease\b""",
                      page, re.I)
    if not match or not re.search(r">\s*Release\s*</span>", page[match.end():].split("</a>", 1)[0], re.I):
        raise ValueError("No stable DST release found")
    return version(match[1])


def timestamp(seconds):
    return datetime.fromtimestamp(seconds, timezone.utc).isoformat()


def valid_settings(data):
    return (isinstance(data, dict) and set(data) == {"auto_update", "interval_minutes"}
            and type(data["auto_update"]) is bool and type(data["interval_minutes"]) is int
            and data["interval_minutes"] in INTERVALS)


class GameUpdates:
    """One scheduler per panel. Network I/O runs outside the service's operation lock."""

    def __init__(self, service):
        self.service = service
        self.path = service.store.root / "game-updates.json"
        self.settings = {"auto_update": True, "interval_minutes": 60}
        if self.path.exists():
            try:
                saved = json.loads(self.path.read_text(encoding="utf-8"))
                if not valid_settings(saved):
                    raise ValueError("Invalid game update settings")
                self.settings = saved
            except (OSError, ValueError):
                logging.exception("Disabling automatic game updates due to unreadable preferences")
                self.settings["auto_update"] = False
        # Recovery belongs to a world, independently of the release or the next update job.
        self.recovery_path = service.store.root / "game-update-recovery.json"
        self.recovery_world_ids = set()
        if self.recovery_path.exists():
            try:
                saved = json.loads(self.recovery_path.read_text(encoding="utf-8"))
                if not isinstance(saved, list) or not all(
                        isinstance(item, str) and re.fullmatch(r"[a-f0-9]{12}", item) for item in saved):
                    raise ValueError("Invalid game update recovery data")
                self.recovery_world_ids = set(saved)
            except (OSError, ValueError):
                logging.exception("Could not load game update recovery notices")
        self.latest = self.last_checked = self.next_check = None
        self.checking = self.failed = self.requested = False
        self.reason = None
        self.wake = threading.Event()

    def set_recovery(self, identifier, *, required):
        with self.service.lock:
            if (identifier in self.recovery_world_ids) == required:
                return
            if required:
                self.recovery_world_ids.add(identifier)
            else:
                self.recovery_world_ids.discard(identifier)
            try:
                write_json(self.recovery_path, sorted(self.recovery_world_ids))
            except OSError:
                # Keep the notice in memory without masking the original operation's result.
                logging.exception("Could not save game update recovery notices")

    def status(self):
        with self.service.lock:
            current = installed_version(self.service.store.game)
            available = current is not None and self.latest is not None and current < self.latest
            return {**self.settings, "current": current, "latest": self.latest, "available": available,
                    "last_checked": self.last_checked, "next_check": timestamp(self.next_check) if self.next_check else None,
                    "checking": self.checking or self.requested, "failed": self.failed,
                    "recovery_world_ids": sorted(self.recovery_world_ids),
                    "reason": self.reason if available and self.settings["auto_update"] else None}

    def configure(self, data):
        if not valid_settings(data):
            raise PanelError("Choose a valid game update schedule.")
        with self.service.lock:
            if self.service.busy or self.service.closing:
                raise PanelError("Another operation is in progress. Wait for it to finish.", 409)
            write_json(self.path, data)
            self.settings = dict(data)
            self.reason = None
            self.next_check = time.time() + data["interval_minutes"] * 60
            self.wake.set()
            return self.status()

    def request_check(self):
        with self.service.lock:
            if not self.checking:
                self.requested = True
                self.wake.set()
            return self.status()

    def start(self):
        threading.Thread(target=self._loop, name="pera-game-versions", daemon=True).start()

    def _loop(self):
        while not self.service.closing:
            with self.service.lock:
                self.wake.clear()
                remaining = (self.next_check or 0) - time.time()
                scheduled = remaining <= 0
                if scheduled or self.requested:
                    self.requested = False
                    self.checking = True
            if not self.checking:
                self.wake.wait(min(remaining, 60))
                continue
            try:
                self.check(scheduled)
            except Exception:
                logging.exception("Could not schedule DST update")
                with self.service.lock:
                    self.failed = True
            finally:
                with self.service.lock:
                    self.checking = False
                    if scheduled:
                        self.next_check = time.time() + self.settings["interval_minutes"] * 60

    def check(self, scheduled):
        try:
            latest = latest_version()
        except (HTTPException, OSError, ValueError) as exc:
            logging.warning("Could not check the latest DST release: %s", exc)
            with self.service.lock:
                self.failed = True
            return
        service = self.service
        with service.lock:
            self.failed = False
            self.latest = latest
            self.last_checked = timestamp(time.time())
            current = installed_version(service.store.game)
            if not scheduled or service.closing or not self.settings["auto_update"] or not current or current >= latest:
                return
            if service.busy or service.upload_lock.locked():
                self.reason = "busy"
                return
            status = service.maintenance.status()
            if not status["available"] or (status["job"] or {}).get("state") == "running":
                self.reason = "updater"
                return
            identifier = service.runtime.world_id if service.runtime.active() else None
            self.reason = "checking"
            service.submit("Scheduled game update", lambda: self._install(latest, identifier), world_id=identifier)

    def _defer(self, reason):
        self.reason = reason
        return {"deferred": True, "reason": reason}

    def _install(self, latest, identifier):
        service = self.service
        runtime = service.runtime
        current = installed_version(service.store.game)
        if service.closing or not current or current >= latest:
            return self._defer(None)
        service.resume_after_operation = identifier
        stopped = False
        try:
            if identifier:
                if not runtime.active(identifier):
                    return self._defer("unknown")
                result = runtime.stop_if_empty(identifier)
                if result != "empty":
                    return self._defer(result)
            if runtime.active():
                return self._defer("unknown")
            if service.closing:
                return self._defer(None)
            stopped = identifier is not None
            return self._update_stopped_game(latest, identifier)
        except Exception:
            if stopped and not runtime.active(identifier):
                self.set_recovery(identifier, required=True)
            elif self.reason == "checking":
                self.reason = "stop_failed"
            raise
        finally:
            service.resume_after_operation = None

    def _update_stopped_game(self, latest, identifier):
        service = self.service
        self.reason = "updating"
        try:
            job = service.maintenance.start("game")["job"]
        except PanelError as exc:
            # An explicit refusal leaves the game files untouched. Never
            # start a world after an ambiguous handoff or a failed install.
            self.reason = "updater"
            status = service.maintenance.status()
            if (exc.status == 409 and identifier and status["available"] and not service.closing
                    and (status["job"] or {}).get("state") != "running"):
                service.start(identifier)
            raise
        while not service.shutdown_event.wait(2):
            status = service.maintenance.status()
            if not status["available"]:
                self.reason = "updater"
                continue
            self.reason = "updating"
            result = status["job"] or {}
            if result.get("id") != job["id"] or result.get("target") != "game":
                break
            if result.get("state") == "running":
                continue
            if result.get("state") == "completed" and (installed_version(service.store.game) or 0) >= latest:
                self.reason = None
                if identifier and not service.closing:
                    service.start(identifier)
                return
            break
        if not service.closing:
            self.reason = "failed"
            raise PanelError("The game update could not be verified. Check Update output before starting a world.")
        return self._defer(None)
