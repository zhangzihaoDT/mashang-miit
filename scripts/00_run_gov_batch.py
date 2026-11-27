#!/usr/bin/env python3
"""Run the proposed MIIT pipeline from an official public notice URL."""

import argparse
import ast
import csv
import fcntl
import hashlib
import json
import re
import subprocess
import sys
import tempfile
from datetime import datetime
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import parse_qs, urljoin, urlsplit
from zipfile import BadZipFile
from zoneinfo import ZoneInfo

import requests
import yaml

import miit_gov_search as gov
from eidc_source import _to_arabic
from miit_paths import (
    BATCHES_PATH,
    RUNS_DIR,
    SCRIPTS_DIR,
    VEHICLE_PARAMETERS_DIR,
    VEHICLE_TAX_DIR,
    WIDE_TABLES_DIR,
    batch_reports_dir,
    ensure_dir,
    gov_batch_dir,
    load_batches,
    write_atomic,
)


class Page(HTMLParser):
    """Read links, frames and unit configuration from an official page."""

    def __init__(self, html):
        super().__init__()
        self.links = []
        self.frames = []
        self.units = []
        self.meta = {}
        self.text = []
        self.anchor = None
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "a" and attrs.get("href"):
            self.anchor = (attrs["href"], [])
        elif tag == "iframe" and attrs.get("src"):
            self.frames.append(attrs["src"])
        elif tag == "script" and attrs.get("querydata"):
            self.units.append(attrs["querydata"])
        elif tag == "meta" and attrs.get("name"):
            self.meta[attrs["name"].lower()] = attrs.get("content", "")

    def handle_endtag(self, tag):
        if tag == "a" and self.anchor:
            href, parts = self.anchor
            self.links.append((href, "".join(parts)))
            self.anchor = None

    def handle_data(self, data):
        self.text.append(data)
        if self.anchor:
            self.anchor[1].append(data)


def official_url(base: str, link: str) -> str:
    url = urljoin(base, link)
    location = urlsplit(url)
    if location.scheme != "https" or location.netloc not in {"www.miit.gov.cn", "wap.miit.gov.cn", "miit.gov.cn"}:
        raise ValueError(f"链接不在工信部官网：{url}")
    return url


def parse_notice(html: str, url: str) -> dict:
    page = Page(html)
    title = page.meta.get("articletitle", "")
    batch = re.search(r"产品公告.{0,8}第\s*(\d+)\s*批", title)
    date = re.search(r"\d{4}-\d{2}-\d{2}", page.meta.get("pubdate", ""))
    if not batch or not date or "拟发布" not in title or "公示" not in title:
        raise ValueError("未识别出车辆拟发布公示的批次和发布时间")
    tax_name = re.search(r"车船税[^（(]*[（(]第([一二三四五六七八九十零\d]+)批", title)
    attachments = {}
    for href, label in page.links:
        label = "".join(label.split())
        if ("新准入车辆生产企业" in label and "变更" in label):
            key = "enterprises"
        elif "车辆新产品公示清单" in label:
            key = "new-products"
        elif "车辆变更扩展产品公示清单" in label:
            key = "extensions"
        elif "车船税" in label and urlsplit(href).path.lower().endswith((".doc", ".docx")):
            key = "tax"
        else:
            continue
        attachments[key] = official_url(url, href)
    if "new-products" not in attachments:
        raise ValueError("公示正文中未找到车辆新产品清单")
    body = re.sub(r"\s+", "", "".join(page.text))

    def count(pattern):
        match = re.search(pattern, body)
        return int(re.sub(r"[,，]", "", match[1])) if match else None

    new_count = count(r"申报的新产品共计([\d,，]+)个")
    extension_count = count(r"变更扩展产品共计([\d,，]+)个")
    rectification = None
    correction = re.search(r"[^。！？]*申请整改", body)
    if correction:
        counts = re.findall(r"([\d,，]+)个(?:汽车|摩托车|三轮汽车)产品", correction[0])
        rectification = sum(int(re.sub(r"[,，]", "", value)) for value in counts) or None
    return {
        "batch": batch[1],
        "notice_date": date[0],
        "notice_url": url,
        "attachments": attachments,
        "new_count": new_count,
        "extension_count": extension_count,
        "rectification_count": rectification,
        "tax_label": f"第{tax_name[1]}批" if tax_name else "",
        "vehicle_tax_batch": int(_to_arabic(tax_name[1])) if tax_name else None,
    }


