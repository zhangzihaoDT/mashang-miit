"""Offline identity checks. No collection or canonical writes."""
import csv
import json
from collections import Counter

import pytest

from vehicle_identity import (
    REGISTRY, VEHICLE_PARAMETERS_DIR, Registry, build, publish, read, summarize,
)


def registry():
    return dict(version=1, brand_aliases={}, decisions=[], vehicles=[
        dict(vehicle_id="V00001", brand="小米", name="SU7", aliases=[], records=[]),
        dict(vehicle_id="V00002", brand="小米", name="SU7 Ultra", aliases=[], records=[]),
    ])


def record(batch="414", code="XMA7001MBEVA8", stage="proposed", full=True):
    rid = f"{batch}:{code}"
    return dict(vehicle_record_id=rid, observation_id=f"{rid}:{stage}", source="miit_gov",
                brand="小米", manufacturer="小米汽车", product_name="纯电动轿车", common_name="",
                model_code=code, batch_no=batch, stage=stage, source_detail="a.md" if full else "",
                multi_brand_flag="0", multi_enterprise_count="1", detail_url="url")


def run(rows, names, config=None):
    def catalogs(batch, source):
        return {"XMA7001MBEVA8": [(name, "小米汽车", "tax.json") for name in names.get(batch, [])]}
    return build(rows, rows[::-1], Registry(config or registry()), {}, catalogs)


def test_stage_rename_order_and_repeat():
    names = {"414": ["小米su7 ultra"], "415": ["SU7 Ultra"]}
    first = run([record()], names)[0]
    cfg = registry()
    cfg["vehicles"][1].update(name="新名称", aliases=["SU7 Ultra"])
    rows = run([record("415"), record(stage="confirmed")], names, cfg)
    assert rows[0]["vehicle_id"] == rows[1]["vehicle_id"] == first["vehicle_id"] == "V00002"
    assert rows[0]["model_id"] == rows[1]["model_id"] == first["model_id"]
    assert rows[0]["observation_id"] != first["observation_id"]
    assert rows[0]["vehicle_record_id"] == first["vehicle_record_id"]
    summary = summarize(rows)[0]
    assert (summary["model_count"], summary["batch_count"], summary["record_count"]) == (1, 2, 2)
    assert run([record(), record("415")], {"414": ["SU7"]})[1]["review_reason"] == "same_model_only"


def test_prefix_and_shared_codes_never_become_models():
    rows = [record(b, "XMA7001", "confirmed", False) for b in ("401", "402", "403")]
    rows[-1]["multi_brand_flag"] = "1"
    output = run(rows, {"401": ["SU7"], "402": ["SU7 Ultra", "SU7"], "403": ["SU7"]})
    assert len({r["base_id"] for r in output}) == 3
    assert [r["review_reason"] for r in output] == ["prefix_only", "multiple_names", "shared_or_missing_owner"]
    assert not any(r["vehicle_id"] or r["model_id"] for r in output)
    assert not summarize(output)


def test_conflicts_new_names_and_brand_separation():
    rows = run([record(), record("415")], {"414": ["SU7"], "415": ["SU7 Ultra"]})
    assert all(r["identity_status"] == "conflict" and not r["vehicle_id"] for r in rows)
    assert run([record()], {"414": ["SU7", "SU7 Ultra"]})[0]["identity_status"] == "conflict"
    assert run([record()], {"414": ["SU7 Max"]})[0]["review_reason"] == "new_vehicle"
    other = dict(record(), brand="其他")
    assert not run([other], {"414": ["SU7"]})[0]["vehicle_id"]
    assert not run([dict(record(), manufacturer="其他")], {"414": ["SU7"]})[0]["vehicle_id"]


def test_invalid_keys_and_registry():
    for field, value in [("aliases", ["小米 SU7"]), ("vehicle_id", "V00001")]:
        cfg = registry()
        cfg["vehicles"][1][field] = value
        with pytest.raises(ValueError):
            Registry(cfg)
    cfg = registry()
    for item in cfg["vehicles"]:
        item["records"] = ["414:XMA7001MBEVA8"]
    with pytest.raises(ValueError):
        Registry(cfg)
    with pytest.raises(ValueError):
        run([record(), record()], {})
    with pytest.raises(ValueError):
        build([record()], [], Registry(registry()), {})
    with pytest.raises(ValueError):
        build([record()], [dict(record(), brand="其他")], Registry(registry()), {})


