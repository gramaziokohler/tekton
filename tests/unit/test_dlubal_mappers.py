"""Offline tests for the Dlubal mappers.

These construct real protobuf messages from the pinned dlubal-api package, so
they catch field-name and field-type mistakes without a running RFEM instance.
"""

import math

import pytest

from tekton_core.core.model import StructuralMember
from tekton_core.core.model import StructuralSurface
from tekton_core.core.model import StructuralThickness
from tekton_core.core.releases import MemberRelease

rfem = pytest.importorskip("dlubal.api.rfem", reason="dlubal-api not installed")

from tekton_dlubal.dlubal.mappers.mapper_members import MemberMapper  # noqa: E402
from tekton_dlubal.dlubal.mappers.mapper_surfaces import SurfaceMapper  # noqa: E402
from tekton_dlubal.dlubal.mappers.mapper_thicknesses import ThicknessMapper  # noqa: E402


@pytest.fixture
def core():
    return rfem.structure_core


def test_thickness_maps_to_valid_proto(core):
    thickness = StructuralThickness(id=1, name="Thickness 0.200m", material_id=2, thickness=0.2)

    proto = ThicknessMapper(core).map(thickness)

    assert proto.no == 1
    assert proto.material == 2
    assert proto.uniform_thickness == pytest.approx(0.2)


def test_surface_boundary_lines_are_node_numbers(core):
    surface = StructuralSurface(id=1, nodes=[1, 2, 3, 4], thickness_id=1)

    objects = SurfaceMapper(core).map(surface)

    lines, dlubal_surface = objects[:-1], objects[-1]
    # A quad has four boundary lines, each defined by two node numbers.
    assert len(lines) == 4
    assert [list(line.definition_nodes) for line in lines] == [[1, 2], [2, 3], [3, 4], [4, 1]]
    assert list(dlubal_surface.boundary_lines) == [line.no for line in lines]
    assert dlubal_surface.thickness == 1


def test_shared_edges_reuse_the_same_line(core):
    """Adjacent surfaces must reference one shared line, or the mesh is discontinuous."""
    mapper = SurfaceMapper(core)

    first = mapper.map(StructuralSurface(id=1, nodes=[1, 2, 3, 4], thickness_id=1))
    second = mapper.map(StructuralSurface(id=2, nodes=[3, 2, 5, 6], thickness_id=1))

    # Edge (2, 3) is common to both surfaces despite opposite direction, so the
    # second surface emits only three new lines and reuses the existing one.
    assert len(second) - 1 == 3
    shared_line = mapper._lines_map[(2, 3)]
    assert shared_line in list(first[-1].boundary_lines)
    assert shared_line in list(second[-1].boundary_lines)


@pytest.fixture
def member_mapper():
    return MemberMapper(rfem.structure_core, nodes_cache={}, types_for_members=rfem.types_for_members)


def _member(member_id, release=None):
    return StructuralMember(id=member_id, node_start=member_id, node_end=member_id + 1, section_id=1, release_start=release)


def test_pinned_release_becomes_a_member_hinge(member_mapper):
    hinges = member_mapper.map_hinges_for_members([_member(1, MemberRelease.pinned())])

    assert len(hinges) == 1
    hinge = hinges[0]
    # Bending released, everything else restrained.
    assert hinge.moment_release_my == 0.0
    assert hinge.moment_release_mz == 0.0
    assert hinge.axial_release_n == math.inf
    assert hinge.moment_release_mt == math.inf


def test_member_references_its_hinge(member_mapper):
    member = _member(1, MemberRelease.pinned())
    member_mapper.map_hinges_for_members([member])

    proto = member_mapper.map_member(member)

    assert proto.member_hinge_start == 1


def test_identical_releases_share_one_hinge(member_mapper):
    members = [_member(1, MemberRelease.pinned()), _member(2, MemberRelease.pinned())]

    hinges = member_mapper.map_hinges_for_members(members)

    assert len(hinges) == 1
    assert member_mapper.map_member(members[0]).member_hinge_start == member_mapper.map_member(members[1]).member_hinge_start


