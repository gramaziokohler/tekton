import os
import re
import uuid
import zipfile

import pandas as pd
from tekton_core.core.materials import Material
from tekton_core.exporter.base import BaseExporter
from tekton_saf.exporter.saf_schema import SHEETS


#: The SAF version written: the one RFEM 6.16's native importer has a definition
#: for (export_import/SafData/SafData_versions.txt lists only 1_0_5).
SAF_VERSION = '1.0.5'

#: Neutral action categories -> SAF 'Action type' enum values (anything else: Variable).
SAF_ACTION_TYPES = {
    'PERMANENT': 'Permanent',
    'VARIABLE': 'Variable',
    'SNOW': 'Variable',
    'WIND': 'Variable',
    'ACCIDENTAL': 'Accidental',
}

#: Variable action categories -> SAF load group 'Load type' (saf.guide,
#: structuralloadgroup: Domestic, Offices, Congregation, Shopping, Storage,
#: Vehicle < 30kN, Vehicle > 30kN, Roofs, Snow, Wind, Temperature). VARIABLE
#: borrows category A's, as the load catalogue does.
SAF_VARIABLE_LOAD_TYPES = {
    'A': 'Domestic',
    'B': 'Offices',
    'C': 'Congregation',
    'D': 'Shopping',
    'E': 'Storage',
    'F': 'Vehicle < 30kN',
    'G': 'Vehicle > 30kN',
    'H': 'Roofs',
    'SNOW': 'Snow',
    'SNOW_HIGH': 'Snow',
    'WIND': 'Wind',
    'THERMAL': 'Temperature',
    'VARIABLE': 'Domestic',
}

#: Neutral combination types -> SAF combination 'Category', spelled out as the
#: enum has it (RFEM maps the full text to its design situations; a bare "ULS"
#: gets none).
_ULS, _SLS, _ALS = 'ULS (Ultimate Limit State)', 'SLS (Serviceability Limit State)', 'ALS (Accidental Limit State)'
SAF_COMBINATION_CATEGORIES = {
    'ULS': _ULS,
    'SLS': _SLS,
    'SLS_CHARACTERISTIC': _SLS,
    'SLS_FREQUENT': _SLS,
    'SLS_QUASI_PERMANENT': _SLS,
    'ACCIDENTAL': _ALS,
    'ALS': _ALS,
}

#: Action categories -> SAF load case 'Load type' (1.0.5 enum: Self weight,
#: Others, Prestress, Dynamic, Static, Temperature, Wind, Snow, Maintenance,
#: Fire, Moving, Seismic, Standard). Anything else: Standard.
SAF_CASE_LOAD_TYPES = {
    'SNOW': 'Snow',
    'SNOW_HIGH': 'Snow',
    'WIND': 'Wind',
    'THERMAL': 'Temperature',
    'H': 'Maintenance',
}

#: EN 1995 load-duration classes (the catalogue's) -> SAF 'Duration'.
SAF_DURATIONS = {
    'permanent': 'Long',
    'long-term': 'Long',
    'medium-term': 'Medium',
    'short-term': 'Short',
    'instantaneous': 'Instantaneous',
}


def case_load_type_and_duration(load_case):
    """SAF 'Load type' and 'Duration' of a load case, from its action category."""
    from tekton_core.core.load_catalogue import category

    if getattr(load_case, 'self_weight', False):
        return 'Self weight', 'Long'
    key = (getattr(load_case, 'action_category', None) or '').upper()
    duration = SAF_DURATIONS.get(category(key).load_duration, 'Long')
    return SAF_CASE_LOAD_TYPES.get(key, 'Standard'), duration

#: kN/m: a line load component below this is noise (RFEM refuses it as zero;
#: the same threshold as the RFEM push, 1 N/m).
MIN_LINE_LOAD = 1e-3


def saf_id(*parts):
    """A deterministic GUID for an object's 'Id' (RFEM writes GUIDs there): the
    same object gets the same Id in every export."""
    return str(uuid.uuid5(uuid.NAMESPACE_URL, 'tekton-saf/' + '/'.join(str(p) for p in parts)))


def timber_subtype(quality):
    """SAF material subtype of a timber grade, as RFEM writes it."""
    name = (quality or '').upper().replace(' ', '')
    glued = name.startswith(('GL', 'BU-SSH', 'BS', 'LVL')) or name.endswith('H')
    return 'Glued Laminated Timber' if glued else 'Solid Timber'


