"""Switch on RFEM's timber design add-on for a pushed model (WP1).

What the add-on needs before ``calculate_all`` produces a ratio table -
found the hard way in the live session of 2026-09-18 (RFEM 6.13, dlubal.api
2.13.8):

1. the add-on flag and the EN 1995 standard in the base data;
2. a service class and a ULS configuration assigned to the timber members -
   RFEM creates no. 1 of each on activation, so they are *updated*;
3. a combination wizard that generates **load** combinations (the enum's
   ``True`` is result combinations, which no design add-on reads);
4. a ULS design situation bound to that wizard, then ``generate_combinations``;
5. the wizard's standard group set to "EN 1990 | Basis + Holz" - which the
   API neither exposes nor accepts, so it stays a one-time GUI step. Without
   it RFEM reports "some errors and warnings", an empty errors table and no
   design results; the reader's ``DESIGN_RESULTS_HINT`` says so.

Everything here is idempotent against a model that already has these
objects, because every run re-pushes the structure but not the base data.
"""

from dlubal.api import common


#: The timber design standard per design code (load_catalogue.CODES), every spelling dlubal.api used.
TIMBER_STANDARDS = {
    "EN": ("TIMBER_DESIGN_STANDARD_NATIONAL_ANNEX_AND_EDITION_EN_1995_CEN_2014_05_STANDARD",
           "TIMBER_DESIGN_NATIONAL_ANNEX_AND_EDITION_EN_1995_CEN_2014_05_STANDARD"),
    "SIA": ("TIMBER_DESIGN_NATIONAL_ANNEX_AND_EDITION_SIA_265_2021_05_STANDARD",
            "TIMBER_DESIGN_STANDARD_NATIONAL_ANNEX_AND_EDITION_SIA_265_2021_05_STANDARD"),
}
#: The timber design standard group per design code. The group ("EN 1995", "SIA 265") and
#: the edition are separate fields; RFEM drops an edition outside the model's group.
TIMBER_STANDARD_GROUPS = {
    "EN": ("TIMBER_DESIGN_EN_1995_STANDARD_GROUP",),
    "SIA": ("TIMBER_DESIGN_SIA_265_STANDARD_GROUP",),
}
#: RFEM's combination wizard, for a code other than its default (EN 1990).
COMBINATION_STANDARDS = {
    "SIA": ("COMBINATION_WIZARD_NATIONAL_ANNEX_AND_EDITION_SIA_260_TIMBER_SIA_260_2013_08_STANDARD",
            "COMBINATION_WIZARD_STANDARD_NATIONAL_ANNEX_AND_EDITION_SIA_260_TIMBER_SIA_260_2013_08_STANDARD"),
}
#: ... and its standard group: the GUI's "SIA 260 | Timber". Setting only the edition
#: leaves the group on EN 1990, and RFEM silently keeps EN 1990's edition (seen
#: 2026-12-08: the push then failed on "Invalid design situation type").
COMBINATION_STANDARD_GROUPS = {
    "SIA": ("COMBINATION_WIZARD_SIA_260_TIMBER_STANDARD_GROUP",),
}


def _enum_value(enum, *names):
    """The first of ``names`` the enum knows (dlubal.api renames values between releases)."""
    for name in names:
        if name in enum.keys():
            return enum.Value(name)
    return enum.Value(names[0])  # raises, naming the first spelling


def _wanted_wizard_standard(base, code):
    """``{field: value}`` of the combination wizard's group and edition for ``code``;
    empty for a code that keeps RFEM's default (EN 1990)."""
    code = (code or "EN").upper()
    if code not in COMBINATION_STANDARDS:
        return {}
    standards = type(base).Standards
    wanted = {"combination_wizard_standard": _enum_value(
        standards.CombinationWizardStandard, *COMBINATION_STANDARDS[code])}
    group_enum = getattr(standards, "CombinationWizardStandardGroup", None)
    if group_enum is not None and code in COMBINATION_STANDARD_GROUPS:  # dlubal.api >= 2.16
        wanted["combination_wizard_standard_group"] = _enum_value(group_enum, *COMBINATION_STANDARD_GROUPS[code])
    return wanted


def _missing(base, wanted):
    """The fields of ``wanted`` the base data does not hold yet."""
    return [field for field, value in wanted.items() if getattr(base.standards, field) != value]


def _apply(base, wanted):
    # the group first: RFEM offers the editions of the model's group only
    for field in sorted(wanted, key=lambda name: not name.endswith("_group")):
        setattr(base.standards, field, wanted[field])


