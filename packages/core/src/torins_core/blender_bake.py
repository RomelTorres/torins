"""Runs INSIDE Blender: bakes the house's lighting into one lightmap for the live view.

    blender -b --factory-startup --python-exit-code 1 -P blender_bake.py -- job.json

Same job as a still (blender_still.setup) plus "bake": {"glb", "lightmap", "size"}. The walls,
floors, ceilings, roofs, panels and stairs get a second UV set ("Lightmap", one shared atlas); the
lightmap holds the sky's light (direct and bounced) and the sun's bounced light, as irradiance / pi
(Cycles' diffuse bake without colour). The viewer keeps drawing the sun's direct light itself, with
its shadows, so moving the sun later only needs a new bake for the bounce. Writes the house as GLB
with the second UVs (furniture models left out: the viewer places them) and the lightmap as .hdr.
"""

import os
import sys

import bpy
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import blender_still as S  # noqa: E402

BAKED = {"wall", "floor", "ceiling", "roof", "panel", "stair", "door", "door_leaf", "window"}  # not railings or furniture


def kind(o) -> str:
    return str(o.get("hg_kind") or o.name.split(":")[0])


def main() -> None:
    job = S.load_job()
    bk = job["bake"]
    res = int(bk.get("size", 2048))
    S.say("progress", 2, "loading the house")
    parts = S.setup(job, keep_shapes=True)
    scene = bpy.context.scene
    dev = S.cycles(scene, job["samples"])
    targets = [o for o in scene.objects if o.type == "MESH" and kind(o) in BAKED and o.data.polygons]
    if not targets:
        raise SystemExit("nothing to bake")
    # a second UV set, all targets packed into one atlas
    S.say("progress", 5, f"unwrapping {len(targets)} parts")
    import bmesh

    for o in targets:
        # the GLB has separate corners per triangle: weld them, or every triangle unwraps as its own
        # island and the lightmap shows seams along each one. Texture UVs are per corner, so they
        # stay; the parts are flat-faced, so flat shading replaces the imported normals.
        if "custom_normal" in o.data.attributes:  # Blender 5: the imported normals are an attribute
            o.data.attributes.remove(o.data.attributes["custom_normal"])
        elif o.data.has_custom_normals:
            bpy.context.view_layer.objects.active = o
            bpy.ops.mesh.customdata_custom_splitnormals_clear()
        bm = bmesh.new()
        bm.from_mesh(o.data)
        bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=1e-5)
        for f in bm.faces:
            f.smooth = False
        bm.to_mesh(o.data)
        bm.free()
    for o in targets:
        o.data.uv_layers.active = o.data.uv_layers.get("Lightmap") or o.data.uv_layers.new(name="Lightmap")
    bpy.ops.object.select_all(action="DESELECT")
    for o in targets:
        o.select_set(True)
    bpy.context.view_layer.objects.active = targets[0]
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.select_all(action="SELECT")
    bpy.ops.uv.smart_project(angle_limit=1.15, island_margin=0.004, area_weight=1.0, correct_aspect=True, scale_to_bounds=False)
    bpy.ops.uv.pack_islands(margin=0.004, rotate=True)
    bpy.ops.object.mode_set(mode="OBJECT")
    # every material on a target bakes into the one image, through the Lightmap UVs
    img = bpy.data.images.new("Lightmap", res, res, float_buffer=True, alpha=False)
    mats = {s.material for o in targets for s in o.material_slots if s.material}
    added = []
    for m in mats:
        m.use_nodes = True
        nt = m.node_tree
        uv = nt.nodes.new("ShaderNodeUVMap")
        uv.uv_map = "Lightmap"
        tex = nt.nodes.new("ShaderNodeTexImage")
        tex.image = img
        nt.links.new(uv.outputs["UV"], tex.inputs["Vector"])
        nt.nodes.active = tex
        added.append((nt, uv, tex))
    # Blender bakes selected objects one at a time, each pass over the whole image: bake one joined
    # copy instead (same Lightmap UVs), the originals hidden meanwhile, and export the originals
    bpy.ops.object.select_all(action="DESELECT")
    copies = []
    for o in targets:
        c = o.copy()
        c.data = o.data.copy()
        scene.collection.objects.link(c)
        copies.append(c)
    for c in copies:
        c.select_set(True)
    bpy.context.view_layer.objects.active = copies[0]
    if len(copies) > 1:
        bpy.ops.object.join()
    joined = bpy.context.view_layer.objects.active
    for o in targets:
        o.hide_render = True
    bpy.ops.object.select_all(action="DESELECT")
    joined.select_set(True)
    bpy.context.view_layer.objects.active = joined
    bake = scene.render.bake
    bake.margin = 0  # the core denoises each island by its exact texels, then fills the margins
    bake.use_clear = True
    # 1: the sky alone, direct and bounced
    S.say("progress", 10, f"baking the sky light on {dev}")
    parts["sun"].hide_render = True
    bpy.ops.object.bake(type="DIFFUSE", pass_filter={"DIRECT", "INDIRECT"}, use_selected_to_active=False)
    sky = np.empty(res * res * 4, np.float32)
    img.pixels.foreach_get(sky)
    # 2: the sun's bounce alone (its direct light stays live in the viewer)
    S.say("progress", 55, "baking the sun's bounce")
    parts["sun"].hide_render = False
    strength = parts["background"].inputs["Strength"]
    keep = strength.default_value
    strength.default_value = 0.0
    bpy.ops.object.bake(type="DIFFUSE", pass_filter={"INDIRECT"}, use_selected_to_active=False)
    strength.default_value = keep
    sun = np.empty_like(sky)
    img.pixels.foreach_get(sun)
    both = sky + sun
    both[3::4] = 1.0
    img.pixels.foreach_set(both)
    img.filepath_raw = bk["lightmap"]
    img.file_format = "HDR"
    img.save()
    # the house as GLB with both UV sets; no furniture models (the viewer places those)
    S.say("progress", 95, "writing")
    for nt, uv, tex in added:
        nt.nodes.remove(uv)
        nt.nodes.remove(tex)
    mesh = joined.data
    bpy.data.objects.remove(joined, do_unlink=True)
    bpy.data.meshes.remove(mesh)
    for o in parts["models"]:
        bpy.data.objects.remove(o, do_unlink=True)
    for o in scene.objects:
        o.hide_render = False
        o.select_set(False)
    for o in list(scene.objects):
        if o.type in ("LIGHT", "CAMERA"):
            bpy.data.objects.remove(o, do_unlink=True)
    bpy.ops.export_scene.gltf(
        filepath=bk["glb"],
        export_format="GLB",
        export_extras=True,
        export_texcoords=True,
        export_normals=True,
        export_materials="EXPORT",
        export_image_format="NONE",
        export_yup=True,
        export_apply=False,
    )
    S.say("done", bk["glb"])


main()
