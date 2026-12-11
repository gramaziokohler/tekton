"""The timber design add-on setup, offline against an Application stub.

The stub uses the real dlubal.api.rfem message classes, so the object
types, enum names and field names the setup relies on are checked against
the pinned wheel; only the gRPC calls are faked. What the live session found
(2026-09-18) is pinned here: update-not-create for the auto-created objects,
load combinations (not result combinations) from the wizard, and the
warning when the wizard's standard group is not the timber one.
"""

import pytest

rfem = pytest.importorskip("dlubal.api.rfem", reason="dlubal-api not installed")

from tekton_dlubal.dlubal.design_setup import setup_timber_design  # noqa: E402


class Member:
    def __init__(self, member_id, member_type="BEAM"):
        self.id = member_id
        self.member_type = member_type


class Model:
    def __init__(self):
        self.members = [Member(1), Member(2), Member(3, "RIGID")]


class ApplicationStub:
    """Remembers objects by (type, no); refuses a second create like RFEM does."""

    def __init__(self, wizard_standard="COMBINATION_WIZARD_NATIONAL_ANNEX_AND_EDITION_EN_1990_BASE_TIMBER_DIN_2012_08_STANDARD",
                 preexisting=()):
        self.base = rfem.BaseData()
        self.base.standards.combination_wizard_standard = (
            rfem.BaseData.Standards.CombinationWizardStandard.Value(wizard_standard))
        self.objects = {}
        self.calls = []
        for obj in preexisting:
            self.objects[(type(obj).__name__, obj.no)] = obj

    def get_base_data(self, **_):
        copy = rfem.BaseData()  # a fresh message per call, as over gRPC
        copy.CopyFrom(self.base)
        return copy

    #: how RFEM treats the combination wizard's edition: "accept" it, "needs_group" (drop it
    #: unless the group is already in place, as seen live 2026-12-08), or "refuse" it always
    standard_behaviour = "accept"

    def set_base_data(self, *, base_data, **_):
        self.calls.append("set_base_data")
        before = self.base.standards.combination_wizard_standard
        group_before = self.base.standards.combination_wizard_standard_group
        self.base = rfem.BaseData()
        self.base.CopyFrom(base_data)
        refused = self.standard_behaviour == "refuse" or (
            self.standard_behaviour == "needs_group"
            and self.base.standards.combination_wizard_standard_group != group_before)
        if refused:
            self.base.standards.combination_wizard_standard = before
            return ["combination_wizard_standard: skipped"]
        return []

    def create_object(self, obj, **_):
        key = (type(obj).__name__, obj.no)
        if key in self.objects:
            raise RuntimeError("Failed to create {} No. {}.  {} Nr. {} existiert bereits.".format(*key, *key))
        self.calls.append("create " + key[0])
        self.objects[key] = obj
        self._after_create(obj)

    def update_object(self, obj, **_):
        key = (type(obj).__name__, obj.no)
        assert key in self.objects, key
        self.calls.append("update " + key[0])
        self.objects[key].MergeFrom(obj)

    def get_object(self, obj, **_):
        key = (type(obj).__name__, obj.no)
        if key not in self.objects:
            raise RuntimeError("{} Nr. {} existiert nicht.".format(*key))
        return self.objects[key]

    def generate_combinations(self, **_):
        self.calls.append("generate_combinations")
        situation = self.objects.get(("DesignSituation", 1))
        if situation is not None:
            timber = "TIMBER" in rfem.BaseData.Standards.CombinationWizardStandard.Name(
                self.base.standards.combination_wizard_standard)
            situation.active_for_timber_design = timber

    def _after_create(self, obj):
        # RFEM fills the EC5 settings tree of a new ULS configuration itself.
        if isinstance(obj, rfem.timber_design_objects.TimberDesignUlsConfiguration):
            row = obj.settings_ec5.rows.add()
            row.key = "allgemeine_optionen"
            leaf = row.rows.add()
            leaf.key = "perform_stability_analysis"
            leaf.value.bool_value = True


class Conn:
    def __init__(self, application):
        self.api = rfem
        self.application = application


