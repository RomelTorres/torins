"""Parts -> binary glTF (GLB), written directly (no exporter library).

* One node per part, named ``kind:id``, with ``extras`` {hg_kind, hg_id, hg_level, ...}; three.js
  puts extras in ``userData``, so a click maps straight back to house.json.
* One primitive per material; materials are named ``hg:<id>`` and carry their house.json spec in
  ``extras`` so the viewer can rebuild patterns (brick, tiles, planks) as textures.
* Flat shading: three vertices per triangle, face normals, UVs in world metres (horizontal
  faces: x, y; walls: along the face and z), matching the Blender builder.
* Axes: model (x east, y north, z up) -> glTF (x, z, -y), a rotation, so winding is kept.
"""

from __future__ import annotations

import json
import struct
from pathlib import Path

import numpy as np

from torins_core.geometry import Part, tri_frames


def _srgb_to_linear(c: float) -> float:
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def _color(hexstr: str) -> list[float]:
    h = hexstr.lstrip("#")
    rgb = [int(h[i : i + 2], 16) / 255 for i in (0, 2, 4)]
    a = int(h[6:8], 16) / 255 if len(h) == 8 else 1.0
    return [_srgb_to_linear(c) for c in rgb] + [a]


def _world_uvs(soup: np.ndarray, nrm: np.ndarray) -> np.ndarray:
    """UVs in metres in each face's own plane, so a texture lies at its real size: floors use x, y;
    any other face u along its level contour, v up its slope (walls: along the wall, height; a
    roof: along the eaves, up the slope, so tile rows run along the eaves)."""
    flat = np.abs(nrm[:, 2]) > 0.999
    h = np.stack([-nrm[:, 1], nrm[:, 0], np.zeros(len(nrm))], axis=1)
    ln = np.sqrt(np.einsum("ij,ij->i", h, h))[:, None]
    h = np.where(ln < 1e-6, np.array([[1.0, 0.0, 0.0]]), h / np.where(ln < 1e-6, 1, ln))
    # nrm x h, element-wise (numpy's cross costs more in axis shuffling than in the work here)
    up = np.stack(
        (
            nrm[:, 1] * h[:, 2] - nrm[:, 2] * h[:, 1],
            nrm[:, 2] * h[:, 0] - nrm[:, 0] * h[:, 2],
            nrm[:, 0] * h[:, 1] - nrm[:, 1] * h[:, 0],
        ),
        axis=1,
    )
    up = up / np.maximum(np.sqrt(np.einsum("ij,ij->i", up, up))[:, None], 1e-9)
    u = np.where(flat[:, None], soup[:, :, 0], np.einsum("mvk,mk->mv", soup, h))
    v = np.where(flat[:, None], soup[:, :, 1], np.einsum("mvk,mk->mv", soup, up))
    return np.stack([u, v], axis=2)  # (m, 3, 2)


def _yup(a: np.ndarray) -> np.ndarray:
    return np.stack([a[..., 0], a[..., 2], -a[..., 1]], axis=-1)


def gltf_material(mid: str, spec: dict) -> dict:
    m = {
        "name": f"hg:{mid}",
        "pbrMetallicRoughness": {
            "baseColorFactor": _color(spec.get("base_color", "#cccccc")),
            "metallicFactor": float(spec.get("metallic", 0.0)),
            "roughnessFactor": float(spec.get("roughness", 0.5)),
        },
        "extras": {"hg_id": mid, "spec": spec},
    }
    if spec.get("transmission", 0) > 0.5:
        m["pbrMetallicRoughness"]["baseColorFactor"][3] = 0.2
        m["alphaMode"] = "BLEND"
    return m


def to_glb(parts: list[Part], materials: dict[str, dict], name: str = "House") -> bytes:
    buf = bytearray()
    views: list[dict] = []
    accessors: list[dict] = []
    meshes: list[dict] = []
    nodes: list[dict] = []
    mat_index: dict[str, int] = {}
    gl_mats: list[dict] = []

    def add_view(data: bytes) -> int:
        while len(buf) % 4:
            buf.append(0)
        views.append({"buffer": 0, "byteOffset": len(buf), "byteLength": len(data), "target": 34962})
        buf.extend(data)
        return len(views) - 1

    def add_accessor(arr: np.ndarray, kind: str, minmax: bool = False) -> int:
        arr = np.ascontiguousarray(arr, dtype=np.float32)
        acc = {"bufferView": add_view(arr.tobytes()), "componentType": 5126, "count": int(arr.shape[0]), "type": kind}
        if minmax:
            acc["min"] = arr.min(axis=0).tolist()
            acc["max"] = arr.max(axis=0).tolist()
        accessors.append(acc)
        return len(accessors) - 1

    def material(mid: str) -> int:
        if mid not in mat_index:
            spec = materials.get(mid) or materials.get("placeholder") or {"base_color": "#ff00ff"}
            gl_mats.append(gltf_material(mid, spec))
            mat_index[mid] = len(gl_mats) - 1
        return mat_index[mid]

    for part in parts:
        prims = []
        for mid in part.groups:
            soup = part.triangles(mid)
            if not len(soup):
                continue
            nrm, _ = tri_frames(soup)
            uv = _world_uvs(soup, nrm).reshape(-1, 2)
            pos = _yup(soup).reshape(-1, 3)
            nor = np.repeat(_yup(nrm), 3, axis=0)  # flat shading: the face normal on all three vertices
            prims.append(
                {
                    "attributes": {
                        "POSITION": add_accessor(pos, "VEC3", minmax=True),
                        "NORMAL": add_accessor(nor, "VEC3"),
                        "TEXCOORD_0": add_accessor(uv, "VEC2"),
                    },
                    "material": material(mid),
                }
            )
        if not prims:
            continue
        meshes.append({"name": part.name, "primitives": prims})
        extras = {"hg_kind": part.kind, "hg_id": part.id, "hg_level": part.level, **part.extras}
        nodes.append({"name": part.name, "mesh": len(meshes) - 1, "extras": extras})

    nodes.append({"name": name, "children": list(range(len(nodes))), "extras": {"hg_name": name}})
    doc = {
        "asset": {"version": "2.0", "generator": "torins-core"},
        "scene": 0,
        "scenes": [{"nodes": [len(nodes) - 1]}],
        "nodes": nodes,
        "meshes": meshes,
        "materials": gl_mats,
        "accessors": accessors,
        "bufferViews": views,
        "buffers": [{"byteLength": len(buf)}],
    }
    js = json.dumps(doc, separators=(",", ":")).encode()
    js += b" " * (-len(js) % 4)
    while len(buf) % 4:
        buf.append(0)
    total = 12 + 8 + len(js) + 8 + len(buf)
    return b"".join(
        [
            struct.pack("<4sII", b"glTF", 2, total),
            struct.pack("<I4s", len(js), b"JSON"),
            js,
            struct.pack("<I4s", len(buf), b"BIN\x00"),
            bytes(buf),
        ]
    )


def read_glb_json(data: bytes) -> dict:
    """The JSON chunk of a GLB (for tests and tools)."""
    magic, version, _ = struct.unpack_from("<4sII", data, 0)
    assert magic == b"glTF" and version == 2
    n, kind = struct.unpack_from("<I4s", data, 12)
    assert kind == b"JSON"
    return json.loads(data[20 : 20 + n])


def write(parts: list[Part], materials: dict[str, dict], path: str | Path, name: str = "House") -> Path:
    path = Path(path)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_bytes(to_glb(parts, materials, name))
    tmp.replace(path)  # atomic: a viewer never reads half a file
    return path
