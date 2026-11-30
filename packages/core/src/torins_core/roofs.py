"""Roofs from parameters: gable, hip, shed and flat roofs over a rectangle, as planar faces.

A parametric roof gives the plan ``outline`` it covers (4 corners of a rectangle, overhangs
included) and heights of its top surface:

* gable: ridge parallel to outline[0]→outline[1]. Eaves at ``eave_z`` (side 0-1) and
  ``eave_z2`` (side 2-3, default eave_z). Either ``pitch_deg`` (and ``pitch2_deg`` for the other
  side) or ``ridge_z`` with ``ridge_at`` (distance of the ridge from side 0-1, default: centre).
* hip: all four sides slope at ``pitch_deg`` (or up to ``ridge_z``) from ``eave_z``; the ridge
  runs along the longer side; a square outline gives a pyramid.
* shed: one plane from ``eave_z`` along side 0-1, rising across at ``pitch_deg`` (or to
  ``eave_z2`` at side 2-3).
* flat: at ``eave_z``.

``kind = "face"`` (the default) is one hand-made planar face given by its 3D ``points``.
Every roof becomes faces; geometry builds each face as a slab, and the faces trim walls below.
"""

from __future__ import annotations

import math

import numpy as np

PARAMETRIC = ("gable", "hip", "shed", "flat")


class RoofError(ValueError):
    pass


def _rect(outline) -> tuple[np.ndarray, np.ndarray, np.ndarray, float, float]:
    """(A, u, v, length along u, span along v) of a rectangular outline; raises if it isn't one."""
    if outline is None or len(outline) != 4:
        raise RoofError("outline needs 4 corners (a rectangle)")
    p = [np.asarray(q, dtype=np.float64)[:2] for q in outline]
    ab, ad = p[1] - p[0], p[3] - p[0]
    la, ls = float(np.linalg.norm(ab)), float(np.linalg.norm(ad))
    if la < 0.1 or ls < 0.1:
        raise RoofError("outline is too small")
    u, v = ab / la, ad / ls
    if abs(float(np.dot(u, v))) > 0.02 or float(np.linalg.norm(p[0] + ab + ad - p[2])) > 0.02:
        raise RoofError("outline must be a rectangle (corners in order)")
    return p[0], u, v, la, ls


def _p3(p2: np.ndarray, z: float) -> list[float]:
    return [round(float(p2[0]), 4), round(float(p2[1]), 4), round(float(z), 4)]


