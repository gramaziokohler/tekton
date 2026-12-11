"""What a Tekton Run costs in Dlubal API requests, counted from the code paths."""

from types import SimpleNamespace

from tekton_gh.worker import api_request_estimate
from tekton_gh.worker import api_request_footer


def _model(cases=8, kinds=("ULS", "ULS", "SLS_CHARACTERISTIC", "SLS_QUASI_PERMANENT"), transfer=True, surfaces=()):
    return SimpleNamespace(
        load_cases=list(range(cases)),
        load_combinations=[SimpleNamespace(combination_type=k) for k in kinds],
        area_loads=[SimpleNamespace(transfer_surface=transfer)],
        materials={},
        surfaces=list(surfaces),
    )


def test_the_push_counts_classification_situations_batch_and_transfer_surfaces():
    # model 4, clear 1, classification 3 (read, write, read back) + 3 kinds of combination, batch 1, transfer surfaces 2
    assert api_request_estimate(_model(), calculate=False)["push"] == 4 + 1 + 3 + 3 + 1 + 2


def test_reading_back_is_five_per_loading_after_select_and_calculate():
    assert api_request_estimate(_model(8))["read"] == 4 + 1 + 5 * (8 + 4)


def test_plates_add_two_tables_per_loading():
    assert api_request_estimate(_model(1, kinds=(), surfaces=[1]))["read"] == 4 + 1 + 7


def test_push_only_reads_nothing():
    estimate = api_request_estimate(_model(), calculate=False)
    assert estimate["read"] == 0 and estimate["total"] == estimate["push"]


def test_an_overwritten_library_material_costs_two():
    model = _model(0, kinds=(), transfer=False)
    model.materials = {1: "C24", 2: "BU-SSH40h"}  # BU-SSH40h: GL28h overwritten
    assert api_request_estimate(model, calculate=False)["push"] == 4 + 1 + 1 + 2


def test_the_footer_only_for_backends_that_use_the_api():
    assert api_request_footer(_model(), "rfem").startswith("~") and api_request_footer(_model(), "rfem").endswith("API req.")
    assert api_request_footer(_model(), "opensees") is None
    assert api_request_footer(_model(), "saf") is None


def test_rfem_s_wizard_route_counts_classification_wizard_situations_and_generation():
    model = _model(8, kinds=(), transfer=False)
    model.design_code = "SIA"  # no combinations of its own: RFEM's wizard makes them
    assert api_request_estimate(model, calculate=False)["push"] == 4 + 1 + (3 + 1 + 4 + 1) + 1
