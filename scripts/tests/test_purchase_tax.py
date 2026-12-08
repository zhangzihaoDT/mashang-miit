from pathlib import Path
import runpy


def test_purchase_catalog_keeps_models_under_merged_enterprise_cell(tmp_path):
    parser = runpy.run_path(str(Path(__file__).resolve().parents[1] / "05_parse_purchase_tax.py"))
    header = [
        "序号", "汽车生产企业名称", "车辆型号", "通用名称", "产品名称",
        "纯电动续驶里程(km)", "整车整备质量(kg)", "动力蓄电池组总质量(kg)",
        "动力蓄电池组总能量（kWh）", "备注", "",
    ]
    records = [
        ["", "甲汽车有限公司", "AAA1001BEV", "甲车", "纯电动轿车", "700", "2000", "500", "100", "", ""],
        ["", "", "AAA1002BEV", "甲车", "纯电动轿车", "600", "1900", "450", "90", "", ""],
        ["", "乙汽车有限公司", "BBB1001BEV", "乙车", "纯电动轿车", "500", "1800", "400", "80", "", ""],
    ]
    source = tmp_path / "purchase.txt"
    source.write_text(chr(7).join(header + sum(records, [])), encoding="utf-8")
    parsed = parser["parse_txt"](source)["sections"]["纯电动汽车"]["records"]
    assert [row["车辆型号"] for row in parsed] == ["AAA1001BEV", "AAA1002BEV", "BBB1001BEV"]
    assert parsed[1]["汽车生产企业名称"] == "甲汽车有限公司"
    assert parsed[1]["动力蓄电池组总能量_kWh"] == "90"
