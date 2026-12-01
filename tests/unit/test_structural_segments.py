"""Translate uses the TimberModel's structural segments as it finds them.

A model can arrive with its segments already made upstream (a design canvas
that sets its own discretisation). compas_timber appends segments, so the
translator must not generate a second set on top - nor add one on every
re-solve. And a beam split into several members must not report its support
points as unmatched just because one of the pieces doesn't end on them.
"""

from compas.geometry import Line
from compas.geometry import Point
from compas.geometry import Vector
from compas_timber.connections import TButtJoint
from compas_timber.elements import Beam
from compas_timber.model import TimberModel

from tekton_core.translator import TimberToStructural


def _girder_and_leg():
    """A 4 m girder on two supports, a 3 m leg T-butted to its middle, fixed at the foot."""
    model = TimberModel()
    girder = Beam.from_centerline(Line(Point(0, 0, 0), Point(4, 0, 0)), 0.2, 0.4, z_vector=Vector(0, 0, 1))
    leg = Beam.from_centerline(Line(Point(2, 0, -3), Point(2, 0, 0)), 0.2, 0.4, z_vector=Vector(1, 0, 0))
    model.add_element(girder)
    model.add_element(leg)
    TButtJoint.create(model, leg, girder)
    girder.attributes["support_points"] = [[0, 0, 0, "pinned"], [4, 0, 0, "pinned"]]
    leg.attributes["support_points"] = [[2, 0, -3, "fixed"]]
    return model, girder, leg


def _segment_counts(model):
    return [len(model.get_beam_structural_segments(beam)) for beam in model.beams]


def test_segments_made_once_when_missing():
    model, _, _ = _girder_and_leg()

    TimberToStructural().translate(model)

    assert _segment_counts(model) == [2, 1]  # the girder split at the leg, the leg whole


def test_existing_segments_kept_as_they_are():
    model, _, _ = _girder_and_leg()
    model.create_beam_structural_segments()
    before = [[seg.line for seg in model.get_beam_structural_segments(b)] for b in model.beams]

    TimberToStructural().translate(model)

    after = [[seg.line for seg in model.get_beam_structural_segments(b)] for b in model.beams]
    assert after == before


def test_repeated_translate_adds_nothing():
    model, _, _ = _girder_and_leg()

    for _ in range(3):  # a Grasshopper re-solve translates the same model again
        structural = TimberToStructural().translate(model)

    assert _segment_counts(model) == [2, 1]
    assert len(structural.members) == 3


def test_beam_added_after_a_translate_gets_segments():
    model = TimberModel()
    girder = Beam.from_centerline(Line(Point(0, 0, 0), Point(4, 0, 0)), 0.2, 0.4, z_vector=Vector(0, 0, 1))
    model.add_element(girder)
    TimberToStructural().translate(model)  # the girder now has its segments, alone

    leg = Beam.from_centerline(Line(Point(2, 0, -3), Point(2, 0, 0)), 0.2, 0.4, z_vector=Vector(1, 0, 0))
    model.add_element(leg)
    TButtJoint.create(model, leg, girder)
    structural = TimberToStructural().translate(model)

    assert _segment_counts(model) == [2, 1]  # regenerated: the girder split at the new leg
    assert len(structural.members) == 3


def test_support_on_split_beam_not_reported_unmatched():
    model, _, _ = _girder_and_leg()

    translator = TimberToStructural()
    structural = translator.translate(model)

    assert not [line for line in translator.report if "matched no structural node" in line]
    supported = {node for support in structural.supports for node in support.nodes}
    assert len(supported) == 3


def test_support_off_the_nodes_still_reported():
    model, girder, _ = _girder_and_leg()
    girder.attributes["support_points"].append([1, 0.5, 0, "pinned"])  # off the axis: no node can match

    translator = TimberToStructural()
    translator.translate(model)

    assert "1 declared support point(s) matched no structural node and were ignored" in translator.report


