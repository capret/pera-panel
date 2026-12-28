# Pera Panel

A self-hosted **Don’t Starve Together** server manager for **Ubuntu 22.04+ / Debian 12+, x86_64, with systemd**. One installer sets up SteamCMD, the DST dedicated server, and a Flask + Waitress dashboard. Run the same script again, or `sudo pera-panel`, for an interactive maintenance menu.

## What it does

- Creates separate saved worlds with surface and optional caves. **One world runs at a time**, using fixed ports.
- Starts, gracefully stops, restarts, saves, pauses/resumes, and announces to the game.
- Configures name, password, game mode, player slots, PvP, pause when empty, world generation, and startup at boot.
- Adds/enables/disables Steam Workshop mods and edits their configuration options as JSON. Both shards receive the same mod configuration.
- Manages in-game administrators (OP), banned users, and whitelisted users by Klei ID.
- Shows process status, DST-reported pause state, exit codes, uptime, game memory, host resources, recent operations, and rotating shard/mod logs.
- Makes consistent backups after stopping both shards; restores both together and creates a safety backup first.
- Replaces a world from an uploaded local save ZIP, optionally inheriting Workshop mod settings (on by default).
- Updates or reinstalls software while preserving worlds, backups, and admin credentials.
- Triggers game and panel updates from **Server overview → Software updates**, with update output and automatic reconnection.
- Uses a generated admin password, hashed credentials, CSRF protection, login throttling, and an unprivileged systemd service.
- Supports Simplified Chinese and English on the login page and throughout the dashboard. The language selector remembers your preference in this browser and preserves unsaved form edits. The initial language follows your browser; world names, custom backup labels, mod option keys, and raw game logs remain unchanged.

**Rollback means restoring a panel backup**, not selecting an arbitrary in-game day. “Save game now” requests a native save; use “Create backup” to make a restore point. World generation happens on the first game start. The UI reports process health, not Steam lobby reachability or live player counts.

## Install by uploading the project

Copy the entire project to your server, for example `/home/ubuntu/pera-panel`, then run:

```bash
cd /home/ubuntu/pera-panel
sudo bash install.sh install
```

Before installing, the script guides you through language, panel address/port, and firewall settings. Press Enter to accept **0.0.0.0:8080** and **automatic UFW setup**. It detects SSH ports and lets you specify an additional SSH port to preserve. Choose `manual` if you manage your firewall separately. The maintenance menu includes Chinese and English labels.

The installer downloads the game through SteamCMD with anonymous login (app `343050`), creates the `pera-panel` system user, and prints a generated password for username **admin**. Existing credentials, game downloads, and worlds are retained when you rerun installation. Existing bind/port settings become the setup defaults; ordinary updates keep them without prompting.

For unattended setup, explicit arguments or environment variables supply the same defaults:

```bash
sudo bash install.sh install --yes --bind 0.0.0.0 --port 8080 --firewall auto --ssh-port 22 --lang zh-CN
# Equivalent defaults: PERA_BIND, PERA_PORT, PERA_FIREWALL, PERA_SSH_PORT, PERA_LANG
```

The panel port must be 1024–65535. Setup currently accepts IPv4 bind addresses. To change networking after installation, run `sudo pera-panel configure` or select **13) Network setup / 网络设置**. Your administrator credentials remain unchanged.

Keep the uploaded source directory: panel updates reuse it. Upload changed code there, then run `sudo pera-panel update-panel`.

## Updates from the dashboard