def test_spring_stiffness_reaches_the_hinge(member_mapper):
    """EC5 connection stiffness must survive into RFEM, not collapse to a hinge."""
    springy = MemberRelease(ry=1500.0, rz=1500.0, name="Kser")

    hinges = member_mapper.map_hinges_for_members([_member(1, springy)])

    assert hinges[0].moment_release_my == 1500.0
    assert hinges[0].name == "Kser"


def test_rigid_members_get_no_hinge(member_mapper):
    hinges = member_mapper.map_hinges_for_members([_member(1, MemberRelease.rigid()), _member(2, None)])

    assert hinges == []
    assert member_mapper.map_member(_member(1)).member_hinge_start == 0


def test_hinged_coupling_needs_no_separate_hinge(member_mapper):
    """RFEM's coupling type is already a hinge-hinge link - for full hinges (all rotations free)."""
    full = MemberRelease(rx=0.0, ry=0.0, rz=0.0, name="full hinge")
    coupling = StructuralMember(
        id=1, node_start=1, node_end=2, section_id=1,
        member_type="COUPLING", release_start=full, release_end=full,
    )

    hinges = member_mapper.map_hinges_for_members([coupling])
    proto = member_mapper.map_member(coupling)

    assert hinges == []
    assert proto.type == 24


def test_coupling_type_follows_which_end_is_hinged(member_mapper):
    """21-24 encode the hinged ends; the translator's one-sided hinge must land on the right side."""
    def coupling(start, end):
        return StructuralMember(id=1, node_start=1, node_end=2, section_id=1, member_type="COUPLING", release_start=start, release_end=end)

    full = MemberRelease(rx=0.0, ry=0.0, rz=0.0, name="full hinge")
    assert member_mapper.map_member(coupling(None, None)).type == 21
    assert member_mapper.map_member(coupling(None, full)).type == 22
    assert member_mapper.map_member(coupling(full, None)).type == 23
    assert member_mapper.map_member(coupling(MemberRelease.rigid(), full)).type == 22


def test_springy_coupling_becomes_a_rigid_member_with_hinges(member_mapper):
    """A spring cannot be expressed by the coupling type, so it needs real hinges."""
    springy = MemberRelease(ry=1500.0, rz=1500.0, name="Kser")
    coupling = StructuralMember(
        id=1, node_start=1, node_end=2, section_id=1,
        member_type="COUPLING", release_start=springy, release_end=springy,
    )

    hinges = member_mapper.map_hinges_for_members([coupling])
    proto = member_mapper.map_member(coupling)

    assert len(hinges) == 1
    assert proto.type == 2
    assert proto.member_hinge_start == 1
    assert proto.member_hinge_end == 1


def test_material_object_resolves_to_rfem_library_name(member_mapper):
    from tekton_core.core.materials import Material as NeutralMaterial

    proto = member_mapper.map_material(1, NeutralMaterial.from_preset("GL24h"))

    assert proto.no == 1
    assert proto.name == "GL24h | EN 14080:2013-09"


def test_string_material_still_maps(member_mapper):
    proto = member_mapper.map_material(2, "C24")

    assert proto.name == "C24 | EN 338:2016-04"


def test_surface_material_variant_is_orthotropic_2d(member_mapper):
    """A plate cannot use the library's 1D timber model; the surface variant is orthotropic 2D, offset in number."""
    proto = member_mapper.map_material(1, "C24", for_surfaces=True)

    models = proto.DESCRIPTOR.fields_by_name["material_model"].enum_type
    assert proto.no == 1001
    assert proto.material_model == models.values_by_name["MATERIAL_MODEL_ORTHOTROPIC_2D"].number
    assert proto.name == "C24 | EN 338:2016-04"