def load_page(session, url, referer, path):
    if path.exists():
        return Page(path.read_text(encoding="utf-8"))
    html = gov.get_official(session, url, referer).text
    page = Page(html)
    if not (page.frames or page.units):
        raise ValueError(f"工信部附件页面无清单或分页入口：{url}")
    write_atomic(path, html)
    return page


def read_unit(page: Page) -> dict:
    for raw in page.units:
        try:
            config = ast.literal_eval(raw)
        except (ValueError, SyntaxError):
            continue
        if not isinstance(config, dict):
            continue
        if config.get("tagId") == "信息列表" and config.get("pageId"):
            return {key: config.get(key, value) for key, value in gov.unit_params(config["pageId"]).items()}
    raise ValueError("工信部附件没有可用的信息列表组件")


def archive_product_list(session, notice, directory, name):
    url = notice["attachments"][name]
    wrapper = load_page(session, url, notice["notice_url"], directory / f"{name}.html")
    if len(wrapper.frames) != 1:
        raise ValueError(f"工信部 {name} 附件的清单入口数量异常")
    index_url = official_url(url, wrapper.frames[0])
    index = load_page(session, index_url, url, directory / f"{name}-index.html")
    unit = read_unit(index)
    count = notice["new_count"] if name == "new-products" else notice["extension_count"]
    expected = {count} if count is not None else None
    if name == "extensions" and expected is not None and notice["rectification_count"] is not None:
        expected.add(count + notice["rectification_count"])
    rows = gov.fetch_pages(
        session, index_url, unit, gov.product_query(notice["batch"]), gov.parse_product_rows,
        cache=directory / f"{name}-pages", expected=expected,
    )
    for row in rows:
        official_url(index_url, row["detail_url"])
    write_json(directory / f"{name}-list.json", {
        "batch": notice["batch"], "stage": "proposed", "source_url": index_url,
        "notice_count": count, "list_count": len(rows), "rows": rows,
    })
    return rows, index_url, unit


def parse_enterprise_rows(html):
    def text(cell):
        page = Page(cell)
        return " ".join("".join(page.text).split())

    table = re.search(r"<table\b[^>]*>(.*?)</table>", html, re.S)
    if not table:
        return []
    headers = [text(cell) for cell in re.findall(r"<th\b[^>]*>(.*?)</th>", table[1], re.S)]
    rows = []
    for tr in re.findall(r"<tr\b[^>]*>(.*?)</tr>", table[1], re.S):
        cells = re.findall(r"<td\b[^>]*>(.*?)</td>", tr, re.S)
        if cells:
            row = dict(zip(headers, map(text, cells), strict=True))
            if "企业名称" not in row:
                raise ValueError("企业清单表头缺少企业名称")
            link = re.search(r'href="(/datainfo/[^"]+)"', tr)
            if link:
                row["detail_url"] = official_url(gov.GOV_BASE, link[1])
            rows.append(row)
    return rows


def archive_enterprises(session, notice, directory):
    url = notice["attachments"]["enterprises"]
    wrapper = load_page(session, url, notice["notice_url"], directory / "enterprises.html")
    groups = []
    for frame in wrapper.frames:
        frame_url = official_url(url, frame)
        parsed = urlsplit(frame_url)
        query = parse_qs(parsed.query)
        if not {"cpggpc", "scqylx"} <= query.keys():
            continue
        if query["cpggpc"] != [notice["batch"]]:
            raise ValueError("企业清单链接批次与公示不符")
        kind = query["scqylx"][0]
        section = Path(parsed.path).parent.name
        index_url = frame_url.split("?", 1)[0]
        index = load_page(session, index_url, url, directory / f"enterprises-{section}.html")
        search = {"title": "", "zcdz": "", "scdz": "", "bz": "",
                  "pc": notice["batch"], "scqylx2": kind}
        rows = gov.fetch_pages(
            session, index_url, read_unit(index), search, parse_enterprise_rows,
            cache=directory / "enterprises-pages" / section / kind,
        )
        groups.append({"section": index.meta.get("columnname", "") or section,
                       "enterprise_type": kind, "count": len(rows), "rows": rows})
    if not groups:
        raise ValueError("企业清单附件没有可识别的分组")
    write_json(directory / "enterprises-list.json", {
        "batch": notice["batch"], "stage": "proposed", "groups": groups,
    })
    return sum(group["count"] for group in groups)


