# Blender Python script: 10-second cinematic room blast (fixed version)
# Run in Blender: Scripting > Open > this file > Run Script.
# Works in Blender 4.2 - 5.x. Lightweight: EEVEE, 960x540 preview, 16 samples
# (fine for 16 GB RAM / RX 580).
#
# Timeline (24 fps, 240 frames):
#   1-60    quiet room, slow camera push-in
#   61      blast: fireball + light flash + camera shake
#   61-150  furniture/debris fly on ballistic arcs, bounce off walls, land on the floor
#   150-240 dust settles, everything lies still on the floor
import bpy, math, random, os
from mathutils import Vector, Euler

random.seed(12)

FPS = 24
BLAST_FRAME = 61
END_FRAME = 240
BLAST_CENTER = Vector((0.1, 0.4, 0.9))

# Interior limits for flying objects (walls at x=+-3.9, back wall y=3.45, ceiling 4.2).
# The front is open toward the camera; y_min keeps things inside the floor area.
ROOM_MIN = Vector((-3.78, -3.3, 0.0))
ROOM_MAX = Vector((3.78, 3.33, 4.08))
GRAVITY = -9.81 * 0.75          # slightly slow-motion for a cinematic feel


# ---------------------------------------------------------------------------
# Clean scene (also purges data left over from previous runs, so materials
# don't pile up as "Warm plaster.001", ".002", ...)
# ---------------------------------------------------------------------------
if bpy.context.object and bpy.context.object.mode != 'OBJECT':
    bpy.ops.object.mode_set(mode='OBJECT')
for ob in list(bpy.data.objects):
    bpy.data.objects.remove(ob, do_unlink=True)
for coll in (bpy.data.meshes, bpy.data.materials, bpy.data.cameras,
             bpy.data.lights, bpy.data.actions):
    for block in list(coll):
        if block.users == 0:
            coll.remove(block)

scene = bpy.context.scene
scene.frame_start = 1
scene.frame_end = END_FRAME
scene.render.fps = FPS
scene.render.resolution_x = 1280
scene.render.resolution_y = 720
scene.render.resolution_percentage = 75   # raise to 100 after preview

# Engine name differs per version: BLENDER_EEVEE_NEXT in 4.2-4.4, BLENDER_EEVEE elsewhere.
for engine in ('BLENDER_EEVEE_NEXT', 'BLENDER_EEVEE'):
    try:
        scene.render.engine = engine
        break
    except TypeError:
        pass

# Video output. Blender 5.x needs media_type = 'VIDEO' before choosing FFMPEG.
img = scene.render.image_settings
if hasattr(img, "media_type"):
    img.media_type = 'VIDEO'
img.file_format = 'FFMPEG'
scene.render.ffmpeg.format = 'MPEG4'
scene.render.ffmpeg.codec = 'H264'
scene.render.ffmpeg.constant_rate_factor = 'HIGH'
img.color_mode = 'RGB'
scene.render.film_transparent = False

# AgX looks only exist with the AgX view transform (the original combined
# 'Standard' with an AgX look, which raises an error).
try:
    scene.view_settings.view_transform = 'AgX'
    scene.view_settings.look = 'AgX - Medium High Contrast'
except TypeError:
    scene.view_settings.view_transform = 'Standard'

if hasattr(scene, "eevee"):
    scene.eevee.taa_render_samples = 16
    scene.eevee.taa_samples = 8
# Motion blur sells the speed of the blast.
if hasattr(scene.render, "use_motion_blur"):
    scene.render.use_motion_blur = True
    scene.render.motion_blur_shutter = 0.5
elif hasattr(scene, "eevee") and hasattr(scene.eevee, "use_motion_blur"):
    scene.eevee.use_motion_blur = True

prefs_edit = bpy.context.preferences.edit
old_interp = prefs_edit.keyframe_new_interpolation_type


def set_interp(kind):
    # Sets the interpolation of newly inserted keyframes. Works in Blender 4 and 5
    # (Blender 5 removed Action.fcurves, which the original script relied on).
    prefs_edit.keyframe_new_interpolation_type = kind


