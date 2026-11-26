#!/usr/bin/env bash
#
# test-51.sh - Test each speaker of a 5.1 system with voice prompts.
#
# Flow:
#   1. Pick the output sink (default sink, or the one given with -t).
#   2. Check the sink layout and warn if it is not 6 channels
#      (PipeWire would then downmix, and the test would not be valid).
#   3. For each channel, speak its name with espeak-ng, route the voice to
#      only that one channel of a 6-channel WAV with ffmpeg, and play it
#      with pw-play.
#   4. The LFE (subwoofer) cannot reproduce speech, so the center speaker
#      announces it and then a low sine tone plays on the LFE channel only.
#
# Requirements: espeak-ng, ffmpeg, pw-play, wpctl (PipeWire).

set -euo pipefail

# ---- Settings -------------------------------------------------------------

RATE=48000          # sample rate of the generated test files
LFE_FREQ=50         # subwoofer test tone frequency in Hz
LFE_SECONDS=3       # subwoofer test tone length
GAP_SECONDS=1       # pause between channels
VOICE="en-us"       # espeak-ng voice

# Test order and labels. The key is the ffmpeg channel name used in the
# "pan" filter; the ffmpeg "5.1" layout is FL+FR+FC+LFE+BL+BR.
CHANNELS=(FL FC FR BR BL LFE)
declare -A LABEL=(
  [FL]="Front left"
  [FC]="Center"
  [FR]="Front right"
  [BR]="Rear right"
  [BL]="Rear left"
  [LFE]="Subwoofer"
)

# PipeWire channel map that matches the ffmpeg "5.1" layout order.
# ffmpeg calls the rear pair BL/BR; PipeWire calls them RL/RR.
PW_MAP="FL,FR,FC,LFE,RL,RR"

# ---- Helpers --------------------------------------------------------------

usage() {
  cat <<EOF
Usage: $(basename "$0") [-t SINK] [-n LOOPS] [-l] [-h]

  -t SINK   Output sink: wpctl ID (e.g. 51) or node name. Default: default sink.
  -n LOOPS  Number of full rounds to play. Default: 1.
  -l        List audio sinks and exit.
  -h        Show this help.
EOF
}

die() { echo "Error: $*" >&2; exit 1; }

# Print one property value of a PipeWire node, e.g. node_prop 51 audio.channels
node_prop() {
  wpctl inspect "$1" 2>/dev/null \
    | sed -n "s/^[ *]*$2 = \"\(.*\)\"/\1/p" | head -n1
}

list_sinks() {
  # Show the Sinks block from wpctl status (IDs and descriptions)
  wpctl status | sed -n '/^Audio/,/^Video/p' | sed -n '/Sinks:/,/Sink endpoints:/p' \
    | sed '$d'
}

# ---- Arguments ------------------------------------------------------------

TARGET="@DEFAULT_AUDIO_SINK@"
LOOPS=1
while getopts ":t:n:lh" opt; do
  case "$opt" in
    t) TARGET="$OPTARG" ;;
    n) LOOPS="$OPTARG" ;;
    l) list_sinks; exit 0 ;;
    h) usage; exit 0 ;;
    *) usage; exit 1 ;;
  esac
done
[[ "$LOOPS" =~ ^[1-9][0-9]*$ ]] || die "LOOPS must be a positive number"

for cmd in espeak-ng ffmpeg pw-play wpctl; do
  command -v "$cmd" >/dev/null || die "'$cmd' is not installed"
done

# ---- Resolve the sink -----------------------------------------------------

# pw-play --target needs a node name or serial, not a wpctl ID,
# so look up node.name for IDs and for the default sink.
if [[ "$TARGET" =~ ^[0-9]+$ || "$TARGET" == "@DEFAULT_AUDIO_SINK@" ]]; then
  SINK_NAME="$(node_prop "$TARGET" node.name)"
  [[ -n "$SINK_NAME" ]] || die "sink '$TARGET' not found (use -l to list sinks)"
else
  SINK_NAME="$TARGET"
fi

SINK_CH="$(node_prop "$TARGET" audio.channels || true)"
SINK_POS="$(node_prop "$TARGET" audio.position || true)"

echo "Sink:     $SINK_NAME"
echo "Layout:   ${SINK_POS:-unknown} (${SINK_CH:-?} channels)"

if [[ -n "$SINK_CH" && "$SINK_CH" -lt 6 ]]; then
  echo
  echo "WARNING: this sink has only $SINK_CH channels."
  echo "PipeWire will downmix the 5.1 signal, so you will NOT hear each"
  echo "speaker on its own. Switch the card to a 5.1 profile first, e.g.:"
  echo "  wpctl status            # find the device ID"
  echo "  pavucontrol             # Configuration tab -> 'Surround 5.1' profile"
  echo
  read -r -p "Continue anyway? [y/N] " ans
  [[ "$ans" =~ ^[Yy]$ ]] || exit 1
fi

# ---- Build the test files -------------------------------------------------

WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

# Render one voice prompt into a 6-channel WAV with sound on one channel only.
# $1 = text, $2 = ffmpeg channel name (FL, FR, FC, BL, BR), $3 = output file
make_voice() {
  espeak-ng -v "$VOICE" -s 150 -w "$WORK/tts.wav" "$1"
  # pan filter: build a 5.1 output, feed mono input to one channel,
  # all channels not listed stay silent.
  ffmpeg -loglevel error -y -i "$WORK/tts.wav" \
    -af "pan=5.1|$2=c0,aresample=$RATE" \
    -c:a pcm_s16le "$3"
}

echo "Preparing prompts..."
for ch in "${CHANNELS[@]}"; do
  if [[ "$ch" == "LFE" ]]; then
    # Announce on center, because a subwoofer cannot play speech clearly.
    make_voice "Subwoofer" FC "$WORK/LFE_voice.wav"
    # Low sine tone on the LFE channel only, with short fades to avoid clicks.
    ffmpeg -loglevel error -y \
      -f lavfi -i "sine=frequency=$LFE_FREQ:sample_rate=$RATE:duration=$LFE_SECONDS" \
      -af "afade=t=in:d=0.2,afade=t=out:st=$((LFE_SECONDS - 1)).8:d=0.2,pan=5.1|LFE=c0" \
      -c:a pcm_s16le "$WORK/LFE_tone.wav"
  else
    make_voice "${LABEL[$ch]}" "$ch" "$WORK/$ch.wav"
  fi
done

# ---- Play -----------------------------------------------------------------

play() {
  pw-play --target "$SINK_NAME" --channels 6 --channel-map "$PW_MAP" "$1"
}

for ((round = 1; round <= LOOPS; round++)); do
  [[ "$LOOPS" -gt 1 ]] && echo "Round $round of $LOOPS"
  for ch in "${CHANNELS[@]}"; do
    printf '  %-4s %s\n' "$ch" "${LABEL[$ch]}"
    if [[ "$ch" == "LFE" ]]; then
      play "$WORK/LFE_voice.wav"
      play "$WORK/LFE_tone.wav"
    else
      play "$WORK/$ch.wav"
    fi
    sleep "$GAP_SECONDS"
  done
done

echo "Done."
