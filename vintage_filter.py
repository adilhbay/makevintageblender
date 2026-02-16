"""
Vintage Film Effect - Blender 5.0 Compositor Pipeline

Transforms input video to look like recently discovered amateur
documentary footage filmed before the 1960s.

Usage (called by render.sh):
    blender --background --python vintage_filter.py -- input.mp4 output.mp4 bw|color
"""

import bpy
import sys
import os
import math
import random

# ---------------------------------------------------------------------------
# 1. CLI Parsing
# ---------------------------------------------------------------------------

def parse_args():
    argv = sys.argv
    if "--" not in argv:
        print("ERROR: Pass arguments after '--': input.mp4 output.mp4 [bw|color]")
        sys.exit(1)
    args = argv[argv.index("--") + 1:]
    if len(args) < 2:
        print("ERROR: Need at least input and output paths")
        sys.exit(1)
    input_path = os.path.abspath(args[0])
    output_path = os.path.abspath(args[1])
    mode = args[2] if len(args) > 2 else "bw"
    if mode not in ("bw", "color"):
        print(f"ERROR: Mode must be 'bw' or 'color', got '{mode}'")
        sys.exit(1)
    scratch_overlay = None
    if len(args) > 3:
        scratch_overlay = os.path.abspath(args[3])
        if not os.path.isfile(scratch_overlay):
            print(f"WARNING: Scratch overlay not found: {scratch_overlay}, using procedural")
            scratch_overlay = None
    if not os.path.isfile(input_path):
        print(f"ERROR: Input file not found: {input_path}")
        sys.exit(1)
    return input_path, output_path, mode, scratch_overlay

# ---------------------------------------------------------------------------
# 2. Video Probe & Scene Setup
# ---------------------------------------------------------------------------

def setup_scene(input_path):
    clip = bpy.data.movieclips.load(input_path)
    scene = bpy.context.scene
    scene.render.resolution_x = clip.size[0]
    scene.render.resolution_y = clip.size[1]
    scene.render.resolution_percentage = 100
    scene.frame_start = 1
    scene.frame_end = clip.frame_duration
    scene.render.fps = int(round(clip.fps))
    scene.render.fps_base = 1.0
    return clip, scene

# ---------------------------------------------------------------------------
# 3. Render Settings
# ---------------------------------------------------------------------------

def configure_render(scene, output_path):
    # Blender 5.0 requires media_type='VIDEO' before FFMPEG is available
    if hasattr(scene.render.image_settings, 'media_type'):
        scene.render.image_settings.media_type = 'VIDEO'
    scene.render.image_settings.file_format = 'FFMPEG'
    scene.render.ffmpeg.format = 'MPEG4'
    scene.render.ffmpeg.codec = 'H264'
    scene.render.ffmpeg.constant_rate_factor = 'MEDIUM'
    scene.render.ffmpeg.audio_codec = 'AAC'
    scene.render.ffmpeg.audio_bitrate = 128
    scene.render.filepath = output_path

# ---------------------------------------------------------------------------
# 4. Compositor Node Tree (Blender 5.0 API with 4.x fallback)
# ---------------------------------------------------------------------------

USE_NODE_GROUP = False  # Tracks which API path we used

def create_compositor_tree(scene):
    global USE_NODE_GROUP
    tree = None

    # Try Blender 5.0 API: external node group assigned to scene
    try:
        tree = bpy.data.node_groups.new("VintageFilter", "CompositorNodeTree")
        scene.compositing_node_group = tree
        tree.interface.new_socket(name="Image", in_out='OUTPUT', socket_type='NodeSocketColor')
        USE_NODE_GROUP = True
        print("INFO: Using Blender 5.0 node group API")
    except Exception as e:
        print(f"INFO: 5.0 API failed ({e}), falling back to 4.x scene.node_tree")
        if tree and tree.name in bpy.data.node_groups:
            bpy.data.node_groups.remove(tree)
        scene.use_nodes = True
        tree = scene.node_tree
        tree.nodes.clear()
        USE_NODE_GROUP = False

    return tree

# ---------------------------------------------------------------------------
# Helper: add a node at position
# ---------------------------------------------------------------------------

def add_node(tree, node_type, x, y, label=""):
    node = tree.nodes.new(type=node_type)
    node.location = (x, y)
    if label:
        node.label = label
    return node

# ---------------------------------------------------------------------------
# Helper: create procedural texture with coordinate offset node
# ---------------------------------------------------------------------------