**Server overview → Software updates** shows the current DST version from `/opt/pera-panel/game/version.txt` alongside the latest stable version from the [DST release feed](https://s3.amazonaws.com/dstbuilds/builds.json). [Klei’s update page](https://kleiforums.com/game-updates/dst/) serves as a fallback. **Check now** refreshes those numbers without installing anything. If both sources fail, Pera marks the last known result as stale and skips automatic installation.

### Scheduled game updates

By default Pera checks on startup and every hour, even when the browser is closed. Change the interval from 15 minutes to one day or clear **Automatically update DST when all worlds are empty** to keep checking without installing. The settings persist in `/var/lib/pera-panel/game-updates.json`. Panel software updates remain manual.

When Pera finds a newer stable game version, it waits for other operations and uploads. Pera manages one running world at a time. It asks Surface and any configured Caves shard for their live client tables only when preparing an automatic installation. If a player is connected, a shard is missing or a reply cannot be verified, the update is deferred until the next scheduled check. The dashboard shows the reason. Ordinary dashboard refreshes do not query game consoles.

After confirming the world is empty, Pera briefly blocks new joins and checks again before requesting a graceful save and shutdown. It runs the existing SteamCMD updater and restarts only the previously running world after the updater succeeds and the installed version is verified. Stopped worlds stay stopped.

If the update or restart fails after Pera stops a world, **Software updates** lists that world under **Offline after a scheduled game update**. A later check can retry the download and show **Up to date** while the world remains offline. The notice survives panel restarts and temporarily overrides **Start at boot** for that world. Review **Recent activity** and **Update output**, then click the world name and choose **Start world** once the game is ready. A successful start or archiving the world clears its notice.

### Manual updates

Choose **Update game** or **Update panel**. Stop running worlds first and wait for other operations/uploads to finish. Manual browser game updates keep the panel online so you can follow SteamCMD output. Worlds remain stopped until you start them. Panel updates disconnect while the service restarts, then reconnect automatically. Update output and the final result survive that restart. Saved worlds, settings, backups, and credentials are preserved. Worlds with **Start at boot** enabled start after a successful panel update unless they are awaiting manual recovery. A failed update leaves them stopped. The updater checks that the panel is available even after a failed download. Console game updates still stop/restart the panel to shut down any running worlds safely.

An existing installation needs one console update to install this capability. Pull the latest project and run `sudo bash install.sh update-panel` from that checkout. New installations enable it automatically. Local development without systemd shows setup guidance and disables the buttons.

Browser panel updates use the root-owned saved source, branch/tag and fallback proxy. GitHub sources fetch the configured ref; local sources redeploy the saved directory, so pull/upload new code there first. Browser updates run without terminal prompts and automatically use the saved proxy if direct GitHub access fails. Change these preferences with the console updater flags below.

If pip cannot install from Tencent’s internal `mirrors.tencentyun.com/pypi/simple` index, Pera retries once using [Tencent’s unified HTTPS mirror](https://cloud.tencent.com/document/product/213/8623). This applies to terminal and dashboard installs and updates. The system pip configuration stays unchanged. Older installers can use this one-time override when the server is empty:

```bash
sudo env PIP_INDEX_URL=https://mirrors.cloud.tencent.com/pypi/simple pera-panel update-panel
```

The web service remains unprivileged with `NoNewPrivileges=true`. A separate socket-activated root service accepts only the two fixed update actions from the panel's Unix account (or root); requests cannot supply commands, URLs, branches, paths, or installer arguments. It shares the console installer's maintenance lock through update and recovery. Root-owned progress is stored in `/var/lib/pera-panel-maintenance/job.json`; diagnostics are also available with `sudo journalctl -u pera-panel-maintenance`. Installation/uninstallation manages its socket and service together with the panel.

## Install from your GitHub repository

```bash
curl -fL https://raw.githubusercontent.com/capret/pera-panel/main/install.sh -o install.sh
sudo bash install.sh install --repo https://github.com/capret/pera-panel.git --ref main
```

The repository URL and branch/tag are saved for future updates. Only public HTTPS GitHub repositories are supported by the remote installer. For a private repository, clone it yourself on the server and use `--source /absolute/path/to/checkout`.

Remote installs and console updates try GitHub directly first. If the clone fails or times out, they offer a proxy fallback, initially [ghfast.top](https://ghfast.top/). In an interactive terminal, press **Enter** to use the saved/default proxy, enter a replacement HTTPS proxy URL, or type **off** to cancel. Invalid URLs prompt again. With `--yes` or without an interactive terminal, the configured proxy is used automatically; a configured `off` disables fallback entirely. The proxy must support Git clone URLs in the form `https://PROXY/https://github.com/OWNER/REPO.git`, as ghfast.top documents.

Each attempt fetches the same repository and branch/tag, with a two-minute limit and a stop after 20 seconds of transfer below 1 KiB/s. The proxy receives the public repository URL and supplies the downloaded source; Git credential helpers and authentication prompts are disabled for these public fetches. The original GitHub URL remains the saved source, so the next update tries GitHub first again. Local `--source` updates do not use the proxy.

The fallback preference, including a replacement entered at the prompt, is saved after a successful deployment. Override it with `PERA_GITHUB_PROXY` or `--github-proxy` (an HTTPS origin without credentials/path, or `off`):

```bash
sudo pera-panel update-panel --github-proxy https://ghfast.top
sudo pera-panel update-panel --github-proxy off
```

An older installed manager does not know this option. To bootstrap it when direct GitHub access fails, download the new installer through the bridge and run it:

```bash
curl -fL --connect-timeout 15 --max-time 120 --proto '=https' --proto-redir '=https' \
  https://ghfast.top/https://raw.githubusercontent.com/capret/pera-panel/main/install.sh -o install.sh
sudo bash install.sh update-panel --repo https://github.com/capret/pera-panel.git --ref main
```

Source fetching and release preparation finish before the running panel is stopped. If both fetches fail, the current release keeps running.

The familiar single-command form is also supported:

```bash
sudo bash -c 'bash <(curl -fsSL https://raw.githubusercontent.com/capret/pera-panel/main/install.sh) install --repo https://github.com/capret/pera-panel.git --ref main'
```

Only execute installer code from a repository you trust. This installer requires root for package installation and service setup; the web app and game run as `pera-panel`.

## Open the panel and create your first world

The installer prints the panel URL after setup and updates. Run `sudo pera-panel status` to check it again without restarting any services. A specific bind address is used directly. With the default `0.0.0.0` bind, Pera checks these sources in order:

1. The SSH server address and local interfaces, skipping common tunnel and container interfaces and the `198.18.0.0/15` range used for synthetic addresses.
2. On recognized Tencent Cloud hosts, the instance’s [public IPv4 metadata](https://cloud.tencent.com/document/product/213/4934). This can identify a VM’s assigned public address even when its network interface has only a private address.
3. Short HTTPS lookups through ipify, icanhazip, IPinfo and ident.me, stopping at the first valid public IPv4. These bypass HTTP proxy settings. A system-wide VPN, Clash TUN or shared NAT can still change the outbound address. Compare any URL labeled **outbound IPv4** with the address in your cloud console.

If lookup fails, Pera prints a local address when available and installation can still finish. Detecting an IP does not check inbound connectivity. NAT may require port forwarding, and the cloud firewall must allow your chosen panel port and game ports.

If you choose a loopback bind (`127.0.0.1`), keep this SSH tunnel running from **your computer**:

```bash
ssh -L 8080:127.0.0.1:8080 ubuntu@YOUR_SERVER_IP
```

1. Open your server’s panel URL (or [http://127.0.0.1:8080](http://127.0.0.1:8080) through the tunnel) and sign in with the printed credentials. Use **Language / 语言** to switch between English and Simplified Chinese.
2. Click **Create a world**. Choose a name, game mode, slots, and whether to include caves.
3. Generate a dedicated server token at [Klei Accounts → Game Servers](https://accounts.klei.com/account/game/servers?game=DontStarveTogether) and paste it into the world form or settings. You need a valid Klei token to start an online world.
4. Add any Workshop mods before the first start, especially world generation mods.
5. Click **Start world**, and check **Live logs** for generation, token authentication, and registration errors. First startup and mod downloads can take several minutes.
6. Find the configured world name in DST’s server browser.

Public binding uses HTTP until you configure a TLS reverse proxy; use HTTPS or the SSH tunnel when sending credentials over an untrusted network.

## Panel domain and automatic HTTPS

Use **14) Domain & HTTPS / 域名与 HTTPS** in `sudo pera-panel`, or run `sudo pera-panel https`. This optional setup runs in the maintenance terminal. It covers one public hostname for Pera and leaves the DST server address and ports unchanged.

1. Create a DNS **A** record such as `panel.example.com` pointing to the server's public IPv4. If you publish an AAAA record, it must also reach this server.
2. Allow inbound **TCP 80 and 443** in the Tencent Cloud security group or Lighthouse firewall. Keep both open. [Let's Encrypt HTTP-01 validation](https://letsencrypt.org/docs/challenge-types/#http-01-challenge) uses port 80 for issuance and renewal. Pera adds both UFW rules in automatic mode. In manual mode, allow both ports in the host firewall yourself.
3. When no one is playing, open menu **14 → 1**. Enter the hostname without a scheme, port or path, optionally enter an email, then review the subscriber agreement and confirm. Pera installs Nginx and Certbot if needed. A different web server already listening on these ports or an existing Nginx site for the same name can prevent setup.
4. Open the printed HTTPS URL. Pera checks the local challenge path and HTTPS proxy before switching the panel to loopback and enabling secure cookies. First setup restarts the panel and interrupts any running world. If a check fails, Pera attempts to restore the previous endpoint. Check DNS, inbound access and Nginx output before retrying.

The **pera-panel-cert.timer** systemd timer checks twice daily with a randomized delay. [Certbot](https://eff-certbot.readthedocs.io/en/stable/using.html#webroot) requests a new certificate when due. Pera checks the certificate served by Nginx and reloads Nginx when needed. Renewals leave the panel and worlds running. Only the current panel domain is managed. Menu **14** shows the certificate expiry, timer status and next check. Use **2** to check now, **3** for a confirmed forced renewal, or **4** to restore the previous bind and cookie settings. Disabling HTTPS can restore public HTTP access. Existing certificates and firewall rules are retained. Disable managed HTTPS before changing the backend bind or port.

```bash
sudo systemctl list-timers pera-panel-cert.timer
sudo journalctl -u pera-panel-cert.service -n 50
```

If you already manage your own reverse proxy, you can continue to use [the manual Nginx example](deploy/nginx.conf.example) with a loopback panel bind and `secure_cookie` enabled.

## Navigation and activity

The **Server overview / 服务器概览** at `/overview` contains host resources, all worlds, and panel-wide activity. Each world has direct routes: `/worlds/<id>/overview`, `/settings`, `/mods`, `/backups`, and `/logs` (the last four share the same `/worlds/<id>` prefix). Tabs support bookmarks, page reloads, and browser Back/Forward. Archived worlds are managed at `/archives`.

Software update output and live shard/mod logs display as plain text. Terminal color/reset codes, titles and cursor controls are hidden, and carriage-return progress output is separated into readable lines. Stored logs remain unchanged; the display cleanup also applies to output saved by older versions.

New jobs keep their world ID and name, including failed jobs and archive deletion. A world's overview shows only its own jobs. Older history without a world ID remains visible on the server overview; it is never guessed to belong to the currently selected world.

## Network ports

Automatic setup installs UFW if needed, adds the panel/game rules and detected/configured SSH ports, then enables UFW. Existing rules and default policies are retained; no firewall reset is performed. Enabling an inactive UFW applies its existing policies to other services too, so use `--firewall manual` on a host whose firewall you manage yourself. Loopback panel binds do not add a public panel rule. Port changes add the new rule without deleting older rules, which may serve other applications.

**Cloud provider rules are separate.** For Tencent Cloud, allow UDP **10999–11000** for players. For managed HTTPS, allow TCP **80 and 443**. Only direct HTTP access needs TCP **8080** (or your chosen panel port). Keep your SSH access rule. The installer cannot change cloud rules without your provider account/API access. No inbound panel port is needed when using the SSH tunnel.

| Purpose | Ports | Exposure |
| --- | --- | --- |
| Surface / caves | UDP 10999 / 11000 | Player access |
| Shard connection | UDP 10888 | Loopback only; keep private |
| Web panel | TCP 8080 (or your selected port) | All IPv4 interfaces by default |
| Managed HTTPS | TCP 80 / 443 | Public validation, redirects and HTTPS. The panel port becomes loopback only |

For this surface/caves setup, normal player connections use only UDP 10999 and 11000. Klei’s [command-line guide](https://support.klei.com/hc/en-us/articles/360029556192-Dedicated-Server-Command-Line-Options-Guide) identifies `server_port` as the UDP connection port and describes the Steam authentication/master ports as internal Steam ports. We retain distinct Steam ports (8766/8767 and 27016/27017) in the generated configuration, but do not add public inbound firewall rules for them. Port 10888 connects shards on this same machine and stays on loopback.

When using manual firewall mode, these are the default application rules:

```bash
sudo ufw allow 8080/tcp
sudo ufw allow 10999:11000/udp
```

Allow the actual SSH port before manually enabling a firewall. Outbound access to Steam, Steam Workshop, and Klei must also work. The installer does not configure provider firewalls, NAT, or port forwarding.

Earlier installer versions added inbound UDP rules for 8766–8767 and 27016–27017. Updating the script does not delete existing host or cloud firewall rules. If you already installed those rules, review and remove them manually if they are not used by another service.

## Maintenance

```bash
sudo pera-panel                    # Interactive menu
sudo pera-panel status
sudo pera-panel update             # Update panel and game
sudo pera-panel update-panel       # Code/dependencies only
sudo pera-panel update-game        # SteamCMD update + validate
sudo pera-panel reinstall          # Fresh game and panel, preserve data
sudo pera-panel start
sudo pera-panel stop               # Stops panel and game processes
sudo pera-panel restart
sudo pera-panel logs
sudo pera-panel reset-password
sudo pera-panel configure          # Guided bind/port/firewall settings
sudo pera-panel https              # Domain, certificate and automatic renewal
sudo pera-panel uninstall          # Preserve worlds/backups/credentials
```

You can also rerun `sudo bash install.sh` for the menu or append any command to the original script. Override the update source using `--repo … --ref …` or `--source …`.

Maintenance disconnects players while the game stops and saves. A world that was running before a clean panel restart resumes afterward. The **Start at boot** preference also handles cold boots. A crash is shown in shard status and logs; failed game shards are not endlessly restarted. Use Restart world after fixing the cause.

The panel deploys into a new release directory and falls back to the prior release if the new service fails its startup check. Old releases remain under `/opt/pera-panel/releases`. Reinstall downloads a fresh game tree and keeps the previous installation as `game-previous-*`; these recovery copies use additional disk space. A failed SteamCMD update leaves the service stopped so you can inspect and retry it.

Ordinary uninstall retains the system user, data directory, and credentials. Reinstall from your original source to recover them. To permanently erase everything, use the explicit destructive form:

```bash
sudo pera-panel uninstall --purge
# Unattended destructive removal (no prompts):
# sudo pera-panel uninstall --purge --yes
```

Installed OS packages are not removed, since other software may use them.

## Recover an interrupted installation

If Steam reports **Success! App '343050' fully installed.** followed by **ln: Permission denied**, the game download succeeded and setup failed during Steam library link creation. This version runs service-user commands from `/var/lib/pera-panel` instead of inheriting a private caller directory, explicitly repairs ownership/mode on `.steam` and both SDK subdirectories, and creates the library links as `pera-panel`. It reports the link step separately. An unexpected linked SDK directory is reported for inspection instead of following it.

Upload this updated project (or publish it to your GitHub repository and download the updated installer) and rerun **install**, not reinstall. SteamCMD validates/reuses the existing game files; it does not intentionally create a fresh game tree. For an uploaded copy:

```bash
cd /home/ubuntu/pera-panel
sudo bash install.sh install --source "$PWD"
```

Messages such as **Failed to connect to system scope bus** indicate a separate systemd problem. Setup now checks the manager before work and after package installation, and sets `NEEDRESTART_MODE=l` so dependency installation does not automatically restart SSH/network services. If systemd remains unreachable, reboot the server after its package upgrades and rerun installation. The script reports this condition instead of continuing into service deployment. A real server retry is still needed to confirm resolution of a reported host failure.

## Replace a world with a local save ZIP

Open the selected world’s **Backups & rollback → Upload local save**. Select a ZIP, type the current world name, and click **Upload & replace save**. Upload progress is displayed; the import result appears in Recent activity.

Zip **one** local Cluster folder, or its contents. A containing folder (such as `Cluster_1/`) is detected automatically. The save should have this layout:

```text
Cluster_1/
  Master/
    save/session/<session-id>/...    # World snapshots and player saves
    modoverrides.lua                # Optional inherited mod settings
    server.ini                      # Optional original shard ID and player path encoding
  Caves/                            # Optional; include its complete save if used
    save/session/<session-id>/...
    modoverrides.lua
    server.ini
```

Klei’s [save location guide](https://support.klei.com/hc/en-us/articles/360029881191-Logs-and-Useful-Information-for-Bug-Reports-for-Don-t-Starve-Together) lists the local Cluster folders and Steam Cloud locations. For Cloud saves, first extract `Master.zip` into a `Master` folder and `Caves.zip` into a `Caves` folder, then ZIP the containing world folder. A bare `save` folder, multiple worlds in one archive, nested shard ZIPs, and extra custom shards are not accepted. Separate `client_save` folders are not merged; include the world/player files under the shard save folders.

**Inherit mod settings** is enabled by default. It reads Workshop IDs, enabled states, and `configuration_options` from the uploaded `Master/modoverrides.lua` and/or `Caves/modoverrides.lua`, then regenerates safe managed configuration files. Standard literal tables, comments, strings, numbers, booleans, and nested options are supported; Lua expressions and functions are never executed. If neither file is provided, inheritance imports an empty mod list. If only one is provided, that list applies to both shards. If both are provided, their settings must match because the current panel uses one shared mod list. Uncheck inheritance to retain your existing panel mods instead. Uploaded mod binaries and `dedicated_server_mods_setup.lua` are not used; Steam Workshop downloads the enabled mods when you start the world.

The archive and its saved data are validated and staged before the running world is stopped. A **Before save import** backup preserves its original saves, settings, and mods. Both shards are replaced together, and a surface-only import disables caves instead of retaining old cave data. Valid original shard IDs are retained when supplied. The panel’s world name, token, join password, player lists, other settings, and boot preference are preserved. The imported world stays **stopped**; review its mods and then click Start world. A failed replacement attempts to restore and restart the original world if it was running.

Limits: **256 MiB ZIP**, **2 GiB expanded**, **512 MiB per file**, and **20,000 entries**. Unsafe paths, symbolic links, encrypted files, duplicate paths, and excessive expansion are rejected. Temporary uploads are removed after successful or failed jobs. The archive must have enough free space to stage its contents and back up the current world. A power loss can leave `.upload-*`, `.import-*`, or `.previous-import-*` directories; inspect these before cleanup, especially the recovery directories.

If you already deployed the Nginx example, update `client_max_body_size` to **257m**, allow sufficient upload time, and reload Nginx. The updated example includes these values. Ordinary JSON API requests still have a 256 KiB limit.

## Imported characters and player permissions

A matching `save/cached_userid` is not enough to identify the saved character. DST's save lookup also depends on online/offline mode and player-path encoding. An offline local world can contain `OU_...` or encoded player directories that do not match the online `KU_...` identity. See the [game's save lookup code](https://github.com/taichunmin/dont-starve-together-game-scripts/blob/master/saveindex.lua), particularly `GetUserSessionFileInClusterSlot`.

Import keeps all shard `save` files byte-for-byte, including `cached_userid`, player snapshots and metadata. It now inherits `[ACCOUNT] encode_user_path` from each `server.ini`. Without that setting it infers a uniform raw (`KU_`/`OU_`) or encoded character directory layout; ambiguous/empty layouts retain the game default. This fixes the previous loss of imported path-encoding configuration. Try importing the original ZIP again and joining before manually recovering a character.

**World settings → Player permissions** shows known IDs from raw player save paths, cached-owner records, authenticated lines in an uploaded shard `server_log.txt` (up to 2 MiB), and players seen by the running server. New authenticated joins are persisted even when the dashboard is closed. Dashboard refreshes read these saved records without sending console commands to either shard. Character recovery works from existing save folders and does not depend on a live console query or the path-encoding API. The list refreshes without overwriting unsaved settings. Candidate buttons only add IDs to the form; stop the world and save settings to apply them. Existing permission lists are never replaced by imported candidates.

Cached-owner entries are labelled as unverified. A raw save folder ending in `_` is matched against known account IDs both with and without that one suffix. Only an unambiguous match supplies the account label; actual IDs from authentication or permission lists are never trimmed. Refreshing characters removes stale save-only candidates created by the old literal-folder parser. Encoded and offline character directories appear separately without inventing Klei IDs. Optional plain-text `.meta` files, including DST's NUL-terminated files, supply character names; unknown/compressed metadata is left untouched. Discovery is limited to 1,000 records and a bounded directory scan, and does not execute uploaded Lua.

If joining still creates a new character, use **Backups & rollback → Recover an imported character**:

1. If you have already joined online and created a character, stop the world. Otherwise join online in the same shard and create a temporary character first, then stop it.
2. Click **Refresh saved characters**, choose the original character, and select **Destination character save**. Destination choices are other existing character folders in the same shard and world session; the live console does not need to be available.
3. Check the exact source and destination paths in the confirmation dialog, then confirm the world name. For a raw `KU_example_` folder the account label may be `KU_example`; the actual directory suffix is preserved.
4. A **Before character recovery** backup is created, then the selected character files replace the destination folder. The original folder is kept. Start the world and verify the character. Repeat for the other shard if it has separate character data; this operation does not change shard migration routing.

This is explicit character-file recovery, not an automatic offline-to-online world converter. The panel does not rewrite account caches, guess encoded IDs, merge external `client_save` data, or alter mod-specific ownership records. If no destination appears, check that the online character has actually been created and saved in the same shard and session, stop the world, then refresh the character list. Account names are display hints; the operation copies into the explicitly selected existing folder. Recovery can be reversed by restoring its safety backup. Synthetic filesystem/console tests verify the workflow; matching a real offline save and its mod data still requires an in-game check.

A destination is a second character save folder in the same shard and session, not merely a known Klei account. If the imported ZIP only contains the original character, the panel disables recovery and shows steps to join and check it. If the original loads, no recovery is needed. If character selection appears, create a temporary character, leave, stop the world, and refresh before choosing that new save as the destination.

Adjacent `Resuming user` and ownership lines in saved/imported logs can provide an account hint for an encoded folder. These hints require a matching authenticated ID and timestamp, are scoped to the exact shard/session/path, and never grant permissions or create a destination automatically. New imports retain these hints; existing worlds can discover them from their current shard log or live game output. Existing imports whose original log was not retained may have no historical hint. Their actual character files are still shown.

## Pausing an empty world

**World settings → Pause when empty** is enabled by default and is written to `[GAMEPLAY] pause_when_empty` in `cluster.ini` before startup. To change it, stop the world, save settings, and start it again. **Running** and the elapsed time describe the server processes. When Caves is running silently, the world header and server list follow the Surface (Master) simulation's `Sim paused` and `Sim unpaused` events. Each shard card keeps its own reading. Conflicting reports and stopped shards still get a separate warning.

**World overview → Game controls → Pause world / Resume world** sends native pause requests to both configured shards (surface only if caves are disabled). All configured shards must be running. The operation waits up to 10 seconds for each shard to report the requested state; an ignored command or a shard exit is reported as a failure, never treated as a confirmed pause. Resume clears manual pausing; DST can still automatically pause an empty world. Controls do not change the saved **Pause when empty** setting.

**Simulation paused** appears when a dedicated server logs `Sim paused`, which can happen on an empty world at startup. Pera tracks `Sim unpaused` separately from `Server Paused`, `Server Autopaused` and `Server Unpaused`. Clearing a manual pause can leave the simulation paused until a player joins. Only server pause events confirm manual controls. **Awaiting pause report** means DST has yet to report a state on this run. Dashboard refreshes never poll the game console. Readings reset on restart and ignore old processes, mod downloaders, chat and echoed commands.

The badge reflects DST's reports. It cannot measure the world clock or detect every mod-specific time control. The native server pause events and `TheNet:SetServerPaused` API are visible in [DST's game scripts](https://github.com/taichunmin/dont-starve-together-game-scripts/blob/master/mainfunctions.lua). Some dedicated-server versions have been [reported to ignore pause requests](https://kleiforums.com/klei-bug-tracker/dont-starve-together/cannot-pause-server-r43934/). If confirmation fails, inspect both shard logs and test the installed game build.

**World overview → Server shards** also shows the setting each current game process reports in its startup `PauseWhenEmpty: true/false` line. A warning appears if either shard reports a different value from the saved panel setting. Missing output is shown as **not reported by DST**, not assumed to be enabled. Readings reset on restart and come only from the current shard processes, not old logs or mod downloaders. This verifies the loaded configuration, not whether the simulation is currently paused. Klei documents this option in its [dedicated server settings guide](https://kleiforums.com/forums/topic/64552-dedicated-server-settings-guide/).

If game time advances while everyone is disconnected, compare those loaded values first. A mismatch points to configuration not taking effect. If both report enabled, the loaded setting alone does not explain the problem; collect both shard logs around the last disconnect and the enabled mod list for further diagnosis. The earlier removal of player polling is not a verified fix for simulation time continuing to advance.

Older panel versions sent `PERA_PLAYERS_…` console queries while the dashboard was open. Those lines show player discovery, not whether the simulation is advancing. Refreshes now read the player registry populated from authenticated game logs. To check a suspected pause problem, verify the setting, disconnect everyone from both surface and caves, and compare in-game day/time before leaving and after rejoining following a wait. Console timestamps alone cannot establish whether world time advanced.

## Graceful shutdown

The panel sends `c_shutdown(true)` to each shard, flushes the command and closes that shard's console input pipe **before** waiting for process exit. Leaving stdin open until after `wait()` can deadlock a child that has logged `Shutting down` but is waiting for its console reader to receive EOF. Both shards receive the shutdown request and EOF before either is awaited. The log readers continue draining stdout during shutdown.

The panel still requires actual process exit; a log line alone does not mark the world stopped. Normal stop/backup/recovery operations do not force-kill a timed-out shard. A regression test runs paired subprocesses that refuse to exit until console EOF, alongside the existing timeout test.

Startup downloads enabled mods before launching the game shards. These updater processes receive closed input (`DEVNULL`) from launch, so a console reader cannot hold them open after `Shutting down`. Game shards retain interactive input for save, announcement, rollback, and shutdown commands. Regression tests cover starting, stopping, adding a mod, and starting both shards again, plus failed-download cleanup and retry.

If Start appears stuck while a Surface/Caves log ends with an old shutdown, use **View mod downloads** in the current operation banner. The panel shows **Updating mods** while the updater is active; the previous shard log remains until that shard launches again. Every spawned process appends a dated PID marker so separate runs can be distinguished. A download failure or timeout still prevents game launch and is reported in Recent activity; the panel does not treat a shutdown log line as success.

## Native rollback and full backup restoration

**Native game rollback** sends `c_rollback(count)` to Master using the existing dedicated-server console connection. Both configured shards must be running; the count must be an integer from 1 to the world's snapshot retention setting. The panel does not stop or relaunch processes for this action. The game decides whether the requested snapshot exists and performs the reload. The job records that the request was sent, not that the reload succeeded: check game logs. Players may see loading or reconnect. This behavior follows the [game's console command](https://github.com/taichunmin/dont-starve-together-game-scripts/blob/master/consolecommands.lua).

**Restore backup** remains a separate full-folder operation. It stops a running world, makes a safety backup, restores both shards and panel settings, then starts the world again. Native rollback does not restore panel settings or make a panel backup.

## Worlds, mods, and backups

Stop the selected world before saving settings or mods. Caves cannot be enabled or disabled after save data is generated. Create a new world for a different shard layout.

**Create a world** and **World settings → World generation** provide common Surface/Caves controls: size, land branches/loops, starting season, season lengths, day/night balance, resources, creatures, hound attacks, and Deerclops. Defaults are shown explicitly (for example, Large worlds, an Autumn start, 20-day Autumn/Spring and 15-day Winter/Summer). Seasons and the day cycle are controlled by Surface. Choices use DST's [customization values](https://github.com/taichunmin/dont-starve-together-game-scripts/blob/master/map/customize.lua) and [season tuning](https://github.com/taichunmin/dont-starve-together-game-scripts/blob/master/tuning.lua); mods can change their behavior. The panel starts with the standard `SURVIVAL_TOGETHER` and `DST_CAVE` presets. The same choices can produce different map layouts.

**Advanced overrides (JSON)** shares the same data with the controls. Editing either updates the other; unknown options and custom values are preserved. Choosing Default removes that override so DST supplies its standard value. Disabled Caves retain their settings for later use. Invalid JSON blocks saving instead of resetting the options.

**Surface → Events & festivals** includes automatic seasonal events, Midsummer Cawnival, Hallowed Nights, Winter’s Feast, and Lunar New Year options from Year of the Gobbler through Year of the Dragonfly. Automatic events follow the current event in the installed DST version (`specialevent` defaults to `default`, or `none` when disabled). Each individual festival can follow that setting or be **Always enabled** (`enabled`). Several can be enabled together. Disabling automatic events does not disable explicitly enabled festivals; to turn everything off, leave all individual festivals at Default as well. These are shared settings controlled by Surface. Event choices are defined in DST’s [customization source](https://github.com/taichunmin/dont-starve-together-game-scripts/blob/master/map/customize.lua) and applied by its [game loading code](https://github.com/taichunmin/dont-starve-together-game-scripts/blob/master/gamelogic.lua). Additional event options supported by newer game versions can be retained in advanced JSON.

Configure generation choices before the world's first start. These fields display the panel's saved choices, not settings read from the live game save. Changes do not regenerate existing terrain, and imported saves may have been generated with different settings. Use a new world to guarantee a fresh layout with the selected generation options.

The panel owns the generated INI/Lua files and regenerates them from each world’s `pera.json` metadata before startup. Use the dashboard to edit these settings; direct edits to generated files are overwritten.

Add a numeric Workshop ID (the `id=` part of its URL). The mod list automatically looks up names, description excerpts, and last-updated dates for new and saved mods through the [public Steam Workshop API](https://partner.steamgames.com/doc/webapi/ISteamRemoteStorage#GetPublishedFileDetails), without an API key. Successful lookups are cached in memory for one hour. If Steam is unavailable or the item is private, deleted, or not a DST item, the ID and Workshop link remain available, with a retry button; saving mods does not depend on the lookup. An empty options object `{}` uses mod defaults. Example:

```json
{"SHOWPLAYERICONS": true}
```

To reuse an existing setup, open the destination world's **Workshop mods → Copy from another world**, select a source, and click **Copy mods**. Other saved worlds with mods appear in the selector, including running worlds. Stop the destination first. Copying replaces the editor's list with the source's saved Workshop IDs, enabled/disabled states, and configuration options; confirm before replacing existing edits. Review the copy, then click **Save mods** to apply it to the destination's shards. The source and the destination's other settings and saves stay unchanged. Later edits to either world are independent.

Options are mod-specific; inspect that mod’s `modinfo.lua` or documentation. Arbitrary Lua is not accepted by the editor. The panel writes `dedicated_server_mods_setup.lua` before startup and `modoverrides.lua` for each shard. Enabled mods download sequentially before game launch; the Mods log shows progress. Client-only mods are not supported as server mods. Steam validation may overwrite the setup file; the panel regenerates it on the next start.

Backups are local directories containing the cluster’s saved games, configuration, token, player lists, and mod settings. Downloaded mod binaries are **not** versioned in a backup; Workshop may deliver a newer mod version after restoring. Backups are manual and retained until explicitly deleted. They are not scheduled automatically. The in-game snapshot setting controls DST’s own save history, not panel backup retention.

To keep the current save on your computer, stop the world, open **Backups & rollback → Download saved game**, and click **Download save ZIP**. The ZIP contains a single `Cluster_<world-id>` folder with surface/cave save data (including player saves), mod options, world-generation settings, and portable INI configuration. It excludes server tokens, passwords, panel metadata, logs, and downloaded mod binaries. Upload it again through **Import local save** to restore its progress and mod settings; the destination world's panel settings and credentials are kept. Downloads use the same limits as imports (256 MiB ZIP, 2 GiB expanded, 512 MiB per file) and reject incomplete or linked saves. The world remains stopped, and the temporary export is removed when the response closes.

Before a restore, the current world is backed up as **Before rollback**. Both shards are restored together; current Klei credentials and boot preference are retained. If a graceful shutdown times out, backup/restore aborts instead of copying a live save. A filesystem error during restore attempts to put the original world directory back. Unexpected power loss during a rename may leave `.restore-*` or `.previous-*` directories for manual recovery; do not delete them without inspection.

Archive world removes it from the UI and keeps its files under `deleted/`, plus a safety backup. To unarchive manually, stop the panel and move the archived directory back to `clusters/<original-12-character-id>`; then start the panel. Open **Archived worlds / 已归档世界** in the sidebar to view existing archives, including those made by older versions. **Delete permanently / 永久删除** removes all archived copies for that world ID, its panel backups, and its logs. The dialog shows the deletion scope and requires the exact world name. This action cannot be undone and creates no extra backup. Other worlds and the shared game/mod installation are kept. Worlds still present in the dashboard must be archived first; linked paths are refused. The archive list remains accessible when no active worlds remain.

| Server path | Contents |
| --- | --- |
| `/etc/pera-panel/config.json` | Admin hash, session secret, bind address, data paths |
| `/etc/pera-panel/acme/` | Root-only managed certificate and account files |
| `/etc/nginx/conf.d/pera-panel.conf` | Managed HTTPS reverse proxy |
| `/etc/pera-panel/source.env` | Root-only update source |
| `/opt/pera-panel/current` | Symlink to active application release |
| `/opt/pera-panel/game` | DST installation and Workshop files |
| `/opt/pera-panel/steamcmd` | SteamCMD |
| `/var/lib/pera-panel/clusters/<id>` | World config and surface/cave saves |
| `/var/lib/pera-panel/backups/<id>` | Full panel backups |
| `/var/lib/pera-panel/logs/<id>` | Rotating Master, Caves, and Mods console logs |
| `/var/lib/pera-panel/deleted` | Archived worlds |

For disaster recovery, copy `/var/lib/pera-panel` and `/etc/pera-panel` off-server while the panel is stopped. These directories contain credentials and tokens; keep the copies private. Trusted server mods run with the same OS permissions as the panel. This is a single-administrator tool, not a multi-tenant hosting platform.

## Local development

Python 3.10+ can run the dashboard on Windows, Linux, or macOS. Actual game process management and the installer target Linux x86_64.

```bash
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt
python -m pera_panel init-admin --config var/config.json --data var/data --game var/game
python -m pera_panel serve --config var/config.json
```

Use the printed local password. The dashboard starts without a game installation; Start world reports that DST is missing. Local development does not install Steam or system services.

```bash
pytest -q
ruff check .
bash -n install.sh
shellcheck install.sh
node --check pera_panel/static/app.js
node --check pera_panel/static/i18n.js
```

Tests cover authentication/CSRF, hostile config inputs, shard configuration, operation serialization, process control using a fake game executable, paired backup restoration, failure recovery, and preservation of current credentials. GitHub Actions runs them on Linux. The installer’s full apt/SteamCMD/systemd lifecycle and real Steam/Klei connectivity still require a smoke test on your target server with a valid token.

## References

- [Klei’s Linux dedicated server setup](https://kleiforums.com/forums/topic/64441-dedicated-server-quick-setup-guide-linux/)
- [Klei’s dedicated server command-line options](https://support.klei.com/hc/en-us/articles/360029556192-Dedicated-Server-Command-Line-Options-Guide)
- [Klei’s dedicated server settings](https://forums.kleientertainment.com/forums/topic/64552-dedicated-server-settings-guide/)
- [Valve SteamCMD documentation](https://developer.valvesoftware.com/wiki/SteamCMD)

MIT license. Don’t Starve Together and Steam are trademarks of their respective owners.