def write_json(path, value):
    write_atomic(path, json.dumps(value, ensure_ascii=False, indent=2) + "\n")


def run_script(name, *args):
    subprocess.run([sys.executable, str(SCRIPTS_DIR / name), *args], check=True)


def register_batch(notice, index_url, unit, tax_file):
    batch = notice["batch"]
    index = Path(urlsplit(index_url).path).parent.name
    source = {"notice_date": notice["notice_date"], "notice_url": notice["notice_url"],
              "page_id": unit["pageId"], "index": index}
    if tax_file:
        source.update(vehicle_tax_batch=notice["vehicle_tax_batch"], tax_file=tax_file.name)
    existing = load_batches().get(batch)
    if existing:
        for key, value in source.items():
            if key in existing and str(existing[key]) != str(value):
                raise ValueError(f"第 {batch} 批配置的 {key} 与本次公示不符")
        if tax_file and "tax_file" not in existing:
            raise ValueError(f"第 {batch} 批已登记但缺少车船税配置，请核对 workflow/batches.yaml")
        return
    entry = {int(batch): {**source,
                         "archive_date": datetime.now(ZoneInfo("Asia/Shanghai")).date().isoformat(),
                         "scan_file": f"scan_batch_{batch}.md"}}
    previous = BATCHES_PATH.read_text(encoding="utf-8")
    write_atomic(BATCHES_PATH, previous.rstrip() + "\n\n" + yaml.safe_dump(entry, allow_unicode=True, sort_keys=False))
    load_batches.cache_clear()


def prepare(session, notice_url, expected_batch=None):
    notice_url = official_url(gov.GOV_BASE, notice_url)
    html = gov.get_official(session, notice_url, gov.GOV_BASE).text
    notice = parse_notice(html, notice_url)
    batch = notice["batch"]
    if expected_batch is not None and batch != expected_batch:
        raise ValueError(f"公示为第 {batch} 批，与参数 {expected_batch} 不符")
    directory = ensure_dir(gov_batch_dir(batch))
    notice_path = directory / "notice.html"
    if not notice_path.exists():
        write_atomic(notice_path, html)
    elif notice_path.read_text(encoding="utf-8") != html:
        name = hashlib.sha256(html.encode()).hexdigest()[:12]
        if not (directory / f"notice-{name}.html").exists():
            write_atomic(directory / f"notice-{name}.html", html)
    rows, index_url, unit = archive_product_list(session, notice, directory, "new-products")
    scan = gov.watchlist_scan(batch, rows)
    manifest = {**notice, "stage": "proposed", "new_products": len(rows),
                "watchlist_models": len({r["cpxh"] for b in scan["brands"] for r in b["all_rows"]})}
    if "extensions" in notice["attachments"]:
        extensions, _, _ = archive_product_list(session, notice, directory, "extensions")
        manifest["extensions"] = len(extensions)
    if "enterprises" in notice["attachments"]:
        manifest["enterprise_entries"] = archive_enterprises(session, notice, directory)

    tax_file = None
    tax_batch = notice["vehicle_tax_batch"]
    if tax_batch:
        tax_url = notice["attachments"].get("tax")
        if not tax_url:
            write_json(directory / "manifest.json", {**manifest, "status": "tax_pending"})
            raise ValueError(f"第 {tax_batch} 批车船税附件尚缺链接；已保留清单，下次可续跑")
        tax_file = VEHICLE_TAX_DIR / f"车型清单_第{tax_batch}批车船税.json"
        doc = tax_file.with_suffix(Path(urlsplit(tax_url).path).suffix.lower())
        if not doc.exists():
            try:
                raw = gov.get_official(session, tax_url, notice_url).content
            except requests.HTTPError as exc:
                if exc.response.status_code == 404:
                    write_json(directory / "manifest.json", {**manifest, "status": "tax_pending"})
                raise
            if not raw.startswith(b"PK\x03\x04" if doc.suffix == ".docx" else bytes.fromhex("D0CF11E0A1B11AE1")):
                raise ValueError("车船税附件响应不是预期的 Word 文件")
            write_atomic(doc, raw)
        with tempfile.TemporaryDirectory() as temporary:
            out = Path(temporary) / tax_file.stem
            run_script("04_parse_vehicle_tax.py", "--input", str(doc), "--output", str(out),
                       "--batch", notice["tax_label"], "--date", notice["notice_date"])
            tax_data = json.loads(out.with_suffix(".json").read_text(encoding="utf-8"))
            for suffix in (".json", ".md"):
                write_atomic(tax_file.with_suffix(suffix), out.with_suffix(suffix).read_bytes())
        manifest["tax"] = {"records": tax_data["stats"]["total_records"],
                           "sha256": hashlib.sha256(doc.read_bytes()).hexdigest()}
    elif "tax" in notice["attachments"]:
        raise ValueError("有车船税附件但未识别出目录批次")

    register_batch(notice, index_url, unit, tax_file)
    write_json(directory / "scan.json", scan)
    write_json(directory / "manifest.json", {**manifest, "status": "prepared"})
    return batch, directory, manifest