def make_texture(tree, name, noise_type, scale, detail, x, y):
    """
    Create a noise/voronoi texture node with ImageCoordinates + VectorMath(ADD)
    for animatable offset. Returns (tex_node, offset_node).
    The offset_node is a ShaderNodeVectorMath whose input[1] can be animated.
    """
    # Coordinates
    coord_node = add_node(tree, 'CompositorNodeImageCoordinates', x - 400, y, f"{name}_coords")

    # VectorMath ADD for animatable offset
    offset_node = add_node(tree, 'ShaderNodeVectorMath', x - 200, y, f"{name}_offset")
    offset_node.operation = 'ADD'
    offset_node.inputs[1].default_value = (0.0, 0.0, 0.0)  # Animated by handler

    tree.links.new(coord_node.outputs['Normalized'], offset_node.inputs[0])

    # Texture node
    if noise_type == "voronoi":
        tex_node = add_node(tree, 'ShaderNodeTexVoronoi', x, y, name)
        tex_node.voronoi_dimensions = '3D'
    else:
        tex_node = add_node(tree, 'ShaderNodeTexNoise', x, y, name)
        tex_node.noise_dimensions = '3D'

    if 'Scale' in tex_node.inputs:
        tex_node.inputs['Scale'].default_value = scale
    if 'Detail' in tex_node.inputs:
        tex_node.inputs['Detail'].default_value = detail

    tree.links.new(offset_node.outputs[0], tex_node.inputs['Vector'])

    return tex_node, offset_node

# ---------------------------------------------------------------------------
# Helper: get the color/value output from a texture node
# ---------------------------------------------------------------------------

def tex_out(tex_node):
    for name in ['Color', 'Factor', 'Distance', 'Value', 'Fac']:
        if name in tex_node.outputs:
            return tex_node.outputs[name]
    return tex_node.outputs[0]

# ---------------------------------------------------------------------------
# 5. Build the Node Pipeline
# ---------------------------------------------------------------------------

