"""Generates metadata.json + placeholder icons for all Tekton components.

Why generated and not hand-written: the componentizer's metadata.json is very
verbose (about 12 lines per parameter). With 14 components a table plus a
generator is easier to read, and it keeps the conventions (GUID assignment,
category, ordering) consistent automatically.

Run it with plain Python 3, no Rhino needed::

    python3 _componentizer/build_metadata.py

Then build the components::

    bash _componentizer/componetize.bash
"""

import json
import os
import struct
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
COMPONENTS_DIR = os.path.join(os.path.dirname(HERE), "components")

CATEGORY = "Tekton"

# Every component has a fixed number ("uid") that the InstanceGuid is built
# from. A changed GUID turns an updated component into a *new* one: existing
# definitions then lose their wiring. That is why the numbers are explicit and
# not derived from the list position - reordering is safe, reassigning never is.
SUB_SETUP = "0 | Setup"
SUB_AUTHOR = "1 | Author"
SUB_TRANSLATE = "2 | Translate"
SUB_RUN = "3 | Run"
SUB_RESULTS = "4 | Results"
SUB_IO = "5 | IO"

# Sections inside a group: Grasshopper draws a separator between exposure
# levels. Same group, same level = same section.
SECTION_1, SECTION_2, SECTION_3, SECTION_4, SECTION_5 = 2, 4, 8, 16, 32


def p(name, hint="ghdoc", access="item", optional=True, desc="", nickname=None):
    """Input parameter definition (shorthand)."""
    return {
        "name": name,
        "nickname": nickname or name,
        "description": desc,
        "optional": optional,
        "allowTreeAccess": True,
        "showTypeHints": True,
        "scriptParamAccess": access,
        "wireDisplay": "default",
        "sourceCount": 0,
        "typeHintID": hint,
        "reverse": False,
        "simplify": False,
    }


def o(name, desc="", nickname=None):
    """Output parameter definition (shorthand)."""
    return {
        "name": name,
        "nickname": nickname or name,
        "description": desc,
        "optional": False,
        "sourceCount": 0,
        "graft": False,
    }


# --------------------------------------------------------------------------
# The component table. Order here = order in the GH menu.
# --------------------------------------------------------------------------

