# MIIT Pipeline — 批次一键入口
#
# 编号 = pipeline topology（SOURCE → ENRICHMENT → CANONICAL → DERIVED → REPORT）：
#   01 Gov scan → 02 Gov archive → 03 EIDC fetch
#   04 vehicle tax → 05 purchase tax
#   06 vehicle dataset（canonical）→ 07 wide table
#   08 brand report → 09 category report
#
# 用法（在仓库根目录执行）：
#   make miit-scan BATCH=410      P1 搜索 + 简报
#   make miit-archive BATCH=410   P2 归档全部缺失车型
#   make miit-build BATCH=410     P7 参数宽表
#   make miit-report BATCH=410    P9 分类报告
#   make miit-run BATCH=410       一键 01→09
#
# 新批次从工信部正文开始：make miit-run NOTICE_URL='...'

BATCH ?= 410
export NOTICE_URL BATCH
MIIT_ROOT := $(patsubst %/,%,$(dir $(abspath $(lastword $(MAKEFILE_LIST)))))
# 优先使用本仓库独立 venv；否则回退系统 python3
PY ?= $(if $(wildcard $(MIIT_ROOT)/.venv/bin/python),$(MIIT_ROOT)/.venv/bin/python,python3)
TIPMIX_PY ?= $(if $(wildcard $(MIIT_ROOT)/../../mashang-service/.venv/bin/python),$(MIIT_ROOT)/../../mashang-service/.venv/bin/python,$(PY))

.PHONY: miit-scan miit-archive miit-archive-retry miit-enrich miit-build miit-dataset miit-eidc-fetch miit-formal-fetch miit-eidc-tax miit-report miit-run miit-tipmix-match test

miit-scan:
	$(PY) $(MIIT_ROOT)/scripts/01_scan_gov_batch.py --batch $(BATCH)

miit-archive:
	$(PY) $(MIIT_ROOT)/scripts/02_archive_gov_vehicle_details.py --batch $(BATCH) --all-missing

miit-archive-retry:
	$(PY) $(MIIT_ROOT)/scripts/02_archive_gov_vehicle_details.py --batch $(BATCH) --retry-failed

miit-enrich:
	@echo "P3 车船税补充为手动步骤：下载附件 .doc → textutil 转 txt → 04_parse_vehicle_tax.py 解析"
	@echo "详见 workflow/commands.md"

miit-build:
	$(PY) $(MIIT_ROOT)/scripts/07_build_wide_table.py --batch $(BATCH)

miit-dataset:
	$(PY) $(MIIT_ROOT)/scripts/06_build_vehicle_dataset.py

.PHONY: miit-identity
miit-identity:
	$(PY) $(MIIT_ROOT)/scripts/vehicle_identity.py

# Cross-dataset analysis; reads local MIIT and mashang-service assets, writes reports only.
miit-tipmix-match:
	$(TIPMIX_PY) $(MIIT_ROOT)/scripts/match_miit_tipmix.py

miit-eidc-fetch:
	$(PY) $(MIIT_ROOT)/scripts/03_fetch_eidc_batch.py --batch $(BATCH)

miit-formal-fetch:
	$(PY) $(MIIT_ROOT)/scripts/03_fetch_miit_formal_batch.py --batch $(BATCH)

miit-eidc-tax:
	@echo "P3 车船税：04_parse_vehicle_tax.py 解析 data/eidc/batch_$(BATCH)/attachment_text_src/ 下的车船税 .txt"
	@echo "购置税：05_parse_purchase_tax.py 解析购置税 .txt"

miit-report:
	$(PY) $(MIIT_ROOT)/scripts/09_generate_category_report.py --batch $(BATCH) --all --output-dir batch_$(BATCH)/category_report

ifneq ($(strip $(NOTICE_URL)),)
miit-run:
	$(PY) $(MIIT_ROOT)/scripts/00_run_gov_batch.py --notice-url "$$NOTICE_URL" $(if $(filter command line,$(origin BATCH)),--batch "$$BATCH")
else
miit-run:
	$(MAKE) miit-scan BATCH=$(BATCH)
	$(MAKE) miit-archive BATCH=$(BATCH)
	$(MAKE) miit-build BATCH=$(BATCH)
	$(MAKE) miit-report BATCH=$(BATCH)
	$(MAKE) miit-dataset BATCH=$(BATCH)
	@echo "Batch $(BATCH) done. 报告见 reports/batch_$(BATCH)/"
endif

test:
	$(PY) -m pytest $(MIIT_ROOT)/scripts/tests -q

.PHONY: workbench workbench-replay
workbench:
	$(PY) $(MIIT_ROOT)/scripts/workbench_server.py

workbench-replay:
	$(PY) $(MIIT_ROOT)/scripts/workbench_server.py --replay-batch 409