def test_thickness_can_point_at_the_surface_material(core):
    from tekton_dlubal.dlubal.mappers.mapper_thicknesses import ThicknessMapper
    from tekton_core.core.model import StructuralThickness

    proto = ThicknessMapper(core).map(StructuralThickness(id=1, name="t", material_id=1, thickness=0.1), material_id=1001)

    assert proto.material == 1001


def test_partial_release_on_coupling_becomes_explicit_hinge(member_mapper):
    """The neutral 'pinned' keeps torsion; coupling type 22 would free it. So: rigid member + explicit hinge."""
    coupling = StructuralMember(id=1, node_start=1, node_end=2, section_id=1, member_type="COUPLING", release_end=MemberRelease.pinned())

    hinges = member_mapper.map_hinges_for_members([coupling])
    proto = member_mapper.map_member(coupling)

    assert len(hinges) == 1
    assert hinges[0].moment_release_mt == float("inf")  # torsion held
    assert proto.type == 2  # TYPE_RIGID with the hinge, not a coupling type
    assert proto.member_hinge_end == hinges[0].no


def test_full_hinge_on_coupling_keeps_the_coupling_type(member_mapper):
    full = MemberRelease(rx=0.0, ry=0.0, rz=0.0, name="full hinge")
    coupling = StructuralMember(id=1, node_start=1, node_end=2, section_id=1, member_type="COUPLING", release_end=full)

    assert member_mapper.map_hinges_for_members([coupling]) == []
    assert member_mapper.map_member(coupling).type == 22


def test_plate_material_is_isotropic_with_the_neutral_stiffness():
    """The library's orthotropic 2D variant (E90 across) made a one-way slab; the plate must carry E0 both ways."""
    from tekton_core.core.materials import Material

    values = MemberMapper.plate_material_values(Material.resolve("C24"))
    assert values["e_x"] == pytest.approx(11000e6)          # N/m2
    assert values["e_y"] == values["e_x"]
    assert values["nu_xy"] == 0.0 and values["nu_yx"] == 0.0
    for key in ("g_xy", "g_xz", "g_yz"):
        assert values[key] == pytest.approx(values["e_x"] / 2.0)


def test_a_tapered_member_varies_linearly_from_start_to_end(member_mapper):
    member = StructuralMember(id=1, node_start=1, node_end=2, section_id=1, section_end_id=2)

    proto = member_mapper.map_member(member)

    assert proto.cross_section_start == 1 and proto.cross_section_end == 2
    assert proto.cross_section_distribution_type == rfem.structure_core.Member.CROSS_SECTION_DISTRIBUTION_TYPE_LINEAR


def test_a_member_of_one_section_stays_uniform(member_mapper):
    proto = member_mapper.map_member(_member(1))

    assert proto.cross_section_start == proto.cross_section_end == 1
    assert proto.cross_section_distribution_type != rfem.structure_core.Member.CROSS_SECTION_DISTRIBUTION_TYPE_LINEAR


def test_a_grade_rfem_lacks_starts_from_its_library_base(member_mapper):
    proto = member_mapper.map_material(1, "BU-SSH40h")

    assert proto.name.startswith("GL28h")
    values = member_mapper.member_material_values("BU-SSH40h")
    assert values["e"] == pytest.approx(14200e6) and values["g"] == pytest.approx(1100e6)
    assert values["gamma"] == pytest.approx(670 * 10.0)  # RFEM's g = 10: it shows rho = gamma / 10


def test_a_tapered_members_end_section_is_pushed_too():
    from types import SimpleNamespace

    from tekton_dlubal.dlubal.importer import used_sections

    model = SimpleNamespace(members=[
        StructuralMember(id=1, node_start=1, node_end=2, section_id=1, section_end_id=2),
        StructuralMember(id=2, node_start=2, node_end=3, section_id=1),
        StructuralMember(id=3, node_start=3, node_end=4, section_id=9, member_type="RIGID"),
    ])
    assert used_sections(model) == {1, 2}