# ---------------------------------------------------------------------------
# World
# ---------------------------------------------------------------------------
world = bpy.data.worlds[0] if bpy.data.worlds else bpy.data.worlds.new("World")
scene.world = world
world.use_nodes = True
bg = world.node_tree.nodes.get("Background")
bg.inputs[0].default_value = (0.035, 0.045, 0.065, 1)
bg.inputs[1].default_value = 0.35


# ---------------------------------------------------------------------------
# Materials
# ---------------------------------------------------------------------------
def socket(node, *names):
    for n in names:
        if n in node.inputs:
            return node.inputs[n]
    raise KeyError(names)


def mat(name, color, rough=0.7, metallic=0.0):
    m = bpy.data.materials.new(name)
    m.diffuse_color = (*color, 1)
    m.use_nodes = True
    bs = m.node_tree.nodes.get("Principled BSDF")
    bs.inputs["Base Color"].default_value = (*color, 1)
    bs.inputs["Roughness"].default_value = rough
    bs.inputs["Metallic"].default_value = metallic
    return m


def make_blended(m):
    if hasattr(m, "surface_render_method"):      # EEVEE Next (4.2+)
        m.surface_render_method = 'BLENDED'
    elif hasattr(m, "blend_method"):
        m.blend_method = 'BLEND'


wallmat = mat("Warm plaster", (0.48, 0.42, 0.34))
floor_mat = mat("Dark oak floor", (0.16, 0.095, 0.055), 0.42)
wood = mat("Walnut furniture", (0.22, 0.105, 0.045), 0.35)
fabric = mat("Muted blue fabric", (0.055, 0.12, 0.19), 0.9)
metal = mat("Dark metal", (0.08, 0.09, 0.10), 0.28, 0.65)
glass = mat("Glass", (0.16, 0.23, 0.28), 0.18, 0.25)
charred = mat("Charred wood", (0.03, 0.022, 0.018), 0.95)

dustmat = mat("Dust", (0.42, 0.36, 0.27), 1.0)
make_blended(dustmat)
dust_alpha = socket(dustmat.node_tree.nodes.get("Principled BSDF"), "Alpha")


# ---------------------------------------------------------------------------
# Geometry helpers
# ---------------------------------------------------------------------------
def cube(name, loc, scale, material, bevel=0.04):
    bpy.ops.mesh.primitive_cube_add(size=1, location=loc)
    o = bpy.context.object
    o.name = name
    o.dimensions = scale
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
    if material:
        o.data.materials.append(material)
    if bevel:
        mod = o.modifiers.new("Soft worn edges", "BEVEL")
        mod.width = bevel
        mod.segments = 2
        o.modifiers.new("Weighted corner normals", "WEIGHTED_NORMAL")
    return o


def attach(child, parent):
    # Parent while keeping the child where it is, so parts move as one unit.
    child.parent = parent
    child.matrix_parent_inverse = parent.matrix_world.inverted()


def hide_until(obj, frame):
    obj.hide_viewport = obj.hide_render = True
    obj.keyframe_insert("hide_viewport", frame=1)
    obj.keyframe_insert("hide_render", frame=1)
    obj.hide_viewport = obj.hide_render = False
    obj.keyframe_insert("hide_viewport", frame=frame)
    obj.keyframe_insert("hide_render", frame=frame)


def hide_from(obj, frame):
    obj.hide_viewport = obj.hide_render = False
    obj.keyframe_insert("hide_viewport", frame=1)
    obj.keyframe_insert("hide_render", frame=1)
    obj.hide_viewport = obj.hide_render = True
    obj.keyframe_insert("hide_viewport", frame=frame)
    obj.keyframe_insert("hide_render", frame=frame)
    obj.hide_viewport = obj.hide_render = False   # visible in the viewport at frame 1