def test_fresh_model_gets_the_full_setup():
    app = ApplicationStub()
    report = setup_timber_design(Conn(app), Model(), service_class=2)

    assert app.base.addons.timber_design_active
    assert app.base.combinations_settings.combination_wizard_active
    assert not app.base.combinations_settings.result_combinations_active

    service_class = app.objects[("TimberServiceClass", 1)]
    assert list(service_class.members) == [1, 2]  # the rigid member carries no timber
    assert service_class.service_class == rfem.timber_design.TimberServiceClass.ServiceClass.SERVICE_CLASS_2

    uls = app.objects[("TimberDesignUlsConfiguration", 1)]
    assert uls.assigned_to_all_members
    assert uls.settings_ec5.rows[0].rows[0].value.bool_value is False  # stability off until WP1c

    wizard = app.objects[("CombinationWizard", 1)]
    assert wizard.generate_combinations == rfem.loading.CombinationWizard.GenerateCombinations.GENERATE_COMBINATIONS_LOAD_COMBINATIONS

    situation = app.objects[("DesignSituation", 1)]
    assert situation.combination_wizard == 1
    assert "generate_combinations" in app.calls
    assert report["design_situation_active_for_timber"] is True
    assert "warning" not in report


def test_auto_created_objects_are_updated_not_recreated():
    """Activating the add-on makes service class 1 and ULS configuration 1 - a second create fails."""
    preexisting = [
        rfem.timber_design.TimberServiceClass(no=1),
        rfem.timber_design_objects.TimberDesignUlsConfiguration(no=1),
    ]
    app = ApplicationStub(preexisting=preexisting)
    app._after_create(preexisting[1])
    report = setup_timber_design(Conn(app), Model())

    assert report["service_class_object"] == "updated"
    assert report["uls_configuration"] == "updated"
    assert list(app.objects[("TimberServiceClass", 1)].members) == [1, 2]


def test_wrong_wizard_standard_is_reported_with_the_gui_step():
    app = ApplicationStub(wizard_standard="COMBINATION_WIZARD_NATIONAL_ANNEX_AND_EDITION_EN_1990_DIN_2012_08_STANDARD")
    report = setup_timber_design(Conn(app), Model())

    assert report["design_situation_active_for_timber"] is False
    assert "Basis + Holz" in report["warning"]


# --- the classification add-on under the model's code ---------------------------

def test_classification_under_sia_sets_the_sia_260_wizard_standard():
    """Without it a push stays under EN 1990 and RFEM refuses SIA's categories and situations."""
    from tekton_dlubal.dlubal.design_setup import set_classification

    app = ApplicationStub()
    assert set_classification(Conn(app), "SIA") is True

    standards = rfem.BaseData.Standards
    name = standards.CombinationWizardStandard.Name(app.base.standards.combination_wizard_standard)
    assert "SIA_260" in name
    group = standards.CombinationWizardStandardGroup.Name(app.base.standards.combination_wizard_standard_group)
    assert group == "COMBINATION_WIZARD_SIA_260_TIMBER_STANDARD_GROUP"  # the edition alone did not take, 8 Dec
    assert app.base.addons.combination_wizard_and_classification_active
    assert not app.base.combinations_settings.combination_wizard_active
    assert app.calls == ["set_base_data"]  # one write, then one read back


def test_classification_writes_the_edition_again_once_the_group_is_in_place():
    from tekton_dlubal.dlubal.design_setup import set_classification

    app = ApplicationStub()
    app.standard_behaviour = "needs_group"
    assert set_classification(Conn(app), "SIA") is True

    name = rfem.BaseData.Standards.CombinationWizardStandard.Name(app.base.standards.combination_wizard_standard)
    assert "SIA_260_TIMBER" in name
    assert app.calls == ["set_base_data", "set_base_data"]


def test_classification_stops_when_rfem_keeps_refusing_the_standard():
    from tekton_dlubal.dlubal.design_setup import set_classification

    app = ApplicationStub()
    app.standard_behaviour = "refuse"
    with pytest.raises(RuntimeError, match="did not accept the SIA combination standard.*Standards I"):
        set_classification(Conn(app), "SIA")


def test_classification_already_under_sia_writes_nothing():
    from tekton_dlubal.dlubal.design_setup import set_classification

    app = ApplicationStub(wizard_standard="COMBINATION_WIZARD_NATIONAL_ANNEX_AND_EDITION_SIA_260_TIMBER_SIA_260_2013_08_STANDARD")
    app.base.standards.combination_wizard_standard_group = (
        rfem.BaseData.Standards.CombinationWizardStandardGroup.Value("COMBINATION_WIZARD_SIA_260_TIMBER_STANDARD_GROUP"))
    app.base.addons.combination_wizard_and_classification_active = True

    assert set_classification(Conn(app), "SIA") is False
    assert "set_base_data" not in app.calls


