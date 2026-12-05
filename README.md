# STLFRC – Fire incident alerts and map for the canteen

A PulsePoint replacement built for the fire canteen. It listens to fire
dispatch radio around the clock, so nobody has to sit on a scanner:

- **Transcribes** every fire dispatch call for St. Louis County, the City of
  St. Louis and Jefferson County.
- **Builds incidents:** pulls the address out of each dispatch, puts it on a
  map, and groups follow-up traffic ("working fire", "2nd alarm",
  "requesting the canteen") into the same incident.
- **Alerts GroupMe** when an incident is significant or the canteen/rehab is
  requested, with a link to the incident on the map.
- **Web map** (phone-friendly) of live incidents with a timeline of
  transcripts and audio for each. Members sign in with GroupMe.
- **Two-way GroupMe:** reply "responding" or "ETA 15" and it shows on the map.
  `!active`, `!status`, `!test` commands.
- **Reports on itself:** posts if the scanner goes quiet, plus a daily check-in.

```
 SDR(s) ──► trunk-recorder ──► audio + JSON per call
                                     │
                         stlfrc watch (listener)
                           ├─ Whisper speech-to-text (local)
                           ├─ alert rules (config.toml)
                           ├─ address extraction (built-in or Claude)
                           ├─ geocoding (Census / OpenStreetMap, free)
                           ├─ incidents ──► SQLite
                           └─ GroupMe bot alerts
                                     │
                         stlfrc web (map app) ◄── members' phones
                           └─ GroupMe sign-in, bot replies & commands
```

Example alert:

```
UPDATE: ☕ CANTEEN REQUESTED – Structure fire
📍 4500 Lemay Ferry Rd, Mehlville (St. Louis County)
South Fire Main 14:32: "Battalion 17 to dispatch, request the canteen to the scene."
Map: https://incidents.example.org/?i=482
(Auto-transcribed – listen before responding)
```

> Transcription isn't perfect. Rules lean toward alerting too often rather
> than missing a call, every alert says it was auto-transcribed, and every
> incident keeps the audio. Run it alongside a human listener for a few
> weeks before relying on it.

## Coverage

| Area | Radio system | Status |
|---|---|---|
| St. Louis County | SLATER (P25) | Configured: [`trunk-recorder/`](trunk-recorder/README.md), talkgroups in `config.example.toml` |
| City of St. Louis | MOSWIN (P25) | Needs site, control channels and fire talkgroups |
| Jefferson County | To confirm | Needs system, site and fire talkgroups |

Each system/site needs its own SDR coverage, and Jefferson County may need a
second receiver location. Multiple receivers can feed one server.

## Try the map now (no radio needed)

```bash
pip install -e '.[test]'
cp config.example.toml dev.toml
# in dev.toml: database = "./dev.db", capture_dir = "./audio", and under [web] auth = "none"
stlfrc -c dev.toml demo
stlfrc -c dev.toml web          # open http://127.0.0.1:8080
```

The demo incidents are made up.

## Hardware (about $150–$400 per receiver site)

| Item | Notes |
|---|---|
| SDR | The SLATER simulcast site spans ~2.9 MHz, more than one RTL-SDR covers: **two RTL-SDR Blog V4s** (~$40 each) or **one Airspy Mini/R2** (~$130–$200). City and Jefferson County each need more. See [`trunk-recorder/README.md`](trunk-recorder/README.md). |
| Antenna | A tuned 700/800 MHz antenna mounted high (attic or roof) beats the stock whip by a lot. |
| Computer | Mini PC (Intel N100 or better, 8–16 GB RAM, ~$150–$250). A Raspberry Pi 5 can record, but Whisper is slow on it; use `base.en`. |
| Power | A small UPS so alerts survive power blips. |

## Setup

### 1. Radio: trunk-recorder