# ---------------------------------------------------------------------------
# Room shell: open front for camera
# ---------------------------------------------------------------------------
cube("Floor", (0, 0, -0.15), (8, 7, 0.3), floor_mat, 0.03)
cube("Back wall", (0, 3.45, 2.0), (8, 0.2, 4.3), wallmat)
cube("Left wall", (-3.9, 0, 2.0), (0.2, 7, 4.3), wallmat)
cube("Right wall", (3.9, 0, 2.0), (0.2, 7, 4.3), wallmat)
cube("Ceiling", (0, 0, 4.2), (8, 7, 0.2), wallmat)

for x in (-3.78, 3.78):
    cube("Baseboard", (x, 0, 0.12), (0.08, 6.8, 0.22), wood, 0.015)
cube("Back baseboard", (0, 3.31, 0.12), (7.7, 0.08, 0.22), wood, 0.015)

# Window on back wall
cube("Window frame", (-1.9, 3.30, 2.55), (2.2, 0.10, 1.55), wood, 0.03)
window_glass = cube("Window glass", (-1.9, 3.235, 2.55), (1.98, 0.035, 1.33), glass, 0.01)
cube("Window vertical bar", (-1.9, 3.20, 2.55), (0.045, 0.04, 1.35), wood, 0.01)
cube("Window horizontal bar", (-1.9, 3.20, 2.55), (2.0, 0.04, 0.045), wood, 0.01)

# Framed picture
picture_frame = cube("Picture frame", (1.1, 3.29, 2.65), (1.05, 0.09, 0.85), wood, 0.035)
attach(cube("Picture", (1.1, 3.235, 2.65), (0.88, 0.025, 0.68), fabric, 0.01), picture_frame)

# Sofa
sofa_base = cube("Sofa base", (0.2, 1.25, 0.48), (2.65, 0.95, 0.42), fabric, 0.12)
sofa_back = cube("Sofa back", (0.2, 1.72, 1.05), (2.65, 0.28, 1.25), fabric, 0.12)
cushions = [cube("Sofa cushion", (x, 1.15, 0.76), (0.78, 0.78, 0.22), fabric, 0.09)
            for x in (-0.65, 0.2, 1.05)]

# Coffee table
table_top = cube("Coffee table top", (0.0, -0.65, 0.72), (1.8, 1.0, 0.14), wood, 0.06)
table_legs = [cube("Table leg", (x, y, 0.34), (0.12, 0.12, 0.68), metal, 0.025)
              for x in (-0.75, 0.75) for y in (-1.02, -0.28)]

# Cabinet: door and drawer seams are parented so they don't float in the air
# after the cabinet is thrown (they were left behind in the original).
cabinet = cube("Side cabinet", (2.55, 2.1, 0.72), (1.0, 0.65, 1.35), wood, 0.06)
attach(cube("Cabinet door", (2.55, 1.755, 0.72), (0.88, 0.035, 1.18), wood, 0.025), cabinet)
for z in (0.42, 0.78, 1.14):
    attach(cube("Drawer seam", (2.55, 1.73, z), (0.78, 0.02, 0.012), metal, 0.002), cabinet)

# TV and stand (screen parented to the TV body)
tv_stand = cube("TV stand", (-2.65, 1.45, 0.52), (1.35, 0.55, 0.9), wood, 0.06)
tv = cube("Television", (-2.65, 1.65, 1.55), (1.55, 0.12, 0.95), metal, 0.035)
attach(cube("TV screen", (-2.65, 1.575, 1.55), (1.42, 0.025, 0.82), glass, 0.01), tv)

# Small loose objects on table
loose = [cube(n, l, s, m, 0.025) for n, l, s, m in [
    ("Ceramic vase", (-0.45, -0.55, 0.92), (0.28, 0.28, 0.42), wallmat),
    ("Book", (0.48, -0.65, 0.83), (0.48, 0.32, 0.07), fabric),
    ("Small box", (0.15, -0.30, 0.88), (0.22, 0.22, 0.18), wood),
]]