def test_archive_pilot_and_all_batches(tmp_path):
    master, params = [read(VEHICLE_PARAMETERS_DIR / f"{n}.json")
                      for n in ("product_master", "vehicle_parameter")]
    report = publish(tmp_path, master, params)
    before = {p.name: p.read_bytes() for p in tmp_path.iterdir()}
    publish(tmp_path, master[::-1], params[::-1])
    assert before == {p.name: p.read_bytes() for p in tmp_path.iterdir()}
    rows = read(tmp_path / "vehicle_identity.json")
    by_id = {r["vehicle_record_id"]: r for r in rows}
    assert len(rows) == len(master) == len(by_id)
    assert all(by_id[m["vehicle_record_id"]]["stage"] == m["stage"] for m in master)
    assert all(not r["model_id"] for r in rows if r["base_id"])
    assert report["pilot"]["models"] == 159
    assert report["pilot"]["family_assigned_models"] == 159
    with (tmp_path / "pilot_parameters.csv").open(newline="", encoding="utf-8") as f:
        pilot = list(csv.DictReader(f))
    assert len(pilot) == 159
    assert Counter(r["batch_no"] for r in pilot) == dict(zip(
        ("409", "410", "411", "412", "413", "414"), (49, 17, 20, 21, 7, 45)))
    reg = Registry(read(REGISTRY))
    assert all(r["vehicle_id"] == reg.records[r["vehicle_record_id"]] for r in pilot)
    assert all(r["vehicle_family_id"] == reg.family_by_vehicle[r["vehicle_id"]] for r in pilot)
    with (tmp_path / "pilot_families.csv").open(newline="", encoding="utf-8") as f:
        families = {r["vehicle_family_id"]: r for r in csv.DictReader(f)}
    assert len(families) == report["pilot"]["vehicle_families"] == 61
    assert sum(int(r["vehicle_count"]) for r in families.values()) == 67
    assert sum(int(r["model_count"]) for r in families.values()) == 159
    assert families["VF00001"]["vehicle_ids"] == "V00044、V00045"
    assert families["VF00002"]["batches"] == "409、410"
    assert families["VF00002"]["model_count"] == "8"
    assert families["VF00003"]["provisional_count"] == "1"
    assert by_id["414:XMA7001MBEVA8"]["vehicle_family_name"] == "小米 SU7"
    assert all(json.loads(r["catalog_matches"]) == by_id[r["vehicle_record_id"]]["catalog_matches"]
               for r in pilot)
    assert by_id["414:XMA7001MBEVA8"]["vehicle_name"] == "小米 SU7 Ultra"
    assert by_id["409:QCJ103044HEV61"]["product_name"] == "插电式混合动力多用途货车"
    assert by_id["410:FZ7000BEVB05L"]["vehicle_name"] == "零跑 Lafa 5 Ultra"
    assert by_id["412:CC6520DH20BHEV"]["vehicle_name"] == "魏牌 V9X"
    assert by_id["414:EQ6531AB5F2BEV"]["identity_status"] == "provisional"


def test_missing_family_and_invalid_members():
    row = run([record()], {"414": ["SU7 Ultra"]})[0]
    assert row["vehicle_id"] == "V00002" and row["review_reason"] == "family_pending"
    cfg = registry()
    cfg["families"] = [dict(vehicle_family_id="VF00001", name="小米 SU7",
                            vehicle_ids=["V00001", "V00002"])]
    cfg["vehicles"][1]["brand"] = "其他"
    with pytest.raises(ValueError, match="Multiple brands"):
        Registry(cfg)
    cfg["families"][0]["vehicle_ids"] = ["V00001", "V00001"]
    with pytest.raises(ValueError, match="duplicate family member"):
        Registry(cfg)


def test_changed_evidence_and_aliases():
    cfg = registry()
    cfg["vehicles"][1]["records"] = ["414:XMA7001MBEVA8"]
    cfg["vehicles"][1]["aliases"] = ["超跑版"]
    row = run([record()], {"414": ["SU7 Ultra", "超跑版"]}, cfg)[0]
    assert row["vehicle_id"] == "V00002"
    row = run([record()], {"414": ["SU7"]}, cfg)[0]
    assert not row["vehicle_id"] and row["review_reason"] == "binding_evidence_changed"
    cfg["decisions"] = [dict(record="414:XMA7001MBEVA8", status="verified",
                             source="data/absent_photo.jpg", note="test")]
    assert run([record()], {}, cfg)[0]["review_reason"] == "missing_evidence"


def test_formal_only_manual_review_does_not_fabricate_full_code():
    cfg = registry()
    cfg["vehicles"][0]["records"] = ["403:XMA7001"]
    cfg["decisions"] = [dict(record="403:XMA7001", status="verified", scope="formal_only",
                             source="workflow/vehicle_registry.json", note="fixture")]
    row = run([record("403", "XMA7001", "confirmed", False)], {}, cfg)[0]
    assert row["vehicle_id"] == "V00001" and row["base_id"] == "B:403:XMA7001"
    assert not row["model_id"] and summarize([row])[0]["model_count"] == 0


def test_pilot_parameter_quality(tmp_path):
    from vehicle_record_builder import explode_variants, parse_motor_power

    assert parse_motor_power("") == (None, [], None)
    assert parse_motor_power("160/227kW") == (2, [160.0, 227.0], 387.0)
    rows, _ = explode_variants([{
        "产品型号": "TEST", "电池容量(kWh)": "81.1(1/3C)/78.5（1C）",
        "纯电续航(km)": "705(WLTC)/680(CLTC)",
    }])
    assert [r["电池容量(kWh)"] for r in rows] == ["81.1(1/3C)", "78.5（1C）"]
    assert [r["纯电续航(km)"] for r in rows] == ["705(WLTC)", "680(CLTC)"]
