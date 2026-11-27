# Commands —— 命令速查

> 在 MIIT 目录执行。`BATCH` 为公告批次号（如 414）。

## 从公示链接开始

```bash
make miit-run NOTICE_URL='https://www.miit.gov.cn/.../art_....html'
```

可同时传入 `BATCH=414` 校验页面批次。入口识别公示正文、附件和分页组件，自动登记批次，归档全量产品清单和企业事项，再按关注品牌补齐车型详情。解析车船税后生成宽表、车型数据与报告。Word `.doc` 附件需要 LibreOffice（`soffice`）。`.docx` 可直接读取。

网络中断或附件暂缺时，使用同一命令继续。已核对的分页和已归档的证据会复用。批次原始目录下的 `manifest.json` 记录 `tax_pending`、`prepared` 或 `complete`。只有 `complete` 表示发布产物已更新。若只处理公示和附件，可运行 `.venv/bin/python scripts/00_run_gov_batch.py --notice-url '...' --prepare-only`。

`make miit-run BATCH=414` 可继续运行已有配置和扫描数据的批次。它按顺序执行扫描、归档、宽表、报告和统一数据集。

## 分步（脚本按管线顺序编号，平铺在 scripts/）

| 步骤 | 命令 |
|------|------|
| 0. 整理公示和附件 | `.venv/bin/python scripts/00_run_gov_batch.py --notice-url '...' --prepare-only` |
| 1. 搜索 + 简报 | `.venv/bin/python scripts/01_scan_gov_batch.py --batch 410` |
| 1b. 只生成简报（已有 scan） | `.venv/bin/python scripts/01_scan_gov_batch.py --from-scan --batch 410` |
| 2. 归档全量缺失 | `.venv/bin/python scripts/02_archive_gov_vehicle_details.py --batch 410 --all-missing` |
| 2b. 归档单品牌 | `.venv/bin/python scripts/02_archive_gov_vehicle_details.py --brand 零跑 --batch 410` |
| 2c. 断点续抓失败车型 | `.venv/bin/python scripts/02_archive_gov_vehicle_details.py --batch 410 --retry-failed` |
| 2d. 预览 | `.venv/bin/python scripts/02_archive_gov_vehicle_details.py --batch 410 --all-missing --dry-run` |
| 3. 独立车船税解析 | `.venv/bin/python scripts/04_parse_vehicle_tax.py --input 车型清单.doc --output 车型清单_第93批车船税 --batch 第九十三批 --date 2026-11-25` |
| 4. 参数宽表 | `.venv/bin/python scripts/07_build_wide_table.py --batch 410` |
| 4.5. 统一Dataset | `.venv/bin/python scripts/06_build_vehicle_dataset.py`（Gov proposed + EIDC confirmed，passenger scope） |
| EIDC fresh 抓取 | `.venv/bin/python scripts/03_fetch_eidc_batch.py --batch 408` |
| EIDC fresh 验收 | `.venv/bin/python scripts/validate_eidc_batch.py` |
| EIDC 超大doc提取 | `.venv/bin/python scripts/eidc_doc_extract.py --input a.doc --output a.txt` |
| MIIT 正式公告抓取 | `.venv/bin/python scripts/03_fetch_miit_formal_batch.py --batch 409` |
| MIIT 正式公告定位 | `.venv/bin/python scripts/03_fetch_miit_formal_batch.py --batch 409 --discover` |
| 5. 分类报告 | `.venv/bin/python scripts/09_generate_category_report.py --batch 410 --all --output-dir batch_410/category_report` |
| 5b. 单品牌报告 | `.venv/bin/python scripts/08_generate_brand_report.py --batch 409 --brand 小米 --output-dir batch_409/brand_report --batch-label "第409批"` |

> 编号 = pipeline topology：01-03 SOURCE / 04-05 ENRICHMENT / 06 CANONICAL / 07 DERIVED / 08-09 REPORT。
> 步骤序号与脚本编号一致（如"4.5 统一Dataset"已并入 06）。

## 历史车船税文本补充

正式或历史归档中只有 `textutil` 转换文本时，仍可输入 `.txt`。有原始 Word 文件时直接使用上面的 Word 解析入口，因为只有表格结构能明确区分合并单元格与真实空白。

```bash
# 1. 下载附件（批次公示页第4个附件：车船税第XX批车型清单）
curl -L -o 车型清单.doc \
  -H "User-Agent: Mozilla/5.0 ..." \
  -H "Referer: https://www.miit.gov.cn/jgsj/zbys/qcgy/art/2026/art_xxx.html" \
  "https://www.miit.gov.cn/cms_files/filemanager/.../xxx.doc"

# 2. 转纯文本（macOS textutil）
textutil -convert txt -output 车型清单.txt 车型清单.doc

# 3. 解析（相对 --output 落在 data/vehicle_tax/ 下）
.venv/bin/python scripts/04_parse_vehicle_tax.py \
  --input data/vehicle_tax/车型清单_第89批车船税.txt \
  --output 车型清单_第89批车船税 \
  --batch "第八十九批" \
  --date "2026-08-07"
```

## 结果位置

| 产物 | 路径 |
|------|------|
| 公示归档、清单、分页和执行摘要 | `data/raw_html/batch_{batch}/` |
| 品牌搜索简报 | `reports/batch_{batch}/scan_report.html` |
| 车型参数归档 | `data/vehicle_details/{batch}_{型号}-{产品名}.md`（身份 batch:型号） |
| 公告照片 | `data/vehicle_photos/{batch}_{型号}/` |
| 抓取状态 checkpoint | `data/fetch_status/fetch_status_{batch}.json` |
| 车船税结构化 | `data/vehicle_tax/车型清单_第XX批车船税.json` |
| 参数宽表 | `data/wide_tables/wide_table_{batch}.csv` |
| 统一Dataset | `data/vehicle_parameters/product_master.csv` + `vehicle_parameter.csv` |
| EIDC历史归档 | `data/eidc/batch_{401..408}/`（含 import_manifest.json provenance） |
| 分类报告 | `reports/batch_{batch}/category_report/` |

## 其他

```bash
make test    # 冒烟：所有脚本 --help 可用
.venv/bin/python scripts/miit_gov_search.py --batch 410 --brand 零跑 --format json   # 只搜索某品牌
```