def build_pipeline(tree, clip, scene, mode, scratch_overlay=None):
    """
    MovieClip -> Transform(gate weave) -> BrightContrast(flicker)
      -> HueSat -> ColorBalance -> [RGBCurves if color]
        -> Mix(grain) -> Mix(scratches) -> Mix(dust)
          -> Mix(vignette) -> Mix(burns)
            -> LensDistortion -> Output
    """

    nodes = {}
    X = 0
    STEP = 300

    # --- Movie Clip Input ---
    clip_node = add_node(tree, 'CompositorNodeMovieClip', X, 0, "Source")
    clip_node.clip = clip
    nodes['clip'] = clip_node
    X += STEP

    # --- Transform (gate weave) ---
    transform = add_node(tree, 'CompositorNodeTransform', X, 0, "GateWeave")
    tree.links.new(clip_node.outputs['Image'], transform.inputs['Image'])
    nodes['transform'] = transform
    X += STEP

    # --- Brightness/Contrast (flicker) ---
    bc = add_node(tree, 'CompositorNodeBrightContrast', X, 0, "Flicker")
    bc.inputs['Brightness'].default_value = 0.0
    bc.inputs['Contrast'].default_value = 15.0
    tree.links.new(transform.outputs['Image'], bc.inputs['Image'])
    nodes['bright_contrast'] = bc
    X += STEP

    # --- Hue/Saturation ---
    huesat = add_node(tree, 'CompositorNodeHueSat', X, 0, "HueSat")
    huesat.inputs['Hue'].default_value = 0.5
    huesat.inputs['Saturation'].default_value = 0.0 if mode == "bw" else 0.4
    huesat.inputs['Value'].default_value = 1.0
    tree.links.new(bc.outputs['Image'], huesat.inputs['Image'])
    nodes['huesat'] = huesat
    X += STEP

    # --- Color Balance (Lift/Gamma/Gain via input sockets) ---
    # In Blender 5.0: inputs[2]=Type, [4]=Lift RGBA, [6]=Gamma RGBA, [8]=Gain RGBA
    cb = add_node(tree, 'CompositorNodeColorBalance', X, 0, "ColorBalance")
    if mode == "bw":
        cb.inputs[4].default_value = (1.02, 0.98, 0.92, 1.0)   # Lift
        cb.inputs[6].default_value = (1.05, 0.98, 0.85, 1.0)   # Gamma
        cb.inputs[8].default_value = (1.1, 1.0, 0.8, 1.0)      # Gain
    else:
        cb.inputs[4].default_value = (1.0, 0.95, 0.88, 1.0)    # Lift
        cb.inputs[6].default_value = (1.08, 1.0, 0.82, 1.0)    # Gamma
        cb.inputs[8].default_value = (1.12, 0.96, 0.78, 1.0)   # Gain
    tree.links.new(huesat.outputs['Image'], cb.inputs['Image'])
    last_color = cb
    nodes['color_balance'] = cb
    X += STEP

    # --- RGB Curves (color mode only) ---
    if mode == "color":
        curves = add_node(tree, 'CompositorNodeCurveRGB', X, 0, "RGBCurves")
        # Lift blacks to 0.05, cap highlights at 0.92
        mapping = curves.mapping
        c_curve = mapping.curves[3]  # Combined (C) channel
        while len(c_curve.points) > 2:
            c_curve.points.remove(c_curve.points[-1])
        c_curve.points[0].location = (0.0, 0.05)
        c_curve.points[1].location = (1.0, 0.92)
        mapping.update()
        tree.links.new(last_color.outputs['Image'], curves.inputs['Image'])
        last_color = curves
        nodes['rgb_curves'] = curves
        X += STEP

    # --- Procedural textures ---
    TEX_Y = -400

    grain_tex, grain_offset = make_texture(
        tree, "Grain", "noise", scale=80.0, detail=6.0, x=X, y=TEX_Y)
    nodes['grain_tex'] = grain_tex
    nodes['grain_offset'] = grain_offset

    if scratch_overlay:
        scratch_clip = bpy.data.movieclips.load(scratch_overlay)
        scratch_clip_node = add_node(tree, 'CompositorNodeMovieClip', X + STEP, TEX_Y, "ScratchOverlay")
        scratch_clip_node.clip = scratch_clip
        scratch_scale = add_node(tree, 'CompositorNodeScale', X + STEP + 200, TEX_Y, "ScratchScale")
        # Blender 5.0: no 'space' property, compute scale to match render size
        render_x = scene.render.resolution_x
        render_y = scene.render.resolution_y
        overlay_w = scratch_clip.size[0] or render_x
        overlay_h = scratch_clip.size[1] or render_y
        scratch_scale.inputs['X'].default_value = render_x / overlay_w
        scratch_scale.inputs['Y'].default_value = render_y / overlay_h
        tree.links.new(scratch_clip_node.outputs['Image'], scratch_scale.inputs['Image'])
        # Boost overlay contrast so faint scratches become visible
        scratch_boost = add_node(tree, 'CompositorNodeBrightContrast', X + STEP + 400, TEX_Y, "ScratchBoost")
        scratch_boost.inputs['Brightness'].default_value = 0.0
        scratch_boost.inputs['Contrast'].default_value = 100.0
        tree.links.new(scratch_scale.outputs['Image'], scratch_boost.inputs['Image'])
        nodes['scratch_clip_node'] = scratch_clip_node
        nodes['scratch_clip'] = scratch_clip
        nodes['scratch_boost'] = scratch_boost
    else:
        scratch_tex, scratch_offset = make_texture(
            tree, "Scratches", "voronoi", scale=200.0, detail=0.0, x=X + STEP, y=TEX_Y)
        nodes['scratch_tex'] = scratch_tex
        nodes['scratch_offset'] = scratch_offset

    dust_tex, dust_offset = make_texture(
        tree, "Dust", "noise", scale=15.0, detail=3.0, x=X + STEP * 2, y=TEX_Y)
    nodes['dust_tex'] = dust_tex
    nodes['dust_offset'] = dust_offset

    burn_tex, burn_offset = make_texture(
        tree, "Burns", "noise", scale=3.0, detail=2.0, x=X + STEP * 3, y=TEX_Y)
    nodes['burn_tex'] = burn_tex
    nodes['burn_offset'] = burn_offset

    # --- Mix: Grain (Overlay) ---
    # Blender 5.0: use ShaderNodeMixRGB (works in compositor context)
    mix_grain = add_node(tree, 'ShaderNodeMixRGB', X, 0, "MixGrain")
    mix_grain.blend_type = 'OVERLAY'
    mix_grain.inputs['Factor'].default_value = 0.35
    tree.links.new(last_color.outputs['Image'], mix_grain.inputs['Color1'])
    tree.links.new(tex_out(grain_tex), mix_grain.inputs['Color2'])
    nodes['mix_grain'] = mix_grain
    X += STEP

    # --- Mix: Scratches (Add for overlay, Screen for procedural) ---
    mix_scratch = add_node(tree, 'ShaderNodeMixRGB', X, 0, "MixScratches")
    mix_scratch.blend_type = 'SCREEN'
    mix_scratch.inputs['Factor'].default_value = 1.0 if scratch_overlay else 0.0
    tree.links.new(mix_grain.outputs['Color'], mix_scratch.inputs['Color1'])
    if scratch_overlay:
        tree.links.new(nodes['scratch_boost'].outputs['Image'], mix_scratch.inputs['Color2'])
    else:
        tree.links.new(tex_out(scratch_tex), mix_scratch.inputs['Color2'])
    nodes['mix_scratch'] = mix_scratch
    X += STEP

    # --- Mix: Dust (Screen) ---
    mix_dust = add_node(tree, 'ShaderNodeMixRGB', X, 0, "MixDust")
    mix_dust.blend_type = 'SCREEN'
    mix_dust.inputs['Factor'].default_value = 0.15
    tree.links.new(mix_scratch.outputs['Color'], mix_dust.inputs['Color1'])
    tree.links.new(tex_out(dust_tex), mix_dust.inputs['Color2'])
    nodes['mix_dust'] = mix_dust
    X += STEP

    # --- Vignette (Ellipse Mask -> Blur -> Mix Multiply) ---
    ellipse = add_node(tree, 'CompositorNodeEllipseMask', X, -400, "VignetteMask")
    ellipse.inputs[4].default_value = (0.85, 0.85)  # Size (width, height)

    blur_vig = add_node(tree, 'CompositorNodeBlur', X + 150, -400, "VignetteBlur")
    blur_vig.inputs[1].default_value = (200.0, 200.0)  # Size (X, Y)
    tree.links.new(ellipse.outputs['Mask'], blur_vig.inputs['Image'])

    mix_vig = add_node(tree, 'ShaderNodeMixRGB', X, 0, "MixVignette")
    mix_vig.blend_type = 'MULTIPLY'
    mix_vig.inputs['Factor'].default_value = 0.7
    tree.links.new(mix_dust.outputs['Color'], mix_vig.inputs['Color1'])
    tree.links.new(blur_vig.outputs['Image'], mix_vig.inputs['Color2'])
    nodes['mix_vignette'] = mix_vig
    X += STEP

    # --- Mix: Burn marks (Multiply) ---
    mix_burn = add_node(tree, 'ShaderNodeMixRGB', X, 0, "MixBurns")
    mix_burn.blend_type = 'MULTIPLY'
    mix_burn.inputs['Factor'].default_value = 0.15
    tree.links.new(mix_vig.outputs['Color'], mix_burn.inputs['Color1'])
    tree.links.new(tex_out(burn_tex), mix_burn.inputs['Color2'])
    nodes['mix_burn'] = mix_burn
    X += STEP

    # --- Lens Distortion ---
    lens = add_node(tree, 'CompositorNodeLensdist', X, 0, "LensDistortion")
    lens.inputs['Distortion'].default_value = -0.02
    lens.inputs['Dispersion'].default_value = 0.01
    tree.links.new(mix_burn.outputs['Color'], lens.inputs['Image'])
    nodes['lens'] = lens
    X += STEP

    # --- Soft Focus (old lens simulation) ---
    blur = add_node(tree, 'CompositorNodeBlur', X, 0, "SoftFocus")
    blur.inputs[1].default_value = (3.0, 3.0)  # Size (X, Y)
    tree.links.new(lens.outputs['Image'], blur.inputs['Image'])
    nodes['blur'] = blur
    X += STEP

    # --- Output ---
    if USE_NODE_GROUP:
        out_node = add_node(tree, 'NodeGroupOutput', X, 0, "Output")
        tree.links.new(blur.outputs['Image'], out_node.inputs[0])
    else:
        out_node = add_node(tree, 'CompositorNodeComposite', X, 0, "Output")
        tree.links.new(blur.outputs['Image'], out_node.inputs['Image'])
    nodes['output'] = out_node

    return nodes