def test_a_load_rfem_would_read_as_zero_is_left_out():
    from compas.geometry import Vector

    from tekton_core.core.model import StructuralMemberLoad
    from tekton_dlubal.dlubal.mappers.mapper_loads import LoadMapper

    mapper = LoadMapper(rfem.structure_core, getattr(rfem, "loads", None))
    tiny = StructuralMemberLoad(id=1, member_id=1, load_case_id=1, force=Vector(0, 0, -1e-5))
    real = StructuralMemberLoad(id=2, member_id=1, load_case_id=1, force=Vector(0, 0, -2.0))
    assert mapper.map_member_load(tiny) == []
    assert len(mapper.map_member_load(real)) == 1


def test_a_load_transfer_surface_takes_its_x_along_global_x():
    from types import SimpleNamespace

    from tekton_dlubal.dlubal.mappers.mapper_sets import LoadTransferMapper

    mapper = LoadTransferMapper(SimpleNamespace(structure_core=rfem.structure_core), None, None)
    surface = mapper._surface(1, [1, 2, 3, 4], [1, 2], "x")
    S = rfem.structure_core.Surface
    assert surface.load_transfer_direction == S.LOAD_TRANSFER_DIRECTION_IN_X
    assert surface.has_input_axes_rotation
    assert surface.input_axes_rotation_specification_type == S.INPUT_AXES_ROTATION_SPECIFICATION_TYPE_PARALLEL_TO_COORDINATE_SYSTEM
    assert surface.input_axes_coordinate_system == 1
    assert mapper._surface(2, [1, 2, 3, 4], [1, 2], "y").load_transfer_direction == S.LOAD_TRANSFER_DIRECTION_IN_Y


def test_a_field_whose_members_do_not_join_is_no_surface():
    from tekton_dlubal.dlubal.mappers.mapper_sets import closed_chain

    ends = {1: (1, 2), 2: (2, 3), 3: (3, 4), 4: (4, 1), 5: (9, 3)}
    assert closed_chain([1, 2, 3, 4], ends)
    assert not closed_chain([1, 5, 3, 4], ends)  # 5 starts at node 9, not at 2: an open outline


def _wall_model(supported):
    from compas.geometry import Point, Vector

    from tekton_core.core.model import StructuralModel, StructuralNode, StructuralWallLoad

    model = StructuralModel()
    model.nodes = [StructuralNode(id=n, point=Point(4 * (n - 1), 0, 3)) for n in (1, 2, 3)]
    model.members = [StructuralMember(id=m, node_start=m, node_end=m + 1, section_id=1) for m in (1, 2)]
    model.wall_loads = [StructuralWallLoad(
        id=1, load_case_id=9, pressure=Vector(0, 2.0, 0), member_load_ids=[7, 8], transfer_surface=True,
        panels=[{"members": [1, 2], "nodes": [1, 2, 3], "floor": 0.0, "supported": supported}])]
    return model


class _RFEM:
    """What the wall mapper reads back: the members' lines, nothing else yet."""

    def get_object_list(self, query):
        from types import SimpleNamespace

        if type(query[0]).__name__ == "Member":
            return [SimpleNamespace(no=1, line=11), SimpleNamespace(no=2, line=12)]
        return []


def _wall_mapper():
    from types import SimpleNamespace

    from tekton_dlubal.dlubal.mappers.mapper_loads import LoadMapper
    from tekton_dlubal.dlubal.mappers.mapper_sets import WallTransferMapper

    api = SimpleNamespace(structure_core=rfem.structure_core, types_for_lines=rfem.types_for_lines)
    return WallTransferMapper(api, None, LoadMapper(rfem.structure_core, getattr(rfem, "loads", None)))


