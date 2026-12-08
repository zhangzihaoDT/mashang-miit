"""Build the cross-batch vehicle index without changing the two canonical tables."""
import argparse
import csv
import io
import json
import re
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path

from miit_paths import (
    EIDC_DIR, MIIT_FORMAL_DIR, MIIT_ROOT, NAME_MAP_PATH, VEHICLE_PARAMETERS_DIR,
    VEHICLE_TAX_DIR, WORKFLOW_DIR, load_batches, vehicle_record_id, write_atomic,
)

REGISTRY = WORKFLOW_DIR / "vehicle_registry.json"


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def norm(text):
    return "".join(unicodedata.normalize("NFKC", text).casefold().split())


def name_key(brand, name):
    return norm(brand), norm(name).removeprefix(norm(brand))


def unique(rows, key):
    result = {}
    for row in rows:
        value = row[key]
        if not value or value in result:
            raise ValueError(f"Missing or duplicate {key}: {value}")
        result[value] = row
    return result


class Registry:
    def __init__(self, config):
        if config["version"] != 1:
            raise ValueError("Unsupported vehicle registry version")
        self.brands = config["brand_aliases"]
        self.vehicles = unique(config["vehicles"], "vehicle_id")
        self.names, self.records = {}, {}
        for vid, item in self.vehicles.items():
            if not re.fullmatch(r"V\d{5,}", vid) or not norm(item["brand"]):
                raise ValueError(f"Invalid vehicle: {vid}")
            for name in [item["name"], *item["aliases"]]:
                key = name_key(item["brand"], name)
                if not key[1] or self.names.setdefault(key, vid) != vid:
                    raise ValueError(f"Invalid or ambiguous alias: {key}")
            for record in item["records"]:
                if record in self.records or not re.fullmatch(r"\d+:[A-Z0-9]+", record):
                    raise ValueError(f"Invalid or duplicate binding: {record}")
                self.records[record] = vid
        self.families = unique(config.get("families", []), "vehicle_family_id")
        self.family_by_vehicle = {}
        for family_id, family in self.families.items():
            if not re.fullmatch(r"VF\d{5,}", family_id) or not family["name"].strip() or not family["vehicle_ids"]:
                raise ValueError(f"Invalid family: {family_id}")
            for vid in family["vehicle_ids"]:
                if vid not in self.vehicles or vid in self.family_by_vehicle:
                    raise ValueError(f"Invalid or duplicate family member: {vid}")
                self.family_by_vehicle[vid] = family_id
            if len({self.vehicles[vid]["brand"] for vid in family["vehicle_ids"]}) != 1:
                raise ValueError(f"Multiple brands in family: {family_id}")
        self.decisions = unique(config["decisions"], "record")
        for record, decision in self.decisions.items():
            if (record not in self.records or not decision["source"] or not decision["note"]
                    or decision["status"] not in {"verified", "provisional"}):
                raise ValueError(f"Invalid decision: {record}")

    def display(self, vid):
        item = self.vehicles[vid]
        return f'{item["brand"]} {item["name"]}'


def catalog_index(batch, source):
    """Keep *all* names, including multi-name cells and conflicting documents."""
    root = EIDC_DIR if source == "eidc" else MIIT_FORMAL_DIR
    manifest = root / f"batch_{batch}" / "import_manifest.json"
    meta = read(manifest) if manifest.exists() else {}
    cfg = load_batches().get(batch, {}) if source != "eidc" else {}
    index = defaultdict(list)
    for field, kind in (("vehicle_tax_batch", "车船税"), ("purchase_tax_batch", "购置税")):
        for num in re.split("[,，]", str(meta.get(field) or cfg.get(field) or "")):
            if not num.strip():
                continue
            path = VEHICLE_TAX_DIR / f"车型清单_第{num.strip()}批{kind}.json"
            if not path.exists():
                continue
            for section in read(path)["sections"].values():
                for item in section["records"]:
                    code = item.get("产品型号") or item.get("车辆型号")
                    company = item.get("企业名称") or item.get("汽车生产企业名称") or ""
                    for name in re.split("[,，;；、]", item.get("通用名称") or ""):
                        if code and name.strip() and not name.endswith(("乘用车", "轿车", "货车")):
                            index[code].append((name.strip(), company, str(path.relative_to(MIIT_ROOT))))
    return index


