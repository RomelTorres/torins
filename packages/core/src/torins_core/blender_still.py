"""Runs INSIDE Blender (not part of the core's imports): a Cycles still of a house.

    blender -b --factory-startup --python-exit-code 1 -P blender_still.py -- job.json

The job (written by torins_core.blender) names the house GLB, the real materials' map files, the
sky, the furniture models and the camera, all in plan coordinates (x east, y north, z up), which is
what Blender's glTF import gives. Progress lines start with "TORINS ".
"""

import json
import math
import sys

import bpy
from mathutils import Matrix, Vector


def say(*a):
    print("TORINS", *a, flush=True)


def lin(hexc: str) -> tuple[float, float, float]:
    """#rrggbb (sRGB) to linear RGB, as Blender's colour inputs want."""
    h = hexc.lstrip("#")
    out = []
    for i in (0, 2, 4):
        c = int(h[i : i + 2], 16) / 255
        out.append(c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4)
    return tuple(out)


def inp(node, *names):
    for n in names:
        if n in node.inputs:
            return node.inputs[n]
    return None


def by_id(sockets, ident):
    return next(s for s in sockets if s.identifier == ident)


def image(nodes, path, color: bool):
    n = nodes.new("ShaderNodeTexImage")
    n.image = bpy.data.images.load(path, check_existing=True)
    if not color:
        try:
            n.image.colorspace_settings.name = "Non-Color"
        except TypeError:
            pass
    return n


def build_material(mat, spec: dict) -> None:
    mat.use_nodes = True
    nt = mat.node_tree
    nodes, links = nt.nodes, nt.links
    nodes.clear()
    out = nodes.new("ShaderNodeOutputMaterial")
    bsdf = nodes.new("ShaderNodeBsdfPrincipled")
    links.new(bsdf.outputs[0], out.inputs["Surface"])
    inp(bsdf, "Base Color").default_value = (*lin(spec.get("base_color") or "#cccccc"), 1)
    inp(bsdf, "Roughness").default_value = float(spec.get("roughness", 0.5))
    inp(bsdf, "Metallic").default_value = float(spec.get("metallic", 0) or 0)
    if (spec.get("transmission") or 0) > 0.5:
        # window glass: clear to light and shadows (thin panes, no refraction), with a faint reflection
        nodes.remove(bsdf)
        clear = nodes.new("ShaderNodeBsdfTransparent")
        gloss = nodes.new("ShaderNodeBsdfGlossy")
        inp(gloss, "Roughness").default_value = 0.02
        mix = nodes.new("ShaderNodeMixShader")
        mix.inputs[0].default_value = 0.08
        links.new(clear.outputs[0], mix.inputs[1])
        links.new(gloss.outputs[0], mix.inputs[2])
        links.new(mix.outputs[0], out.inputs["Surface"])
        return
    tex = spec.get("tex")
    base = tex or spec.get("paint_base")
    if not base:
        return
    uv = nodes.new("ShaderNodeTexCoord")
    mapping = nodes.new("ShaderNodeVectorMath")  # UVs are metres: divide by the size of one repeat
    mapping.operation = "DIVIDE"
    w, h = base["size"]
    mapping.inputs[1].default_value = (w, h, 1)
    links.new(uv.outputs["UV"], mapping.inputs[0])
    nrm_img = image(nodes, base["normal"], False)
    links.new(mapping.outputs[0], nrm_img.inputs["Vector"])
    nmap = nodes.new("ShaderNodeNormalMap")
    nmap.inputs["Strength"].default_value = 1.0 if tex else 0.35
    links.new(nrm_img.outputs["Color"], nmap.inputs["Color"])
    links.new(nmap.outputs["Normal"], inp(bsdf, "Normal"))
    if not tex:
        return
    col = image(nodes, tex["color"], True)
    rough = image(nodes, tex["rough"], False)
    for n in (col, rough):
        links.new(mapping.outputs[0], n.inputs["Vector"])
    links.new(rough.outputs["Color"], inp(bsdf, "Roughness"))
    mul = nodes.new("ShaderNodeMix")
    mul.data_type = "RGBA"
    mul.blend_type = "MULTIPLY"
    by_id(mul.inputs, "Factor_Float").default_value = 1.0
    links.new(col.outputs["Color"], by_id(mul.inputs, "A_Color"))
    by_id(mul.inputs, "B_Color").default_value = (*tex["factor"], 1)
    links.new(by_id(mul.outputs, "Result_Color"), inp(bsdf, "Base Color"))


