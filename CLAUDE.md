# Vintage Film Effect - Blender 5.0 CLI Pipeline

## Project Overview
CLI tool that transforms input MP4 video into footage that looks like a recently discovered amateur documentary filmed before the 1960s. Uses Blender's compositor for visual effects and ffmpeg for audio degradation.

## Usage
```bash
./render.sh input.mp4 output.mp4                              # B&W vintage (default)
./render.sh input.mp4 output.mp4 bw                           # B&W vintage (explicit)
./render.sh input.mp4 output.mp4 color                        # Faded Kodachrome color
./render.sh input.mp4 output.mp4 bw "Film Scratches.mp4"      # With overlay scratches
```

## File Structure
- `vintage_filter.py` - Main Blender Python script (compositor node tree + frame handler)
- `render.sh` - Shell wrapper orchestrating Blender → ffmpeg pipeline

## Architecture
```
render.sh
  Step 1: blender --background --python vintage_filter.py -- input.mp4 intermediate.mp4 mode [scratch_overlay.mp4]
  Step 2: ffmpeg audio degradation (highpass/lowpass/hiss via anoisesrc) → output.mp4
  Step 3: cleanup intermediate file
```

## Dependencies
- **Blender 5.0+** - installed at `C:\Program Files\Blender Foundation\Blender 5.0\blender.exe`
- **ffmpeg/ffprobe** - on PATH

## Blender 5.0 API Notes (Critical)
This project targets Blender 5.0 which has breaking API changes from 4.x:

- **Render output**: Must set `media_type = 'VIDEO'` before `file_format = 'FFMPEG'`
- **Compositor tree**: Uses `bpy.data.node_groups.new()` + `scene.compositing_node_group` (not `scene.node_tree`)
- **No CompositorNodeMixRGB**: Use `ShaderNodeMixRGB` instead (inputs: Factor/Color1/Color2, output: Color)
- **No CompositorNodeTexture**: Removed entirely; use ShaderNodeTexNoise/ShaderNodeTexVoronoi
- **No ShaderNodeMapping in compositor**: Use `ShaderNodeVectorMath` (ADD) for coordinate offsets
- **ColorBalance**: No properties (`correction_method`, `lift`, `gamma`, `gain`). Use input sockets by index: [4]=Lift RGBA, [6]=Gamma RGBA, [8]=Gain RGBA
- **Blur**: No `size_x`/`size_y`. Use `inputs[1]` (Size, 2D vector)
- **EllipseMask**: No `width`/`height`. Use `inputs[4]` (Size, 2D vector)
- **Transform**: No `filter_type` property
- **BrightContrast**: Input is `'Brightness'` not `'Bright'`
- **LensDistortion**: Input is `'Distortion'` not `'Distort'`
- **Output node**: Use `NodeGroupOutput` (not `CompositorNodeComposite`) with node group API
- **CompositorNodeScale**: No `space` property; compute scale factors manually from render vs source resolution
- **CompositorNodeMovieClip**: No `frame_offset` or `frame_start`; cannot programmatically loop clips
- **VSE**: `sequence_editor.sequences` doesn't exist; audio strip API changed

## ffmpeg 8.0 Notes
- **`aevalsrc=random(0)`** produces NaN/Inf — use `anoisesrc` instead for white noise/hiss
- **`vibrato` filter** produces NaN when chained with certain filters — removed from pipeline
- Audio degradation pulls from original input file (not Blender intermediate which has empty audio)

## Compositor Pipeline (13 stages)
```
MovieClip → Transform(gate weave) → BrightContrast(flicker)
  → HueSat → ColorBalance → [RGBCurves if color]
    → Mix(Overlay: grain) → Mix(Screen: scratches) → Mix(Screen: dust)
      → Mix(Multiply: vignette) → Mix(Multiply: burns)
        → LensDistortion → Blur(soft focus) → NodeGroupOutput
```

### Scratch Overlay (optional)
When a scratch overlay video is provided (4th CLI arg):
- Loaded as a second MovieClip → Scale(to render size) → BrightContrast(boost) → Mix(Screen)
- Replaces the procedural voronoi scratch texture
- SCREEN blend mode makes the overlay's black background transparent
- BrightContrast boost (contrast +100) amplifies faint scratches

## Temporal Effects (frame_change_pre handler)
All animated per-frame via seeded RNG for deterministic output:
- Frame stutter (~16fps simulation)
- Gate weave (±4px pseudo-perlin shift)
- Flicker (brightness variation + 3% deep dips)
- Splice artifacts (bright flash every 300-600 frames)
- Grain/dust/burn texture animation via VectorMath offset nodes
- Scratch visibility randomization (procedural mode only)