# ---------------------------------------------------------------------------
# 6. Frame Change Handler (temporal effects)
# ---------------------------------------------------------------------------

def make_frame_handler(nodes, clip, scene):
    """
    Returns a frame_change_pre handler that drives all per-frame animation:
    stutter, gate weave, flicker, splice artifacts, grain/scratch/dust/burn animation.
    """
    source_fps = scene.render.fps
    stutter_ratio = max(1, round(source_fps / 16))

    transform_node = nodes.get('transform')
    bc_node = nodes.get('bright_contrast')
    mix_scratch = nodes.get('mix_scratch')
    grain_offset = nodes.get('grain_offset')
    scratch_offset = nodes.get('scratch_offset')
    dust_offset = nodes.get('dust_offset')
    burn_offset = nodes.get('burn_offset')
    clip_node = nodes.get('clip')

    # Splice timing: pre-compute random splice frames
    rng_setup = random.Random(42)
    splice_frames = set()
    f = rng_setup.randint(300, 600)
    while f <= scene.frame_end:
        splice_frames.add(f)
        splice_frames.add(f + 1)
        f += rng_setup.randint(300, 600)

    def perlin_1d(seed, t, octaves=3):
        """Simple pseudo-perlin using seeded random for smooth-ish noise."""
        rng = random.Random(seed + int(t * 1000))
        val = 0.0
        amp = 1.0
        for _ in range(octaves):
            val += (rng.random() * 2.0 - 1.0) * amp
            amp *= 0.5
        return val

    def handler(scene_ref):
        frame = scene_ref.frame_current
        rng = random.Random(42 + frame)

        # --- Frame stutter: snap clip offset to simulate ~16fps ---
        if clip_node and hasattr(clip_node, 'frame_offset'):
            stuttered = (frame // stutter_ratio) * stutter_ratio
            clip_node.frame_offset = stuttered - frame

        # --- Gate weave: +/-4px random shift ---
        if transform_node:
            weave_x = perlin_1d(1001, frame * 0.1) * 4.0
            weave_y = perlin_1d(2002, frame * 0.1) * 4.0
            transform_node.inputs['X'].default_value = weave_x
            transform_node.inputs['Y'].default_value = weave_y

        # --- Flicker: brightness variation ---
        if bc_node:
            flicker = perlin_1d(3003, frame * 0.15) * 10.0
            # 3% chance of deeper brightness dip
            if rng.random() < 0.03:
                flicker -= rng.uniform(20, 40)
            bc_node.inputs['Brightness'].default_value = flicker

        # --- Splice artifacts: bright flash every 300-600 frames ---
        if bc_node and frame in splice_frames:
            bc_node.inputs['Brightness'].default_value = rng.uniform(70, 120)

        # --- Grain animation: shift offset Z ---
        if grain_offset:
            grain_offset.inputs[1].default_value = (0.0, 0.0, frame * 0.5)

        # --- Scratch animation: shift procedural offset + randomize visibility ---
        if scratch_offset:
            scratch_offset.inputs[1].default_value = (0.0, 0.0, frame * 2.0)
            if mix_scratch:
                r = rng.random()
                if r < 0.10:
                    mix_scratch.inputs['Factor'].default_value = 0.0
                elif r < 0.60:
                    mix_scratch.inputs['Factor'].default_value = 0.5
                else:
                    mix_scratch.inputs['Factor'].default_value = 0.85

        # --- Dust animation: random UV offset ---
        if dust_offset:
            dust_offset.inputs[1].default_value = (
                rng.uniform(-10, 10), rng.uniform(-10, 10), frame * 0.3)

        # --- Burn drift: slow Z shift ---
        if burn_offset:
            burn_offset.inputs[1].default_value = (0.0, 0.0, frame * 0.02)

    return handler

# ---------------------------------------------------------------------------
# 7. Audio Passthrough via VSE
# ---------------------------------------------------------------------------

def setup_audio(scene, input_path):
    if not scene.sequence_editor:
        scene.sequence_editor_create()
    try:
        strip = scene.sequence_editor.sequences.new_sound(
            name="AudioSource",
            filepath=input_path,
            channel=1,
            frame_start=1
        )
        strip.volume = 0.7
        print("INFO: Audio strip added")
    except Exception as e:
        print(f"WARNING: Could not add audio strip ({e}), output may lack audio")

# ---------------------------------------------------------------------------
# 8. Main
# ---------------------------------------------------------------------------

def main():
    input_path, output_path, mode, scratch_overlay = parse_args()

    print(f"=== Vintage Film Effect ===")
    print(f"  Input:  {input_path}")
    print(f"  Output: {output_path}")
    print(f"  Mode:   {mode}")
    if scratch_overlay:
        print(f"  Scratches: {scratch_overlay}")

    # Setup
    clip, scene = setup_scene(input_path)
    print(f"  Resolution: {clip.size[0]}x{clip.size[1]}")
    print(f"  Frames: {clip.frame_duration} @ {clip.fps} fps")

    configure_render(scene, output_path)
    tree = create_compositor_tree(scene)
    nodes = build_pipeline(tree, clip, scene, mode, scratch_overlay)
    setup_audio(scene, input_path)

    # Register frame change handler
    handler = make_frame_handler(nodes, clip, scene)
    bpy.app.handlers.frame_change_pre.clear()
    bpy.app.handlers.frame_change_pre.append(handler)

    # Render
    print("=== Starting render ===")
    bpy.ops.render.render(animation=True)
    print(f"=== Render complete: {output_path} ===")


if __name__ == "__main__":
    main()