COMPONENTS = [
    # ---------------- Setup ----------------
    dict(
        folder="tekton_info",
        uid=1,
        name="Tekton Info",
        nickname="TInfo",
        sub=SUB_SETUP,
        exposure=SECTION_1,
        description=(
            "Status report of the Tekton environment: Python version, compas_timber version, "
            "whether compas_timber.structural is present, whether the repo and the worker venv "
            "are found. First place to look when a component turns red. For a Tekton from the "
            "Package Manager, 'setup' creates or updates the worker environment."
        ),
        inputs=[
            p("repo", "str", desc="Path to the Tekton monorepo. Empty = environment variable TEKTON_REPO."),
            p(
                "setup",
                "bool",
                desc=(
                    "Connect a Button. Installed Tekton only: sets up (or updates) the worker "
                    "environment in ~/.tekton/worker in the background - Python 3.12 and the "
                    "backends, a few minutes the first time. Recompute to follow the progress."
                ),
            ),
        ],
        outputs=[o("report", "Diagnostic lines"), o("ok", "True when everything needed is there")],
    ),
    dict(
        folder="tekton_upgrade",
        uid=26,
        name="Tekton Upgrade",
        nickname="TUpgrade",
        sub=SUB_SETUP,
        exposure=SECTION_1,
        description=(
            "Brings every Tekton component in this definition up to date with one button "
            "press. A component you placed keeps the script it was placed with, even when "
            "Tekton is updated; this swaps each one for the current version, in place, with "
            "its wires and nickname. Press it after a Tekton update. The report tells you what "
            "was replaced and names any wire it could not carry over (a renamed or removed "
            "input) - reconnect those by hand. Nothing else on the canvas is touched."
        ),
        inputs=[
            p("upgrade", "bool", desc="Connect a Button. One press replaces every Tekton component in this definition."),
            p("repo", "str", desc="Path to the Tekton repo. Empty = the one TektonInfo/TektonBackend already set for this session."),
        ],
        outputs=[o("report", "One line per replaced component: how many wires came along, and which were dropped - reconnect those by hand.")],
    ),
    # ---------------- Author ----------------
    dict(
        folder="tekton_material",
        uid=2,
        name="Tekton Material",
        nickname="TMat",
        sub=SUB_AUTHOR,
        exposure=SECTION_1,
        description=(
            "Define a material, and optionally assign it to elements. Without 'elements' it "
            "returns a material for TektonTranslate, which then applies to the whole model. "
            "Wire beams or plates into 'elements' and the grade is written onto them "
            "instead, so one model can mix C24 joists, GL24h beams and CLT plates - the "
            "translator gives each grade its own material and its own sections. Single "
            "properties can be overridden; an overridden or unknown grade is marked as an "
            "assumption wherever it shows up."
        ),
        inputs=[
            p("grade", "str", desc="Grade, e.g. 'C24' or 'GL24h'."),
            p("E0_mean", "float", desc="Optional override for E0,mean [N/mm2]."),
            p("density", "float", desc="Optional override for density [kg/m3]."),
            p("elements", access="list", desc="Optional: beams or plates to assign this grade to. Empty = the material applies to the whole model through TektonTranslate."),
        ],
        outputs=[o("material", "Material for TektonTranslate"), o("info", "What was actually set")],
    ),
    dict(
        folder="tekton_material_library",
        uid=21,
        name="Tekton Material Library",
        nickname="TMatLib",
        sub=SUB_AUTHOR,
        exposure=SECTION_1,
        description=(
            "Pick a material from the library. On placement it attaches its own drop-down "
            "with all grades - no typing, no typos. Without a selection it lists what is "
            "available, along with the property values."
        ),
        inputs=[
            p("grade", "str", desc="Grade. Empty = only list what is available."),
        ],
        outputs=[
            o("material", "Material for TektonTranslate"),
            o("grades", "All available grades"),
            o("properties", "Property values of the selection"),
        ],
    ),
    dict(
        folder="tekton_support",
        uid=3,
        name="Tekton Support",
        nickname="TSup",
        sub=SUB_AUTHOR,
        exposure=SECTION_2,
        description=(
            "Mark support points on beams. Writes beam.attributes['support_points'] (compas_timber's "
            "channel: the segments split there) and each point's type in "
            "beam.attributes['support_types']. A model that arrives with support_points needs no "
            "Support. The points have to lie on the beam axis (tolerance 1e-4 in model units)."
        ),
        inputs=[
            p("model", desc="TimberModel (COMPAS Timber).", optional=False),
            p("points", "point", access="list", desc="Support points."),
            p("support_type", "str", desc="Support type; pick from the drop-down. pinned, fixed, roller, roller_x/y, sliding, hinge_x/y/z, vertical_only, horizontal_only, free."),
            p("tolerance", "float", desc="Search radius around the beam axis. Default 1e-4 (model units)."),
        ],
        outputs=[
            o("model", "TimberModel with support attributes set"),
            o("found", "Points that were assigned"),
            o("missed", "Points with no beam within reach - check these!"),
        ],
    ),
    dict(
        folder="tekton_load_case",
        uid=4,
        name="Tekton Load Case",
        nickname="TCase",
        sub=SUB_AUTHOR,
        exposure=SECTION_3,
        description=(
            "Define a load case. Load cases are the containers that loads and combinations "
            "refer to, and the action category is what makes a combination possible: it "
            "carries the EN 1990 psi factors and the EN 1995 duration class that sets k_mod. "
            "The drop-down lists the catalogue - permanent, imposed A to H, snow below and "
            "above 1000 m, wind, thermal. The factors are EN 1990 recommended values, NOT "
            "checked by an engineer and not a national annex."
        ),
        inputs=[
            p("name", "str", desc="Name of the load case."),
            p("category", "str", desc="EN 1990 action category; pick from the drop-down. PERMANENT, A-H (imposed), SNOW, SNOW_HIGH, WIND, THERMAL."),
            p("self_weight", "bool", desc="Apply self-weight automatically."),
            p("ID", "int", desc="Optional fixed ID. Empty = numbered consecutively."),
        ],
        outputs=[o("load_case", "Load case for Translate/Loads")],
    ),
    dict(
        folder="tekton_point_load",
        uid=5,
        name="Tekton Point Load",
        nickname="TPLoad",
        sub=SUB_AUTHOR,
        exposure=SECTION_4,
        description=(
            "Point load at a location. On application it is assigned to the nearest node of "
            "the analysis model - so the assignment happens after translating, because only "
            "then do nodes exist."
        ),
        inputs=[
            p("point", "point", desc="Point of application."),
            p("force", "vector", desc="Force [kN]."),
            p("moment", "vector", desc="Moment [kNm]. Optional."),
            p("load_case", desc="Load case from TektonLoadCase."),
        ],
        outputs=[o("load", "Point load for TektonApplyLoads")],
    ),
    dict(
        folder="tekton_member_load",
        uid=6,
        name="Tekton Member Load",
        nickname="TMLoad",
        sub=SUB_AUTHOR,
        exposure=SECTION_4,
        description=(
            "Line load on beams. The assignment goes through the element GUID, not through "
            "member numbers - one physical beam is split into several members when it is "
            "idealised, and the load has to reach all of them."
        ),
        inputs=[
            p("beams", access="list", desc="Beams (COMPAS Timber) or their GUIDs."),
            p("force", "vector", desc="Line load [kN/m]."),
            p("load_case", desc="Load case from TektonLoadCase."),
            p("start", "float", desc="Relative start 0..1 along the whole beam. Default 0."),
            p("end", "float", desc="Relative end 0..1 along the whole beam. Default 1."),
        ],
        outputs=[o("load", "Line load for TektonApplyLoads")],
    ),
    dict(
        folder="tekton_area_load",
        uid=30,
        name="Tekton Area Load",
        nickname="TALoad",
        sub=SUB_AUTHOR,
        exposure=SECTION_4,
        description=(
            "Pressure on a beam grid, in kN/m2 - for roofs and floors framed with beams and no "
            "plates. The fields between the horizontal members of one level take the pressure; "
            "TektonApplyLoads hands each field's load to the members around it (45-degree rule "
            "for rectangles, centroid rule otherwise). Regions are closed curves tested in "
            "plan, even-odd: outline plus inner curve is the ring between. On plates use "
            "Surface Load. On a shaped (folded) roof give 'band'; 'transfer' makes RFEM carry "
            "the load as load transfer surfaces. A pressure and a load case per region: loads "
            "computed elsewhere, zone by zone, and pattern loading (a load case per group)."
        ),
        inputs=[
            p("regions", "curve", access="list", desc="Closed curves; a field is loaded when its centre lies inside (even-odd, in plan). Empty = the whole level."),
            p("pressure", "vector", access="list", desc="Area load [kN/m2], one per region (a shorter list repeats its last). Negative z is downward.", optional=False),
            p("load_case", access="list", desc="Load case from TektonLoadCase, one per region (a shorter list repeats its last). Pattern loading: a load case per group of regions."),
            p("level", "float", desc="z of the beam grid (document units). Empty = the highest level."),
            p("band", "float", desc="Shaped roof: every near-horizontal member (rising up to 0.25 m per m) whose mid-height lies within this depth below the level (document units). Empty = one flat level."),
            p("transfer", "bool", desc="RFEM: carry the load as load transfer surfaces (Lastuebertragungsflaechen) on the fields instead of member loads, as an engineer models it. Other backends always get the member loads."),
            p("span", "str", access="list", desc="One-way span per region (a shorter list repeats its last): x or y - decking or a secondary structure bearing on the two girders across it, each region (a cell of an open bay) by the lever rule. Empty = both ways (45-degree rule)."),
        ],
        outputs=[o("load", "Area loads for TektonApplyLoads, one per pressure and load case")],
    ),
    dict(
        folder="tekton_line_load",
        uid=32,
        name="Tekton Line Load",
        nickname="TLLoad",
        sub=SUB_AUTHOR,
        exposure=SECTION_4,
        description=(
            "Line load along curves, in kN/m - a hung facade, a parapet, a wall on a beam grid. "
            "TektonApplyLoads puts it on the horizontal members lying along each curve (in plan, "
            "within 0.15 m), not on the columns under them; a member covered only in part takes "
            "its share over its whole length (the total kept). A force and a load case per curve."
        ),
        inputs=[
            p("lines", "curve", access="list", desc="Polylines the load runs along (tested in plan).", optional=False),
            p("force", "vector", access="list", desc="Line load [kN/m], one per line (a shorter list repeats its last). Negative z is downward.", optional=False),
            p("load_case", access="list", desc="Load case from TektonLoadCase, one per line (a shorter list repeats its last)."),
            p("band", "float", desc="Only members within this depth below the highest level (document units). Empty = every level."),
        ],
        outputs=[o("load", "Line loads for TektonApplyLoads, one per force and load case")],
    ),
    dict(
        folder="tekton_surface_load",
        uid=28,
        name="Tekton Surface Load",
        nickname="TSLoad",
        sub=SUB_AUTHOR,
        exposure=SECTION_4,
        description=(
            "Pressure on plates, in kN/m2. Like Member Load the assignment goes through the "
            "element GUID, because which surfaces a plate becomes is decided during "
            "idealisation. The load belongs to the plate, not to its mesh: how finely a "
            "backend tessellates is its own business, and the pressure survives a change of "
            "mesh density unchanged."
        ),
        inputs=[
            p("plates", access="list", desc="Plates (COMPAS Timber) or their GUIDs."),
            p("pressure", "vector", desc="Area load [kN/m2]. Negative z is downward."),
            p("load_case", desc="Load case from TektonLoadCase."),
            p("projected", "bool", desc="The value is per m2 of plan area rather than of the sloped surface - how snow is given. Default False."),
        ],
        outputs=[o("load", "Area load for TektonApplyLoads")],
    ),
    dict(
        folder="tekton_combination",
        uid=7,
        name="Tekton Load Combination",
        nickname="TComb",
        sub=SUB_AUTHOR,
        exposure=SECTION_3,
        description=(
            "Load combinations, generated or by hand. With 'generate' on, the EN 1990 "
            "combinations for the wired load cases are built: ULS 6.10 with every variable "
            "action leading once and the others entering by psi_0, plus SLS characteristic "
            "(6.14b) and quasi-permanent (6.16b) for deflection and creep. The psi factors "
            "come from the action category on each load case. Without 'generate', give "
            "factors parallel to load_cases and it builds that one combination. "
            "The factors are EN 1990 recommended values, NOT checked by an engineer and "
            "not a national annex - see docs/discussion/work-packages.md."
        ),
        inputs=[
            p("name", "str", desc="Name, e.g. 'ULS 1'. Only for a manual combination; generated ones name themselves."),
            p("load_cases", access="list", desc="Load cases."),
            p("factors", "float", access="list", desc="Factors, parallel to load_cases. Ignored when 'generate' is on."),
            p("combination_type", "str", desc="ULS | SLS, for a manual combination. Default ULS."),
            p("generate", "bool", desc="Build the EN 1990 combinations from the load cases' action categories instead of taking 'factors'."),
            p("favourable", "bool", desc="Treat permanent actions as favourable (gamma_G = 1.0). For uplift, where self-weight helps and must not be inflated."),
            p("code", "str", desc="Design code for generated combinations: EN (EN 1990, default) or SIA (SIA 260: accompanying actions by psi_0 without gamma_Q, gamma_G favourable 0.80; categories D and F refused, unsourced). RFEM sets the matching timber standard (EN 1995 / SIA 265)."),
            p("altitude", "float", desc="SIA 260 only: the site's reference altitude h0 in m (SIA 261 Anhang D) - the snow factors depend on it (psi = 1 - 60/h0, 1 - 250/h0, 1 - 1000/h0)."),
        ],
        outputs=[
            o("combination", "Combination(s) for TektonApplyLoads"),
            o("report", "What was generated, with the clause each combination came from"),
        ],
    ),
    dict(
        folder="tekton_joint_policy",
        uid=8,
        name="Tekton Joint Policy",
        nickname="TPolicy",
        sub=SUB_AUTHOR,
        exposure=SECTION_5,
        description=(
            "Rule for how timber joints are idealised mechanically (pinned, rigid, spring). "
            "That is an engineering decision, not geometry - so it is explicit, overridable "
            "and documented in the assumptions report."
        ),
        inputs=[
            p("preset", "str", desc="'conservative' (everything pinned) | 'rigid' | 'catalogue'."),
            p("joint_types", "str", access="list", desc="Joint types that should deviate."),
            p("releases", "str", access="list", desc="Matching: 'rigid'|'pinned'|'spherical', parallel to joint_types."),
        ],
        outputs=[o("policy", "JointPolicy for TektonTranslate"), o("info", "Resolved rules")],
    ),
    dict(
        folder="tekton_plate_policy",
        uid=9,
        name="Tekton Plate Policy",
        nickname="TPlatePol",
        sub=SUB_AUTHOR,
        exposure=SECTION_5,
        description=(
            "How plate edges are coupled to each other (hinged edge vs. continuous). "
            "The counterpart to the joint policy for the plate path."
        ),
        inputs=[
            p("preset", "str", desc="'hinged' (default) | 'continuous'."),
            p("span_direction", "vector", desc="Span direction. Not optional for timber - orthotropy."),
        ],
        outputs=[o("policy", "PlateConnectionPolicy for TektonTranslate")],
    ),
    # ---------------- Translate ----------------
    dict(
        folder="tekton_apply_loads",
        uid=20,
        name="Tekton Apply Loads",
        nickname="TApply",
        sub=SUB_TRANSLATE,
        exposure=SECTION_2,
        description=(
            "Applies the authored loads to the translated analysis model. Has to run AFTER "
            "TektonTranslate: point loads need nodes, line loads need the members a beam was "
            "split into. Neither exists before translating."
        ),
        inputs=[
            p("structural", desc="StructuralModel from TektonTranslate.", optional=False),
            p("loads", access="list", desc="From TektonPointLoad / TektonMemberLoad / TektonAreaLoad / TektonSurfaceLoad."),
            p("combinations", access="list", desc="From TektonLoadCombination."),
            p("tolerance", "float", desc="Search radius point load -> node [m]. Default 0.01."),
        ],
        outputs=[
            o("structural", "StructuralModel with loads"),
            o("report", "What was assigned - and what was not"),
        ],
    ),
    dict(
        folder="tekton_support_nodes",
        uid=22,
        name="Tekton Support Nodes",
        nickname="TSupN",
        sub=SUB_TRANSLATE,
        exposure=SECTION_2,
        description=(
            "Add supports directly to nodes of the analysis model, selected by a plane or by "
            "proximity to points. Needed for plates: the translator reads support_points off "
            "beams only, so a plate model reaches analysis unsupported - a mechanism. Runs "
            "after Translate, because nodes only exist from then on."
        ),
        inputs=[
            p("structural", desc="StructuralModel from TektonTranslate.", optional=False),
            p("points", "point", access="list", desc="Support locations. Empty = use the level below."),
            p("level", "float", desc="Alternative: every node at this z (document units)."),
            p("support_type", "str", desc="Support type; pick from the drop-down. pinned, fixed, roller, roller_x/y, sliding, hinge_x/y/z, vertical_only, horizontal_only, free."),
            p("stiffness", "float", access="list", desc="Optional: six values ux, uy, uz, rx, ry, rz overriding the type. A number is a spring stiffness in kN/m or kNm/rad; use a large number for held, 0 for free."),
            p("tolerance", "float", desc="Match radius in document units. Default 1.0."),
        ],
        outputs=[
            o("structural", "StructuralModel with supports"),
            o("nodes", "Supported node points"),
            o("report", "What was matched, and what was not"),
        ],
    ),
    dict(
        folder="tekton_translate",
        uid=10,
        name="Tekton Translate",
        nickname="TTrans",
        sub=SUB_TRANSLATE,
        exposure=SECTION_1,
        description=(
            "The core of the bridge: TimberModel -> neutral StructuralModel. Produces system "
            "lines, nodes, cross-sections, releases, supports. The 'report' output lists every "
            "assumption made - that is not debug output, it is what the engineer will argue "
            "about later."
        ),
        inputs=[
            p("model", desc="TimberModel (COMPAS Timber).", optional=False),
            p("material", desc="From TektonMaterial. Empty = C24."),
            p("joint_policy", desc="From TektonJointPolicy. Empty = conservative (pinned)."),
            p("plate_policy", desc="From TektonPlatePolicy."),
            p("load_cases", access="list", desc="From TektonLoadCase. Empty = self-weight only."),
            p("units", "str", desc="Units of the timber model. Empty = Rhino document unit."),
            p("repo", "str", desc="Path to the Tekton monorepo (see TektonInfo)."),
        ],
        outputs=[
            o("structural", "Neutral StructuralModel"),
            o("report", "Assumptions report - read it!"),
            o("preview", "System lines for checking"),
        ],
    ),
    dict(
        folder="tekton_preflight",
        uid=11,
        name="Tekton Preflight",
        nickname="TCheck",
        sub=SUB_TRANSLATE,
        exposure=SECTION_1,
        description=(
            "Checks the analysis model before calculating: supports present? model connected? "
            "cross-sections plausible? Otherwise a model without supports goes into the "
            "calculation without comment and returns nonsense or a solver abort."
        ),
        inputs=[
            p("structural", desc="StructuralModel from TektonTranslate.", optional=False),
            p("strict", "bool", desc="True = findings raise an error instead of a warning."),
        ],
        outputs=[
            o("ok", "True when nothing critical was found"),
            o("issues", "Findings in plain language"),
        ],
    ),
    # ---------------- Run ----------------
    dict(
        folder="tekton_backend",
        uid=12,
        name="Tekton Backend",
        nickname="TBackend",
        sub=SUB_RUN,
        exposure=SECTION_1,
        description=(
            "Bundles the backend and its connection data. The API key does NOT belong in the "
            "GH file - that file gets emailed around. Leave it empty (the worker reads "
            "TEKTON_API_KEY / DLUBAL_API_KEY or the repo's .env) or pass the path to a file "
            "holding the key."
        ),
        inputs=[
            p("backend", "str", desc="'rfem' | 'rstab' | 'saf' | 'opensees' (beams only, no licence)."),
            p("api_key", "str", desc="Empty: environment or repo .env. A file path: key is read from it. Anything else: the key itself (warns)."),
            p("repo", "str", desc="Path to the monorepo (that is where the worker venv lives)."),
            p("filepath", "str", desc="Only for 'saf': target path of the xlsx file."),
            p("design", "bool", desc="rfem only: run RFEM's timber design add-on and read its utilisation (EC5). Needs the add-on licence and, once per model, the combination-wizard standard group 'EN 1990 | Basis + Holz' set in the GUI."),
            p("port", "int", desc="rfem/rstab: the gRPC port the application listens on. Empty: 9000-9003 are tried, which covers the usual case. RFEM gives its first running instance 9000, the next 9001 and so on, so pin this only when several are open or the API port was changed in Program Options."),
            p("mesh_size", "float", desc="opensees: target edge length for plate meshing, in metres. Default 0.5. Smaller is finer, slower and closer to converged; shared edges between plates are subdivided from the same value on both sides, so conformity holds at any setting. Ignored for other backends."),
        ],
        outputs=[o("backend", "Backend configuration for TektonRun")],
    ),
    dict(
        folder="tekton_run",
        uid=13,
        name="Tekton Run",
        nickname="TRun",
        sub=SUB_RUN,
        exposure=SECTION_1,
        description=(
            "Send the model to the backend, calculate, fetch the results back. "
            "Runs in a separate process (backends need Python >= 3.10). "
            "Trigger by button ONLY - every run rebuilds the RFEM model from scratch and "
            "blocks Grasshopper while it calculates."
        ),
        inputs=[
            p("structural", desc="StructuralModel from TektonTranslate.", optional=False),
            p("backend", desc="From TektonBackend.", optional=False),
            p("load_cases", "int", access="list", desc="Load cases whose results are read. Empty = all."),
            p("model_name", "str", desc="Name of the model in the backend."),
            p("calculate", "bool", desc="False = only hand over, do not calculate (handoff)."),
            p("run", "bool", desc="Button. Triggers the run.", optional=False),
        ],
        outputs=[
            o("structural", "Model with results"),
            o("log", "Worker output"),
            o("stamp", "Fingerprint + timestamp of the run"),
        ],
    ),
    # ---------------- Results ----------------
    dict(
        folder="tekton_results",
        uid=14,
        name="Tekton Results",
        nickname="TRes",
        sub=SUB_RESULTS,
        exposure=SECTION_1,
        description=(
            "Results per physical beam, straight off the StructuralModel: one envelope value "
            "per beam, the samples along each beam as a tree (t on the beam axis, not on the "
            "member), the full record as JSON - and a staleness check against the connected "
            "model. Wire the TimberModel into 'model' to get the Beam objects in the same order."
        ),
        inputs=[
            p("structural", desc="StructuralModel with results (from TektonRun).", optional=False),
            p("model", desc="TimberModel (optional). If given, 'beams' carries the Beam objects."),
            p("load_case", "int", desc="Load case. Empty = first available."),
            p("quantity", "str", desc="'N' | 'Vy' | 'Vz' | 'Mt' | 'My' | 'Mz' | 'displacement'. Forces signed (kN, kNm), displacement as magnitude (m)."),
        ],
        outputs=[
            o("beam_ids", "Element GUIDs, the order of every other output"),
            o("beams", "Beam objects in that order (only with 'model'; None where a GUID is missing)"),
            o("envelope", "Envelope value per beam"),
            o("samples", "Tree: per beam the quantity at each station along the beam"),
            o("params", "Tree: per beam the parameter t (0..1 on the beam axis) of each station"),
            o("analysis", "Full record per beam as JSON (samples + envelope)"),
            o("stale", "True when the results do not match the connected model"),
            o("info", "Quantity, load case, coverage, freshness"),
        ],
    ),
    dict(
        folder="tekton_attach_results",
        uid=15,
        name="Tekton Attach Results",
        nickname="TAttach",
        sub=SUB_RESULTS,
        exposure=SECTION_1,
        description=(
            "Writes the results back onto the timber model "
            "(beam.attributes['analysis']) - with their provenance: which model state, "
            "which load case, when. A number without that is a liability question."
        ),
        inputs=[
            p("model", desc="TimberModel.", optional=False),
            p("structural", desc="StructuralModel with results.", optional=False),
            p("load_case", "int", desc="Load case. Empty: every load case with results."),
        ],
        outputs=[o("model", "TimberModel with analysis attributes"), o("attached", "Number of elements written to")],
    ),
    dict(
        folder="tekton_visualize",
        uid=16,
        name="Tekton Visualize",
        nickname="TViz",
        sub=SUB_RESULTS,
        exposure=SECTION_2,
        description=(
            "Deformed shape and colour by result value: system lines through the deformed "
            "stations, the sections swept along them as meshes with a colour per station, "
            "and one colour per member. Values above the upper bound turn hard red - an "
            "exceedance should stand out, not fade away."
        ),
        inputs=[
            p("structural", desc="StructuralModel with results.", optional=False),
            p("load_case", "int", desc="Load case. Default: the first one with results."),
            p("quantity", "str", desc="'displacement' | 'N' | 'Vy' | 'Vz' | 'Mt' | 'My' | 'Mz' | 'utilization'. Forces by absolute value."),
            p("exaggeration", "float", desc="Factor on the deformation. Default 1 (true scale); 100 makes a stiff frame visible."),
            p("low", "float", desc="Lower bound of the scale. Default 0."),
            p("high", "float", desc="Upper bound. Default: the model's maximum (utilization: 1.0). Fix it to compare runs."),
            p("mesh", "bool", desc="Build the section meshes. Default True; False for lines only on large models."),
        ],
        outputs=[
            o("geometry", "Undeformed system lines"),
            o("colours", "Colour per member (its maximum)"),
            o("legend", "Labels of the scale"),
            o("deformed", "Deformed system lines, one polyline per member"),
            o("facet_edges", "Facet edges of the deformed plate meshes: the mesh edges that lie on a plate boundary, i.e. the folds the structure is made of. Wire to a Custom Preview and give them their own colour and weight."),
            o("mesh_edges", "Tessellation edges: the interior mesh edges of each plate, the mesher's discretisation. Draw these thin and faint, or not at all."),
            o("meshes", "Sections swept along the deformed lines, vertex-coloured by quantity"),
            o("values", "Maximum of the quantity per member, same order as the members"),
        ],
    ),
    dict(
        folder="tekton_inspect",
        uid=17,
        name="Tekton Inspect",
        nickname="TInspect",
        sub=SUB_RESULTS,
        exposure=SECTION_2,
        description=(
            "Shows the analysis model itself: system lines, nodes, support symbols, "
            "release markers. For checking the idealisation before calculating - kept "
            "separate from the display of results."
        ),
        inputs=[
            p("structural", desc="StructuralModel.", optional=False),
            p("show", "str", access="list", desc="'members' | 'nodes' | 'supports' | 'releases' | 'surfaces'."),
            p("scale", "float", desc="Symbol size in document units."),
        ],
        outputs=[
            o("members", "System lines"),
            o("nodes", "Nodes"),
            o("supports", "Support symbols"),
            o("releases", "Release markers"),
        ],
    ),
    # ---------------- IO ----------------
    dict(
        folder="tekton_display",
        uid=25,
        name="Tekton Display",
        nickname="TDisplay",
        sub=SUB_RESULTS,
        exposure=SECTION_2,
        description=(
            "The analysis model as a picture: elements as their sections, connections "
            "highlighted (rigid links dark, couplings magenta with white hinge spheres), "
            "supports as engineering symbols by condition (pyramid on a plate = pinned, "
            "rollers = free direction, ball, block = fixed) with a label, loads as arrows "
            "scaled by value, moments as rings, reactions in blue once results exist. "
            "Member geometry (beams, plates) on a toggle, drawn semi-transparent. "
            "Vertex-coloured meshes - no Custom Preview needed. The presentation view; "
            "Tekton Inspect is the bare debug view."
        ),
        inputs=[
            p("structural", desc="StructuralModel.", optional=False),
            p("show", "str", access="list", desc="Any of 'members' | 'connections' | 'supports' | 'loads' | 'reactions'. Empty = all."),
            p("geometry", "bool", desc="Show the member geometry - beam sections and plate slabs - semi-transparent. Default False."),
            p("load_case", "int", desc="Only this load case's loads and reactions. Empty = all loads, first result set."),
            p("scale", "float", desc="Symbol size in metres. Default 0.15."),
            p("load_scale", "float", desc="Arrow length per kN in metres. Default 0.25."),
            p("opacity", "float", desc="Opacity of the beams, 0..1. Default 0.35 - the connections inside stay visible."),
            p("badges", "bool", desc="Text dots with support types and load values. Default off - on a real model there are hundreds."),
        ],
        outputs=[
            o("elements", "Section meshes of the beam members (drawn by the component with 'opacity'; solid meshes for downstream use)"),
            o("members", "System lines"),
            o("connections", "Connector rods, hinge spheres, shared-node markers"),
            o("supports", "Support symbols"),
            o("loads", "Load arrows and moment rings"),
            o("reactions", "Reaction arrows (with results)"),
            o("labels", "Text dots: support conditions, load and reaction values"),
            o("legend", "Counts and scales"),
        ],
    ),
    dict(
        folder="tekton_summary",
        uid=27,
        name="Tekton Summary",
        nickname="TSummary",
        sub=SUB_RESULTS,
        exposure=SECTION_1,
        description=(
            "The analysis summary as a readable report: maximum and mean displacement with "
            "the node they sit on, support reactions with an equilibrium check against the "
            "applied loads, extreme section forces with their location, and utilisation per "
            "EC5 computed here in the neutral layer - so it also works with the OpenSees "
            "backend, offline, without a licence or a design add-on. Every design number "
            "names the k_mod, gamma_M and service class it used. Buckling and "
            "lateral-torsional buckling are NOT verified: the neutral model carries no "
            "buckling length, and the report says so - a member that passes here may still "
            "fail on stability. Outputs the text, a CSV with one row per member, and the "
            "headline numbers separately; give 'path' a file name to write both to disk."
        ),
        inputs=[
            p("structural", desc="StructuralModel with results (from TektonRun).", optional=False),
            p("service_class", "int", desc="EC5 service class 1, 2 or 3. 1 = heated interior, 2 = covered outdoors, 3 = fully exposed. Default 1. An assumption, not a result - it is printed in the report."),
            p("duration", "str", desc="Load-duration class for k_mod: permanent | long-term | medium-term | short-term | instantaneous. Empty = inferred per load case from its action category, and the report says which."),
            p("gamma_M", "float", desc="Partial factor for the material. Empty = per material (1.3 solid timber, 1.25 glulam)."),
            p("path", "str", desc="Optional file path. Writes the report there and the CSV next to it with a .csv suffix."),
        ],
        outputs=[
            o("report", "The summary as text, ready for a panel"),
            o("csv", "One row per member sample, worst first"),
            o("max_displacement", "Largest nodal displacement, in metres"),
            o("max_utilization", "Largest utilisation ratio; None when no check could run"),
            o("worst_member", "Member id carrying that ratio"),
            o("backend_utilization", "Largest utilisation the backend's own design add-on reported (RFEM, 'design' on Tekton Backend); None otherwise"),
            o("ok", "True when a report was produced"),
        ],
    ),
    dict(
        folder="tekton_save_model",
        uid=18,
        name="Tekton Save Model",
        nickname="TSave",
        sub=SUB_IO,
        exposure=SECTION_2,
        description=(
            "Writes the neutral model as JSON. That is also the handover format for "
            "engineers: traceable, versionable, open to discussion - including the "
            "assumptions report."
        ),
        inputs=[
            p("structural", desc="StructuralModel.", optional=False),
            p("filepath", "str", desc="Target path (.json).", optional=False),
            p("report", "str", access="list", desc="Assumptions report from TektonTranslate."),
            p("save", "bool", desc="Button.", optional=False),
        ],
        outputs=[o("path", "File that was written")],
    ),
    dict(
        folder="tekton_load_model",
        uid=19,
        name="Tekton Load Model",
        nickname="TLoad",
        sub=SUB_IO,
        exposure=SECTION_2,
        description=(
            "Reads a neutral model (results included) from JSON back onto the canvas - "
            "for instance what the engineer sends back, or an earlier calculation run."
        ),
        inputs=[
            p("filepath", "str", desc="Source file (.json).", optional=False),
            p("repo", "str", desc="Path to the monorepo."),
        ],
        outputs=[
            o("structural", "StructuralModel"),
            o("info", "Short overview: nodes, members, load cases, results"),
        ],
    ),
    dict(
        folder="tekton_load_timber",
        uid=29,
        name="Tekton Load Timber",
        nickname="TLoadTimber",
        sub=SUB_IO,
        exposure=SECTION_1,
        description=(
            "Reads a compas_timber model from JSON onto the canvas - the design model, "
            "with its beams, plates and joints. Everything downstream starts from one. "
            "For a neutral model (with results) use Tekton Load Model instead."
        ),
        inputs=[
            p("filepath", "str", desc="Source file (.json), saved by COMPAS.", optional=False),
            p("repo", "str", desc="Path to the monorepo."),
        ],
        outputs=[
            o("model", "TimberModel"),
            o("info", "Beams, plates, joints - and which unit the geometry looks like"),
        ],
    ),
    dict(
        folder="tekton_to_timber",
        uid=23,
        name="Tekton To Timber",
        nickname="TToTimber",
        sub=SUB_IO,
        exposure=SECTION_1,
        description=(
            "Rebuilds the TimberModel from a StructuralModel: beams from their segments, "
            "sections and orientation, with the original GUIDs, results attached as "
            "beam.attributes['analysis']. Joints are not rebuilt (their types are not in the "
            "neutral model). Use it when only the analysis model is at hand - a JSON from the "
            "engineer, an earlier run - or to get the calculated model as timber elements."
        ),
        inputs=[
            p("structural", desc="StructuralModel, with or without results.", optional=False),
            p("attach", "bool", desc="Attach results to the beams. Default True."),
            p("repo", "str", desc="Path to the monorepo."),
        ],
        outputs=[
            o("model", "TimberModel"),
            o("report", "What was rebuilt, what was skipped"),
            o("connections", "Beam pairs that were connected, by GUID prefix"),
        ],
    ),
]


