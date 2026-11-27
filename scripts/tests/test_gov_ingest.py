import importlib
import json
from types import SimpleNamespace
from zipfile import ZipFile

import pytest
import requests

import miit_gov_search as gov

pipeline = importlib.import_module("00_run_gov_batch")
archive = importlib.import_module("02_archive_gov_vehicle_details")
tax = importlib.import_module("04_parse_vehicle_tax")


def test_notice_counts_separate_rectifications():
    notice = """
    <meta name="ArticleTitle" content="关于《道路机动车辆生产企业及产品公告》（第414批）和《享受车船税减免优惠的节约能源 使用新能源汽车车型目录》（第九十三批）拟发布内容的公示">
    <meta name="PubDate" content="2026-11-25 21:30">
    <p>申报的新产品共计1,276个。申报的变更扩展产品共计6541个。
    本批有22户汽车生产企业的60个汽车产品、32户摩托车生产企业的110个摩托车产品申请整改。</p>
    <a href="/new">车辆新产品公示清单</a>
    <a href="/tax.doc">第九十三批车船税车型清单</a>
    """
    result = pipeline.parse_notice(notice, gov.GOV_BASE + "/notice")
    assert (result["batch"], result["vehicle_tax_batch"]) == ("414", 93)
    assert (result["new_count"], result["extension_count"], result["rectification_count"]) == (1276, 6541, 170)
    assert result["attachments"]["tax"] == gov.GOV_BASE + "/tax.doc"


def test_pagination_resumes_without_accepting_duplicate_or_missing_pages(tmp_path, monkeypatch):
    monkeypatch.setattr(gov, "PAGE_SIZE", 2)
    monkeypatch.setattr(gov.time, "sleep", lambda _: None)
    requested = []
    duplicate = True

    def response(session, url, referer, *, params, ajax):
        page = json.loads(params["paramJson"])["pageNo"]
        requested.append(page)
        data = {"success": True, "data": {"html": f'{{rows: "20", count: "3", pageNo: "{page}"}}'}}
        return SimpleNamespace(json=lambda: data)

    def parse_rows(html):
        if '"1"' in html:
            return [{"detail_url": "/1"}, {"detail_url": "/2"}]
        return [{"detail_url": "/2" if duplicate else "/3"}]

    monkeypatch.setattr(gov, "get_official", response)
    with pytest.raises(ValueError, match="重复"):
        gov.fetch_pages(None, "", {}, {}, parse_rows, cache=tmp_path, expected={3})
    assert requested == [1, 2]
    assert [p.name for p in tmp_path.iterdir()] == ["page_0001.json"]

    duplicate = False
    assert len(gov.fetch_pages(None, "", {}, {}, parse_rows, cache=tmp_path, expected={3})) == 3
    assert requested == [1, 2, 2]
    with pytest.raises(ValueError, match="总数"):
        gov.fetch_pages(None, "", {}, {}, parse_rows, cache=tmp_path, expected={4})


def test_docx_uses_explicit_merges_and_keeps_numeric_blanks(tmp_path):
    headers = ["序号", "企业名称", "商标", "产品型号", "产品名称", "纯电续驶里程(km)",
               "燃料消耗量(L/100km)", "发动机排量(mL)", "整车整备质量(kg)",
               "动力蓄电池总质量(kg)", "动力蓄电池总能量(kWh)", "备注"]

    def tr(values, merge=None):
        cells = []
        for i, value in enumerate(values):
            props = f"<w:tcPr><w:vMerge {merge}/></w:tcPr>" if i == 1 and merge is not None else ""
            cells.append(f"<w:tc>{props}<w:p><w:r><w:t>{value}</w:t></w:r></w:p></w:tc>")
        return f"<w:tr>{''.join(cells)}</w:tr>"

    xml = ('<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
           '<w:body><w:tbl>' + tr(headers)
           + tr(["1", "甲企业", "甲牌", "ABC1", "插混车", "80", "10.44", "1497", "1234", "100", "30", ""],
                'w:val="restart"')
           + tr(["2", "", "乙牌", "ABC2", "插混车", "100", "", "", "1234", "100", "30", ""], "")
           + '</w:tbl></w:body></w:document>')
    path = tmp_path / "tax.docx"
    with ZipFile(path, "w") as file:
        file.writestr("word/document.xml", xml)

    result = tax.parse_docx(path)
    first, second = result["sections"]["插电式混合动力商用车"]["records"]
    assert first["燃料消耗量_L_per_100km"] == "10.44"
    assert second["企业名称"] == "甲企业"
    assert second["燃料消耗量_L_per_100km"] is None
    assert second["发动机排量_mL"] is None


def test_archive_photo_labels_and_retry_with_cached_detail(tmp_path, monkeypatch):
    def block(filename, label):
        return f'<div class="cppic"><p><a href="/cms_files/filemanager/datainfo/cpgs/{filename}">查看原图</a></p><p>{label}</p></div>'

    html = block("rear.jpg", "后部照片") + block("side.jpg", "左/右部照片")
    assert [p["view"] for p in archive.extract_photos(html)] == ["后部照片.jpg", "左-右部照片.jpg"]

    raw = tmp_path / "detail.html"
    md = tmp_path / "detail.md"
    images = tmp_path / "images"
    monkeypatch.setattr(archive, "raw_cache_path", lambda *_: raw)
    monkeypatch.setattr(archive, "detail_md_path", lambda *_: md)
    monkeypatch.setattr(archive, "photo_dir", lambda *_: images)
    monkeypatch.setattr(archive, "fetch_status_path", lambda _: tmp_path / "state.json")
    monkeypatch.setattr(archive, "parse_tables", lambda _: [{"产品型号": "ABC1"}])
    fetch = []
    downloads = []
    unavailable = True

    def detail(*args, **kwargs):
        fetch.append(True)
        return html, 1

    def download(url, dest, batch):
        downloads.append(dest.name)
        if unavailable and dest.name == "左-右部照片.jpg":
            raise requests.Timeout("missing")
        archive.write_atomic(dest, b"\xff\xd8photo\xff\xd9")

    monkeypatch.setattr(archive, "fetch_detail_page", detail)
    monkeypatch.setattr(archive, "download_photo", download)
    entry = {"cpxh": "ABC1", "cpmc": "乘用车", "cpsb": "甲牌", "qymc": "甲企业",
             "detail_url": "/datainfo/dljdclscqyjcpgg/detail.html"}
    state = archive.FetchState("414")
    first = archive.archive_model(entry, state, "甲", batch="414")
    assert first["status"] == archive.TRANSIENT_ERROR
    assert raw.exists() and not md.exists()

    unavailable = False
    second = archive.archive_model(entry, state, "甲", batch="414")
    assert second["status"] == archive.SUCCESS
    assert len(fetch) == 1
    assert downloads == ["后部照片.jpg", "左-右部照片.jpg", "左-右部照片.jpg"]
    assert "后部照片.jpg | [查看原图](/cms_files/filemanager/datainfo/cpgs/rear.jpg)" in md.read_text()