def run_pipeline(batch, directory, manifest):
    run_script("01_scan_gov_batch.py", "--batch", batch, "--scan-json", str(directory / "scan.json"))
    run_script("02_archive_gov_vehicle_details.py", "--batch", batch, "--all-missing")
    with tempfile.TemporaryDirectory(dir=ensure_dir(RUNS_DIR)) as temporary:
        staging = Path(temporary)
        wide, canonical, report = (staging / name for name in ("wide", "canonical", "category"))
        run_script("07_build_wide_table.py", "--batch", batch, "--output-dir", str(wide))
        run_script("09_generate_category_report.py", "--batch", batch, "--all", "--output-dir", str(report))
        run_script("06_build_vehicle_dataset.py", "--output-dir", str(canonical))
        product = validate_canonical(canonical, batch)
        for source, target in ((wide, WIDE_TABLES_DIR), (report, batch_reports_dir(batch) / "category_report"),
                               (canonical, VEHICLE_PARAMETERS_DIR)):
            for path in source.iterdir():
                write_atomic(target / path.name, path.read_bytes())
    write_json(directory / "manifest.json", {**manifest, "status": "complete",
                                            "passenger_models": product})


def validate_canonical(directory: Path, batch: str) -> int:
    def load(file):
        return json.loads(file.read_text(encoding="utf-8"))

    names = ("product_master", "vehicle_parameter")
    tables = [load(directory / f"{name}.json") for name in names]
    identities = [{row["vehicle_record_id"] for row in table} for table in tables]
    if (any(len(keys) != len(table) for keys, table in zip(identities, tables))
            or identities[0] != identities[1]):
        raise ValueError("统一数据集的两张表型号不一致或存在重复")
    for name, table in zip(names, tables):
        with (directory / f"{name}.csv").open(encoding="utf-8", newline="") as stream:
            csv_ids = [row["vehicle_record_id"] for row in csv.DictReader(stream)]
        if csv_ids != [row["vehicle_record_id"] for row in table]:
            raise ValueError(f"{name} 的 CSV 和 JSON 型号不一致")
    baseline = VEHICLE_PARAMETERS_DIR / "product_master.json"
    if baseline.exists():
        historical = {row["vehicle_record_id"] for row in load(baseline) if str(row["batch_no"]) != batch}
        if not historical <= identities[0]:
            raise ValueError("重建将丢失既有历史车型，请检查源数据是否完整")
    return sum(str(row["batch_no"]) == batch for row in tables[0])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--notice-url", required=True, help="工信部车辆拟发布公示正文链接")
    parser.add_argument("--batch", help="可选的预期批次号，用于交叉校验")
    parser.add_argument("--prepare-only", action="store_true", help="只整理公示、全量清单与车船税")
    args = parser.parse_args()
    try:
        with (ensure_dir(RUNS_DIR) / "gov_pipeline.lock").open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise ValueError("已有公示采集在运行") from exc
            with requests.Session() as session:
                batch, directory, manifest = prepare(session, args.notice_url, args.batch)
            if not args.prepare_only:
                run_pipeline(batch, directory, manifest)
        print(f"第 {batch} 批结果见 {directory / 'manifest.json'}")
    except (ValueError, OSError, BadZipFile, requests.RequestException, subprocess.SubprocessError) as exc:
        parser.exit(1, f"MIIT 公示管线暂停：{exc}\n")


if __name__ == "__main__":
    main()