def faces(rf: dict) -> list[list[list[float]]]:
    """Top-surface faces (3D point lists) of any roof."""
    kind = rf.get("kind") or "face"
    if kind == "face":
        pts = rf.get("points")
        if not pts or len(pts) < 3:
            raise RoofError("a face roof needs at least 3 points")
        return [pts]
    if kind not in PARAMETRIC:
        raise RoofError(f"unknown roof kind {kind!r}")
    a, u, v, length, span = _rect(rf.get("outline"))
    e1 = rf.get("eave_z")
    if e1 is None:
        raise RoofError(f"a {kind} roof needs eave_z")
    pitch, pitch2 = rf.get("pitch_deg"), rf.get("pitch2_deg")
    corners = [a, a + u * length, a + u * length + v * span, a + v * span]
    A, B, C, D = corners

    if kind == "flat":
        return [[_p3(q, e1) for q in corners]]

    if kind == "shed":
        e2 = rf.get("eave_z2")
        if e2 is None:
            if pitch is None:
                raise RoofError("a shed roof needs pitch_deg or eave_z2")
            e2 = e1 + span * math.tan(math.radians(pitch))
        return [[_p3(A, e1), _p3(B, e1), _p3(C, e2), _p3(D, e2)]]

    if kind == "gable":
        e2 = rf.get("eave_z2", None)
        e2 = e1 if e2 is None else e2
        if pitch is not None:
            t1 = math.tan(math.radians(pitch))
            t2 = math.tan(math.radians(pitch2 if pitch2 is not None else pitch))
            x = (e2 - e1 + span * t2) / (t1 + t2)
            rz = e1 + x * t1
        elif rf.get("ridge_z") is not None:
            rz = rf["ridge_z"]
            x = rf.get("ridge_at")
            x = span / 2 if x is None else x
        else:
            raise RoofError("a gable roof needs pitch_deg or ridge_z")
        if not 0.05 < x < span - 0.05:
            raise RoofError(f"the ridge must lie inside the outline (at {x:.2f} m of {span:.2f} m)")
        if rz <= max(e1, e2) + 0.05:
            raise RoofError(f"the ridge ({rz:.2f} m) must be above the eaves ({e1:.2f} / {e2:.2f} m)")
        RA, RB = A + v * x, B + v * x
        return [
            [_p3(A, e1), _p3(B, e1), _p3(RB, rz), _p3(RA, rz)],
            [_p3(RA, rz), _p3(RB, rz), _p3(C, e2), _p3(D, e2)],
        ]

    # hip: ridge along the longer side
    if span > length:
        A, B, C, D = B, C, D, A
        length, span = span, length
        u, v = (B - A) / length, (D - A) / span
    if pitch is not None:
        rz = e1 + span / 2 * math.tan(math.radians(pitch))
    elif rf.get("ridge_z") is not None:
        rz = rf["ridge_z"]
    else:
        raise RoofError("a hip roof needs pitch_deg or ridge_z")
    if rz <= e1 + 0.05:
        raise RoofError("the ridge must be above the eaves")
    R1 = A + u * (span / 2) + v * (span / 2)
    R2 = A + u * (length - span / 2) + v * (span / 2)
    if length - span < 0.01:  # pyramid
        top = _p3((A + C) / 2, rz)
        return [[_p3(p, e1), _p3(q, e1), top] for p, q in ((A, B), (B, C), (C, D), (D, A))]
    return [
        [_p3(A, e1), _p3(B, e1), _p3(R2, rz), _p3(R1, rz)],
        [_p3(B, e1), _p3(C, e1), _p3(R2, rz)],
        [_p3(C, e1), _p3(D, e1), _p3(R1, rz), _p3(R2, rz)],
        [_p3(D, e1), _p3(A, e1), _p3(R1, rz)],
    ]


def describe(rf: dict) -> dict:
    """Derived numbers for a parametric roof: ridge height, pitches per face."""
    out = {"faces": len(faces(rf))}
    zs = [p[2] for f in faces(rf) for p in f]
    out["top_z"], out["eave_z"] = round(max(zs), 3), round(min(zs), 3)
    pitches = []
    for f in faces(rf):
        p = np.asarray(f, dtype=np.float64)
        n = np.zeros(3)
        for i in range(len(p)):
            a, b = p[i], p[(i + 1) % len(p)]
            n += [(a[1] - b[1]) * (a[2] + b[2]), (a[2] - b[2]) * (a[0] + b[0]), (a[0] - b[0]) * (a[1] + b[1])]
        n /= np.linalg.norm(n) or 1
        pitches.append(round(math.degrees(math.acos(min(1.0, abs(n[2])))), 1))
    out["pitch_deg"] = pitches
    return out


def ridges(rf: dict) -> list[tuple[list[float], list[float]]]:
    """Ridge and hip lines (3D segments) of a parametric roof, for ridge tiles. Faces: none."""
    kind = rf.get("kind") or "face"
    if kind not in ("gable", "hip"):
        return []
    fs = faces(rf)
    if kind == "gable":
        return [(fs[0][3], fs[0][2])]
    if len(fs) == 4 and len(fs[0]) == 3:  # pyramid: every face is a triangle to the top
        return [(f[0], f[2]) for f in fs]
    r1, r2 = fs[0][3], fs[0][2]
    b, c = fs[1][0], fs[1][1]
    d, a = fs[3][0], fs[3][1]
    return [(r1, r2), (a, r1), (d, r1), (b, r2), (c, r2)]