_INLINE_CELL = re.compile(r'<c r="([A-Z]+\d+)"((?: s="\d+")?) t="inlineStr"(?: />|><is><t(?: [^>]*)?>(.*?)</t></is></c>)', re.S)
_SST_CT = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sharedStrings+xml'
_SST_REL = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships/sharedStrings'


def shared_strings(path):
    """Rewrite the .xlsx at ``path`` the way Excel and RFEM write one: every text
    cell a shared string (``t="s"``, ``xl/sharedStrings.xml``), empty text cells
    left out, the workbook's sheet paths relative.

    openpyxl writes text inline (``t="inlineStr"``) and paths absolute - valid,
    but RFEM 6.16's native SAF importer reads shared strings only: it found no
    'SAF Version' and refused the file ("Unable to find appropriate
    documentation file of SAF version"). Standard library only."""
    with zipfile.ZipFile(path) as source:
        entries = [(info, source.read(info.filename)) for info in source.infolist()]

    strings, index = [], {}

    def to_shared(match):
        ref, style, text = match.group(1), match.group(2), match.group(3)
        if text is None or text == '':
            return ''
        if text not in index:
            index[text] = len(strings)
            strings.append(text)
        return '<c r="{}"{} t="s"><v>{}</v></c>'.format(ref, style, index[text])

    out = []
    for info, data in entries:
        name = info.filename
        if name.startswith('xl/worksheets/') and name.endswith('.xml'):
            data = _INLINE_CELL.sub(to_shared, data.decode('utf-8')).encode('utf-8')
        elif name == 'xl/_rels/workbook.xml.rels':
            text = data.decode('utf-8').replace('Target="/xl/', 'Target="')
            if _SST_REL not in text:
                rel = '<Relationship Id="rIdSharedStrings" Type="{}" Target="sharedStrings.xml"/>'.format(_SST_REL)
                text = text.replace('</Relationships>', rel + '</Relationships>')
            data = text.encode('utf-8')
        elif name == '[Content_Types].xml':
            text = data.decode('utf-8')
            if _SST_CT not in text:
                override = '<Override PartName="/xl/sharedStrings.xml" ContentType="{}"/>'.format(_SST_CT)
                text = text.replace('</Types>', override + '</Types>')
            data = text.encode('utf-8')
        elif name == 'xl/sharedStrings.xml':
            continue  # rebuilt below
        out.append((info.filename, data))

    sst = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
           '<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" count="{0}" uniqueCount="{0}">'
           .format(len(strings))
           + ''.join('<si><t xml:space="preserve">{}</t></si>'.format(s) for s in strings) + '</sst>')
    out.append(('xl/sharedStrings.xml', sst.encode('utf-8')))

    tmp = path + '.tmp'
    with zipfile.ZipFile(tmp, 'w', zipfile.ZIP_DEFLATED) as target:
        for name, data in out:
            target.writestr(name, data)
    os.replace(tmp, path)


def _mm(metres):
    """m -> mm, rounded (0.115 m is 115, not 114), without a trailing .0."""
    value = round(float(metres) * 1000.0, 1)
    return str(int(value)) if value == int(value) else str(value)


def load_group(load_case):
    """(name, load group type, load type) of a load case's SAF load group: one
    for the permanent actions, one per variable category (its load type is what
    the receiving program reads the category from), one for accidental ones."""
    key = (getattr(load_case, 'action_category', None) or 'VARIABLE').upper()
    if key == 'PERMANENT':
        return 'G', 'Permanent', 'Permanent'
    if key == 'ACCIDENTAL':
        return 'A', 'Accidental', 'Accidental'
    return 'Q_{}'.format(key), 'Variable', SAF_VARIABLE_LOAD_TYPES.get(key, 'Domestic')


def torsion_constant(width, height):
    """It (m4) of a solid rectangle (Roark: a b^3 (1/3 - 0.21 b/a (1 - b^4 / 12 a^4)),
    a the longer side, b the shorter)."""
    a, b = max(width, height), min(width, height)
    if a <= 0 or b <= 0:
        return 0.0
    return a * b ** 3 * (1.0 / 3.0 - 0.21 * (b / a) * (1.0 - b ** 4 / (12.0 * a ** 4)))