def test_a_standing_wall_is_a_vertical_surface_on_the_beams_and_a_supported_foot():
    mapper = _wall_mapper()
    model = _wall_model(supported=True)
    assert mapper.skipped_member_loads(model) == {7, 8}
    objects = mapper.build(_RFEM(), model)
    kinds = [type(o).__name__ for o in objects]
    assert kinds.count("Node") == 2 and kinds.count("Line") == 3 and kinds.count("LineSupport") == 1
    (surface,) = [o for o in objects if type(o).__name__ == "Surface"]
    S = rfem.structure_core.Surface
    assert surface.type == S.TYPE_LOAD_TRANSFER
    assert list(surface.loaded_members) == [1, 2] and len(surface.loaded_lines) == 1
    assert surface.load_transfer_direction == S.LOAD_TRANSFER_DIRECTION_IN_X
    assert surface.input_axes_rotation_specification_type == S.INPUT_AXES_ROTATION_SPECIFICATION_TYPE_PARALLEL_TO_LINES
    assert list(surface.boundary_lines)[:2] == [11, 12]
    (load,) = [o for o in objects if type(o).__name__ == "SurfaceLoad"]
    assert list(load.surfaces) == [surface.no]
    feet = [o for o in objects if type(o).__name__ == "Node"]
    assert {round(n.coordinate_3, 6) for n in feet} == {0.0}  # at the floor


def test_a_hung_wall_has_a_free_foot():
    objects = _wall_mapper().build(_RFEM(), _wall_model(supported=False))
    (surface,) = [o for o in objects if type(o).__name__ == "Surface"]
    assert list(surface.loaded_lines) == []
    assert not any(type(o).__name__ == "LineSupport" for o in objects)


def test_an_outline_load_is_one_transfer_surface_on_new_corners_loading_the_members_inside():
    from types import SimpleNamespace

    from compas.geometry import Point, Vector

    from tekton_core.core.model import StructuralAreaLoad, StructuralModel, StructuralNode
    from tekton_dlubal.dlubal.mappers.mapper_loads import LoadMapper
    from tekton_dlubal.dlubal.mappers.mapper_sets import LoadTransferMapper
    from tekton_dlubal.dlubal.numbering import Numbering

    model = StructuralModel()
    model.nodes = [StructuralNode(id=n, point=Point(4 * (n - 1), 0, 3)) for n in (1, 2, 3)]
    model.members = [StructuralMember(id=m, node_start=m, node_end=m + 1, section_id=1) for m in (1, 2)]
    outline = [[-2, -2, 3], [10, -2, 3], [10, 2, 3], [-2, 2, 3]]
    model.area_loads = [StructuralAreaLoad(id=1, load_case_id=5, pressure=Vector(0, 0, -3.0), member_load_ids=[7, 8],
                                           transfer_surface=True, panels=[{"outline": outline, "members": [1, 2]}])]
    api = SimpleNamespace(structure_core=rfem.structure_core)
    from tekton_core.core.backend_map import BackendMap

    numbering = Numbering(BackendMap("rfem"))
    for m in (1, 2):  # as the push numbers the members first
        numbering.member(m)
    loads = LoadMapper(rfem.structure_core, getattr(rfem, "loads", None), numbering=numbering)
    mapper = LoadTransferMapper(api, numbering, loads)
    assert mapper.skipped_member_loads(model) == {7, 8}
    objects = mapper.build(_RFEM(), model)
    kinds = [type(o).__name__ for o in objects]
    assert kinds.count("Node") == 4 and kinds.count("Line") == 4 and kinds.count("Surface") == 1
    (surface,) = [o for o in objects if type(o).__name__ == "Surface"]
    assert surface.type == rfem.structure_core.Surface.TYPE_LOAD_TRANSFER
    assert list(surface.loaded_members) == [1, 2] and len(surface.boundary_lines) == 4
    (load,) = [o for o in objects if type(o).__name__ == "SurfaceLoad"]
    assert list(load.surfaces) == [surface.no]
