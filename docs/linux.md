# Linux

On Linux, sessionvoice asks PulseAudio (or PipeWire's pulse server) through `pactl` for
everything it asks Core Audio for on a Mac: the audio devices file, the default output and
input, the device lists, setting the default output, and the output volume and mute.
The ears and the mouth speak to any OpenAI-compatible speech server, so on Linux point them
at the whisper.cpp and Kokoro servers you already run (VoiceMode's are on :2022 and :8880).

What works and what does not yet:

| piece | Linux |
|---|---|
| audio devices file ([audio-devices.md](audio-devices.md)) | `python -m ears.pulse watch`, the same file and rules as `input-watch` |
| the keeper's `SwitchAudioSource` and `system_profiler` | `pactl`, through `ears.pulse` |
| `keeper/has-input.sh`, `keeper/speak` | `pactl`, through `ears.pulse` |
| `mouth devices` current output, input, volume, mute | `pactl` (`src/mouth/coreaudio.py` hands off to `ears.pulse`); the output list is still PortAudio's (`pulse`, `default`), so no line is marked current |
| the install mic check | the devices file, else `pactl` |
| the lid probe | `/proc/acpi/button/lid/*/state`; none (WSL, a desktop) is `unknown`, which counts as open |
| the speech server probe ([speech-server.md](speech-server.md)) | `lsof`, else `ss`; no launch-agent scan |
| `ears services install`, `uninstall`, `status` | systemd --user units, [below](#the-services); stt, speech and speakers are macOS only and skipped |

## Pointing the ears and the mouth at the servers

Nothing auto-detects VoiceMode's servers: the built-in default for both is the mlx-audio
server on :8890, which is macOS-only. Name the servers once, in the settings files or the
environment. The environment (the session layer) wins over the file (the host layer).

The mouth (Kokoro, `tts` in `~/.sessionkit/voice/settings/mouth.json`):

    {"tts": {"url": "http://127.0.0.1:8880/v1"}}

or `MOUTH_KOKORO_URL=http://127.0.0.1:8880/v1` (and `MOUTH_KOKORO_MODEL`).

The ears (whisper.cpp, `final` in `~/.sessionkit/voice/settings/ears.json`):

    {"final": {"url": "http://127.0.0.1:2022/v1"}}

or `EARS_LISTEN_STT_URL=http://127.0.0.1:2022/v1` (and `EARS_LISTEN_STT_MODEL`). A URL
named without a model asks for `whisper-1`, which whisper.cpp ignores.

Check them with `mouth say "hello"` and `ears backends`.

## The services

On a host with no `launchctl` and systemd running (`/run/systemd/system`), `ears services
install`, `uninstall` and `status` manage the same jobs as systemd user units, one per job, in
`~/.config/systemd/user/<label>.service`: the same labels (`dev.sessionkit.voice.` then
`ears-keeper`, `ears-mail`, `ears-mouth`, `ears-sounds`, `mouth-sounds` or `talk`), arguments,
environment and log files as the launchd plists. Install writes each unit, reloads the user manager and
starts it with `systemctl --user enable --now`, so it runs at the next login too; `status`
reads `systemctl --user show`; a job that does not start names its
`journalctl --user -u <label>.service`.

| job | Linux |
|---|---|
| keeper, mail, mouth, sounds, talk | installed as units |
| stt (Apple speech), speech (mlx-audio), speakers (the mlx diarizer) | skipped, one line each: macOS only. Install with only these exits 2 |

- A fresh `ears.json` gets `final` = whisper on `:2022`, not mlx-audio on `:8890`
  (`EARS_STT_URL` still wins). The mouth's Kokoro is still yours to name (below).
- A unit at our label without `SESSIONKIT_INSTALLED_BY` in its environment is hand-made: left
  as it is, and ours is skipped, as a hand-made plist is on a Mac.
- The keeper's unit has `KillMode=process` (launchd's AbandonProcessGroup): a restart stops the
  keeper only and leaves its running captures alone, as on a Mac.
- Run install from the shell your seats run under. When it has a `CLAUDE_CONFIG_DIR` other
  than `~/.claude` (a separate profile), the jobs that send mail (keeper, mail, mouth) carry
  it: the mail drop finds live sessions in `$CLAUDE_CONFIG_DIR/sessions`, and without it
  every heard turn reached no seat. The same holds on a Mac.
- `SESSIONPLATFORM_SERVICE_MANAGER` (`launchd` or `systemd`) and `SESSIONPLATFORM_SYSTEMCTL`
  choose the manager and the program (sessionplatform's own variables).

## Choosing the audio path

The keeper, `has-input.sh`, `speak`, the mic check and `mouth devices` take the Linux path
when `uname -s` (Python: `sys.platform`) says Linux. `EARS_AUDIO_OS` (`Darwin` or `Linux`)
overrides it; the tests set it to `Darwin` so the macOS paths stay the ones tested by
default on any host.

## The device names

A device's `name` is pactl's description (`RDP Sink`, `Built-in Audio Analog Stereo`), what
a person reads, as Core Audio's name is on a Mac. Its `uid` is pactl's sink or source name
(`RDPSink`, `alsa_output.pci-...`), stable across reboots. Setting the default output takes
either. A sink's monitor source is never an input. `transport` is `builtin` for a device
whose form factor is `internal`, then the bus (`usb`, `bluetooth`, `pci`, `hdmi`), and
`virtual` for null, RDP (WSLg) and other software devices.

The keeper's macOS name patterns (`EARS_BUILTIN_PAT`, `EARS_BUILTIN_OUT`, `EARS_VIRTUAL_PAT`)
are Mac names; on Linux set them to your devices' descriptions.

## The watcher by hand

    python -m ears.pulse snapshot                       # what pactl says now, as the file's content
    python -m ears.pulse watch --once --json /tmp/d.json  # one read, write, exit
    python -m ears.pulse sas -c -t output               # SwitchAudioSource -c, from pactl

`pactl -f json` is asked first (PulseAudio 16; Ubuntu 22.04 ships 15.99, which has it); a
`pactl` without it is read in its text form.

## WSL2 (WSLg)

WSLg's PulseAudio server (`PULSE_SERVER=unix:/mnt/wslg/PulseServer`) has one sink, `RDP
Sink`, and one source, `RDP Source`, both `virtual`: Windows decides which real speaker and
microphone they are. There is no lid to probe.
