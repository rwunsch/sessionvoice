# Configuration

What sessionvoice configures, part by part: which files, which environment
variables, and where each one lives. Most of it is three JSON settings files
in `~/.sessionkit/voice/settings/`, read live, plus a few variables that move
a file or win over one key. Each key, its type and its default are on the
[settings page][settings].

- **The state root:** one folder for the heard log and the state of
  every part, `~/.sessionkit/voice/state` on a new host ([the state root](#the-state-root)).
- **The ears:** `~/.sessionkit/voice/settings/ears.json`, followed live by every
  capture ([the ears](#the-ears)).
- **The keeper and the launch agents:** `ears services install` writes
  them; the keeper reads `ears.json` every loop
  ([the keeper](#the-keeper-and-the-launch-agents)).
- **Turn mail:** the wake rules, `~/.sessionkit/voice/settings/wake.json`
  ([turn mail](#turn-mail)).
- **Ears sounds:** `~/.sessionkit/voice/settings/ears-sounds.json`
  ([ears sounds](#ears-sounds)).
- **The mouth:** `~/.sessionkit/voice/settings/mouth.json`, and for some keys the
  layers above it ([the mouth](#the-mouth)).
- **Mouth sounds:** `~/.sessionkit/voice/settings/mouth-sounds.json`
  ([mouth sounds](#mouth-sounds)).
- **Talk:** flags and `TALK_*` variables; no settings file
  ([talk](#talk)).
- **The speech server, the speakers side-car, the audio devices file and
  the operator:** [below](#the-speech-server).
- **Settings:** every key of the three settings files:
  [docs/settings.md][settings].

Paths are shown under `~`, your home folder. A launch agent's variables are
fixed when its plist is written, so a change to one takes a fresh
`ears services install`; a settings file is reread with no restart.

## The state root

The heard log, `heard.lock`, the speakers rows, the mouth's folder (`mouth/`), talk's token
(`talk/`), the ears' state (`state/`) and the state items below all live under one folder,
the state root. On a new host it is `~/.sessionkit/voice/state`. It is the first of:

1. `$SESSIONVOICE_HOME`, if it is set;
2. `$VOICEMODE_BASE_DIR`, if it is set (the old name, still read);
3. `~/.sessionvoice`, if it holds a heard log (an old root, adopted in place);
4. `~/.sessionkit/voice/state`, if it holds a heard log;
5. `~/.voicemode`, if it holds a heard log (an old root, adopted in place);
6. otherwise `~/.sessionkit/voice/state`.

`ears home state-dir` prints the root, `ears home state-dir ITEM` one item, and `--json` all
of them with their sources. `ears services status` prints the root and why in its `state`
row, and warns when more than one of these folders holds a heard log. The full rule, and the
case of a host that also runs VoiceMode: [logs.md][home].

**The two root variables move the root's own tree only:** the heard log, `mouth/`, `talk/`
and `state/`. They never move a state item or a seat's own home. Each item has its own
variable instead, and a launch agent is given neither root variable, so the items' root
(`<root>` in the table) is the rule above without steps 1 and 2.

Each state item is its variable when that is set; else its OLD path while that path is real
(a host that has used it keeps it there); else its place under the root. A new host never
makes an old path.

| Item | Default | Variable | Old path, used while it is real |
| --- | --- | --- | --- |
| `call-tap` | `<root>/call-tap/` | `EARS_CALL_TAP_RUN` | `${XDG_STATE_HOME:-~/.local/state}/ears/call-tap` |
| `call-ears` | `<root>/call-ears/` | `CALL_EARS_DIR` | `${XDG_STATE_HOME:-~/.local/state}/ears/call-ears` |
| `audio-devices` | `<root>/audio-devices.json` | `AUDIO_DEVICES_FILE` | `${XDG_STATE_HOME:-~/.local/state}/audio/devices.json` |
| `speakers` | `<root>/speakers/` | `EARS_SPEAKERS_HOME` | `~/.local/share/ears/speakers`, while it holds more than its `venv/` |
| `ears-mail-state` | `<root>/ears-mail.state.json` | none: ears-mail's `--state` | `~/.cache/ears/ears-mail.state.json` |

- **`XDG_STATE_HOME` only finds an old path.** It no longer says where a new host writes.
- **The speakers side-car's venv stays** in `~/.local/share/ears/speakers/venv`
  (`EARS_SPEAKER_PY` names its python). Only the enrolment moved into the root.
- **A seat's own home:** a seat with no home of its own (none in sessiontools, no
  `~/.<seat>`) arms in `<root>/seats/<seat>/`, which `ears-arm` makes. 0.3.2 made one shared
  `~/.ears` for them all; a host that has one keeps reading it while it is real, and a new
  host makes none. `EARS_HOME` names a seat's home outright.

### Moving an old root: `ears home migrate`

A host that still keeps its state in `~/.sessionvoice` or `~/.voicemode`, or a state item at
its old path, keeps using it there until it is moved. `ears services status` says so in a
second `state` row: *the state is in `<old>`; `ears home migrate` moves it to
`~/.sessionkit/voice/state`*. The row goes once nothing is left at an old path. A root
variable set in the shell is a root set by hand: status names no move, and the migrate
refuses.

The move is one step per host, run by hand in a stop window. No upgrade or merge runs it.

1. **Look first.** `ears home migrate --dry-run` prints the plan and every refusal, and writes
   nothing.
2. **Stop the writers.** The migrate refuses, and writes nothing, while a voice launch agent
   is loaded or a voice writer runs. The plan names each one.
3. **Move.** `ears home migrate` acts by default. It copies, verifies, and leaves each old
   path as a link to its new place, with the original beside it as `<path>.pre-sessionkit`.
   It never deletes. Run it again if it stops part-way: a second run finishes the move, or
   does nothing.
4. **Re-arm the readers** that hold the heard log open, as its report lists them.
5. **Install again: `ears services install`**, before any writer starts and before the next
   login. Install writes each launch agent's paths from the state root, so the new plists
   name the new places. A plist left from before still names an old path, and its job makes
   that path real again: ears-mail saves its `--state` over the link, and the speakers
   side-car works in its old home. `ears services status` warns while an ears-mail or
   speakers plist that `ears services install` wrote still names an old path, until it is
   installed again. A plist rendered by hand from `launchd/` gets no such warning: render it
   again with `bin/render-plist` and install it by hand, as its header says.

The speakers side-car's venv does not move. Nothing in `~/.sessionkit/voice/settings` or
`~/.sessionkit/voice/log` changes, and nothing of VoiceMode's own does either.

## The ears

The capture (`ears capture`, run by the keeper) reads one settings file,
`ears.json`, and follows it live: a new engine lands on the next chunk,
with no restart.

- **The file:** `~/.sessionkit/voice/settings/ears.json`, or the path in `EARS_CONF`.
  `ears services install` seeds its `final` engine when the file has none.
  `ears recording on|off` writes its `record` key.
- **Only this file.** The ears do not read the agent, seat or session
  layers ([the settings page][cascade-ears]).
- **The key files:** the speech-to-text key is `$EARS_LISTEN_STT_KEY`, else
  `~/.sessionkit/voice/settings/stt.key` (a fixed path; `EARS_CONF` does not move it).
- **The models:** `ears install` puts the Silero model at
  `~/.cache/ears/silero_vad.onnx`; `EARS_SILERO_ONNX`, when set, is read
  first. `ears services install` fetches it too when it is missing, to
  `EARS_SILERO_ONNX` when that is set, else the same path. The Smart
  Turn gate's ONNX file is read from `~/.cache/ears/`, or the path in
  `EARS_SMART_TURN_ONNX` ([models.md][models]).

The variables that win over a key of `ears.json`, each on its own:

| Variable | Wins over | What it does |
| --- | --- | --- |
| `EARS_LISTEN_STT_URL`, `EARS_LISTEN_STT_MODEL` | `final` | Pin one capture's engine. A capture started with either keeps it and does not follow the file. |
| `EARS_STT_HINT` | `stt_hint` | `0`, `false`, `no` or `off` turns the seat-name prompt off; anything else turns it on. |
| `EARS_RECORD` | `record` | `1`, `true`, `on` or `0`, `false`, `off`. A capture's `--record` or `--no-record` wins over both. |
| `EARS_RECORD_DAYS` | `record_days` | A whole number of days, 0 or more. |
| `EARS_RECORD_NOTICE`, `EARS_RECORD_SPOKEN_NOTICE` | `record_notice`, `record_spoken_notice` | Read by the call bot; the ears only report them (`ears recording status`). |
| `EARS_HEARD_PARTIALS_ONLY` | `heard_partials_only` | The heard hook's partials-only mode: `1`, `on`, `true`, `yes` or `0`, `off`, `false`, `no`. The hook's `--partials-only` or `--no-partials-only` wins over both ([ears.md][heard-hook]). |

`EARS_STT_URL` and `EARS_STT_MODEL` are different: `ears services install`
reads them once, to write `final` into `ears.json`. Thirteen of the ears'
variables had a `VOICEMODE_` name before, which is still read
([ears.md][ears-old]).

## The keeper and the launch agents

`ears services install` writes one launch agent per service to
`~/Library/LaunchAgents/`, and `ears services status` reports each one.

| Service | Label | What it runs |
| --- | --- | --- |
| `keeper` | `dev.sessionkit.voice.ears-keeper` | the keeper, following the Mac's default input |
| `mouth` | `dev.sessionkit.voice.ears-mouth` | `mouth mail`, the mouth's player |
| `mail` | `dev.sessionkit.voice.ears-mail` | the turn mailer |
| `speech` | `dev.sessionkit.voice.mlx-audio` | the speech server on `127.0.0.1:8890` |
| `stt` | `dev.sessionkit.voice.ears-stt` | Apple's speech on `127.0.0.1:2023`, with `--apple` or `--only stt` |
| `speakers` | `dev.sessionkit.voice.ears-speakers` | the speakers side-car, with `--only speakers` only |
| `sounds` | `dev.sessionkit.voice.ears-sounds`, `dev.sessionkit.voice.mouth-sounds` | the ears sounds and the mouth sounds, two agents, with `--only sounds` only |
| `talk` | `dev.sessionkit.voice.talk` | `talk serve` on `127.0.0.1:8780`, with `--only talk` only |

How install tells its own plist from a hand render of a `launchd/` template,
which carries the same label: every plist install writes has
`SESSIONKIT_INSTALLED_BY=ears services install` in its
`EnvironmentVariables`, and no template does. A plist at one of these labels
without it is hand-made: install leaves it alone and skips its own job. A job
loaded under one of these labels with no plist in `~/Library/LaunchAgents` is
judged by the environment `launchctl print` lists for it, the same way.
`ears services status` names a hand-made one and says how to run ours instead. These
labels were `com.sessionvoice.ears-<name>` and `com.sessionvoice.mlx-audio`
before; install moves each service it installs off its old label. The move,
step by step, with each check and undo: [upgrade-labels.md][upgrade-labels].

Each service also gets a service file, which is how `sessionkit service`
finds it: `~/.sessionkit/voice/services/<name>.json`, beside `settings/`.
`<name>` is the label after `dev.sessionkit.voice.`, for example
`ears-keeper`, `mlx-audio` or `talk`. Install writes the file with
`"enabled": true` once its own job has loaded. A job that failed to load
gets no file, and a dry run writes none. Uninstall rewrites the file with
`"enabled": false` and keeps it, so the service stays known on this Mac.
The file names the label, the `ears services install --only` and
`uninstall --only` commands, and, where they apply, the port, a health URL
and `"hazard": ["call"]` for a job whose restart can drop a live call. Talk's,
for example:

```json
{"service": 1, "name": "talk", "label": "dev.sessionkit.voice.talk",
 "enabled": true, "install": "ears services install --only talk",
 "uninstall": "ears services uninstall --only talk",
 "description": "the live view in a browser",
 "port": 8780, "bind": "127.0.0.1"}
```

When ours does not run, the file still says so, under our own label (never
another program's), with `"enabled": false` and a short `note`:

| What install found | `note` |
| --- | --- |
| a hand-made job it skips, under an old name or at our label | `a hand-made <label> runs instead` |
| the speech port held by another program's server | `:8890 is served by another program` |
| `final.url` pointing at a server elsewhere | `final.url points elsewhere; not managed here` |
| the speech server's checks failing, as a `WARNING` | `not installed: <the reason, one line>` |

Our own speech server, already serving or loaded, keeps `"enabled": true`.
Uninstall that leaves a hand-made job in place writes the same note. A
refused install writes no file.

If a file cannot be written (a read-only `services/` folder, say), install or
uninstall still finishes its launchd work and rolls nothing back: the job
stands. It prints one line on stderr per file, naming the file and the reason,
then exits 3, which means exactly that: the job stands, the service file is not
written. A refusal, a job that did not load or a `mic NOT HEARD` still exits 2,
which wins over 3.

```text
ears services install: service file ~/.sessionkit/voice/services/talk.json not written: Permission denied; the job stands
```

Every exit code `ears services` uses:

| Code | Meaning |
| --- | --- |
| 0 | done |
| 2 | a usage error, a refusal, no launchd, a job that did not load, or a [`mic NOT HEARD`][mic-not-heard] |
| 3 | install or uninstall did its launchd work, but a service file is not written |

The keeper reads `ears.json` on every loop: `listen` (off stops every ear),
`input` (`default` follows the Mac, a name pins the ears to it),
`room_on_call`, and the engine keys, which the capture then follows. Its
variables, set in the plist or the shell that starts it:

| Variable | Default | What it does |
| --- | --- | --- |
| `EARS_CONF` | `~/.sessionkit/voice/settings/ears.json` | The settings file it reads. |
| `EARS_LOG_DIR` | `~/.sessionkit/voice/log` | Where its logs go, and every agent's. |
| `EARS_RUN` | `~/.cache/ears/run` | Its stop files, the input watcher and its state. |
| `EARS_NOTIFY` | the operator's address | Who its notices are mailed to. Set but empty: nobody. |
| `EARS_CALLS` | `1` | `0` runs the room's ear only, no call ears. |
| `CALL_EARS_DIR` | `<root>/call-ears` (the state item [`call-ears`](#the-state-root)) | The call ears' folder and their `STOP` file. |
| `EARS_OUTPUT_FALLBACK` | `1` | `0` never moves the Mac's default output. |
| `EARS_PY` | `.venv/bin/python` in the checkout it runs from | The Python that runs the capture. Install sets it to its own. |
| `EARS_AGENT` | `ears` | The seat the keeper writes and mails as. Install reads it once. |

When its notices fail: each notice's send has 30 seconds. At the third
notice in a row that fails (by default; no `message` found counts), the
keeper says so once, out loud, through the mouth (`mouth say --alert`), and
once more when a notice goes through again. It obeys `ears.json`'s
`mail_alert` and `mail_alert_after`, and `EARS_MAIL_ALERT` and
`EARS_MAIL_ALERT_AFTER` over them, as the turn mailer does
([settings](settings.md#earsjson)), but keeps its own count, in
`keeper-mail.json` in `EARS_RUN`. `EARS_MOUTH` names the mouth command
(default: `EARS_PY -m mouth`).

Its timing knobs (`EARS_INTERVAL`, `EARS_STABLE`, `EARS_BEAT_STALE` and
more) are listed with the log lines they change: [logs.md][log-files].

Install's microphone check (`ears services install`, with listening on) reads
one variable from the shell that runs install:

| Variable | Default | What it does |
| --- | --- | --- |
| `EARS_MIC_CHECK_S` | `60` | How long install waits for the keeper's first heartbeat with sound, in seconds (up to 600). `0` turns the check off. Any other value is the default, and the wait line says so. |

What each outcome means: [troubleshooting][mic-not-heard].

`ears-sounds`, `mouth-sounds` and talk have no `ears services` agent. Their
plists are templates in `launchd/`, which `bin/render-plist` fills in for
this machine.

## Turn mail

The turn mailer (`keeper/ears-mail.py`) mails each finished turn, and wakes
a seat called by name.

- **The wake rules:** `~/.sessionkit/voice/settings/wake.json`, or the path in
  `EARS_WAKE`. `ears wake add SEAT` writes it; the copy the repo ships in
  `keeper/defaults/` names no seats and is never written.
- **Install fixes the path.** The launch agent is given `--rules` with the
  path as it was at install.
- **Its state:** `<root>/ears-mail.state.json`, the state item `ears-mail-state`
  ([the state root](#the-state-root)); a host that already has
  `~/.cache/ears/ears-mail.state.json` keeps it there. Install gives the job `--state`.
- **Its variables:** `EARS_SPEAKER` (who a turn is from, when the speaker
  side-car names nobody), `EARS_MAIL_FROM` (the box, `heard` by default),
  `EARS_MAIL_ROOM` (the room's tag: turns go To `heard+room` by default),
  `EARS_MAIL_DOMAIN` (the host part of the address), `EARS_MAIL_MESSAGE`
  (the `message` command it sends with), and `EARS_MAIL_ALERT` and
  `EARS_MAIL_ALERT_AFTER`, which win over `ears.json`'s `mail_alert` and
  `mail_alert_after` ([settings](settings.md#earsjson)).
- **When mail fails:** at the third send in a row that fails (by default),
  the turn mailer says so once, out loud, through the mouth (`--mouth`,
  `mouth say --alert`), and once more when a send goes through again. It
  reads `ears.json` itself, at `$EARS_CONF` when that is set, else
  `~/.sessionkit/voice/settings/ears.json`.
- **The device copy:** `--device-copy on` (the default) also Cc's each
  room turn to `heard+<device>` on the same send, so a session subscribed
  to a device's address keeps hearing it; `off` sends to the room's
  address only.
- **Delta-call turns:** with `--calls on` (the default) each finished turn
  of a Delta call is mailed To `calls+<bot>-<N>`, From `ears`
  (`--calls-from`), and never to any `heard+` address. `EARS_CALL_SOCKS` names
  the bots' `call-ears.sock` legs, else they are found in sessionphone's
  root and each `~/.<agent>/delta-chat`. See "The call-box mail" in
  [ears.md](ears.md).

## Ears sounds

`keeper/ears-sounds.py` plays a short sound when the ears log an event.

- **The file:** `~/.sessionkit/voice/settings/ears-sounds.json`, or the path in
  `EARS_SOUNDS_SETTINGS` (or `--settings`). It is reread when it changes;
  a bad edit keeps the last good copy.
- **The global switch:** `allow` in `~/.settings/notifications/global.json`
  (or `NOTIFY_GLOBAL`). Off there, no sound plays.
- **Its log:** `~/.sessionkit/voice/log/ears-sounds.jsonl`, or
  `EARS_SOUNDS_LOG`.
- **The heard log it follows:** the home's, or `EARS_SOUNDS_HEARD_DIR`.
- **As a launch agent:** `ears services install` (bare, or `--only sounds`) runs it as
  `dev.sessionkit.voice.ears-sounds`, beside the mouth sounds, on the
  agents' Python. The plist passes the settings file and the log above, and
  `--stop-file ~/.sessionkit/voice/STOP-ears-sounds`: create that file and
  it exits and stays down until the next install. Its output goes to
  `ears-sounds.log` beside the other agents' logs.
- **The dot:** `"dot": true` in the same file shows a small dot on the screen,
  as an alternative to the ticks or beside them. It is off by default, and
  switching it needs no restart.
  - Grey: no sound reaches the ears (listening is off, or the mic gives only
    silence). When listening starts it stays grey until the first sound arrives,
    with a working mic up to about 15 s. Small dim green: sound arrives. Blinking
    green: they hear speech. Blue: a line is being spoken;
    music does not count.
  - It follows the room's microphone, not a call's.
  - It starts at the top right of the main screen. Drag it anywhere; it keeps
    its place in `ears-dot.position` in voice's state root.
  - `keeper/ears_dot.py` builds the window from `keeper/ears-dot.swift` the
    first time, which needs Apple's Command Line Tools
    (`xcode-select --install`). Without them there is no dot, and
    `ears-sounds.log` says so. `EARS_DOT_BIN` names another program to run
    in its place.
  - On Windows, and in WSL, the window is `keeper/ears-dot.ps1`, run by
    Windows' own PowerShell: nothing to build or install. Other Linux systems
    have no dot yet, and `ears-sounds.log` says so.

## The mouth

The mouth reads its settings file for every line, so a change applies to
the next line queued.

- **The file:** `$MOUTH_SETTINGS`; else `~/.sessionkit/voice/settings/mouth.json`
  when it exists; else the old `<root>/mouth/settings.json`.
- **The layers above it.** For a line's voice, volume, duck, levelling and
  lead, the mouth also reads the agent, seat and session layers, through
  `session settings`, over the file. Every other key comes from the file
  alone ([the settings page][cascade-mouth]).
- **The key:** a speech server's key is `$MOUTH_TTS_KEY`, else
  `~/.sessionkit/voice/settings/tts.key` (yours, mode 600). It is never read from
  `mouth.json`.
- **Its folder:** `$MOUTH_DIR`, else `<root>/mouth/`. The timed overrides
  live there: `barge.json` (`mouth barge`) and `duck.json` (`mouth duck`).
- **Clone voices:** read from VoiceMode's config, never written:
  `VOICEMODE_VOICES_DIR` and the other `VOICEMODE_` clone variables, from
  the environment, then `~/.voicemode/voicemode.env` ([models.md][models]).

The variables most often set:

| Variable | What it does |
| --- | --- |
| `MOUTH_DEVICE` | The output a line plays on when it names none. Wins over `output`. |
| `MOUTH_VOICE` | The voice for a line that names none. In the caller, it wins over `voice` unless the host file locks `voice`. |
| `MOUTH_KOKORO_URL`, `MOUTH_KOKORO_MODEL` | The speech server and its model. Each wins over its half of `tts`. |
| `MOUTH_BARGE_WORDS` | The words that cut a line, when `barge_words` is unset. The setting wins over it. |
| `MOUTH_RESUME_ANSWER_WORDS`, `MOUTH_RESUME_ANSWER_QUESTION` | Used when `resume_answer_words` or `resume_answer_question` is unset. The setting wins. |
| `MOUTH_ROOM_HOLD` | `off` plays a room line that asks no hold at once, as before; `on` holds it for the end of your turn. Wins over `room_hold`. |
| `MOUTH_MUSIC_INSTRUMENTAL` | `off` plays a file as it is, vocals and all; `on` plays its instrumental. Read by the command that plays the file. Wins over `music_instrumental` in every layer; `mouth play --instrumental` or `--no-instrumental` wins over it. |
| `MOUTH_SEPARATOR` | A command that `mouth split` runs in place of the installed separator. It must take the runner's arguments and print its JSON line. Set, it counts as a separator present. |
| `MOUTH_SEPARATOR_HOME` | Where `mouth split --install` puts the separator's venv, its model and its `installed.json`, in place of `~/.local/share/ears/separator`. |
| `MOUTH_LOG_DIR` | Where the mouth writes its heard-log lines, in place of the home's. |
| `MOUTH_SESSION_BIN` | The `session` command. Set to `""`, the layers above the file are off. |
| `MOUTH_SENDMAIL`, `MOUTH_NOTICE` | How the mouth mails its notices; `MOUTH_NOTICE=off` sends none. |
| `MOUTH_NOTICE_ALERT`, `MOUTH_NOTICE_ALERT_AFTER` | Whether the mouth says so out loud when its notices fail several times in a row (`speak` or `off`), and after how many. Read in the process that sends the notice. Win over `notice_alert` and `notice_alert_after` ([settings](settings.md#mouthjson)). |

The mouth's 39 variables had a `VOICEMODE_MOUTH_` name before, which is
still read; the full list is in [mouth.md][mouth-old].

## Mouth sounds

`keeper/mouth-sounds.py` plays small sounds for the mouth's flow: a line
landing, a line sent to the front, the canned opener, a mid-turn wake, and
an agent taking your words.

- **The file:** `~/.sessionkit/voice/settings/mouth-sounds.json`, or the path in
  `MOUTH_SOUNDS_SETTINGS`. It has no schema; its defaults are in the
  script, and `keeper/defaults/mouth-sounds.json` shows the shape.
- **Its log:** `~/.sessionkit/voice/log/mouth-sounds.jsonl`, or
  `MOUTH_SOUNDS_LOG`.
- **As a launch agent:** `ears services install` (bare, or `--only sounds`) runs it as
  `dev.sessionkit.voice.mouth-sounds`. The plist sets `MOUTH_SOUNDS_SETTINGS`
  and `MOUTH_SOUNDS_LOG` to the paths above and `MOUTH_SOUNDS_STOP` to
  `~/.sessionkit/voice/STOP-mouth-sounds`. `MOUTH_SOUNDS_FIRED` and
  `MOUTH_SOUNDS_CANNED` stay in the keeper's run folder (`EARS_RUN`, else
  `~/.cache/ears/run`): `mid-turn.fired` and `auto-opener.utts`, where the
  scripts that write them put them.

## Talk

`talk serve` has no settings file. Each setting is a flag or a `TALK_*`
variable: `TALK_PERSON`, `TALK_ALLOW_HOSTS`, `TALK_UNIX_SOCKET`,
`TALK_SETTINGS_URL`, `TALK_CALL_URL` and `TALK_SMART_TURN_DIR`. The table
is in [talk.md][talk-settings].

- **As a service:** `ears services install --only talk` (opt-in) runs it
  as `dev.sessionkit.voice.talk` on `127.0.0.1:8780`, its log
  `~/.sessionkit/voice/log/talk.log`. `--allow-host NAME` writes
  `TALK_ALLOW_HOSTS` into the job; a re-run keeps the job's `TALK_*`
  settings.
- **Its token:** `<root>/talk/token`, mode 0600, made by the first
  `talk serve`.
- **Its socket,** in socket mode: `<root>/talk/talk.sock` by default.
- **Each seat's offsets** it reads: `$EARS_HOME`, else the seat's home.

## The speech server

The mlx-audio server that the ears' Parakeet and the mouth's Kokoro both
use, on `127.0.0.1:8890`. `ears services install` uses an mlx-audio
server it finds there, and installs its own only when the port is free.

- **Its home:** `~/.local/share/ears/speech` (its venv), or
  `EARS_SPEECH_HOME`. `EARS_SPEECH_PY` names a Python that already has it.
- **Its logs:** `~/.sessionkit/voice/log/mlx-audio/`.
- **Its cache cap:** MLX's buffer cache is capped at 512 MiB (536870912
  bytes). Set `MLX_AUDIO_CACHE_LIMIT` (whole bytes) when you run
  `ears services install` to change it; install writes it into the plist
  ([the speech server](speech-server.md#its-memory-cap)).

## The speakers side-car

Opt-in (`ears services install --only speakers`). It names who spoke each
heard line.

- **Its home:** `<root>/speakers` (the references), the state item `speakers`
  ([the state root](#the-state-root)), or `EARS_SPEAKERS_HOME`. Install makes it 0700. A host
  whose `~/.local/share/ears/speakers` already holds references keeps it there.
- **Its venv:** `~/.local/share/ears/speakers/venv`, which stays outside the root.
- **More:** [speakers/README.md][speakers].

## The audio devices file

The keeper's input watcher writes this Mac's audio devices to
`<root>/audio-devices.json`, the state item `audio-devices` ([the state root](#the-state-root)).
`AUDIO_DEVICES_FILE` (a full path) moves it, and a host that already has
`${XDG_STATE_HOME:-~/.local/state}/audio/devices.json` keeps it there
([audio-devices.md][devices]). A reader asks `ears home state-dir audio-devices`.

## The operator

Who the operator is comes from sessiontools' settings, read only through
`session operator`. sessionvoice never opens that file. Three things use
it: the keeper's notices (when `EARS_NOTIFY` is unset), who may barge in
when `barge_in` is unset, and which senders the mouth takes mail from. With
no operator configured, none of the three uses one.

## Settings

Every key of `ears.json`, `ears-sounds.json` and `mouth.json`: its type,
its default, what it does and which file it lives in, and how far each
part follows the family's settings layers today:
[docs/settings.md][settings].

[settings]: settings.md
[cascade-ears]: settings.md#the-ears-read-one-file
[cascade-mouth]: settings.md#the-mouth-reads-some-keys-from-the-layers
[home]: logs.md#the-state-root
[log-files]: logs.md#the-log-files
[models]: models.md
[ears-old]: ears.md#old-environment-names
[heard-hook]: ears.md#the-heard-hook
[mouth-old]: mouth.md#old-environment-names
[talk-settings]: talk.md#settings
[speakers]: ../speakers/README.md
[devices]: audio-devices.md
[upgrade-labels]: upgrade-labels.md
[mic-not-heard]: troubleshooting.md#install-the-microphone-was-not-heard