def curve_actions(model):
    """The member loads as StructuralCurveAction rows: one per non-zero global
    component of each load (SAF takes one direction per row), uniform, on its
    beam, in its load case. Raises on a load whose case or member is unknown."""
    case_names = {lc.id: lc.name for lc in model.load_cases}
    members = {m.id for m in model.members}
    rows = []
    for load in getattr(model, 'member_loads', None) or []:
        if load.load_case_id not in case_names:
            raise ValueError("member load {} is in load case {}, which the model does not have".format(
                load.id, load.load_case_id))
        if load.member_id not in members:
            raise ValueError("member load {} is on member {}, which the model does not have".format(
                load.id, load.member_id))
        force = load.force
        for axis, value in (('X', force.x), ('Y', force.y), ('Z', force.z)):
            if abs(value) < MIN_LINE_LOAD:
                continue
            name = 'LL{}{}'.format(load.id, axis)
            rows.append({
                'Name': name,
                'Type': 'Standard',
                'Force action': 'On beam',
                'Distribution': 'Uniform',
                'Direction': axis,
                'Value 1 [kN/m]': round(float(value), 6),
                'Value 2 [kN/m]': round(float(value), 6),  # uniform: RFEM writes both
                'Member': 'CM{}'.format(load.member_id),
                'Load case': case_names[load.load_case_id],
                'Coordinate system': 'Global',
                'Location': 'Length',
                'Coordinate definition': 'Relative',
                'Origin': 'From start',
                'Extent': 'Full',
                'Start point [m]': float(getattr(load, 'dist_start', 0.0) or 0.0),
                'End point [m]': float(1.0 if getattr(load, 'dist_end', None) is None else load.dist_end),
                'Eccentricity ey [mm]': 0.0,
                'Eccentricity ez [mm]': 0.0,
                'Id': saf_id('curve-action', name),
            })
    return rows


def load_combinations(model):
    """(rows, columns) of the StructuralLoadCombination sheet: each combination
    written out, its load cases in id order with their factors and a
    multiplier of 1. The SLS kind (characteristic, quasi-permanent) has no SAF
    category of its own: it stays in the name and description."""
    case_names = {lc.id: lc.name for lc in model.load_cases}
    rows, most = [], 0
    for combination in getattr(model, 'load_combinations', None) or []:
        kind = (getattr(combination, 'combination_type', None) or 'ULS').upper()
        row = {
            'Name': 'CO{}'.format(combination.id),
            'Description': '{} ({}{})'.format(
                combination.name or 'CO{}'.format(combination.id), kind,
                ', ' + combination.design_code if getattr(combination, 'design_code', None) else ''),
            'Category': SAF_COMBINATION_CATEGORIES.get(kind, 'Not defined'),
            'Id': saf_id('combination', combination.id),
        }
        factors = sorted((int(k), float(v)) for k, v in dict(combination.factors).items())
        for n, (case_id, factor) in enumerate(factors, start=1):
            if case_id not in case_names:
                raise ValueError("combination {} uses load case {}, which the model does not have".format(
                    combination.id, case_id))
            row['Load factor {}'.format(n)] = factor
            row['Multiplier {}'.format(n)] = 1.0
            row['Load case name {}'.format(n)] = case_names[case_id]
        most = max(most, len(factors))
        rows.append(row)
    columns = list(SHEETS['StructuralLoadCombination'])
    for n in range(1, most + 1):
        columns += ['Load factor {}'.format(n), 'Multiplier {}'.format(n), 'Load case name {}'.format(n)]
    return rows, columns + ['Id']


def varying_members(model):
    """{member id: definition name} and the StructuralCurveMemberVarying rows for
    the tapered members (``section_end_id`` set and not the start's): one span,
    the section varying linearly from start to end, aligned at the top - as RFEM
    has the girders Tekton pushes (their tops flat under the roof, the taper
    underneath; RFEM's own SAF export of such a model says "Top")."""
    names = {s.id: s.name for s in model.sections}
    by_member, rows = {}, []
    for member in model.members:
        end = getattr(member, 'section_end_id', None)
        if end is None or end == member.section_id:
            continue
        if end not in names:
            raise ValueError("member {} tapers to section {}, which the model does not have".format(member.id, end))
        name = 'AD{}'.format(member.id)
        by_member[member.id] = name
        rows.append({
            'Name': name,
            'Cross sections 1': '{},{}'.format(names.get(member.section_id, 'Unknown'), names[end]),
            'Span 1': 1.0,
            'Alignment 1': 'Top',
            'Id': saf_id('varying', member.id),
        })
    columns = list(SHEETS['StructuralCurveMemberVarying']) + ['Cross sections 1', 'Span 1', 'Alignment 1', 'Id']
    return by_member, rows, columns