def make_placeholder_icon(path, seed):
    """Write a 24x24 PNG as a placeholder (no PIL, plain zlib/struct).

    The componentizer requires an icon.png; real icons come later. The colour
    varies per group so the components stay distinguishable in the menu as long
    as nothing drawn exists.
    """
    size = 24
    palette = {
        SUB_SETUP: (110, 110, 120),
        SUB_AUTHOR: (70, 130, 180),
        SUB_TRANSLATE: (60, 150, 110),
        SUB_RUN: (200, 130, 50),
        SUB_RESULTS: (170, 80, 140),
        SUB_IO: (120, 120, 70),
    }
    r, g, b = palette.get(seed, (100, 100, 100))

    rows = []
    for y in range(size):
        row = b"\x00"  # filter type
        for x in range(size):
            border = x < 2 or y < 2 or x >= size - 2 or y >= size - 2
            if border:
                row += bytes((r // 2, g // 2, b // 2, 255))
            else:
                row += bytes((r, g, b, 255))
        rows.append(row)
    raw = b"".join(rows)

    def chunk(tag, data):
        return (
            struct.pack(">I", len(data))
            + tag
            + data
            + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
        )

    png = b"\x89PNG\r\n\x1a\n"
    png += chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0))
    png += chunk(b"IDAT", zlib.compress(raw, 9))
    png += chunk(b"IEND", b"")

    with open(path, "wb") as handle:
        handle.write(png)


