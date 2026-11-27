#!/usr/bin/env python3
"""
MIIT 公告品牌搜索工具

从 workflow/brand_watchlist.yaml 读取品牌列表，
在指定批次的 MIIT 新产品公示中搜索各品牌的新车申报信息。

用法:
  python scripts/miit_gov_search.py                    # 搜索第 409 批所有品牌
  python scripts/miit_gov_search.py --batch 409        # 指定批次
  python scripts/miit_gov_search.py --brand 智己       # 只搜索指定品牌
  python scripts/miit_gov_search.py --format json      # JSON 输出

（由 01_scan_gov_batch.py 调用，也可独立使用）
"""

import argparse
import json
import re
import time
from html import unescape

import requests
import yaml

from miit_paths import DEFAULT_BATCH, WATCHLIST_PATH, gov_batch_dir, load_batches, write_atomic

# ── MIIT API 配置 ──────────────────────────────────────────────────
MIIT_API = "https://www.miit.gov.cn/api-gateway/jpaas-publish-server/front/page/build/unit"
# 批次 page_id / index 统一维护在 workflow/batches.yaml。

GOV_BASE = "https://www.miit.gov.cn"
USER_AGENT = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
              "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/150.0.0.0 Safari/537.36")
PAGE_SIZE = 100
PAGE_INFO = re.compile(
    r"""\{rows:\s*["'](\d+)["'],\s*count:\s*["'](\d+)["'],\s*pageNo:\s*["'](\d+)["']"""
)

BASE_PARAMS_TEMPLATE = {
    "webId": "b3eba6883f9240e2b51025f690afbae8",
    "parseType": "buildstatic",
    "pageType": "column",
    "tagId": "信息列表",
    "tplSetId": "9a9a7b87a4444169bdef99ff1f84e1aa",
    "unitUrl": "/api-gateway/jpaas-publish-server/front/page/build/unit",
}


def load_watchlist():
    """Load and flatten MIIT/brand_watchlist.yaml into brand list format.

    Original format is category-grouped:
       一线新能源:
         - 小米
         - 蔚来

    Returns same structure as old priority_brand_watchlist.yaml for compatibility.
    """
    with open(WATCHLIST_PATH, "r", encoding="utf-8") as f:
        data = yaml.safe_load(f)
    brands = []
    for category, names in data.items():
        for name in names:
            brands.append({"catalog": name, "keywords": [name]})
    return {"brands": brands, "watchlist_name": "MIIT 公告关注品牌清单"}


def batch_index_url(batch: str) -> str:
    cfg = load_batches().get(batch)
    if not cfg:
        raise ValueError(f"批次 {batch} 未登记，请先提供工信部公示链接")
    return f"{GOV_BASE}/datainfo/dljdclscqyjcpgg/{cfg['index']}/index.html"


SESSION = requests.Session()


def get_official(session, url: str, referer: str, *, params=None, ajax=False, timeout=(10, 30)):
    """Bounded retries for transient errors. Leave access restrictions to an explicit resume."""
    headers = {"User-Agent": USER_AGENT, "Referer": referer}
    if ajax:
        headers["X-Requested-With"] = "XMLHttpRequest"
    for attempt in range(3):
        try:
            response = session.get(url, params=params, headers=headers, timeout=timeout)
            response.raise_for_status()
            if "html" in response.headers.get("Content-Type", "").lower() and any(
                word in response.text[:2000] for word in ("安全验证", "访问验证", "请输入验证码")
            ):
                raise ValueError(f"工信部要求访问验证：{url}")
            return response
        except requests.HTTPError as exc:
            status = exc.response.status_code
            if status != 429 and not 500 <= status < 600:
                raise
            retry_after = exc.response.headers.get("Retry-After", "")
            delay = int(retry_after) if retry_after.isdigit() else 2 ** (attempt + 1)
            if attempt == 2 or delay > 30:
                raise
        except (requests.ConnectionError, requests.Timeout):
            if attempt == 2:
                raise
            delay = 2 ** (attempt + 1)
        time.sleep(delay)


def unit_params(page_id: str, **params) -> dict:
    return {**BASE_PARAMS_TEMPLATE, "pageId": page_id, **params}