def resolve(m, p, registry, index, supplements):
    rid, code, batch = m["vehicle_record_id"], m["model_code"], m["batch_no"]
    brand = registry.brands.get(m["brand"], m["brand"])
    company = m["manufacturer"]
    full = bool(p["source_detail"])
    if rid != vehicle_record_id(batch, code) or not (batch.isdigit() and re.fullmatch("[A-Z0-9]+", code)):
        raise ValueError(f"Invalid record identity: {rid}")
    if m["stage"] not in {"proposed", "confirmed"} or m["observation_id"] != f'{rid}:{m["stage"]}':
        raise ValueError(f"Invalid observation: {rid}")
    for key in ("batch_no", "model_code", "brand", "stage", "observation_id", "source", "common_name"):
        if m[key] != p[key]:
            raise ValueError(f"{rid}: master/parameter mismatch in {key}")

    # A formal product-list prefix is batch-scoped. Never turn its tax hits into models.
    keys = [code] if full else sorted(k for k in index if k.startswith(code))
    hits = {(k, name, path) for k in keys for name, maker, path in index.get(k, [])
            if not maker or norm(maker) == norm(company)}
    names = sorted({name for _, name, _ in hits})
    keys_found = {name_key(brand, n) for n in names}
    candidates = sorted({registry.names[k] for k in keys_found if k in registry.names})
    # Multiple explicitly registered aliases of one vehicle are compatible.
    distinct = len(candidates) + len(keys_found - registry.names.keys())
    evidence = sorted({path for _, _, path in hits})
    pinned = registry.records.get(rid, "")
    decision = registry.decisions.get(rid)
    if pinned and registry.vehicles[pinned]["brand"] != brand:
        raise ValueError(f"{rid}: registered brand mismatch")
    shared = str(m["multi_brand_flag"]) == "1" or int(m["multi_enterprise_count"]) > 1
    vid, state, reason, note = "", "unresolved", "", ""
    if shared or not (brand and company):
        reason = "shared_or_missing_owner"
    elif decision and (full or decision.get("scope") == "formal_only"):
        vid, state, note = pinned, decision["status"], decision["note"]
        evidence.append(decision["source"])
        if not (MIIT_ROOT / decision["source"]).is_file():
            state, reason = "provisional", "missing_evidence"
        elif full and keys_found and pinned not in candidates:
            state, reason = "conflict", "decision_catalog_conflict"
        elif state == "provisional":
            reason = "version_pending"
    elif not full:
        if m["stage"] == "proposed":
            reason = "missing_detail"
        elif distinct > 1:
            reason = "multiple_names"
        elif names and candidates:
            state, reason = "candidate", "prefix_only"
        else:
            reason = "unregistered_name" if names else "no_full_code"
    elif names:
        if distinct != 1:
            state, reason = "conflict", "multiple_names"
        elif not candidates:
            reason = "new_vehicle"
        else:
            vid, state = candidates[0], "verified"
    elif code in supplements and supplements[code]["name"] == m["common_name"]:
        item = supplements[code]
        vid = registry.names.get(name_key(brand, item["name"]), "")
        state = "provisional" if vid else "unresolved"
        reason = "name_map_only" if vid else "new_vehicle"
        note = item.get("note", "")
        evidence.append("workflow/model_name_map.json")
    else:
        reason = "no_name_evidence"
    if pinned and full and not shared and not decision and vid != pinned:
        vid, state, reason = "", "conflict", "binding_evidence_changed"
    if state == "conflict":
        vid = ""
    if vid and m["common_name"] and registry.names.get(name_key(brand, m["common_name"])) != vid:
        note = (note + " 原表名称与选定名称不同，保留原值。").strip()
    # Use the complete legal manufacturer and code, independent of name, stage and batch.
    model = f"M:{norm(company)}:{code}" if full and company and not shared else ""
    return {
        "vehicle_id": vid, "vehicle_name": registry.display(vid) if vid else "",
        "model_id": model, "base_id": f"B:{rid}" if not full and m["stage"] == "confirmed" else "",
        "vehicle_record_id": rid, "batch_no": batch, "model_code": code,
        "code_scope": "full" if full else ("formal_only" if m["stage"] == "confirmed" else "missing_detail"),
        "identity_status": state,
        "review_reason": reason, "brand": m["brand"], "manufacturer": company,
        "common_name": m["common_name"], "product_name": m["product_name"],
        "stage": m["stage"], "observation_id": m["observation_id"], "source": m["source"],
        "source_detail": p["source_detail"], "detail_url": m["detail_url"],
        "catalog_names": " | ".join(names), "candidate_vehicle_ids": " | ".join(candidates),
        "candidate_vehicle_names": " | ".join(map(registry.display, candidates)),
        "catalog_codes": " | ".join(sorted({k for k, _, _ in hits})),
        "catalog_matches": [dict(code=k, name=n, source=path,
                                 vehicle_id=registry.names.get(name_key(brand, n), ""))
                            for k, n, path in sorted(hits)],
        "evidence": " | ".join(evidence), "note": note,
    }


