"""MIIT 模块 CLI 冒烟测试：验证所有可执行 pipeline entrypoint 可用（--help 可执行）。

01–09 = pipeline stages（编号表达 pipeline topology，非开发顺序）；
未编号模块（eidc_source / eidc_parser / vehicle_record_builder / ...）是内部实现，不在此列。
"""
import subprocess
import sys
from pathlib import Path

MIIT = Path(__file__).resolve().parents[2]

ENTRY_POINTS = [
    "scripts/00_run_gov_batch.py",
    "scripts/01_scan_gov_batch.py",
    "scripts/02_archive_gov_vehicle_details.py",
    "scripts/03_fetch_eidc_batch.py",
    "scripts/03_fetch_miit_formal_batch.py",
    "scripts/04_parse_vehicle_tax.py",
    "scripts/05_parse_purchase_tax.py",
    "scripts/06_build_vehicle_dataset.py",
    "scripts/07_build_wide_table.py",
    "scripts/08_generate_brand_report.py",
    "scripts/09_generate_category_report.py",
    "scripts/eidc_doc_extract.py",
    "scripts/validate_eidc_batch.py",
]


def test_all_cli_help():
    for ep in ENTRY_POINTS:
        r = subprocess.run(
            [sys.executable, str(MIIT / ep), "--help"],
            capture_output=True, text=True,
        )
        assert r.returncode == 0, f"{ep} --help failed:\n{r.stderr}"


def test_vehicle_type_classification():
    """两层分类规则确定性测试（分类不参与 identity，但映射必须稳定）。"""
    import sys as _sys
    _sys.path.insert(0, str(MIIT / "scripts"))
    from vehicle_record_builder import classify_vehicle_type  # noqa: E402

    cases = {
        "轿车": ("passenger_vehicle", "sedan"),
        "多用途乘用车": ("passenger_vehicle", "suv_mpv"),
        "纯电动轿车": ("passenger_vehicle", "sedan"),
        "插电式混合动力多用途乘用车": ("passenger_vehicle", "suv_mpv"),
        "城市客车": ("commercial_vehicle", "bus"),
        "中小学生专用校车": ("commercial_vehicle", "bus"),
        "牵引汽车": ("commercial_vehicle", "tractor"),
        "压缩式垃圾车": ("commercial_vehicle", "sanitation_fire"),
        "泡沫消防车": ("commercial_vehicle", "sanitation_fire"),
        "厢式货车": ("commercial_vehicle", "truck"),
        "载货汽车底盘": ("commercial_vehicle", "truck"),
        "高空作业车": ("commercial_vehicle", "special_vehicle"),
        "电动正三轮摩托车": ("motorcycle", "motorcycle"),
        "电动两轮轻便摩托车": ("motorcycle", "motorcycle"),
        "半挂车": ("trailer", "trailer"),
        "运输类中置轴挂车": ("trailer", "trailer"),
        "": ("other", "other"),
    }
    for src, expected in cases.items():
        got = classify_vehicle_type(src)
        assert got == expected, f"{src!r}: expected {expected}, got {got}"


def test_vehicle_type_classification_official_signal():
    """官方目录序号信号兜底（（X）数字 = 专用车企业）。产品名无强规则时归入 special_vehicle。"""
    import sys as _sys
    _sys.path.insert(0, str(MIIT / "scripts"))
    from vehicle_record_builder import classify_vehicle_type  # noqa: E402

    # 产品名明确 → 产品名优先（即便目录序号带地区前缀）
    assert classify_vehicle_type("电动两轮摩托车", "(一)03") == ("motorcycle", "motorcycle")
    assert classify_vehicle_type("半挂车", "(十五)125") == ("trailer", "trailer")
    assert classify_vehicle_type("纯电动轿车", "(一)03") == ("passenger_vehicle", "sedan")
    # 产品名无强规则 + （X）数字 → 官方信号归入 special_vehicle
    assert classify_vehicle_type("生僻专用车", "(一)03") == ("commercial_vehicle", "special_vehicle")
    assert classify_vehicle_type("生僻专用车", "(十五)125") == ("commercial_vehicle", "special_vehicle")
    # 无官方信号 → other
    assert classify_vehicle_type("生僻专用车", "") == ("other", "other")


def test_canonical_scope_gate():
    """canonical scope gate：仅 passenger_vehicle 进入 canonical。"""
    import sys as _sys
    _sys.path.insert(0, str(MIIT / "scripts"))
    from vehicle_record_builder import is_canonical_in_scope, CANONICAL_VEHICLE_CATEGORY  # noqa: E402

    assert CANONICAL_VEHICLE_CATEGORY == "passenger_vehicle"
    assert is_canonical_in_scope({"vehicle_category": "passenger_vehicle"}) is True
    assert is_canonical_in_scope({"vehicle_category": "commercial_vehicle"}) is False
    assert is_canonical_in_scope({"vehicle_category": "motorcycle"}) is False
    assert is_canonical_in_scope({"vehicle_category": "trailer"}) is False
    assert is_canonical_in_scope({"vehicle_category": "other"}) is False
    assert is_canonical_in_scope({}) is False


def test_408_canonical_all_passenger():
    """408 regression：canonical 中 408 eidc 全部为 passenger，非乘用车 0。"""
    import csv as _csv
    import sys as _sys
    _sys.path.insert(0, str(MIIT / "scripts"))
    from miit_paths import VEHICLE_PARAMETERS_DIR  # noqa: E402

    with open(VEHICLE_PARAMETERS_DIR / "product_master.csv", encoding="utf-8") as f:
        rows = list(_csv.DictReader(f))
    p408 = [r for r in rows if r.get("batch_no") == "408"]
    assert p408, "408 canonical 应为空？"
    assert all(r.get("vehicle_category") == "passenger_vehicle" for r in p408), \
        "408 canonical 中存在非 passenger 记录"
    assert all(r.get("analysis_scope") == "in_scope" for r in p408)


def test_canonical_retains_only_designated_truck():
    """canonical 保留指定多用途货车。"""
    import csv as _csv
    import sys as _sys
    _sys.path.insert(0, str(MIIT / "scripts"))
    from miit_paths import VEHICLE_PARAMETERS_DIR  # noqa: E402

    with open(VEHICLE_PARAMETERS_DIR / "product_master.csv", encoding="utf-8") as f:
        rows = list(_csv.DictReader(f))
    assert rows, "canonical 为空"
    non_passenger = [r for r in rows if r.get("vehicle_category") != "passenger_vehicle"]
    assert [r["vehicle_record_id"] for r in non_passenger] == ["409:QCJ103044HEV61"]
    truck = non_passenger[0]
    assert truck["vehicle_category"] == "commercial_vehicle"
    assert truck["vehicle_subcategory"] == "truck"
    assert truck["source_vehicle_type"] == "插电式混合动力多用途货车"