def _set_base_data(app, base, wanted, what):
    """Write ``base``, read it back and make sure RFEM kept ``wanted``.

    RFEM skips base data it does not accept without an error, only as a
    warning in the reply - so a standard that did not take shows up later as
    "Invalid design situation type" on the first object that depends on it.
    Here it is checked at once: when the first write did not take, the fields
    are applied once more to RFEM's fresh base data (the group may have to be
    in place before the edition is accepted), then it stops with RFEM's
    warnings. Two calls when it takes, four at most.
    """
    warnings = []
    for _ in range(2):
        warnings += list(app.set_base_data(base_data=base) or [])
        if not wanted:
            return warnings
        base = app.get_base_data()
        missing = _missing(base, wanted)
        if not missing:
            return warnings
        _apply(base, wanted)
    names = {field: type(base).Standards.DESCRIPTOR.fields_by_name[field].enum_type.values_by_number[wanted[field]].name
             for field in missing}
    raise RuntimeError(
        "RFEM did not accept {} ({}). Set it by hand in Edit > Model - Base Data > Standards I > "
        "Load Case Classification & Combination Wizard, then push again. RFEM's warnings: {}".format(
            what, ", ".join("{} = {}".format(k, v) for k, v in names.items()), warnings or "none"))


def create_or_update(application, obj):
    """create_object, or update_object when RFEM says the number is taken."""
    try:
        application.create_object(obj)
        return "created"
    except Exception as error:  # the API raises a generic RpcError
        text = str(error)
        if "existiert bereits" in text or "already exists" in text:
            application.update_object(obj)
            return "updated"
        raise