# Floor lamp: one unit
lamp = cube("Lamp base", (2.55, 0.2, 0.12), (0.42, 0.42, 0.16), metal)
attach(cube("Lamp stem", (2.55, 0.2, 0.72), (0.07, 0.07, 1.1), metal), lamp)
attach(cube("Lamp shade", (2.55, 0.2, 1.35), (0.48, 0.48, 0.28), wallmat), lamp)

# Debris chunks: hidden until the blast (the original had them hovering in mid-air
# from frame 1).
debris = []
for i in range(30):
    ang = random.uniform(0, math.tau)
    rad = random.uniform(0.1, 0.6)
    start = BLAST_CENTER + Vector((math.cos(ang) * rad, math.sin(ang) * rad,
                                   random.uniform(-0.3, 0.6)))
    s = random.uniform(0.06, 0.2)
    d = cube("Flying debris", start, (s, s * random.uniform(0.5, 1.3), s * random.uniform(0.3, 1.0)),
             random.choice([wood, wallmat, floor_mat, charred]), 0.01)
    d.rotation_euler = (random.uniform(0, 3), random.uniform(0, 3), random.uniform(0, 3))
    hide_until(d, BLAST_FRAME)
    debris.append(d)


# ---------------------------------------------------------------------------
# Ballistic blast simulation, baked to keyframes.
# Objects launch away from the blast centre (closer = earlier & faster),
# arc under gravity, bounce off walls/ceiling, and come to rest on the floor
# lying flat on a face, instead of hovering mid-air.
# ---------------------------------------------------------------------------
def local_corners(obj):
    # Bounding-box corners of obj and its children, in obj's local space.
    inv = obj.matrix_world.inverted()
    pts = []
    for o in [obj] + list(obj.children):
        mw = o.matrix_world
        pts += [inv @ (mw @ Vector(c)) for c in o.bound_box]
    return pts


def extents(corners, rot):
    m = rot.to_matrix()
    w = [m @ c for c in corners]
    return (Vector((min(p.x for p in w), min(p.y for p in w), min(p.z for p in w))),
            Vector((max(p.x for p in w), max(p.y for p in w), max(p.z for p in w))))


def nearest(a, step, offset=0.0):
    return round((a - offset) / step) * step + offset


def flat_target(rot, corners):
    # Lie on the largest face (smallest dimension pointing up): a table top ends
    # up flat, not balanced on its edge. Euler XYZ: rx=pi/2 -> local Y up,
    # ry=pi/2 -> local X up, both multiples of pi -> local Z up.
    lo, hi = extents(corners, Euler((0, 0, 0)))
    size = hi - lo
    up_axis = min(range(3), key=lambda i: size[i])
    h = math.pi / 2
    if up_axis == 2:
        return nearest(rot.x, math.pi), nearest(rot.y, math.pi)
    if up_axis == 1:
        return nearest(rot.x, math.pi, h), nearest(rot.y, math.pi)
    return nearest(rot.x, math.pi), nearest(rot.y, math.pi, h)


