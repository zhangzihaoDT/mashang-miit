#!/usr/bin/env python3
"""Match MIIT pilot vehicle-energy pairs to local TP&MIX-ways model_monthly."""

import argparse
import csv
import hashlib
import json
import re
import unicodedata
from collections import Counter
from datetime import datetime
from pathlib import Path

import pandas as pd
import yaml

from miit_paths import MIIT_ROOT, REPORTS_DIR, VEHICLE_PARAMETERS_DIR, write_atomic

DEFAULT_SERVICE_ROOT = MIIT_ROOT.parents[1] / "mashang-service"
RULES_PATH = MIIT_ROOT / "workflow" / "miit_tipmix_matching.yaml"
DEFAULT_MiiT = VEHICLE_PARAMETERS_DIR / "pilot_parameters.csv"
DEFAULT_TIPMIX = DEFAULT_SERVICE_ROOT / "dataset" / "TP&MIX-ways" / "parquet" / "model_monthly.parquet"
DEFAULT_DATA_DIR = MIIT_ROOT / "data" / "cross_source_matches" / "miit_tipmix"
DEFAULT_REPORT_DIR = REPORTS_DIR / "miit_tipmix_match"


def normalize(value: str) -> str:
    value = unicodedata.normalize("NFKC", str(value)).casefold()
    return re.sub(r"[\s·•\-—_（）()【】\[\]]+", "", value)


def load_rules(path: Path) -> dict:
    rules = yaml.safe_load(path.read_text(encoding="utf-8"))
    if rules.get("version") != 1:
        raise ValueError("Unsupported MIIT × TIPMIX rule version")
    return rules


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def split_vehicle_name(name: str, brand: str) -> str:
    if name.startswith(brand):
        return name[len(brand):].strip()
    return name.strip()


def match(miit_path: Path, tipmix_path: Path, rules: dict) -> tuple[list[dict], dict]:
    miit = pd.read_csv(miit_path, dtype=str).fillna("")
    miit_fields = ["vehicle_id", "vehicle_name", "brand", "energy_type"]
    required_miit = set(miit_fields)
    if not required_miit.issubset(miit.columns):
        raise ValueError(f"MIIT file missing fields: {sorted(required_miit - set(miit.columns))}")

    tipmix_keys = ["brand", "model", "sub_model", "fuel_type"]
    tipmix_frame = pd.read_parquet(tipmix_path, columns=[*tipmix_keys, "date_month", "sales"])
    tipmix_frame[tipmix_keys] = tipmix_frame[tipmix_keys].astype(str)
    months = pd.to_datetime(tipmix_frame["date_month"]).dt.to_period("M")
    latest_month = months.max()
    cumulative_sales = tipmix_frame.groupby(tipmix_keys)["sales"].sum(min_count=1).to_dict()
    latest_sales = (tipmix_frame.loc[months.eq(latest_month)]
                    .groupby(tipmix_keys)["sales"].sum(min_count=1).to_dict())
    tipmix = tipmix_frame[tipmix_keys].drop_duplicates().to_dict("records")

    def sum_sales(totals, keys):
        values = [totals.get(key) for key in keys]
        observed = [value for value in values if pd.notna(value)]
        return sum(observed) if observed else None

    required_map = {fuel for entry in rules["energy_type_mapping"].values()
                    for fuel in entry.get("tipmix_fuel_type", [])}
    available_fuels = {row["fuel_type"] for row in tipmix}
    missing_fuels = required_map - available_fuels
    if missing_fuels:
        raise ValueError(f"Mapped TIPMIX fuel_type values absent from data: {sorted(missing_fuels)}")

    pairs = miit[miit_fields].drop_duplicates(["vehicle_id", "energy_type"])
    aliases = rules.get("brand_aliases", {})
    results = []
    for row in pairs.to_dict("records"):
        brand = row["brand"]
        model_name = split_vehicle_name(row["vehicle_name"], brand)
        data_brand = aliases.get(brand, brand)
        energy_rule = rules["energy_type_mapping"].get(row["energy_type"],
                                                       {"tipmix_fuel_type": [], "status": "unmapped"})
        expected_fuels = set(energy_rule.get("tipmix_fuel_type", []))
        subset = [r for r in tipmix if normalize(r["brand"]) == normalize(data_brand)
                  and r["fuel_type"] in expected_fuels]
        target = normalize(model_name)

        def fields_match(r):
            return any(normalize(r[field]) == target for field in rules["matching"]["exact_fields"])

        def approximate_match(r):
            return any(normalize(r[field]) == target
                       or normalize(r[field]).startswith(target)
                       or target.startswith(normalize(r[field]))
                       for field in rules["matching"]["approximate_fields"])

        exact = [r for r in subset if fields_match(r)]
        approximate = [r for r in subset if approximate_match(r)]

        def candidate_text(rows):
            return sorted({f'{r["model"]} / {r["sub_model"]} / {r["fuel_type"]}' for r in rows})

        status = "exact" if exact else "review" if approximate else "unmatched"
        exact_keys = {tuple(candidate[field] for field in tipmix_keys) for candidate in exact}
        results.append({
            "vehicle_id": row["vehicle_id"], "vehicle_name": row["vehicle_name"],
            "miit_brand": brand, "miit_model_name": model_name,
            "miit_energy_type": row["energy_type"],
            "tipmix_expected_fuel_type": "|".join(sorted(expected_fuels)),
            "energy_mapping_status": energy_rule.get("status", "unmapped"),
            "match_status": status,
            "tipmix_cumulative_sales": sum_sales(cumulative_sales, exact_keys),
            "tipmix_latest_month_sales": sum_sales(latest_sales, exact_keys),
            "tipmix_sales_through_month": str(latest_month) if exact else "",
            "exact_candidates": json.dumps(candidate_text(exact), ensure_ascii=False),
            "review_candidates": json.dumps(candidate_text(approximate), ensure_ascii=False),
        })

    summary = {
        "rule_version": rules["version"], "miit_source": str(miit_path),
        "tipmix_source": str(tipmix_path), "tipmix_brand_model_fuel_rows": len(tipmix),
        "source_sha256": {"miit": sha256_file(miit_path), "tipmix": sha256_file(tipmix_path)},
        "tipmix_latest_month": str(latest_month),
        "count_unit": "unique vehicle_id + energy_type",
        "total_pairs": len(results),
        "exact_pairs": sum(r["match_status"] == "exact" for r in results),
        "review_pairs": sum(r["match_status"] == "review" for r in results),
        "unmatched_pairs": sum(r["match_status"] == "unmatched" for r in results),
        "match_status_counts": dict(Counter(r["match_status"] for r in results)),
        "energy_mapping": rules["energy_type_mapping"],
        "tipmix_fuel_types_observed": sorted({r["fuel_type"] for r in tipmix}),
    }
    return results, summary