def setup_timber_design(conn, structural_model, service_class=1, stability=False,
                        analysis_settings_no=1, wizard_no=1, design_situation_no=1, member_sets=None):
    """Activate and configure the timber design add-on for the pushed model.

    Parameters
    ----------
    conn : DlubalClient
        An open connection.
    structural_model : StructuralModel
        The model that was just pushed; its BEAM members get the service class.
    service_class : int
        EN 1995 service class 1, 2 or 3 (``DesignAssumptions.service_class``).
    stability : bool
        Run RFEM's buckling / lateral-torsional checks. Off until WP1c
        supplies effective lengths - with the check on and no lengths the
        add-on fails silently.
    member_sets : list of int, optional
        RFEM numbers of the member sets to design - the continuous ones, a
        beam made of several members. Group sets only gather members for
        selection; designing them would check those members twice and run
        stability over the whole group as if it were one beam. ``None``
        keeps RFEM's "all member sets".

    Returns
    -------
    dict
        What was set, for the log and the result metadata.
    """
    api = conn.api
    app = conn.application
    report = {"service_class": service_class, "stability": stability}

    # 1. base data: add-on, standard, combination wizard on, load combinations
    BaseData = api.base_data_pb2.BaseData
    base = app.get_base_data()
    base.addons.timber_design_active = True
    base.addons.combination_wizard_and_classification_active = True
    from tekton_core.core.load_catalogue import model_design_code

    code = model_design_code(structural_model)
    report["design_code"] = code
    # dlubal.api 2.13 / 2.16 spell the same standard differently
    wanted = _wanted_wizard_standard(base, code)
    group_enum = getattr(BaseData.Standards, "TimberDesignStandardGroup", None)
    if group_enum is not None:  # dlubal.api >= 2.16
        wanted["timber_design_standard_group"] = _enum_value(group_enum, *TIMBER_STANDARD_GROUPS[code])
    wanted["timber_design_standard"] = _enum_value(BaseData.Standards.TimberDesignStandard, *TIMBER_STANDARDS[code])
    _apply(base, wanted)
    base.combinations_settings.combination_wizard_active = not bool(getattr(structural_model, "load_combinations", None))
    base.combinations_settings.result_combinations_active = False
    report["base_data_warnings"] = _set_base_data(app, base, wanted, "the {} design standards".format(code))
    base = app.get_base_data()
    report["timber_design_active"] = bool(base.addons.timber_design_active)
    report["timber_design_standard"] = BaseData.Standards.TimberDesignStandard.Name(base.standards.timber_design_standard)
    report["combination_wizard_standard"] = BaseData.Standards.CombinationWizardStandard.Name(base.standards.combination_wizard_standard)

    timber_members = [m.id for m in structural_model.members if getattr(m, "member_type", "BEAM") == "BEAM"]

    # 2. service class (EN 1995) or moisture class (SIA 265), and the
    # ULS and SLS configurations (RFEM made no. 1 of each on activation)
    if code == "SIA":
        MoistureClass = api.timber_design.TimberMoistureClass
        report["moisture_class_object"] = create_or_update(app, MoistureClass(
            no=1, name="Moisture class {}".format(service_class), members=timber_members,
            moisture_class=getattr(MoistureClass.MoistureClass, "MOISTURE_CLASS_{}".format(int(service_class)))))
    else:
        ServiceClass = api.timber_design.TimberServiceClass
        report["service_class_object"] = create_or_update(app, ServiceClass(
            no=1, name="Service class {}".format(service_class), members=timber_members,
            service_class=getattr(ServiceClass.ServiceClass, "SERVICE_CLASS_{}".format(int(service_class)))))
    assignment = {"assigned_to_all_members": True}
    if member_sets is not None:
        assignment.update(assigned_to_all_member_sets=False, assigned_to_member_sets=list(member_sets))
        report["member_sets"] = len(assignment["assigned_to_member_sets"])
    SlsConfiguration = api.timber_design_objects.TimberDesignSlsConfiguration
    report["sls_configuration"] = create_or_update(app, SlsConfiguration(no=1, name="SLS", **assignment))

    UlsConfiguration = api.timber_design_objects.TimberDesignUlsConfiguration
    report["uls_configuration"] = create_or_update(app, UlsConfiguration(no=1, name="ULS", **assignment))
    # The stability switch lives in the EC5 settings tree, which only exists
    # once RFEM has made the object - so read it back and update.
    if code == "EN":
        existing = app.get_object(UlsConfiguration(no=1))
        tree = existing.settings_ec5
        common.tree_table.set_values_by_key(tree=tree, key="perform_stability_analysis", values=[bool(stability)])
        app.update_object(UlsConfiguration(no=1, settings_ec5=tree))
    else:  # SIA 265 keeps its settings in a tree of its own, not written yet (untested without the API)
        report["stability"] = "RFEM default (SIA 265 settings not set by Tekton)"

    # 3. + 4. combinations. Authored ones (WP3) arrived with the push, in
    # their own design situations (mapper_loads.DESIGN_SITUATIONS, ULS = 1);
    # without them the wizard makes RFEM's default 1.35 G from the action
    # categories, in a ULS design situation of its own.
    DesignSituation = api.loading.DesignSituation
    authored = list(getattr(structural_model, "load_combinations", []) or [])
    by_wizard = not authored and bool(getattr(structural_model, "design_code", None))
    report["combinations"] = ("authored ({})".format(len(authored)) if authored
                              else "RFEM's wizard ({})".format(code) if by_wizard else "combination wizard")
    if by_wizard:
        # the push made them (generate_wizard_combinations): its situations, now for timber design
        for number, _, _ in WIZARD_SITUATIONS[code]:
            app.update_object(DesignSituation(no=number, active_for_timber_design=True))
    elif not authored:
        Wizard = api.loading.CombinationWizard
        report["combination_wizard"] = create_or_update(app, Wizard(
            no=wizard_no, name="Tekton design", static_analysis_settings=analysis_settings_no,
            generate_combinations=Wizard.GenerateCombinations.GENERATE_COMBINATIONS_LOAD_COMBINATIONS))
        report["design_situation"] = create_or_update(app, DesignSituation(
            no=design_situation_no, name="ULS persistent/transient (6.10)",
            design_situation_type=DesignSituation.DesignSituationType.DESIGN_SITUATION_TYPE_STR_PERMANENT_AND_TRANSIENT_6_10,
            combination_wizard=wizard_no, active_for_timber_design=True))
        app.generate_combinations()

    situation = app.get_object(DesignSituation(no=design_situation_no))
    report["design_situation_active_for_timber"] = bool(situation.active_for_timber_design)
    # The one thing the API cannot fix (set_base_data ignores the field): the
    # wizard's standard group. RFEM exposes it in the enum name - "..._EN_1990_
    # BASE_TIMBER_DIN_..." is the GUI's "EN 1990 | Basis + Holz" with the DIN
    # annex - so at least it can be checked before the calculation hides it.
    if "TIMBER" not in report["combination_wizard_standard"] or not situation.active_for_timber_design:
        report["warning"] = (
            "the design situation is not active for timber design. Set the combination wizard's "
            "standard group to 'EN 1990 | Basis + Holz' in RFEM (Basisangaben > Normen > "
            "Lastkombinations-Assistent) - the API cannot - then run again.")
    return report



def disable_timber_design(conn):
    """Switch the timber design add-on (and the wizard) off if it is on.

    Base data survive ``delete_all_objects``; an active add-on whose
    configuration objects were just deleted makes ``calculate_all`` report
    "errors and warnings" and produce nothing (seen 2026-09-19 on the plate
    model, right after the sticks design run). One read, one write when
    needed.
    """
    app = conn.application
    base = app.get_base_data()
    if not base.addons.timber_design_active:
        return False
    base.addons.timber_design_active = False
    app.set_base_data(base_data=base)
    return True


