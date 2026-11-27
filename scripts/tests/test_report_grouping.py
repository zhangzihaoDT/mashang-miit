from report_common import group_models


def test_grouping_preserves_leapmotor_family_codes():
    model_ids = [
        "FZ6500REEVWC11LB",
        "FZ6430BEVA10E",
        "FZ6530REEVWD19G",
        "FZ6530BEVWD99C",
        "FZ7000BEVA05E",
    ]
    tax_index = {
        "FZ6500REEVWC11LB": {"通用名称": "C11L"},
        "FZ6530REEVWD19G": {"通用名称": "D19"},
    }

    groups = group_models(
        [{"model_id": model_id} for model_id in model_ids], tax_index
    )

    assert {group["group_name"]: group["variant_count"] for group in groups} == {
        "C11L": 1,
        "FZ6430BEVA10E": 1,
        "D19": 1,
        "FZ6530BEVWD99C": 1,
        "FZ7000BEVA05E": 1,
    }


def test_grouping_shares_only_a_unique_name_for_a_base():
    model_ids = [
        "ABC6500BEV1",
        "ABC6500BEV2",
        "ABC6500REEV",
        "ABC6510PHEV",
        "ABC6510BEV1",
    ]
    names = {
        "ABC6500BEV1": "车型甲",
        "ABC6500BEV2": "车型乙",
        "ABC6510PHEV": "车型丙",
    }

    groups = group_models(
        [{"model_id": model_id} for model_id in model_ids], {}, names
    )

    assert {group["group_name"]: group["variant_count"] for group in groups} == {
        "车型甲": 1,
        "车型乙": 1,
        "ABC6500REEV": 1,
        "车型丙": 2,
    }