def render_markdown(summary: dict, rows: list[dict]) -> str:
    lines = [
        "# MIIT × TIPMIX 车型与动力形式匹配",
        "",
        f"生成时间：{summary['generated_at']}",
        "",
        f"- 统计单位：{summary['count_unit']}；总计 {summary['total_pairs']} 个组合。",
        f"- 精确匹配：{summary['exact_pairs']}；待复核：{summary['review_pairs']}；未匹配：{summary['unmatched_pairs']}。",
        "- 精确匹配要求品牌别名归一后相同、动力形式按映射一致，且 MIIT 车型名与 TIPMIX model 或 sub_model 完全匹配。",
        "- 待复核只表示车型名称有前缀/包含关系；不会自动视为已匹配。",
        "- 增程映射为 TIPMIX `增程型电动`；不映射到 `插电式混合动力`。",
        "",
        "## 匹配明细",
        "",
        "| 状态 | MIIT 车型 | MIIT 动力 | TIPMIX 燃料 | TIPMIX 候选 |",
        "|---|---|---|---|---|",
    ]
    labels = {"exact": "精确", "review": "待复核", "unmatched": "未匹配"}
    for row in rows:
        candidates = row["exact_candidates"] if row["match_status"] == "exact" else row["review_candidates"]
        parsed = json.loads(candidates)
        text = "；".join(parsed) if parsed else "—"
        cells = [labels[row["match_status"]], row["vehicle_name"], row["miit_energy_type"],
                 row["tipmix_expected_fuel_type"] or "无映射", text]
        lines.append("| " + " | ".join(c.replace("|", "\\|") for c in cells) + " |")
    lines.extend(["", "## 动力形式映射", "", "| MIIT energy_type | TIPMIX fuel_type | 规则 |", "|---|---|---|"])
    for energy, rule in summary["energy_mapping"].items():
        fuels = "、".join(rule.get("tipmix_fuel_type", [])) or "—"
        lines.append(f"| {energy} | {fuels} | {rule.get('status', '')} |")
    lines.append("")
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--miit", type=Path, default=DEFAULT_MiiT)
    parser.add_argument("--tipmix", type=Path, default=DEFAULT_TIPMIX)
    parser.add_argument("--rules", type=Path, default=RULES_PATH)
    parser.add_argument("--data-dir", type=Path, default=DEFAULT_DATA_DIR,
                        help="MIIT data/ 下的中间表目录")
    parser.add_argument("--report-dir", type=Path, default=DEFAULT_REPORT_DIR,
                        help="人工浏览报告目录")
    args = parser.parse_args()
    for path in (args.miit, args.tipmix, args.rules):
        if not path.is_file():
            raise FileNotFoundError(path)
    rules = load_rules(args.rules)
    rows, summary = match(args.miit, args.tipmix, rules)
    summary["generated_at"] = datetime.now().astimezone().isoformat(timespec="seconds")
    args.data_dir.mkdir(parents=True, exist_ok=True)
    args.report_dir.mkdir(parents=True, exist_ok=True)
    fields = list(rows[0]) if rows else []
    from io import StringIO
    buffer = StringIO(newline="")
    writer = csv.DictWriter(buffer, fieldnames=fields)
    writer.writeheader()
    writer.writerows(rows)
    write_atomic(args.data_dir / "vehicle_energy_match.csv", buffer.getvalue())
    write_atomic(args.data_dir / "manifest.json",
                 json.dumps(summary, ensure_ascii=False, indent=2) + "\n")
    write_atomic(args.report_dir / "miit_tipmix_match_summary.json",
                 json.dumps(summary, ensure_ascii=False, indent=2) + "\n")
    write_atomic(args.report_dir / "miit_tipmix_match.md", render_markdown(summary, rows))
    print(json.dumps({k: summary[k] for k in (
        "total_pairs", "exact_pairs", "review_pairs", "unmatched_pairs")},
        ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