def simulate(obj, power=1.0, extra_delay=0):
    bpy.context.view_layer.update()
    corners = local_corners(obj)
    pos = obj.location.copy()
    rot = obj.rotation_euler.copy()
    dims = obj.dimensions
    volume = max(dims.x * dims.y * dims.z, 0.001)

    offset = pos - BLAST_CENTER
    dist = max(offset.length, 0.2)
    direction = offset.normalized() if offset.length > 1e-4 else Vector((0, -1, 0))
    direction.z = max(direction.z, 0) + 0.55        # kick everything upward a bit
    direction += Vector((random.uniform(-.25, .25), random.uniform(-.25, .25), 0))
    direction.normalize()

    speed = power * 9.0 / (1.0 + 1.8 * volume ** 0.5) / (0.6 + 0.4 * dist)
    vel = direction * speed
    spin = Vector((random.uniform(-1, 1), random.uniform(-1, 1), random.uniform(-1, 1)))
    spin *= speed * random.uniform(0.6, 1.3) / (1.0 + volume)

    launch = BLAST_FRAME + int(dist * 1.5) + extra_delay   # shock wave travels outward

    obj.keyframe_insert("location", frame=1)
    obj.keyframe_insert("rotation_euler", frame=1)
    obj.keyframe_insert("location", frame=launch)
    obj.keyframe_insert("rotation_euler", frame=launch)

    dt = 1.0 / FPS
    resting = False
    target_rot = None
    still_frames = 0
    for f in range(launch + 1, END_FRAME + 1):
        vel.z += GRAVITY * dt
        if not resting:
            vel *= 0.995                      # air drag
        pos += vel * dt
        rot = Euler((rot.x + spin.x * dt, rot.y + spin.y * dt, rot.z + spin.z * dt))

        lo, hi = extents(corners, rot)
        # Walls / ceiling: bounce with energy loss
        for axis in range(3):
            if axis == 2:
                if pos.z + hi.z > ROOM_MAX.z:
                    pos.z = ROOM_MAX.z - hi.z
                    vel.z = -abs(vel.z) * 0.3
                continue
            if pos[axis] + lo[axis] < ROOM_MIN[axis]:
                pos[axis] = ROOM_MIN[axis] - lo[axis]
                vel[axis] = abs(vel[axis]) * 0.35
                spin *= 0.6
            elif pos[axis] + hi[axis] > ROOM_MAX[axis]:
                pos[axis] = ROOM_MAX[axis] - hi[axis]
                vel[axis] = -abs(vel[axis]) * 0.35
                spin *= 0.6
        # Floor
        if pos.z + lo.z <= ROOM_MIN.z + 1e-4:
            pos.z = ROOM_MIN.z - lo.z
            if vel.z < -1.6 and not resting:      # hard hit: bounce
                vel.z = -vel.z * 0.3
                vel.x *= 0.6
                vel.y *= 0.6
                spin *= 0.5
            else:                                 # slide and settle flat on a face
                resting = True
                vel.z = 0
                vel.x *= 0.72
                vel.y *= 0.72
                spin *= 0.6
                if target_rot is None:
                    target_rot = flat_target(rot, corners)
                rot.x += (target_rot[0] - rot.x) * 0.3
                rot.y += (target_rot[1] - rot.y) * 0.3
                lo, hi = extents(corners, rot)
                pos.z = ROOM_MIN.z - lo.z

        obj.location = pos
        obj.rotation_euler = rot
        obj.keyframe_insert("location", frame=f)
        obj.keyframe_insert("rotation_euler", frame=f)

        if resting and vel.length < 0.02 and spin.length < 0.02 and \
                abs(target_rot[0] - rot.x) + abs(target_rot[1] - rot.y) < 0.01:
            still_frames += 1
            if still_frames > 6:
                break
        else:
            still_frames = 0


set_interp('LINEAR')     # dense baked keys: linear avoids overshoot
simulate(sofa_base, 0.9)
simulate(sofa_back, 1.0, 2)
for c in cushions:
    simulate(c, 1.2)
simulate(table_top, 1.1)
for leg in table_legs:
    simulate(leg, 1.1, random.randint(0, 3))
for o in loose:
    simulate(o, 1.3)
simulate(cabinet, 0.9, 3)
simulate(tv, 1.0, 1)
simulate(tv_stand, 0.8, 2)
simulate(lamp, 1.0)
simulate(picture_frame, 0.5, 4)
for d in debris:
    simulate(d, random.uniform(1.2, 1.8), random.randint(0, 3))

# Window glass blows out (it would not survive a blast).
hide_from(window_glass, BLAST_FRAME + 3)