def fetch_pages(session, referer, unit, search, parse_rows, *, cache=None, expected=None):
    """Collect and validate an official list, checkpointing each complete page."""
    page, page_size, total = 1, PAGE_SIZE, None
    result = []
    seen = set()
    search_json = json.dumps(search, ensure_ascii=False, separators=(",", ":"))
    while total is None or len(result) < total:
        request_params = {
            **unit,
            "paramJson": json.dumps(
                {"pageNo": page, "loadEnabled": True, "search": search_json,
                 "pageSize": str(page_size)},
                ensure_ascii=False, separators=(",", ":"),
            ),
        }
        path = cache / f"page_{page:04d}.json" if cache else None
        saved = json.loads(path.read_text(encoding="utf-8")) if path and path.exists() else {}
        cache_match = saved.get("params") == request_params
        if cache_match:
            payload = saved["response"]
        else:
            time.sleep(0.7)
            payload = get_official(
                session, MIIT_API, referer, params=request_params, ajax=True
            ).json()
        html = (payload.get("data") or {}).get("html", "")
        footer = PAGE_INFO.search(html)
        if payload.get("success") is not True or not footer:
            raise ValueError(f"工信部清单第 {page} 页未返回有效分页：{payload.get('message')}")
        default_size, reported, returned_page = map(int, footer.groups())
        rows = parse_rows(html)
        if total is None:
            total = reported
            if expected is not None and total not in expected:
                raise ValueError(f"工信部清单总数 {total} 与公示正文 {sorted(expected)} 不一致")
            # 新版接口接受 pageSize；部分旧版始终使用页面默认页长。
            if (default_size > 0 and len(rows) != min(page_size, total)
                    and len(rows) == min(default_size, total)):
                page_size = default_size
        if returned_page != page or reported != total or len(rows) != min(page_size, total - len(result)):
            raise ValueError(f"工信部清单第 {page} 页不完整或分页已变动（{len(rows)} 条 / 总数 {reported}）")
        for row in rows:
            key = row.get("detail_url") or json.dumps(row, ensure_ascii=False, sort_keys=True)
            if key in seen:
                raise ValueError(f"工信部清单第 {page} 页出现重复条目：{key}")
            seen.add(key)
        if path and not cache_match:
            write_atomic(path, json.dumps({"params": request_params, "response": payload}, ensure_ascii=False))
        result.extend(rows)
        page += 1
    return result


def product_query(batch: str, cpsb: str = "", qymc: str = "") -> dict:
    return {"title": "", "PICI": batch, "QYMC": qymc, "CPSB": cpsb, "CPMC": "", "CPXH": ""}


def search_batch(batch: str, cpsb: str = "", qymc: str = "") -> dict:
    cfg = load_batches().get(batch)
    referer = batch_index_url(batch)
    unit = unit_params(cfg["page_id"])
    cache = gov_batch_dir(batch) / "new-products-pages" if not (cpsb or qymc) else None
    rows = fetch_pages(SESSION, referer, unit, product_query(batch, cpsb, qymc),
                       parse_product_rows, cache=cache)
    return {"batch": batch, "cpsb": cpsb, "qymc": qymc, "count": len(rows), "rows": rows}


def parse_product_rows(html: str) -> list[dict]:
    """从 MIIT 返回的 HTML 中解析表格行"""
    rows = []
    # 找 tbody 内的所有 tr
    pattern = r'<tbody[^>]*>(.*?)</tbody>'
    m = re.search(pattern, html, re.DOTALL)
    if not m:
        # 可能没有 tbody, 直接找 tr
        m = re.search(r'<table[^>]*>(.*?)</table>', html, re.DOTALL)
    if not m:
        return rows

    table_html = m.group(1)
    tr_pattern = re.compile(r'<tr[^>]*>(.*?)</tr>', re.DOTALL)

    for tr_match in tr_pattern.finditer(table_html):
        tr_content = tr_match.group(1)
        tds = re.findall(r'<td[^>]*>(.*?)</td>', tr_content, re.DOTALL)
        # 列顺序: 标题 / 批次 / 企业名称 / 产品商标 / 产品名称 / 产品型号
        if len(tds) >= 6:
            def extract(td):
                text = re.sub(r'<[^>]+>', ' ', td)
                return re.sub(r'\s+', ' ', unescape(text)).strip()
            # Extract detail URL from first column's anchor
            url_m = re.search(r'href=\"([^\"]+)\"', tds[0])
            detail_url = url_m.group(1) if url_m else ""
            rows.append({
                "qymc": extract(tds[2]),
                "cpsb": extract(tds[3]),
                "cpmc": extract(tds[4]),
                "cpxh": extract(tds[5]),
                "detail_url": detail_url,
            })

    # 跳过表头行
    return [r for r in rows if r["detail_url"] and r["cpxh"]]


