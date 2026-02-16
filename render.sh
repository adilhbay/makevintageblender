#!/usr/bin/env bash
#
# Vintage Film Effect - CLI Wrapper
#
# Usage: ./render.sh input.mp4 output.mp4 [bw|color] [scratch_overlay.mp4]
#
# Runs Blender for visual effects, then ffmpeg for audio degradation.
#

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# ---------------------------------------------------------------------------
# Parse arguments
# ---------------------------------------------------------------------------

if [ $# -lt 2 ]; then
    echo "Usage: $0 input.mp4 output.mp4 [bw|color] [scratch_overlay.mp4]"
    echo "  bw    - Black & white vintage (default)"
    echo "  color - Faded Kodachrome color"
    echo "  scratch_overlay - Optional film scratches overlay video"
    exit 1
fi

INPUT="$(realpath "$1")"
OUTPUT="$2"
MODE="${3:-bw}"
SCRATCH_OVERLAY="${4:-}"

# ---------------------------------------------------------------------------
# Validate
# ---------------------------------------------------------------------------

if [ ! -f "$INPUT" ]; then
    echo "ERROR: Input file not found: $INPUT"
    exit 1
fi

OUTPUT_DIR="$(dirname "$OUTPUT")"
if [ ! -d "$OUTPUT_DIR" ]; then
    echo "ERROR: Output directory does not exist: $OUTPUT_DIR"
    exit 1
fi

if [[ "$MODE" != "bw" && "$MODE" != "color" ]]; then
    echo "ERROR: Mode must be 'bw' or 'color', got '$MODE'"
    exit 1
fi

BLENDER="blender"
if ! command -v blender &>/dev/null; then
    # Try common Windows install path
    if [ -x "/c/Program Files/Blender Foundation/Blender 5.0/blender.exe" ]; then
        BLENDER="/c/Program Files/Blender Foundation/Blender 5.0/blender.exe"
    else
        echo "ERROR: 'blender' not found on PATH or in default install location"
        exit 1
    fi
fi

if ! command -v ffmpeg &>/dev/null; then
    echo "ERROR: 'ffmpeg' not found on PATH"
    exit 1
fi

# ---------------------------------------------------------------------------
# Intermediate file
# ---------------------------------------------------------------------------

INTERMEDIATE="${OUTPUT%.mp4}_intermediate.mp4"

# ---------------------------------------------------------------------------
# Step 1: Blender visual effects
# ---------------------------------------------------------------------------

echo "=== Step 1/2: Applying visual effects via Blender ==="

BLENDER_ARGS=("$INPUT" "$INTERMEDIATE" "$MODE")
if [ -n "$SCRATCH_OVERLAY" ]; then
    BLENDER_ARGS+=("$(realpath "$SCRATCH_OVERLAY")")
fi

"$BLENDER" --background --python "$SCRIPT_DIR/vintage_filter.py" -- \
    "${BLENDER_ARGS[@]}"

if [ ! -f "$INTERMEDIATE" ]; then
    echo "ERROR: Blender render failed - intermediate file not created"
    exit 1
fi

# ---------------------------------------------------------------------------
# Step 2: ffmpeg audio degradation
# ---------------------------------------------------------------------------

# Check if input has an audio stream
HAS_AUDIO=false
if command -v ffprobe &>/dev/null; then
    AUDIO_STREAMS=$(ffprobe -v error -select_streams a -show_entries stream=index \
        -of csv=p=0 "$INPUT" 2>/dev/null | wc -l)
    if [ "$AUDIO_STREAMS" -gt 0 ]; then
        HAS_AUDIO=true
    fi
else
    # Without ffprobe, assume audio exists and let ffmpeg handle errors
    HAS_AUDIO=true
fi

if [ "$HAS_AUDIO" = true ]; then
    echo "=== Step 2/2: Degrading audio via ffmpeg ==="

    ffmpeg -y \
        -i "$INTERMEDIATE" \
        -i "$INPUT" \
        -f lavfi -i "anoisesrc=d=9999:c=white:r=44100:a=0.015" \
        -filter_complex "\
            [1:a]highpass=f=200,lowpass=f=3000[degraded]; \
            [degraded][2:a]amix=inputs=2:duration=first:dropout_transition=0[out]" \
        -map 0:v -map "[out]" \
        -c:v copy \
        -c:a aac -b:a 96k \
        -shortest \
        "$OUTPUT"

    if [ $? -ne 0 ]; then
        echo "WARNING: Audio degradation failed, copying without audio processing"
        mv "$INTERMEDIATE" "$OUTPUT"
    fi
else
    echo "=== Step 2/2: No audio detected, skipping audio degradation ==="
    mv "$INTERMEDIATE" "$OUTPUT"
fi

# ---------------------------------------------------------------------------
# Step 3: Cleanup
# ---------------------------------------------------------------------------

if [ -f "$INTERMEDIATE" ] && [ "$INTERMEDIATE" != "$OUTPUT" ]; then
    rm -f "$INTERMEDIATE"
fi

echo "=== Done: $OUTPUT ==="