def test_classification_under_en_leaves_the_standard_alone():
    from tekton_dlubal.dlubal.design_setup import set_classification

    app = ApplicationStub()
    before = app.base.standards.combination_wizard_standard
    set_classification(Conn(app), "EN")

    assert app.base.standards.combination_wizard_standard == before


# --- RFEM's wizard makes the combinations -----------------------------------------

def test_wizard_route_switches_the_wizard_on_and_sets_the_altitude():
    from tekton_dlubal.dlubal.design_setup import set_classification

    app = ApplicationStub()
    assert set_classification(Conn(app), "SIA", wizard=True, altitude=528) is True
    assert app.base.combinations_settings.combination_wizard_active
    assert app.base.location.altitude == 528


def test_wizard_route_makes_the_four_sia_situations_and_generates():
    from tekton_dlubal.dlubal.design_setup import generate_wizard_combinations

    app = ApplicationStub()
    assert generate_wizard_combinations(Conn(app), "SIA") == 4
    wizard = app.objects[("CombinationWizard", 1)]
    assert wizard.generate_combinations == rfem.loading.CombinationWizard.GenerateCombinations.GENERATE_COMBINATIONS_LOAD_COMBINATIONS
    types = rfem.loading.DesignSituation.DesignSituationType
    names = [types.Name(app.objects[("DesignSituation", n)].design_situation_type) for n in (1, 2, 3, 4)]
    assert names == ["DESIGN_SITUATION_TYPE_TYPE_2_FUNDAMENTAL", "DESIGN_SITUATION_TYPE_SLS_RARE",
                     "DESIGN_SITUATION_TYPE_SLS_FREQUENT", "DESIGN_SITUATION_TYPE_SLS_QUASI_PERMANENT"]
    assert all(app.objects[("DesignSituation", n)].combination_wizard == 1 for n in (1, 2, 3, 4))
    assert app.calls[-1] == "generate_combinations"


def test_sia_design_on_the_wizard_route_uses_a_moisture_class_and_keeps_the_sia_situations():
    from types import SimpleNamespace

    from tekton_dlubal.dlubal.design_setup import generate_wizard_combinations

    app = ApplicationStub(wizard_standard="COMBINATION_WIZARD_NATIONAL_ANNEX_AND_EDITION_SIA_260_TIMBER_SIA_260_2013_08_STANDARD")
    generate_wizard_combinations(Conn(app), "SIA")
    model = Model()
    model.load_combinations, model.design_code = [], "SIA"
    report = setup_timber_design(Conn(app), model)

    moisture = app.objects[("TimberMoistureClass", 1)]
    assert moisture.moisture_class == rfem.timber_design.TimberMoistureClass.MoistureClass.MOISTURE_CLASS_1
    assert ("TimberServiceClass", 1) not in app.objects
    assert app.objects[("TimberDesignSlsConfiguration", 1)].assigned_to_all_members
    types = rfem.loading.DesignSituation.DesignSituationType
    assert types.Name(app.objects[("DesignSituation", 1)].design_situation_type) == "DESIGN_SITUATION_TYPE_TYPE_2_FUNDAMENTAL"
    assert all(app.objects[("DesignSituation", n)].active_for_timber_design for n in (1, 2, 3, 4))
    assert report["combinations"] == "RFEM's wizard (SIA)"
    assert "warning" not in report


def test_design_covers_the_beam_sets_and_leaves_the_groups_out():
    app = ApplicationStub()
    report = setup_timber_design(Conn(app), Model(), member_sets=[3, 5])

    for name in ("TimberDesignUlsConfiguration", "TimberDesignSlsConfiguration"):
        config = app.objects[(name, 1)]
        assert config.assigned_to_all_members
        assert config.HasField("assigned_to_all_member_sets") and not config.assigned_to_all_member_sets
        assert list(config.assigned_to_member_sets) == [3, 5]
    assert report["member_sets"] == 2


def test_without_sets_rfem_keeps_all_member_sets():
    app = ApplicationStub()
    setup_timber_design(Conn(app), Model())

    uls = app.objects[("TimberDesignUlsConfiguration", 1)]
    assert not uls.HasField("assigned_to_all_member_sets")
    assert list(uls.assigned_to_member_sets) == []
