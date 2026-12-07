#!/usr/bin/env bash
# has-input.sh NAME: exit 0 if macOS lists an audio device called NAME with
# input channels. Parses one device block (its header is at 8 spaces).
# On Linux (EARS_AUDIO_OS, else uname -s): pactl, through ears.pulse (docs/linux.md).
if [ "${EARS_AUDIO_OS:-$(uname -s)}" = Linux ]; then
  exec "${EARS_PY:-$(cd "$(dirname "$0")/.." && pwd)/.venv/bin/python}" -m ears.pulse has-input "$1"
fi
system_profiler SPAudioDataType | awk -v n="        $1:" '
  /^        [^ ].*:$/ { inblk = ($0 == n) ; next }
  inblk && /Input Channels/ { found = 1 }
  END { exit !found }'