def test_support_types_beside_the_points_survive_the_json():
    """The points as compas_timber has them, [x, y, z]; the types in support_types
    (as Tekton Support writes them) - read back from a model's JSON."""
    from compas.data import json_dumps
    from compas.data import json_loads

    model, girder, leg = _girder_and_leg()
    girder.attributes["support_points"] = [[0, 0, 0], [4, 0, 0]]
    girder.attributes["support_types"] = {"1": "roller"}  # point 0 has none: pinned
    leg.attributes["support_points"] = [[2, 0, -3]]
    leg.attributes["support_types"] = {"0": "fixed"}

    loaded = json_loads(json_dumps(model))
    structural = TimberToStructural().translate(loaded)

    count = {support.name: len(support.nodes) for support in structural.supports}
    assert count == {"Designated pinned support": 1, "Designated roller support": 1, "Designated fixed support": 1}


def test_a_tapered_girder_gives_each_piece_its_two_end_depths():
    """A 6 m girder 0.4 deep at its start to 0.8 at its end, a leg at 3 m: 0.4-0.6 and 0.6-0.8."""
    model = TimberModel()
    girder = Beam.from_centerline(Line(Point(0, 0, 0), Point(6, 0, 0)), 0.2, 0.6, z_vector=Vector(0, 0, 1))
    leg = Beam.from_centerline(Line(Point(3, 0, -3), Point(3, 0, 0)), 0.2, 0.2, z_vector=Vector(1, 0, 0))
    model.add_element(girder)
    model.add_element(leg)
    TButtJoint.create(model, leg, girder)
    girder.attributes["height_profile"] = [[0.0, 0.4], [6.0, 0.8]]
    girder.attributes["support_points"] = [[0, 0, 0], [6, 0, 0]]
    leg.attributes["support_points"] = [[3, 0, -3]]

    structural = TimberToStructural(source_units="m").translate(model)

    sections = {s.id: s for s in structural.sections}
    nodes = {n.id: n.point for n in structural.nodes}
    pieces = []
    for member in structural.members:
        if member.section_end_id is None:
            continue
        x = (nodes[member.node_start].x, nodes[member.node_end].x)
        pieces.append((x, round(sections[member.section_id].height, 3), round(sections[member.section_end_id].height, 3)))
    expect = {((0.0, 3.0), 0.4, 0.6), ((3.0, 6.0), 0.6, 0.8)}
    flipped = {((b, a), hb, ha) for (a, b), ha, hb in expect}
    assert len(pieces) == 2 and all(p in expect | flipped for p in pieces)


def test_the_material_comes_from_the_element():
    """A grade in the beam's attributes, or compas_model's own material on it: the member's material."""
    from compas_model.materials import Timber

    model = TimberModel()
    a = Beam.from_centerline(Line(Point(0, 0, 0), Point(4, 0, 0)), 0.2, 0.4, z_vector=Vector(0, 0, 1))
    b = Beam.from_centerline(Line(Point(0, 1, 0), Point(4, 1, 0)), 0.2, 0.4, z_vector=Vector(0, 0, 1))
    model.add_element(a)
    model.add_element(b)
    a.attributes["material"] = "BU-SSH40h"
    beech = Timber(name="SSH40h")
    model.add_material(beech)
    b.material = beech
    for beam in (a, b):
        beam.attributes["support_points"] = [[0, beam.centerline.start.y, 0], [4, beam.centerline.start.y, 0]]

    structural = TimberToStructural(source_units="m").translate(model)

    sections = {s.id: s for s in structural.sections}
    used = {sections[m.section_id].material_id for m in structural.members}
    assert len(used) == 1  # the alias is the same grade: one material for both beams
    grade = structural.materials[used.pop()]
    assert grade.name == "BU-SSH40h" and grade.E0_mean == 14200 and grade.library_base == "GL28h"