def _saf_constraint(value, rigid_threshold=1e10):
    """Translate a neutral stiffness value into a SAF constraint and stiffness.

    inf (or a very large value) means fully restrained, 0 means free, and any
    finite value in between is a spring, which SAF expresses as 'Flexible' plus
    a numeric stiffness.
    """
    if value == float('inf') or value > rigid_threshold:
        return 'Rigid', ''
    if not value:
        return 'Free', ''
    return 'Flexible', value


class UnsupportedModel(Exception):
    """The model holds something a SAF export would silently change.

    Raised rather than returning False, because the caller's natural reaction
    to False is to look for a file that is not there - while the real problem
    is that writing one would have been wrong.
    """


class FidelityReport:
    """What a SAF export would drop, split by whether it changes the answer."""

    def __init__(self):
        #: Losses that make the exported model a *different structure*.
        self.refuses = []
        #: Losses that make it an *emptier* one - visible to whoever opens it.
        self.warnings = []

    def describe(self):
        lines = []
        if self.refuses:
            lines.append("This model cannot be written to SAF without changing it:")
            lines.extend("  - {}".format(reason) for reason in self.refuses)
            lines.append(
                "Use the RFEM or OpenSees backend instead, which carry these. "
                "To export the geometry anyway, knowing the rest is missing, "
                "pass allow_loss=True."
            )
        if self.warnings:
            lines.append("The SAF export does not carry:")
            lines.extend("  - {}".format(warning) for warning in self.warnings)
        return "\n".join(lines)


def fidelity_report(model):
    """What an export of `model` would lose.

    The split is by consequence, not by effort. A released member end that
    arrives rigid is a **wrong** answer in a file that looks right - nobody
    opening it has any way to notice. A missing load leaves an obviously empty
    load case, which the engineer sees immediately. So the first refuses and
    the second warns.
    """
    report = FidelityReport()

    released = [
        member.id for member in model.members
        if member.release_start is not None or member.release_end is not None
    ]
    if released:
        report.refuses.append(
            "{} member(s) carry a release ({}); SAF export writes no member hinges, "
            "so they would arrive rigid".format(
                len(released), ", ".join(str(i) for i in released[:5])
                + (" ..." if len(released) > 5 else ""))
        )

    surfaces = getattr(model, "surfaces", None) or []
    if surfaces:
        report.refuses.append(
            "{} surface(s); SAF export writes no surface sheet, so the plates "
            "would be missing entirely".format(len(surfaces))
        )

    line_supports = getattr(model, "line_supports", None) or []
    if line_supports:
        report.refuses.append(
            "{} line support(s); SAF export writes point supports only, so the "
            "model would arrive unsupported along those edges".format(len(line_supports))
        )

    # Member loads and combinations are written; point and surface loads not yet.
    unwritten = (
        len(getattr(model, "point_loads", None) or [])
        + len(getattr(model, "surface_loads", None) or [])
    )
    if unwritten:
        report.warnings.append(
            "{} point / surface load(s) - only member loads are written".format(unwritten)
        )

    transfer = [a for a in getattr(model, "area_loads", None) or [] if getattr(a, "transfer_surface", False)]
    if transfer:
        report.warnings.append(
            "{} area load(s) meant as RFEM load transfer surfaces - written as the member "
            "loads they distribute to (the same loads, no surfaces)".format(len(transfer))
        )

    if any((getattr(c, "combination_type", "") or "").upper().startswith("SLS_")
           for c in getattr(model, "load_combinations", None) or []):
        report.warnings.append(
            "the SLS kind (characteristic, quasi-permanent) - SAF has one SLS category; "
            "it stays in each combination's name and description"
        )

    return report