def build(master, parameters, registry, supplements, catalogs=catalog_index):
    records = unique(master, "vehicle_record_id")
    params = unique(parameters, "vehicle_record_id")
    if not records or records.keys() != params.keys():
        raise ValueError("Empty dataset or unmatched master/parameter keys")
    indexes, rows = {}, []
    models = defaultdict(list)
    for rid, m in sorted(records.items()):
        key = (m["batch_no"], m["source"])
        if key not in indexes:
            indexes[key] = catalogs(*key)
        row = resolve(m, params[rid], registry, indexes[key], supplements)
        rows.append(row)
        if row["model_id"]:
            models[row["model_id"]].append(row)
    for group in models.values():
        assigned = {r["vehicle_id"] for r in group if r["vehicle_id"]}
        if len(assigned) > 1:
            for row in group:
                row.update(vehicle_id="", vehicle_name="", identity_status="conflict",
                           review_reason="cross_batch_conflict")
        elif len(assigned) == 1:
            prior = next(r for r in group if r["vehicle_id"])
            for row in group:
                if (row["review_reason"] == "no_name_evidence" and not row["common_name"]
                        and row["brand"] == prior["brand"]):
                    row.update(vehicle_id=prior["vehicle_id"], vehicle_name=prior["vehicle_name"],
                               identity_status="provisional", review_reason="same_model_only",
                               evidence=prior["vehicle_record_id"])
    for row in rows:
        family_id = registry.family_by_vehicle.get(row["vehicle_id"], "")
        row["vehicle_family_id"] = family_id
        row["vehicle_family_name"] = registry.families[family_id]["name"] if family_id else ""
        if row["vehicle_id"] and not family_id and not row["review_reason"]:
            row["review_reason"] = "family_pending"
    return rows


def summarize_families(rows):
    groups = defaultdict(list)
    for row in rows:
        if row["vehicle_family_id"]:
            groups[row["vehicle_family_id"]].append(row)
    result = []
    for family_id, group in sorted(groups.items()):
        batches = sorted({row["batch_no"] for row in group}, key=int)
        vehicles = {row["vehicle_id"]: row["vehicle_name"] for row in group}
        vehicle_ids = sorted(vehicles)
        models = {row["model_id"] for row in group if row["model_id"]}
        codes = sorted({row["model_code"] for row in group if row["model_id"]})
        result.append(dict(
            vehicle_family_id=family_id, vehicle_family_name=group[0]["vehicle_family_name"],
            vehicle_count=len(vehicles), vehicle_ids="、".join(vehicle_ids), model_count=len(models),
            batch_count=len(batches), batches="、".join(batches), record_count=len(group),
            vehicle_names="、".join(vehicles[vid] for vid in vehicle_ids),
            model_codes="、".join(codes),
            provisional_count=sum(row["identity_status"] == "provisional" for row in group),
        ))
    return result


def summarize(rows):
    groups = defaultdict(list)
    for row in rows:
        if row["vehicle_id"]:
            groups[row["vehicle_id"]].append(row)
    result = []
    for vid, group in sorted(groups.items()):
        batches = sorted({r["batch_no"] for r in group}, key=int)
        models = {r["model_id"] for r in group if r["model_id"]}
        codes = sorted({r["model_code"] for r in group if r["model_id"]})
        result.append(dict(vehicle_id=vid, vehicle_name=group[0]["vehicle_name"],
                           vehicle_family_id=group[0]["vehicle_family_id"],
                           vehicle_family_name=group[0]["vehicle_family_name"],
                           model_count=len(models), batch_count=len(batches),
                           batches="、".join(batches), model_codes="、".join(codes),
                           record_count=len(group),
                           verified_count=sum(r["identity_status"] == "verified" for r in group),
                           provisional_count=sum(r["identity_status"] == "provisional" for r in group)))
    return result