def place_model(item: dict, keep_shape: bool = False) -> list:
    """A furniture model in place of its plain shape: footprint centred, standing on the floor,
    squeezed to the furniture's size and turned (glTF's front, -y after import, is rotation 0).
    keep_shape hides the plain shape instead of removing it. Returns the model's objects."""
    old = bpy.data.objects.get(f"furniture:{item['id']}")
    if old is not None:
        if keep_shape:
            old.hide_render = True
        else:
            bpy.data.objects.remove(old, do_unlink=True)
    before = set(bpy.data.objects)
    bpy.ops.import_scene.gltf(filepath=item["gltf"])
    new = [o for o in bpy.data.objects if o not in before]
    meshes = [o for o in new if o.type == "MESH"]
    if not meshes:
        return new
    bpy.context.view_layer.update()
    pts = [o.matrix_world @ Vector(c) for o in meshes for c in o.bound_box]
    lo = Vector((min(p.x for p in pts), min(p.y for p in pts), min(p.z for p in pts)))
    hi = Vector((max(p.x for p in pts), max(p.y for p in pts), max(p.z for p in pts)))
    size = hi - lo
    w, d, h = item["size"]
    x, y, z = item["position"]
    m = (
        Matrix.Translation((x, y, z))
        @ Matrix.Rotation(math.radians(item.get("rotation_deg") or 0), 4, "Z")
        @ Matrix.Diagonal((w / max(size.x, 1e-3), d / max(size.y, 1e-3), h / max(size.z, 1e-3), 1))
        @ Matrix.Translation((-(lo.x + hi.x) / 2, -(lo.y + hi.y) / 2, -lo.z))
    )
    for o in new:
        if o.parent is None or o.parent not in new:
            o.matrix_world = m @ o.matrix_world
    return new


def gpu() -> str:
    try:
        prefs = bpy.context.preferences.addons["cycles"].preferences
    except KeyError:
        return "CPU"
    for kind in ("OPTIX", "CUDA", "HIP", "METAL", "ONEAPI"):
        try:
            prefs.compute_device_type = kind
            prefs.get_devices()
        except TypeError:
            continue
        devs = [dv for dv in prefs.devices if dv.type == kind]
        if devs:
            for dv in prefs.devices:
                dv.use = dv.type == kind
            return kind
    return "CPU"


def load_job() -> dict:
    return json.load(open(sys.argv[sys.argv.index("--") + 1], encoding="utf-8"))


def setup(job: dict, keep_shapes: bool = False) -> dict:
    """The house with its real materials, furniture models, sky and sun. Returns the parts the bake
    switches on and off: {"sun", "background", "models"}."""
    bpy.ops.wm.read_factory_settings(use_empty=True)
    say("progress", 2, "loading the house")
    bpy.ops.import_scene.gltf(filepath=job["glb"])
    for mat in bpy.data.materials:
        if mat.name.startswith("hg:") and mat.name[3:] in job["materials"]:
            build_material(mat, job["materials"][mat.name[3:]])
    models = []
    for item in job.get("furniture", []):
        try:
            models += place_model(item, keep_shapes)
        except Exception as e:  # a model that does not load leaves its plain shape out, not the picture
            say("warn", f"furniture {item['id']}: {e}")
    scene = bpy.context.scene
    # sky and sun
    world = bpy.data.worlds.new("Sky")
    scene.world = world
    world.use_nodes = True
    wn = world.node_tree.nodes
    bg = next(n for n in wn if n.type == "BACKGROUND")
    if job.get("sky"):
        env = wn.new("ShaderNodeTexEnvironment")
        env.image = bpy.data.images.load(job["sky"])
        world.node_tree.links.new(env.outputs["Color"], bg.inputs["Color"])
    else:
        bg.inputs["Color"].default_value = (*lin("#cfe0ee"), 1)
    sun = bpy.data.lights.new("Sun", "SUN")
    sun.energy = job.get("sun_strength", 3.0)
    sun.angle = math.radians(1.5)
    so = bpy.data.objects.new("Sun", sun)
    scene.collection.objects.link(so)
    so.rotation_euler = (-Vector(job["sun_dir"])).to_track_quat("-Z", "Y").to_euler()
    return {"sun": so, "background": bg, "models": models}


def cycles(scene, samples: int) -> str:
    try:
        scene.render.engine = "CYCLES"
    except TypeError as e:
        raise SystemExit(f"no Cycles in this Blender: {e}") from e
    dev = gpu()
    scene.cycles.device = "CPU" if dev == "CPU" else "GPU"
    scene.cycles.samples = int(samples)
    scene.cycles.max_bounces = 8
    return dev


def main() -> None:
    job = load_job()
    setup(job)
    scene = bpy.context.scene
    # camera
    cam = bpy.data.cameras.new("Camera")
    cam.sensor_fit = "VERTICAL"
    cam.angle = math.radians(job["camera"]["fov_deg"])
    cam.clip_start, cam.clip_end = 0.05, 1000
    co = bpy.data.objects.new("Camera", cam)
    scene.collection.objects.link(co)
    pos, tgt = Vector(job["camera"]["position"]), Vector(job["camera"]["target"])
    co.location = pos
    co.rotation_euler = (tgt - pos).to_track_quat("-Z", "Y").to_euler()
    scene.camera = co
    dev = cycles(scene, job["samples"])
    scene.cycles.use_denoising = True
    scene.cycles.adaptive_threshold = float(job.get("noise", 0.01))
    if dev != "CPU":
        try:
            scene.cycles.denoising_use_gpu = True  # OpenImageDenoise on the GPU: seconds less per still
        except (AttributeError, TypeError):
            pass
    scene.render.resolution_x, scene.render.resolution_y = job["width"], job["height"]
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    scene.render.filepath = job["out"]
    try:
        scene.view_settings.view_transform = "AgX"
    except TypeError:
        pass
    scene.view_settings.exposure = float(job.get("exposure", 0))
    say("progress", 10, f"rendering on {dev}")
    bpy.ops.render.render(write_still=True)
    say("done", job["out"])


if __name__ == "__main__":
    main()