# ---------------------------------------------------------------------------
# Dust puffs: soft, semi-transparent clouds that expand, drift and fade.
# (The original only keyed location once, so puffs sat at their end position
# the whole time, and they were opaque.)
# ---------------------------------------------------------------------------
set_interp('BEZIER')
for i in range(36):
    ang = random.uniform(0, math.tau)
    rad = random.uniform(0.1, 1.2)
    start = BLAST_CENTER + Vector((math.cos(ang) * rad, math.sin(ang) * rad,
                                   random.uniform(-0.4, 1.4)))
    bpy.ops.mesh.primitive_ico_sphere_add(subdivisions=2, radius=1, location=start)
    p = bpy.context.object
    p.name = "Dust puff"
    bpy.ops.object.shade_smooth()
    p.data.materials.append(dustmat)
    p0 = BLAST_FRAME + i % 6
    p.scale = (0.05, 0.05, 0.05)
    p.keyframe_insert("location", frame=p0)
    p.keyframe_insert("scale", frame=p0)
    p.location = start + Vector((math.cos(ang) * random.uniform(1.0, 2.8),
                                 math.sin(ang) * random.uniform(1.0, 2.8),
                                 random.uniform(0.2, 1.0)))
    big = random.uniform(0.3, 0.7)
    p.scale = (big, big, big * 0.8)
    p.keyframe_insert("location", frame=p0 + 40 + i % 12)
    p.keyframe_insert("scale", frame=p0 + 40 + i % 12)
    p.location.z -= random.uniform(0.3, 0.8)         # slowly sinks
    p.scale = (big * 1.3, big * 1.3, big * 0.9)
    p.keyframe_insert("location", frame=END_FRAME)
    p.keyframe_insert("scale", frame=END_FRAME)
    hide_until(p, p0)
    # Hide once fully faded (stacked transparent layers render black in Cycles).
    p.hide_viewport = p.hide_render = True
    p.keyframe_insert("hide_viewport", frame=226)
    p.keyframe_insert("hide_render", frame=226)
    p.hide_viewport = p.hide_render = False

# Dust opacity: invisible -> thick -> mostly settled
for f, a in [(1, 0.0), (BLAST_FRAME, 0.0), (BLAST_FRAME + 8, 0.35), (150, 0.15), (225, 0.0)]:
    dust_alpha.default_value = a
    dust_alpha.keyframe_insert("default_value", frame=f)


# ---------------------------------------------------------------------------
# Blast flash: emissive fireball + a point light that actually lights the room.
# (The original never keyframed Emission Strength, so the sphere never glowed
# and stayed in the middle of the room for the rest of the video.)
# ---------------------------------------------------------------------------
flashmat = mat("Blast flash", (1.0, 0.3, 0.06))
fb = flashmat.node_tree.nodes.get("Principled BSDF")
socket(fb, "Emission Color", "Emission").default_value = (1.0, 0.35, 0.06, 1)
emit = socket(fb, "Emission Strength")

bpy.ops.mesh.primitive_uv_sphere_add(segments=24, ring_count=12, radius=0.5, location=BLAST_CENTER)
flash = bpy.context.object
flash.name = "Blast fireball"
bpy.ops.object.shade_smooth()
flash.data.materials.append(flashmat)

for f, s, e in [(BLAST_FRAME - 1, 0.02, 0.0), (BLAST_FRAME, 0.6, 12.0),
                (BLAST_FRAME + 3, 2.0, 5.0), (BLAST_FRAME + 8, 2.6, 0.0)]:
    flash.scale = (s, s, s)
    flash.keyframe_insert("scale", frame=f)
    emit.default_value = e
    emit.keyframe_insert("default_value", frame=f)
hide_until(flash, BLAST_FRAME)
flash.hide_viewport = flash.hide_render = True
flash.keyframe_insert("hide_viewport", frame=BLAST_FRAME + 9)
flash.keyframe_insert("hide_render", frame=BLAST_FRAME + 9)
flash.hide_viewport = flash.hide_render = False

bpy.ops.object.light_add(type='POINT', location=BLAST_CENTER + Vector((0, 0, 0.3)))
flash_light = bpy.context.object
flash_light.name = "Blast light"
flash_light.data.color = (1.0, 0.55, 0.22)
flash_light.data.shadow_soft_size = 0.6
for f, e in [(1, 0), (BLAST_FRAME - 1, 0), (BLAST_FRAME, 25000), (BLAST_FRAME + 3, 12000),
             (BLAST_FRAME + 12, 1500), (BLAST_FRAME + 30, 0)]:
    flash_light.data.energy = e
    flash_light.data.keyframe_insert("energy", frame=f)


