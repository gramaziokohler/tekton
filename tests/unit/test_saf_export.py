"""Conformance tests for the SAF exporter.

SAF is a Z-up format (like COMPAS), so the neutral model must be written out
without the Z-down conventions of the Dlubal backend.
"""

import pandas as pd
import pytest
from compas.geometry import Point
from compas.geometry import Vector

from tekton_saf.exporter.saf import SAFExporter
from tekton_core.core.model import StructuralMember
from tekton_core.core.model import StructuralModel
from tekton_core.core.model import StructuralNode
from tekton_core.core.model import StructuralSection
from tekton_core.core.model import StructuralSupport

# Valid enum values per the SAF specification (saf.guide).
SAF_SUPPORT_TYPES = {"Fixed", "Hinged", "Sliding", "Custom"}
SAF_TRANSLATION_CONSTRAINTS = {
    "Rigid",
    "Free",
    "Flexible",
    "Compression only",
    "Tension only",
    "Flexible compression only",
    "Flexible tension only",
    "Non linear",
}
SAF_ROTATION_CONSTRAINTS = {"Free", "Rigid", "Flexible", "Non linear"}


@pytest.fixture
def column_model():
    """A single vertical column from z=0 to z=3, supported at its base."""
    model = StructuralModel()
    model.materials[1] = "C24"
    model.nodes.append(StructuralNode(id=1, point=Point(0, 0, 0)))
    model.nodes.append(StructuralNode(id=2, point=Point(0, 0, 3)))
    model.sections.append(StructuralSection(id=1, name="R_M1 0.1/0.2", width=0.1, height=0.2, shape_type="rectangular", material_id=1))
    model.members.append(
        StructuralMember(
            id=1,
            node_start=1,
            node_end=2,
            section_id=1,
            orientation_vector=Vector(0, 1, 0),
            source_element_id="beam-guid-1",
            source_element_type="beam",
        )
    )
    model.supports.append(
        StructuralSupport(
            id=1,
            nodes=[1],
            name="Base",
            ux=float("inf"),
            uy=float("inf"),
            uz=float("inf"),
            rx=0.0,
            ry=0.0,
            rz=0.0,
        )
    )
    return model


def _sheet(path, name):
    return pd.read_excel(path, sheet_name=name)


@pytest.fixture
def exported(column_model, tmp_path):
    path = tmp_path / "model.xlsx"
    assert SAFExporter(column_model).export(str(path)) is not False
    return path


def test_z_coordinates_are_not_inverted(exported):
    """SAF is Z-up: a column at z=3 must not be exported at z=-3."""
    nodes = _sheet(exported, "StructuralPointConnection")

    z_values = sorted(float(z) for z in nodes["Coordinate Z [m]"])
    assert z_values == [0.0, 3.0]


def test_support_enums_are_spec_conformant(exported):
    supports = _sheet(exported, "StructuralPointSupport")

    assert not supports.empty, "support rows are missing"
    row = supports.iloc[0]
    assert row["Type"] in SAF_SUPPORT_TYPES
    for dof in ("ux", "uy", "uz"):
        assert row[dof] in SAF_TRANSLATION_CONSTRAINTS
    for dof in ("fix", "fiy", "fiz"):
        assert row[dof] in SAF_ROTATION_CONSTRAINTS


def test_fixed_translations_are_rigid_and_free_rotations_are_free(exported):
    supports = _sheet(exported, "StructuralPointSupport")
    row = supports.iloc[0]

    assert row["ux"] == "Rigid"
    assert row["uy"] == "Rigid"
    assert row["uz"] == "Rigid"
    assert row["fix"] == "Free"


def test_member_lcs_vector_is_written(exported):
    """With LCS 'y by vector' the coordinate columns must carry the local-y vector."""
    members = _sheet(exported, "StructuralCurveMember")
    row = members.iloc[0]

    vector = (row["Coordinate X [m]"], row["Coordinate Y [m]"], row["Coordinate Z [m]"])
    assert any(abs(float(c)) > 0 for c in vector), "LCS vector is (0,0,0), which defines no direction"
    assert (float(row["Coordinate X [m]"]), float(row["Coordinate Y [m]"]), float(row["Coordinate Z [m]"])) == (0.0, 1.0, 0.0)