def stats(rows):
    return dict(records=len(rows), vehicles=len(summarize(rows)),
                vehicle_families=len({r["vehicle_family_id"] for r in rows if r["vehicle_family_id"]}),
                family_assigned_models=len({r["model_id"] for r in rows if r["vehicle_family_id"] and r["model_id"]}),
                verified_vehicles=len({r["vehicle_id"] for r in rows if r["identity_status"] == "verified"}),
                models=len({r["model_id"] for r in rows if r["model_id"]}),
                formal_only=sum(r["code_scope"] == "formal_only" for r in rows),
                stages=dict(Counter(r["stage"] for r in rows)),
                identity_status=dict(Counter(r["identity_status"] for r in rows)),
                review=dict(Counter(r["review_reason"] for r in rows if r["review_reason"])))


def csv_text(rows, fields):
    buffer = io.StringIO(newline="")
    writer = csv.DictWriter(buffer, fieldnames=fields)
    writer.writeheader()
    for row in rows:
        writer.writerow({k: json.dumps(v, ensure_ascii=False) if isinstance(v, list) else v
                         for k, v in row.items()})
    return buffer.getvalue()


def publish(directory, master, parameters):
    registry = Registry(read(REGISTRY))
    rows = build(master, parameters, registry, read(NAME_MAP_PATH)["models"])
    pilot = [r for r in rows if 409 <= int(r["batch_no"]) <= 414 and r["source_detail"]]
    params = unique(parameters, "vehicle_record_id")
    joined = [{**r, **params[r["vehicle_record_id"]]} for r in pilot]
    review = [r for r in rows if r["review_reason"]]
    candidates = [r for r in rows if r["identity_status"] == "candidate"]
    summary = {"version": 1, "all": stats(rows), "pilot": stats(pilot),
               "by_batch": {b: stats([r for r in rows if r["batch_no"] == b])
                            for b in sorted({r["batch_no"] for r in rows})}}
    tables = {"vehicle_identity": rows, "vehicle_catalog": summarize(rows)}
    files = {"identity_summary.json": summary, **{f"{k}.json": v for k, v in tables.items()}}
    output = {k: json.dumps(v, ensure_ascii=False, indent=2) + "\n" for k, v in files.items()}
    output["vehicle_identity.csv"] = csv_text(rows, rows[0])
    output["identity_review.csv"] = csv_text(review, rows[0])
    output["formal_candidates.csv"] = csv_text(candidates, rows[0])
    output["pilot_parameters.csv"] = csv_text(joined, dict.fromkeys(
        k for r in [rows[0], *(params[r["vehicle_record_id"]] for r in rows)] for k in r))
    family_fields = ("vehicle_family_id", "vehicle_family_name", "vehicle_count", "vehicle_ids",
                     "model_count", "batch_count", "batches", "record_count",
                     "vehicle_names", "model_codes", "provisional_count")
    output["pilot_families.csv"] = csv_text(summarize_families(pilot), family_fields)
    fields = ("vehicle_id", "vehicle_name", "vehicle_family_id", "vehicle_family_name", "model_count", "batch_count", "batches",
              "model_codes", "record_count", "verified_count", "provisional_count")
    output["vehicle_catalog.csv"] = csv_text(tables["vehicle_catalog"], fields)
    output["pilot_catalog.csv"] = csv_text(summarize(pilot), fields)
    for name, text in output.items():
        write_atomic(directory / name, text)
    return summary


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--directory", type=Path, default=VEHICLE_PARAMETERS_DIR)
    directory = cli.parse_args().directory
    result = publish(directory, read(directory / "product_master.json"),
                     read(directory / "vehicle_parameter.json"))
    print(json.dumps({k: result[k] for k in ("pilot", "all")}, ensure_ascii=False, indent=2))
