"""Build a beam model that arrives with its supports, for tekton_timbermodel.ghx.

A design tool that knows where its structure bears hands Tekton a TimberModel
with the supports already in it, and the canvas only loads the file: no
Support component. A 2 x 2 field beam grid (4 m fields) on five columns, the
four corners and the middle.

- The supports go where compas_timber keeps them, ``support_points`` on the
  column, at its foot: the column's structural segments split there.
- Their type goes beside them, ``support_types`` by the point's index, as
  Tekton Support writes it: the corners pinned (no type given), the middle
  column fixed.

Dimensions in mm, matching the Rhino convention.

    python build_beam_model.py [OUT.json]
"""

import sys

from compas.data import json_dump
from compas.geometry import Line
from compas.geometry import Point
from compas.geometry import Vector
from compas_timber.connections import TButtJoint
from compas_timber.connections import XLapJoint
from compas_timber.elements import Beam
from compas_timber.model import TimberModel

FIELD = 4000.0  # mm
FIELDS = 2
HEIGHT = 3000.0  # the grid's axis level
GIRDER = (160.0, 400.0)  # width, height
COLUMN = (200.0, 200.0)
FIXED = {(1, 1)}  # the middle column


def build():
    model = TimberModel()
    span = FIELD * FIELDS
    along_x, along_y = [], []
    for k in range(FIELDS + 1):
        at = k * FIELD
        along_x.append(Beam.from_centerline(Line(Point(0, at, HEIGHT), Point(span, at, HEIGHT)), *GIRDER, z_vector=Vector(0, 0, 1)))
        along_y.append(Beam.from_centerline(Line(Point(at, 0, HEIGHT), Point(at, span, HEIGHT)), *GIRDER, z_vector=Vector(0, 0, 1)))
    for beam in along_x + along_y:
        beam.attributes["category"] = "girder"
        model.add_element(beam)
    for a in along_x:
        for b in along_y:
            XLapJoint.create(model, a, b)

    for i, j in [(0, 0), (FIELDS, 0), (FIELDS, FIELDS), (0, FIELDS), (1, 1)]:
        x, y = i * FIELD, j * FIELD
        column = Beam.from_centerline(Line(Point(x, y, 0), Point(x, y, HEIGHT)), *COLUMN, z_vector=Vector(1, 0, 0))
        column.attributes["category"] = "column"
        column.attributes["support_points"] = [[x, y, 0.0]]
        if (i, j) in FIXED:
            column.attributes["support_types"] = {"0": "fixed"}
        model.add_element(column)
        TButtJoint.create(model, column, along_x[j])
    return model


if __name__ == "__main__":
    out = sys.argv[1] if len(sys.argv) > 1 else "beam_grid_model.json"
    json_dump(build(), out, pretty=True)
    print("wrote", out)