def main():
    if not os.path.isdir(COMPONENTS_DIR):
        os.makedirs(COMPONENTS_DIR)

    for spec in COMPONENTS:
        folder = os.path.join(COMPONENTS_DIR, spec["folder"])
        if not os.path.isdir(folder):
            os.makedirs(folder)

        metadata = {
            "name": spec["name"],
            "nickname": spec["nickname"],
            "category": CATEGORY,
            "subcategory": spec["sub"],
            "description": spec["description"],
            "exposure": spec.get("exposure", SECTION_1),
            "instanceGuid": "7ec70000-0000-0000-0000-{:012d}".format(spec["uid"]),
            "ghpython": {
                "marshalGuids": True,
                "iconDisplay": 0,
                "inputParameters": spec["inputs"],
                "outputParameters": spec["outputs"],
            },
        }

        with open(os.path.join(folder, "metadata.json"), "w") as handle:
            json.dump(metadata, handle, indent=4)
            handle.write("\n")

        icon_path = os.path.join(folder, "icon.png")
        if not os.path.exists(icon_path):
            make_placeholder_icon(icon_path, spec["sub"])

        print("[x] {:<24} {}".format(spec["folder"], spec["sub"]))

    print("\n{} components written to {}".format(len(COMPONENTS), COMPONENTS_DIR))
    print("Create the missing code.py files, then: bash _componentizer/componetize.bash")


if __name__ == "__main__":
    main()