def test_empty_sheets_still_have_headers(column_model, tmp_path):
    """A model without supports must still produce a valid, header-bearing sheet."""
    column_model.supports = []
    path = tmp_path / "no_supports.xlsx"
    SAFExporter(column_model).export(str(path))

    supports = _sheet(path, "StructuralPointSupport")
    assert list(supports.columns), "sheet was written without a header row"
    assert supports.empty


def test_section_dimensions_are_rounded_not_truncated(tmp_path):
    """0.115 m must become 115 mm, not 114; height first (SAF's Rectangle is
    "H; B", as RFEM writes 880;240 for a 240 x 880 girder)."""
    model = StructuralModel()
    model.materials[1] = "C24"
    model.sections.append(StructuralSection(id=1, name="R_M1 0.115/0.2", width=0.115, height=0.2, shape_type="rectangular", material_id=1))

    path = tmp_path / "sections.xlsx"
    SAFExporter(model).export(str(path))

    sections = _sheet(path, "StructuralCrossSection")
    assert sections.iloc[0]["Parameters [mm]"] == "200;115"


def test_load_case_attributes_come_from_the_model(column_model, tmp_path):
    """Action type and load type must reflect the case, not a hardcoded default."""
    from tekton_core.core.model import StructuralLoadCase

    column_model.load_cases.append(StructuralLoadCase(id=1, name="Self-Weight", action_category="PERMANENT", self_weight=True))
    column_model.load_cases.append(StructuralLoadCase(id=2, name="Snow", action_category="SNOW"))

    path = tmp_path / "loads.xlsx"
    SAFExporter(column_model).export(str(path))
    cases = _sheet(path, "StructuralLoadCase")

    self_weight = cases[cases["Name"] == "Self-Weight"].iloc[0]
    snow = cases[cases["Name"] == "Snow"].iloc[0]

    assert self_weight["Action type"] == "Permanent"
    assert snow["Action type"] == "Variable"
    # SAF spells it without a hyphen, and only self-weight cases may use it.
    assert self_weight["Load type"] == "Self weight"
    assert snow["Load type"] != "Self weight"


def test_material_properties_come_from_the_material(column_model, tmp_path):
    """A GL24h model must not export with C24 stiffness."""
    from tekton_core.core.materials import Material

    column_model.materials[1] = Material.from_preset("GL24h")

    path = tmp_path / "materials.xlsx"
    SAFExporter(column_model).export(str(path))
    materials = _sheet(path, "StructuralMaterial")

    row = materials.iloc[0]
    assert row["Quality"] == "GL24h"
    assert float(row["E modulus [MPa]"]) == 11500.0
    assert float(row["Unit mass [kg/m3]"]) == 420.0
    assert float(row["G modulus [MPa]"]) == 650.0


def test_legacy_string_material_still_exports_with_real_properties(column_model, tmp_path):
    """The fixture stores the grade as a plain string - it must still resolve."""
    path = tmp_path / "legacy.xlsx"
    SAFExporter(column_model).export(str(path))
    materials = _sheet(path, "StructuralMaterial")

    row = materials.iloc[0]
    assert row["Quality"] == "C24"
    assert float(row["E modulus [MPa]"]) == 11000.0


# --- loads, combinations, tapered members ---------------------------------

@pytest.fixture
def loaded(column_model, tmp_path):
    """The column with a permanent and a roof case, a line load in each, a
    combination of both, and a second section it tapers to."""
    from tekton_core.core.model import StructuralLoadCase
    from tekton_core.core.model import StructuralMemberLoad
    from tekton_core.core.releases import LoadCombination

    column_model.sections.append(StructuralSection(id=2, name="R_M1 0.1/0.4", width=0.1, height=0.4, shape_type="rectangular", material_id=1))
    column_model.members[0].section_end_id = 2
    column_model.load_cases.append(StructuralLoadCase(id=1, name="G3 substrate", action_category="PERMANENT"))
    column_model.load_cases.append(StructuralLoadCase(id=2, name="Q imposed", action_category="H"))
    column_model.member_loads.append(StructuralMemberLoad(id=1, member_id=1, load_case_id=1, force=Vector(0, 0, -2.5)))
    column_model.member_loads.append(StructuralMemberLoad(id=2, member_id=1, load_case_id=2, force=Vector(0.5, 0, -1.0)))
    column_model.load_combinations.append(
        LoadCombination(id=1, name="ULS Q leading", factors={1: 1.35, 2: 1.5}, combination_type="ULS", design_code="SIA"))
    path = tmp_path / "loaded.xlsx"
    assert SAFExporter(column_model).export(str(path)) is not False
    return path