1. Install [trunk-recorder](https://github.com/robotastic/trunk-recorder) (Docker image or packages).
2. Follow [`trunk-recorder/README.md`](trunk-recorder/README.md) for the SLATER
   config, SDR setup and talkgroup list.
3. Start it and confirm audio files appear under `/var/lib/trunk-recorder/audio/slater/`.

### 2. GroupMe

1. **Bot (posts alerts):** at <https://dev.groupme.com/bots> choose **Create Bot**,
   pick the canteen group, name it (e.g. "Canteen Scanner"), and copy the **Bot ID**.
   For two-way replies, set its **Callback URL** to
   `https://<your site>/groupme/callback/<STLFRC_BOT_CALLBACK_SECRET>` (after step 4).
2. **Application (members sign in to the map):** at
   <https://dev.groupme.com/applications> create an application with callback URL
   `https://<your site>/auth/callback`. Copy its **client ID** into
   `[web] groupme_client_id`.
3. Find the group's id (it's in the bot list, or in the group's share link) and
   put it in `[web] groupme_group_id`. Only members of that group can sign in.

### 3. Install STLFRC

```bash
sudo useradd -r -s /usr/sbin/nologin stlfrc
sudo mkdir -p /opt/stlfrc /etc/stlfrc /var/lib/stlfrc
sudo chown stlfrc /var/lib/stlfrc
sudo git clone https://github.com/dottieconsultinginc-cloud/STLFRC /opt/stlfrc
sudo python3 -m venv /opt/stlfrc/.venv
sudo /opt/stlfrc/.venv/bin/pip install '/opt/stlfrc[ai]'
sudo cp /opt/stlfrc/config.example.toml /etc/stlfrc/config.toml
sudo cp /opt/stlfrc/deploy/env.example /etc/stlfrc/env
sudo chmod 600 /etc/stlfrc/env
sudo timedatectl set-timezone America/Chicago
```

Fill in `/etc/stlfrc/env` (bot ID, two random secrets, optional Anthropic API
key) and `/etc/stlfrc/config.toml` (talkgroups, `[web]` settings, alert level).
The stlfrc user needs read access to trunk-recorder's audio folder.

Send a test message:

```bash
sudo -u stlfrc env $(sudo cat /etc/stlfrc/env | xargs) /opt/stlfrc/.venv/bin/stlfrc -c /etc/stlfrc/config.toml test-alert
```

Start both services:

```bash
sudo cp /opt/stlfrc/deploy/stlfrc.service /opt/stlfrc/deploy/stlfrc-web.service /etc/systemd/system/
sudo systemctl enable --now stlfrc stlfrc-web
journalctl -u stlfrc -f
```

### 4. Put the map online (HTTPS)

The web app listens on `127.0.0.1:8080`. Put HTTPS in front of it, either:

- **Caddy** on a machine with a public IP and a domain name: see
  `deploy/Caddyfile.example` (certificates are automatic), or
- **Cloudflare Tunnel** from the receiver box, which needs no open ports on your network.

Then set `[web] base_url` to the public address so alerts link to the map.

### Address extraction with Claude (optional)

The built-in extractor finds addresses like "4500 Lemay Ferry Road" or
"1234 Gravois". With `ANTHROPIC_API_KEY` set in `/etc/stlfrc/env`, Claude
also fixes misheard street names ("gravy oh" → Gravois) and handles
intersections. It only runs on transcribed fire talkgroup calls, so it costs a
few dollars a month. Get a key at console.anthropic.com. If Claude is
unavailable, the built-in extractor is used automatically.

## Knowing it's working

- **Offline warning:** if no radio traffic is heard for 45 minutes, GroupMe gets
  "⚠️ Scanner offline?", then "✅ Scanner back online" when it returns.
- **Daily check-in** at 08:00: "Daily scanner check-in: ✅ OK. Heard 412 calls
  and sent 3 alerts…" If that doesn't arrive, something is wrong.
- **The map header** shows when the last call was heard.
- **In GroupMe**, `!status` answers on demand.

## Alert levels

| Level | Meaning | Example |
|---|---|---|
| 1 | Dispatch | "Engine 1712 respond to 4500 Lemay Ferry Rd, house fire" |
| 2 | Working incident | "working fire", "fire showing" |
| 3 | Multiple alarm | "give me a second alarm" |
| flag | Canteen / rehab requested | always alerts |

`[alerts] min_level` picks which levels post to GroupMe (default 2). Every
dispatch with an address appears on the map either way.

## Commands

| Command | What it does |
|---|---|
| `stlfrc watch` | Listener: transcribe new calls, build incidents, send alerts |
| `stlfrc web` | Run the incident map web app |
| `stlfrc test-alert ["message"]` | Send a test message to GroupMe |
| `stlfrc transcribe file.m4a` | Transcribe a recording and show which rules match |
| `stlfrc match "some text"` | Check a sentence against the rules and address extraction |
| `stlfrc demo [--clear]` | Load sample incidents to try the map |

GroupMe commands: `!active`, `!status`, `!test`, `!help`.

## Tuning

- Rules live in `config.toml` as case-insensitive regular expressions. After a
  few days, check `journalctl -u stlfrc` for how Whisper actually writes
  "canteen" and add those spellings.
- Add frequent street, unit and town names to `[whisper] prompt`.
- Comment out talkgroups you don't need under `[systems.*.talkgroups]`.

## Privacy

Incidents include addresses, so the map defaults to **members only**
(GroupMe sign-in). `auth = "none"` makes it public like PulsePoint was;
audio stays private unless `public_audio = true`. Only fire talkgroups are
transcribed, not EMS.

## Development

```bash
pip install -e '.[test,ai]'
pytest
```

## Roadmap

- Receivers and configs for City of St. Louis (MOSWIN) and Jefferson County
- External uptime check, so an alert still goes out if the whole box or its internet is down
- Backup alert channel (SMS or push)
- Tone-out detection, if dispatch tones the canteen
- Pull incident addresses from CAD if access becomes available