class SAFExporter(BaseExporter):
    """Exporter für das Structural Analysis Format (SAF) mittels Excel (.xlsx).

    The export is lossy, and deliberately noisy about it: see
    :func:`fidelity_report`. Losses that would change the structure raise
    :class:`UnsupportedModel` unless ``allow_loss`` is set.
    """

    def __init__(self, model, allow_loss=False):
        super().__init__(model)
        #: Write the file even when something structural would be lost.
        self.allow_loss = allow_loss
        #: Populated by :meth:`export`, so a caller can show the losses rather
        #: than relying on a console nobody is reading.
        self.report = None

    def export(self, filepath: str):
        self.report = fidelity_report(self.model)
        if self.report.refuses and not self.allow_loss:
            raise UnsupportedModel(self.report.describe())
        if self.report.refuses or self.report.warnings:
            print(self.report.describe())

        print(f"Starte SAF-Export nach: {filepath}")
        
        # Determine model name from filename (standard SAF behavior)
        model_name = os.path.basename(filepath).split('.')[0]

        # 0. Model and Project: label / value rows, no header row, exactly as
        # RFEM 6.16 writes them in its own SAF export (its native importer
        # finds the version by these rows: "Unable to find appropriate
        # documentation file of SAF version" otherwise).
        df_model = pd.DataFrame([
            ('Name', model_name),
            ('Description', ''),
            ('Discipline', ''),
            ('Level of detail', ''),
            ('Status', ''),
            ('Owner', ''),
            ('Revision number', ''),
            ('Created', ''),
            ('Last update', ''),
            ('Source type', ''),
            ('Source application', 'Tekton SAF'),
            ('Source company', ''),
            ('Global coordinate system', 'Z vertical'),
            ('LCS of cross-section', 'MinusZMinusYX'),
            ('System of units', 'Metric'),
            ('SAF Version', SAF_VERSION),
            ('Module version', ''),
            ('Ignored objects', ''),
            ('Ignored groups', ''),
            ('Id', '{' + saf_id('model', model_name) + '}'),
        ])
        df_project = pd.DataFrame([
            ('Name', model_name),
            ('Description', 'Exported from Tekton'),
            ('Project nr', ''),
            ('Created', ''),
            ('Last update', ''),
            ('Project type', ''),
            ('Project kind', ''),
            ('Building type', ''),
            ('Status', ''),
            ('Location', ''),
        ])

        # 2. Materials Sheet - physical properties come from the neutral
        # material, not from a hardcoded grade. A GL24h model must not export
        # with C24 stiffness.
        materials_data = []
        for mat_id, mat_value in self.model.materials.items():
            material = Material.resolve(mat_value)
            data = {
                'Name': f"MAT{mat_id}",
                'Type': 'Timber',
                'Subtype': timber_subtype(material.name),
                'Quality': material.name,
                'Unit mass [kg/m3]': material.density_mean,
                'E modulus [MPa]': material.E0_mean,
                'G modulus [MPa]': material.G_mean,
                # RFEM writes the isotropic equivalent E / 2G - 1 for timber
                'Poisson Coefficient': material.poisson or (
                    material.E0_mean / (2.0 * material.G_mean) - 1.0 if material.G_mean else 0.0),
                'Thermal expansion [1/K]': 5e-06,
                'Design properties': '',
                'Id': saf_id('material', mat_id),
            }
            materials_data.append({col: data.get(col, '') for col in SHEETS['StructuralMaterial']})
        df_materials = pd.DataFrame(materials_data, columns=SHEETS['StructuralMaterial'])

        # 3. Sections Sheet
        sections_data = []
        for i, sec in enumerate(self.model.sections):
            mat_name = f"MAT{sec.material_id}"
            data = {
                'Name': sec.name,
                'Material': mat_name,
                'Cross-section type': 'Parametric',
                'Shape': 'Rectangle',
                # SAF's Rectangle is "H; B" - height first (RFEM writes 880;240
                # for a 240 x 880 girder); width first would turn the beam over
                'Parameters [mm]': "{};{}".format(_mm(sec.height), _mm(sec.width)),
                'Profile': 'R_M1',
                'Form code': '',
                'Description ID of the profile': '',
                'A [m2]': sec.width * sec.height,
                'Iy [m4]': (sec.width * (sec.height**3)) / 12.0,
                'Iz [m4]': (sec.height * (sec.width**3)) / 12.0,
                'It [m4]': torsion_constant(sec.width, sec.height),
                'Iw [m6]': 0.0,
                'Wply [m3]': 0.0,
                'Wplz [m3]': 0.0,
                'Id': saf_id('section', sec.id)
            }
            sections_data.append({col: data.get(col, '') for col in SHEETS['StructuralCrossSection']})
        df_sections = pd.DataFrame(sections_data, columns=SHEETS['StructuralCrossSection'])

        # 4. Nodes (Point Connections)
        nodes_data = []
        for node in self.model.nodes:
            data = {
                'Name': str(node.id),
                'Coordinate X [m]': round(float(node.point.x), 6),
                'Coordinate Y [m]': round(float(node.point.y), 6),
                'Coordinate Z [m]': round(float(node.point.z), 6),
                'Id': saf_id('node', node.id)
            }
            nodes_data.append({col: data.get(col, '') for col in SHEETS['StructuralPointConnection']})
        df_nodes = pd.DataFrame(nodes_data, columns=SHEETS['StructuralPointConnection'])

        # 5. Members (Curve Members); a tapered one names its varying definition
        varying, varying_rows, varying_columns = varying_members(self.model)
        df_varying = pd.DataFrame(varying_rows, columns=varying_columns)
        members_data = []
        sections_by_id = {s.id: s for s in self.model.sections}
        points_by_id = {n.id: n.point for n in self.model.nodes}

        for i, mem in enumerate(self.model.members):
            section = sections_by_id.get(mem.section_id)
            section_name = section.name if section else "Unknown"

            p1 = points_by_id.get(mem.node_start)
            p2 = points_by_id.get(mem.node_end)
            length = p1.distance_to_point(p2) if p1 and p2 else 0.0

            # SAF's "y by vector" takes the local y direction in global coordinates.
            # The neutral model already stores it, so no backend-specific rotation
            # convention is involved.
            orientation = mem.orientation_vector
            lcs_x, lcs_y, lcs_z = (float(orientation.x), float(orientation.y), float(orientation.z)) if orientation else (0.0, 0.0, 1.0)

            data = {
                'Name': f"CM{mem.id}",
                'Type': 'Beam' if not mem.is_rigid else 'Rigid',
                'Cross section': section_name,
                'Arbitrary definition': varying.get(mem.id, ''),
                'Nodes': f"{mem.node_start};{mem.node_end}",
                'Segments': 'Line',
                'Begin node': str(mem.node_start),
                'End node': str(mem.node_end),
                'Internal nodes': '',
                'Length [m]': round(length, 6),
                'Geometrical shape': 'Line',
                'Parent ID': mem.source_element_id or '',
                'LCS': 'y by vector',
                'LCS Rotation [deg]': 0.0,
                'Coordinate X [m]': round(lcs_x, 6),
                'Coordinate Y [m]': round(lcs_y, 6),
                'Coordinate Z [m]': round(lcs_z, 6),
                'System line': 'Centre',
                'Eccentricity ey [mm]': '',
                'Eccentricity ez [mm]': '',
                'Layer': '',
                'Behaviour in analysis': 'Standard',
                'Color': '',
                'Id': saf_id('member', mem.id)
            }
            members_data.append({col: data.get(col, '') for col in SHEETS['StructuralCurveMember']})
        df_members = pd.DataFrame(members_data, columns=SHEETS['StructuralCurveMember'])

        # 6. Supports
        supports_data = []
        for supp in self.model.supports:
            for node_id in supp.nodes:
                # SAF constraint enums: 'Rigid' (fully restrained), 'Free', or
                # 'Flexible' with a stiffness value. Stiffness columns apply to
                # flexible degrees of freedom only and stay empty otherwise.
                constraints = {}
                stiffnesses = {}
                for dof, value, stiffness_column in (
                    ('ux', supp.ux, 'Stiffness X [MN/m]'),
                    ('uy', supp.uy, 'Stiffness Y [MN/m]'),
                    ('uz', supp.uz, 'Stiffness Z [MN/m]'),
                    ('fix', supp.rx, 'Stiffness Fix [MNm/rad]'),
                    ('fiy', supp.ry, 'Stiffness Fiy [MNm/rad]'),
                    ('fiz', supp.rz, 'Stiffness Fiz [MNm/rad]'),
                ):
                    constraint, stiffness = _saf_constraint(value)
                    constraints[dof] = constraint
                    stiffnesses[stiffness_column] = stiffness

                support_data = {
                    'Name': f"S_{supp.id}_{node_id}",
                    'Type': 'Custom',
                    'Node': str(node_id),
                    **constraints,
                    **stiffnesses,
                    'Id': saf_id('support', supp.id, node_id)
                }
                # Ensure all columns match the schema
                full_support_data = {col: support_data.get(col, '') for col in SHEETS['StructuralPointSupport']}
                supports_data.append(full_support_data)
        df_supports = pd.DataFrame(supports_data, columns=SHEETS['StructuralPointSupport'])

        # 7. Loading: groups (permanent, one per variable category), cases,
        # combinations, the member loads
        groups = {}
        for lc in self.model.load_cases:
            name, group_type, load_type = load_group(lc)
            groups.setdefault(name, {'Name': name, 'Load group type': group_type, 'Relation': 'Standard',
                                     'Load type': load_type, 'Id': saf_id('group', name)})
        if not groups:  # no load cases: the sheet as before, one permanent group
            groups['G'] = {'Name': 'G', 'Load group type': 'Permanent', 'Relation': 'Standard',
                           'Load type': 'Permanent', 'Id': saf_id('group', 'G')}
        df_groups = pd.DataFrame([{col: g.get(col, '') for col in SHEETS['StructuralLoadGroup']}
                                  for g in groups.values()], columns=SHEETS['StructuralLoadGroup'])

        combination_rows, combination_columns = load_combinations(self.model)
        df_combinations = pd.DataFrame(
            [{col: row.get(col, '') for col in combination_columns} for row in combination_rows],
            columns=combination_columns)
        df_actions = pd.DataFrame(
            [{col: row.get(col, '') for col in SHEETS['StructuralCurveAction']} for row in curve_actions(self.model)],
            columns=SHEETS['StructuralCurveAction'])

        lc_data = []
        for i, lc in enumerate(self.model.load_cases):
            data = {
                'Name': lc.name,
                'Description': f"Exported Case {lc.id}",
                'Action type': SAF_ACTION_TYPES.get((lc.action_category or '').upper(), 'Variable'),
                'Load group': load_group(lc)[0],
                # SAF reserves the 'Self weight' load type for automatically
                # generated self-weight cases; snow, wind, maintenance (roofs)
                # by their category, everything else 'Standard'.
                'Load type': case_load_type_and_duration(lc)[0],
                'Duration': case_load_type_and_duration(lc)[1],
                'Id': saf_id('load-case', lc.id)
            }
            lc_data.append({col: data.get(col, '') for col in SHEETS['StructuralLoadCase']})
        df_lc = pd.DataFrame(lc_data, columns=SHEETS['StructuralLoadCase'])

        # Excel Export
        try:
            # FIX: pandas ExcelWriter needs a .xlsx extension for the engine to auto-detect correctly
            # or a specific engine like 'openpyxl'. We ensure we write to a temporary .xlsx 
            # if the target extension is .saf, then rename it.
            tmp_path = filepath
            if filepath.lower().endswith('.saf'):
                tmp_path = filepath + ".xlsx"

            with pd.ExcelWriter(tmp_path, engine='openpyxl') as writer:
                # Write sheets without index
                df_model.to_excel(writer, sheet_name='Model', index=False, header=False)
                df_project.to_excel(writer, sheet_name='Project', index=False, header=False)
                df_materials.to_excel(writer, sheet_name='StructuralMaterial', index=False)
                df_sections.to_excel(writer, sheet_name='StructuralCrossSection', index=False)
                df_nodes.to_excel(writer, sheet_name='StructuralPointConnection', index=False)
                df_members.to_excel(writer, sheet_name='StructuralCurveMember', index=False)
                df_varying.to_excel(writer, sheet_name='StructuralCurveMemberVarying', index=False)
                df_supports.to_excel(writer, sheet_name='StructuralPointSupport', index=False)
                df_groups.to_excel(writer, sheet_name='StructuralLoadGroup', index=False)
                df_lc.to_excel(writer, sheet_name='StructuralLoadCase', index=False)
                df_combinations.to_excel(writer, sheet_name='StructuralLoadCombination', index=False)
                df_actions.to_excel(writer, sheet_name='StructuralCurveAction', index=False)

            # Text as shared strings, as Excel and RFEM write it (see shared_strings)
            shared_strings(tmp_path)

            # If we used a temporary path, move it to the final .saf path
            if tmp_path != filepath:
                if os.path.exists(filepath):
                    os.remove(filepath)
                os.rename(tmp_path, filepath)

            print(f"SAF-Datei erfolgreich erstellt: {filepath}")
            return True
        except Exception as e:
            print(f"Fehler beim SAF-Export: {e}")
            return False