def test_member_loads_are_written_one_row_per_component(loaded):
    actions = _sheet(loaded, "StructuralCurveAction")
    rows = {(r["Load case"], r["Direction"]): r for _, r in actions.iterrows()}

    assert set(rows) == {("G3 substrate", "Z"), ("Q imposed", "X"), ("Q imposed", "Z")}
    assert rows[("G3 substrate", "Z")]["Value 1 [kN/m]"] == pytest.approx(-2.5)
    first = rows[("G3 substrate", "Z")]
    assert first["Member"] == "CM1" and first["Force action"] == "On beam"
    assert (first["Coordinate definition"], first["Start point [m]"], first["End point [m]"]) == ("Relative", 0.0, 1.0)


def test_combinations_are_written_with_their_factors(loaded):
    row = _sheet(loaded, "StructuralLoadCombination").iloc[0]

    assert row["Category"] == "ULS (Ultimate Limit State)"  # the enum's full text: RFEM maps it
    assert (row["Load case name 1"], row["Load factor 1"]) == ("G3 substrate", 1.35)
    assert (row["Load case name 2"], row["Load factor 2"]) == ("Q imposed", 1.5)


def test_each_variable_category_gets_its_own_load_group(loaded):
    groups = _sheet(loaded, "StructuralLoadGroup").set_index("Name")
    cases = _sheet(loaded, "StructuralLoadCase").set_index("Name")

    assert groups.loc["G", "Load group type"] == "Permanent"
    assert (groups.loc["Q_H", "Load group type"], groups.loc["Q_H", "Load type"]) == ("Variable", "Roofs")
    assert cases.loc["Q imposed", "Load group"] == "Q_H"


def test_a_tapered_member_names_its_varying_definition(loaded):
    member = _sheet(loaded, "StructuralCurveMember").iloc[0]
    varying = _sheet(loaded, "StructuralCurveMemberVarying").set_index("Name")

    assert member["Cross section"] == "R_M1 0.1/0.2"
    definition = varying.loc[member["Arbitrary definition"]]
    assert definition["Cross sections 1"] == "R_M1 0.1/0.2,R_M1 0.1/0.4"
    assert definition["Span 1"] == 1.0


def test_the_torsion_constant_is_the_rectangle_s():
    from tekton_saf.exporter.saf import torsion_constant

    assert torsion_constant(0.1, 0.1) == pytest.approx(0.1406 * 0.1 ** 4, rel=0.01)  # square: 0.1406 a^4
    assert torsion_constant(0.1, 0.4) == torsion_constant(0.4, 0.1)


def test_the_model_sheet_is_label_value_rows_as_rfem_reads_them(exported):
    """No header row, the rows as RFEM 6.16 writes them in its own SAF export (SAF
    Version on row 16): its native importer refuses the file otherwise ("Unable to
    find appropriate documentation file of SAF version")."""
    rows = pd.read_excel(exported, sheet_name="Model", header=None).fillna("").values.tolist()

    assert rows[0] == ["Name", "model"]
    assert rows[15] == ["SAF Version", "1.0.5"]
    assert [r[0] for r in rows].count("Name") == 1


def test_snow_and_roof_cases_carry_their_load_type_and_duration(loaded):
    cases = _sheet(loaded, "StructuralLoadCase").set_index("Name")

    assert (cases.loc["Q imposed", "Load type"], cases.loc["Q imposed", "Duration"]) == ("Maintenance", "Short")
    assert (cases.loc["G3 substrate", "Load type"], cases.loc["G3 substrate", "Duration"]) == ("Standard", "Long")


def test_text_is_written_as_shared_strings_as_rfem_reads_it(loaded):
    """RFEM 6.16's native SAF importer reads shared strings only; inline text
    (openpyxl's default) leaves it without a 'SAF Version'."""
    import zipfile

    with zipfile.ZipFile(loaded) as z:
        sheets = [z.read(n).decode() for n in z.namelist() if n.startswith("xl/worksheets/")]
        rels = z.read("xl/_rels/workbook.xml.rels").decode()
        assert "xl/sharedStrings.xml" in z.namelist()
    assert not any("inlineStr" in s for s in sheets)
    assert 'Target="/xl/' not in rels
    assert _sheet(loaded, "StructuralLoadCase").set_index("Name").loc["Q imposed", "Load group"] == "Q_H"