def set_classification(conn, code="EN", wizard=False, altitude=None):
    """Switch the "load case classification and combination wizard" add-on on, under the model's
    design ``code``; RFEM's combination wizard on only with ``wizard`` (the model brings no
    combinations: :func:`generate_wizard_combinations` makes them). ``altitude``: the site's,
    m, into the base data's location (SIA 260's snow factors).

    Authored combinations (WP3) need design situations, which exist only
    with this add-on. It is never switched off again: doing so resets the
    wizard's standard group, i.e. the one GUI setting the timber design
    depends on (seen 2026-09-19 - "EN 1990 | Basis + Holz" came back as
    plain "EN 1990" after an off/on).

    Under SIA the wizard's standard group and edition are set to SIA 260 |
    Timber here, before the load cases go in: which action categories and
    design situation types RFEM accepts depends on them. They are read back,
    and a standard RFEM did not take stops the push with a clear message
    (``_set_base_data``) instead of failing on the first design situation.
    One read when nothing changes; one write and one read back when it does.
    """
    app = conn.application
    base = app.get_base_data()
    addons, settings = base.addons, base.combinations_settings
    wanted = _wanted_wizard_standard(base, code)
    same_altitude = altitude is None or abs(base.location.altitude - float(altitude)) < 1e-6
    if addons.combination_wizard_and_classification_active and settings.combination_wizard_active == bool(wizard) \
            and not settings.result_combinations_active and not _missing(base, wanted) and same_altitude:
        return False
    addons.combination_wizard_and_classification_active = True
    settings.combination_wizard_active = bool(wizard)
    settings.result_combinations_active = False
    if altitude is not None:
        base.location.altitude = float(altitude)
    _apply(base, wanted)
    for warning in _set_base_data(app, base, wanted, "the {} combination standard".format((code or "EN").upper())):
        print("[RFEM base data] {}".format(warning))
    return True


#: The design situations RFEM's wizard generates combinations for, per code:
#: (number, DesignSituationType, name).
WIZARD_SITUATIONS = {
    "SIA": [(1, "DESIGN_SITUATION_TYPE_TYPE_2_FUNDAMENTAL", "ULS Type 2 - Fundamental"),
            (2, "DESIGN_SITUATION_TYPE_SLS_RARE", "SLS - Rare"),
            (3, "DESIGN_SITUATION_TYPE_SLS_FREQUENT", "SLS - Frequent"),
            (4, "DESIGN_SITUATION_TYPE_SLS_QUASI_PERMANENT", "SLS - Quasi-permanent")],
    "EN": [(1, "DESIGN_SITUATION_TYPE_STR_PERMANENT_AND_TRANSIENT_6_10", "ULS (STR/GEO) - Permanent and transient"),
           (2, "DESIGN_SITUATION_TYPE_SLS_CHARACTERISTIC", "SLS - Characteristic"),
           (3, "DESIGN_SITUATION_TYPE_SLS_FREQUENT", "SLS - Frequent"),
           (4, "DESIGN_SITUATION_TYPE_SLS_QUASI_PERMANENT", "SLS - Quasi-permanent")],
}


def generate_wizard_combinations(conn, code="EN", wizard_no=1, analysis_settings_no=1):
    """RFEM's combination wizard makes the combinations from the load cases' action categories,
    under the code set by :func:`set_classification` (``wizard=True``): one wizard generating
    load combinations, the code's design situations bound to it, then ``generate_combinations``.

    What the code asks for - partial factors, psi values, favourable permanent loads and, under
    SIA 260 | Timber, the creep factor on G in the serviceability combinations - is RFEM's,
    not Tekton's. Run after the load cases exist. 2 + situations requests.
    """
    api, app = conn.api, conn.application
    Wizard, DesignSituation = api.loading.CombinationWizard, api.loading.DesignSituation
    create_or_update(app, Wizard(
        no=wizard_no, name="Tekton - {}".format(code), static_analysis_settings=analysis_settings_no,
        generate_combinations=Wizard.GenerateCombinations.GENERATE_COMBINATIONS_LOAD_COMBINATIONS))
    for number, type_name, name in WIZARD_SITUATIONS[(code or "EN").upper()]:
        create_or_update(app, DesignSituation(
            no=number, name=name, combination_wizard=wizard_no,
            design_situation_type=_enum_value(DesignSituation.DesignSituationType, type_name)))
    app.generate_combinations()
    return len(WIZARD_SITUATIONS[(code or "EN").upper()])