def get_search_keywords(brand_entry: dict) -> list[str]:
    """
    从品牌配置中提取搜索关键词。
    先试 catalog, 再试 keywords.
    """
    keywords = [brand_entry["catalog"]]
    if "keywords" in brand_entry:
        keywords.extend(brand_entry["keywords"])
    return list(dict.fromkeys(keywords))  # 去重保序


def watchlist_scan(batch: str, rows: list[dict], brand: str | None = None) -> dict:
    """Filter a complete official list using the project's brand/company matching."""
    watchlist = load_watchlist()
    brands = [b for b in watchlist["brands"] if brand in (None, b["catalog"])]
    if not brands:
        raise ValueError(f"未找到品牌：{brand}")
    results = []
    models = {}
    for entry in brands:
        hits = {}
        searches = []
        for term in get_search_keywords(entry):
            for field, label in (("cpsb", "产品商标"), ("qymc", "企业名称")):
                matched = [row for row in rows if term.casefold() in row[field].casefold()]
                if matched:
                    searches.append({"field": label, "term": term, "count": len(matched)})
                for row in matched:
                    model = row["cpxh"]
                    detail = row["detail_url"]
                    previous = models.setdefault(model, detail)
                    if detail != previous:
                        raise ValueError(f"关注型号 {model} 对应多个详情页，无法按批次和型号唯一归档")
                    hits[model] = row
        results.append({"catalog": entry["catalog"], "searches": searches,
                        "all_rows": list(hits.values()), "total_count": len(hits)})
    return {"watchlist": watchlist["watchlist_name"], "batch": batch, "brands": results}


def format_text_report(brand_results: list[dict]) -> str:
    lines = []
    for br in brand_results:
        lines.append(f"\n{'='*60}")
        lines.append(f"品牌: {br['catalog']}")
        ways = ", ".join(f'{s["field"]}={s["term"]}({s["count"]}条)' for s in br["searches"])
        lines.append(f"共 {br['total_count']} 条记录 (搜索方式: {ways})")
        lines.append("-"*60)
        if br["total_count"] == 0:
            lines.append("  无数据")
        else:
            for row in br["all_rows"]:
                lines.append(f"  {row['qymc']} | {row['cpsb']} | {row['cpmc']} | {row['cpxh']}")
                if "extra" in row:
                    lines.append(f"    备注: {row['extra']}")
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description="MIIT 公告品牌搜索工具")
    parser.add_argument("--batch", default=DEFAULT_BATCH, help=f"公告批次号 (默认 {DEFAULT_BATCH})")
    parser.add_argument("--brand", help="只搜索指定品牌 catalog (如 智己)")
    parser.add_argument("--format", choices=["text", "json"], default="text", help="输出格式")
    args = parser.parse_args()

    try:
        if args.brand:
            # 单品牌继续使用查商标和查企业，分页后在本地合并。
            watchlist = load_watchlist()
            entry = next((b for b in watchlist["brands"] if b["catalog"] == args.brand), None)
            if not entry:
                raise ValueError(f"未找到品牌：{args.brand}")
            rows = {}
            for term in get_search_keywords(entry):
                for field in ("cpsb", "qymc"):
                    for row in search_batch(args.batch, **{field: term})["rows"]:
                        rows[row["detail_url"]] = row
            report = watchlist_scan(args.batch, list(rows.values()), brand=args.brand)
        else:
            report = watchlist_scan(args.batch, search_batch(args.batch)["rows"])
    except (ValueError, requests.RequestException) as exc:
        parser.exit(1, f"扫描失败：{exc}\n")

    if args.format == "json":
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(format_text_report(report["brands"]))


if __name__ == "__main__":
    main()