# ---------------------------------------------------------------------------
# Camera: slow push-in, focus on a fixed point (the original focused on the
# sofa, which flies away), decaying shake after the blast.
# ---------------------------------------------------------------------------
bpy.ops.object.empty_add(type='PLAIN_AXES', location=(0, 0.6, 1.1))
focus = bpy.context.object
focus.name = "Camera focus"

# Below ceiling height, so the camera looks into the room instead of at the
# ceiling's top and the outside of the right wall.
cam_start = Vector((3.4, -10.5, 3.3))
cam_end = Vector((2.7, -8.6, 2.9))
target = Vector((0, 0.8, 1.3))

bpy.ops.object.camera_add(location=cam_start)
cam = bpy.context.object
cam.name = "Cinematic Camera"
cam.data.lens = 35
cam.data.dof.use_dof = True
cam.data.dof.focus_object = focus
cam.data.dof.aperture_fstop = 8.0
scene.camera = cam
cam.rotation_mode = 'XYZ'

cam.keyframe_insert("location", frame=1)
cam.location = cam_end
cam.keyframe_insert("location", frame=END_FRAME)


def aim(loc):
    return (target - loc).to_track_quat('-Z', 'Y').to_euler()


# Rotation: aim at the target along the dolly, plus shake that decays after the blast.
set_interp('LINEAR')
for f in range(1, END_FRAME + 1):
    if f < BLAST_FRAME and f % 4 != 1:
        continue                                  # sparse keys before the blast
    t = (f - 1) / (END_FRAME - 1)
    t = t * t * (3 - 2 * t)                       # same ease as the bezier dolly
    r = aim(cam_start.lerp(cam_end, t))
    if f >= BLAST_FRAME:
        k = math.exp(-(f - BLAST_FRAME) / 8.0) * 0.012
        r.x += random.uniform(-k, k)
        r.y += random.uniform(-k, k) * 0.5
        r.z += random.uniform(-k, k)
    cam.rotation_euler = r
    cam.keyframe_insert("rotation_euler", frame=f)


# ---------------------------------------------------------------------------
# Lighting (key light moved below the ceiling: at z=6.5 the ceiling slab
# blocked most of it).
# ---------------------------------------------------------------------------
def area(name, loc, energy, size, color, aim_at):
    bpy.ops.object.light_add(type='AREA', location=loc)
    l = bpy.context.object
    l.name = name
    l.data.energy = energy
    l.data.shape = 'DISK'
    l.data.size = size
    l.data.color = color
    if hasattr(l, "visible_camera"):
        l.visible_camera = False
    l.rotation_euler = (Vector(aim_at) - l.location).to_track_quat('-Z', 'Y').to_euler()
    return l


area("Warm key", (1.5, -5.5, 3.6), 1100, 4.0, (1.0, 0.78, 0.58), (0, 0.5, 1))
area("Cool window fill", (-3.0, 2.2, 3.8), 600, 2.5, (0.55, 0.72, 1.0), (0, 0, 1))
area("Back rim", (3.2, 2.0, 3.8), 450, 2.0, (1.0, 0.45, 0.2), (0, 0, 1))


# ---------------------------------------------------------------------------
# Finish
# ---------------------------------------------------------------------------
set_interp(old_interp)
scene.frame_set(1)

# "//" paths only work once the .blend has been saved; an unsaved session would
# otherwise write next to the Blender executable (often not writable).
blend_path = bpy.data.filepath or os.path.join(os.path.expanduser("~"), "room_blast_10sec.blend")
bpy.ops.wm.save_as_mainfile(filepath=blend_path)
scene.render.filepath = "//room_blast_10sec.mp4"
bpy.ops.wm.save_mainfile()
print("Scene ready:", blend_path)
print("10 seconds / 240 frames. Press Play to preview, then Render > Render Animation.")
