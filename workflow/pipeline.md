# MIIT Pipeline

工信部新车情报管线：Source → Enrichment → Canonical → Derived → Report。

```
SOURCE
01 Gov scan（01_scan_gov_batch + miit_gov_search）
   ↓  data/search_results/scan_batch_{batch}.md + reports/batch_{batch}/scan_report.html
02 Gov archive（02_archive_gov_vehicle_details）
   ↓  data/vehicle_details/ + data/vehicle_photos/ + data/raw_html/ + data/fetch_status/
03 EIDC fetch（03_fetch_eidc_batch → eidc_parser）
   ↓  data/eidc/batch_{401..408}/
03' MIIT formal fetch（03_fetch_miit_formal_batch → miit_formal_source + eidc_parser）
   ↓  data/miit_formal/batch_{N}/（Gov 正式公告，source=miit_gov, stage=confirmed）

ENRICHMENT
04 vehicle tax（04_parse_vehicle_tax）
05 purchase tax（05_parse_purchase_tax）
   ↓  data/vehicle_tax/车型清单_第XX批{车船税|购置税}.json

CANONICAL
06 vehicle dataset（06_build_vehicle_dataset）← canonical 唯一入口
   ↓  data/vehicle_parameters/product_master + vehicle_parameter（passenger scope）

DERIVED
07 wide table（07_build_wide_table）
   ↓  data/wide_tables/wide_table_{batch}.csv

REPORT
08 brand report（08_generate_brand_report）
09 category report（09_generate_category_report）
   ↓  reports/batch_{batch}/
```

Gov proposed（01→02→04→06→07→09）、MIIT formal confirmed（03'→04→06）与 EIDC confirmed（03→04/05→06）共用同一 canonical 出口（06）；401-408 全 fresh rebuild，legacy 导入已删除。编号 = pipeline topology，非开发顺序（`03` 与 `03'` 均为 SOURCE fetch，分别对应 EIDC 镜像与 Gov 正式公告）。

## 5 类资产（顶层认知入口）

| 目录 | 是什么 | 阅读目的 |
|------|--------|----------|
| `reports/` | ① 最终给人看的产出 | 想知道"已经得出了什么结果" |
| `data/` | ② 获取的数据 + 加工中间数据 | 想看原始/中间数据 |
| `scripts/` | ③ 所有可执行脚本（平铺，按管线顺序编号） | 想运行 |
| `runs/` | ④ 每轮运行记录 / 经验沉淀 | 想知道上一批踩了什么坑 |
| `workflow/` | ⑤ 规则、规划、配置、命令 | 想知道怎么用、为什么存在 |

```
MIIT/
├── README.md
├── Makefile
├── reports/           ① 最终报告（batch_409/ batch_410/）
├── data/              ② 事实数据（按内容命名：search_results / vehicle_details / vehicle_photos / raw_html / vehicle_tax / vehicle_parameters / wide_tables / fetch_status）
├── scripts/           ③ 执行脚本（01~07 按管线编号平铺 + miit_gov_search / miit_paths / report_common / tests）
├── runs/              ④ 运行记录（batch_409.md batch_410.md）
└── workflow/          ⑤ 规则与配置（pipeline.md commands.md batches.yaml brand_watchlist.yaml model_name_map.json schemas/ docs/）
```

## 脚本一览（scripts/ 平铺）

> **01–09 = 可执行 pipeline entrypoint（编号 = pipeline topology）；未编号 = 内部实现 / validation。**

| 脚本 | 管线 | 说明 |
|------|------|------|
| `00_run_gov_batch.py` | Gov 公示入口 | 从官方公示正文发现批次、附件和分页入口，归档、核验并生成下游产物 |
| `01_scan_gov_batch.py` | SOURCE | Gov 品牌搜索 + 简报（scan 快照 + scan_report.html） |
| `02_archive_gov_vehicle_details.py` | SOURCE | Gov 车型详情归档（可恢复：失败分类 + checkpoint + retry） |
| `03_fetch_eidc_batch.py` | SOURCE | EIDC 公告抓取/解析/归档（fresh，401-408；confirmed fallback） |
| `03_fetch_miit_formal_batch.py` | SOURCE | MIIT 正式公告抓取/解析/归档（`/jgsj/zbys/wjfb/`，confirmed 主源） |
| `04_parse_vehicle_tax.py` | ENRICHMENT | 车船税 Word 表格 → JSON/Markdown，兼容历史 TXT |
| `05_parse_purchase_tax.py` | ENRICHMENT | 购置税 doc/txt → json/md |
| `06_build_vehicle_dataset.py` | CANONICAL | **canonical 唯一入口**（product_master / vehicle_parameter，passenger scope；proposed→confirmed merge） |
| `07_build_wide_table.py` | DERIVED | 参数宽表 csv/md |
| `08_generate_brand_report.py` | REPORT | 单品牌车型对比 HTML |
| `09_generate_category_report.py` | REPORT | 按分类多品牌对比 HTML |
| `validate_eidc_batch.py` | validation | 每批 EIDC 批次验收（schema_status） |
| `eidc_parser.py` | EIDC/MIIT formal source | 正式公告附件 source record 解析（road/tax/purchase；MIIT formal 与 EIDC 附件同构复用） |
| `eidc_source.py` | EIDC source | EIDC 网络抓取/附件下载/doc→txt |
| `miit_formal_source.py` | MIIT formal source | MIIT 正式公告栏目发现/页面抓取/元数据/附件下载（复用 eidc doc/parse） |
| `eidc_doc_extract.py` | EIDC source | 超大 .doc 备用提取（olefile FIB 文本区） |
| `miit_gov_search.py` | Gov source | MIIT 搜索底层（HTTP/反爬/API），供 01 调用 |
| `vehicle_record_builder.py` | 公共领域 | 原始资料→标准字段（build_record/build_eidc_record/classify/is_canonical_in_scope/derive_metrics/explode_variants），06/07 共用 |
| `miit_paths.py` | utils | 统一路径/批次配置入口（唯一 I/O 基座） |
| `report_common.py` | utils | 报告公共逻辑（参数提取/车型分组/对比渲染），08/09 共用 |

## 车型身份（canonical key）

**`vehicle_record_id = "{batch_no}:{model_code}"`** —— 不假设 `model_code` 全局唯一。
同一型号未来可能在不同批次再次申报（参数变更/扩展/重新申报），必须用批次号区分版本，
避免历史数据被覆盖。对应文件名：
`data/vehicle_details/{batch}_{model_code}-{产品名}.md`、`data/vehicle_photos/{batch}_{model_code}/`、`data/raw_html/{batch}_{model_code}.html`。

### 领域逻辑层（vehicle_record_builder.py）

**`vehicle_record_builder.py` 是「原始资料 → 标准字段」的公共领域逻辑层**，04 宽表与 07 统一 Dataset 共同 import，双向消除重复，canonical 构建器不再反向依赖消费脚本。

```
                    raw sources
                        ↓
              vehicle_record_builder      parse_detail / merge_tax / resolve_name /
                 /            \           build_record / derive_metrics / explode_variants
                ↓              ↓
product_master/parameter   wide_table
   车型一行                  配置一行
```

- `parse_detail(model, batch)`：读取并解析详情页 .md
- `merge_tax(model_id, batch)`：按型号合并车船税记录
- `resolve_name(model, tax)`：通用名称解析（车船税 > model_name_map）
- `build_record(model, md, tax)`：一行标准记录
- `derive_metrics(record)`：就地计算衍生指标（首值口径）
- `explode_variants(records)`：多配置展开（宽表用，配置一行）

## data/ 二级目录（按内容命名）

| 目录 | 内容 | 对应管线 |
|------|------|----------|
| `search_results/` | Gov 品牌/车型搜索结果（scan 快照，可重放） | 01 |
| `vehicle_details/` | Gov 车型完整参数归档（{batch}_{型号}-{产品名}.md） | 02 |
| `vehicle_photos/` | Gov 公告照片（{batch}_{型号}/ 下） | 02 |
| `raw_html/` | Gov 原始详情页缓存（{batch}_{型号}.html） | 02 |
| `eidc/` | EIDC source archive（batch_401..408 + 迁移记录） | 03 |
| `miit_formal/` | MIIT Gov 正式公告 source archive（batch_{N}，与 eidc/ 同构） | 03' |
| `vehicle_tax/` | 车船税/购置税 doc/txt/json/md | 04 / 05 |
| `vehicle_parameters/` | **canonical 事实层**（product_master / vehicle_parameter，passenger scope） | 06 |
| `wide_tables/` | 参数宽表 csv/md | 07 |
| `fetch_status/` | checkpoint / 抓取状态 | 02 |

## 批次处理流程

从工信部公示正文开始执行 `make miit-run NOTICE_URL='...'`。公示数据进入 `proposed`，正式公告仍由独立入口处理。详见[命令速查](commands.md)。

| 步骤 | 命令 | 前置条件 | 产出 |
|------|------|----------|------|
| 0. 发现和归档公示 | `scripts/00_run_gov_batch.py --notice-url '...' --prepare-only` | 工信部公示页 | 批次配置、全量清单、分页响应和运行摘要 |
| 1. 搜索 | `python3 MIIT/scripts/01_scan_gov_batch.py --batch 410` | `batches.yaml` + `brand_watchlist.yaml` | `data/search_results/scan_batch_410.md` + `reports/batch_410/scan_report.html` |
| 2. 归档 | `python3 MIIT/scripts/02_archive_gov_vehicle_details.py --batch 410 --all-missing` | scan 中有 `detail_url` | `data/vehicle_details/*.md` + `data/vehicle_photos/` |
| 3. 补充 | 入口自动下载并调用 `scripts/04_parse_vehicle_tax.py` | 公示附件 `.doc` / `.docx` | 车船税原始 Word 和结构化目录 |
| 4. 宽表 | `python3 MIIT/scripts/07_build_wide_table.py --batch 410` | 归档目录 + 车船税 JSON | `data/wide_tables/wide_table_410.csv` |
| 4.5. 统一Dataset | `python3 MIIT/scripts/06_build_vehicle_dataset.py` | 全部批次归档 + 车船税 | `data/vehicle_parameters/product_master.{csv,json}` + `vehicle_parameter.{csv,json}` |
| 5. 报告 | `python3 MIIT/scripts/09_generate_category_report.py --batch 410 --all --output-dir batch_410/category_report` | 归档目录 + 车船税 JSON | `reports/batch_410/category_report/` |

> 公示链接入口自动登记 `workflow/batches.yaml`。正文声明车船税目录而附件暂缺时，记录 `tax_pending`，下次继续。同批可独立执行单品牌归档或生成已有数据的报告。

### 第 414 批复盘与校验

| 卡点 | 管线处理 |
| --- | --- |
| 正文与数据页使用不同链接，批次、iframe、pageId 和企业分组需要手工找 | 从正文附件和页面组件发现来源，并保存原始页面及各组响应 |
| 品牌搜索每页默认 20 条，零跑首屏正好 20 条。高速翻页曾遇到 403 | 每页请求 100 条并校验实际页长、页码、总数和明细唯一性。完整页落盘，429/超时有限退避，403 停止后从缺页继续 |
| 变更扩展正文是 6,541 条，清单实际是 6,711 条 | 同时记录正文变更数和 170 条整改，核对页面总数 |
| Word 平铺文本丢失合并信息，曾把 7 个数值空格继承为上一行 | 读取 Word 单元格，只沿明确的纵向合并继承，校验列宽、型号和连续序号 |
| 车型照片相近，按位置归档且下载失败仍可能报成功 | 按原图视角归档并验证文件。根据原始详情核对申报型号。缺图进入失败队列，复跑补缺失或无效文件 |
| 步骤可并行先后失序，验证曾直接重写正式数据 | 公示入口串行执行。归档成功后隔离生成下游产物，核对两表主键和历史覆盖。幂等测试比较临时输出 |

## 管线 01：Gov 品牌搜索 + 简报

```bash
python3 MIIT/scripts/01_scan_gov_batch.py --batch 410               # 搜索 + 生成简报 + 保存扫描
python3 MIIT/scripts/01_scan_gov_batch.py --from-scan               # 从已有扫描 MD 生成简报（跳过搜索）
python3 MIIT/scripts/01_scan_gov_batch.py --open                    # 生成后自动打开浏览器
```

### 产出物

| 文件 | 格式 | 说明 |
|------|------|------|
| `data/search_results/scan_batch_410.md` | Markdown (含 JSON 块) | 搜索结果快照，可重放 |
| `reports/batch_410/scan_report.html` | HTML | 品牌搜索简报，按分类分组 |

### 关键细节

- 搜索 API：`/api-gateway/jpaas-publish-server/front/page/build/unit`（miit_gov_search.py）
- 全量新产品清单核验通过后，在本地按产品商标和企业名称匹配关注品牌。同一完整型号若对应多个详情页，暂停归档以保留可追溯身份。
- 参数通过 `paramJson` 传递，需紧凑 JSON 序列化（`separators=(",", ":")`）
- 需设置 Referer / X-Requested-With / User-Agent 三头，否则 403
- 响应 `data.html` 为 HTML 片段，用正则从 `<td>` 提取字段
- `detail_url` 从第一栏 `<a href>` 中提取
- 批次 pageId / iframe index 登记在 `workflow/batches.yaml`

## 管线 02：Gov 车型详情归档

```bash
python3 MIIT/scripts/02_archive_gov_vehicle_details.py --brand 小鹏 --batch 410
python3 MIIT/scripts/02_archive_gov_vehicle_details.py --batch 410 --all-missing
python3 MIIT/scripts/02_archive_gov_vehicle_details.py --batch 410 --all-missing --dry-run
python3 MIIT/scripts/02_archive_gov_vehicle_details.py --batch 410 --retry-failed
```

### 归档产出

```
data/vehicle_details/{batch}_{型号}-{产品名}.md   ← 完整参数文档（身份 = batch:型号）
data/vehicle_photos/{batch}_{型号}/              ← 左-右部照片 / 后部照片 / 选装照片1
data/raw_html/{batch}_{型号}.html                ← 原始详情页缓存（失败恢复解析用）
data/fetch_status/fetch_status_{batch}.json ← checkpoint
```

### 失败处理模型（410 批重构核心）

**原则：抓取任务不追求 single-run perfection，而追求 pipeline reliability。** 每次尽可能推进数据状态，失败可识别、可恢复、可补抓，最终数据逐渐达到完整。

#### 1. 失败分类（多状态，不再二元成功/失败）

| 状态 | 含义 | 处理 |
|------|------|------|
| `SUCCESS` | 原始页、车型详情和约定视角的照片已齐备 | 写入归档 |
| `NOT_FOUND` | 明确确认页面/车型不存在（404） | 记录，不再重试 |
| `TRANSIENT_ERROR` | timeout / 502/503 / connection reset | 有限重试，耗尽后进 retry 队列 |
| `BLOCKED` | 403 / 429 / 验证码 / 风控 | 记录，需人工介入 |
| `PARSE_ERROR` | 页面拿到但结构解析失败 | 记录，保留 raw 供排查 |
| `SKIPPED` | 无 detail_url 等数据问题 | 跳过 |

> 关键：`Read timed out` 归入 `TRANSIENT_ERROR` 而非 `FAILED`，这是整个恢复系统能正确工作的前提。

#### 2. 瞬态失败有限重试（不拖死整批）

- `max_retries=3`（`--retries` 可调）
- `backoff = 2 ** attempt + random_jitter`（约 2s → 4s → 8s + 抖动）
- 瞬态错误耗尽重试后记录并继续下一条。遇到访问限制时保存进度并停止。本轮存在失败时，归档命令返回失败并暂停下游发布。

#### 3. 网络参数（政府站点保守设置）

- `timeout=(10, 60)`：connect timeout 10s / read timeout 60s（`Read timed out` 说明连接已建立，只是响应慢，需调大 read）
- 请求间隔随机 `0.8~1.5s`，串行抓取，**不做高并发**（政府站点不适合程序化高频访问）
- `--retries` 可覆盖；403/429 或页面含"安全验证/验证码"识别为 BLOCKED

#### 4. checkpoint / resume

- 每款车型状态写入 `data/fetch_status/fetch_status_{batch}.json`：
  ```json
  {"FZ7000BEVB05L": {"status": "TRANSIENT_ERROR", "attempts": 3,
    "last_error": "Read timed out", "last_success": "2026-08-06",
    "data_status": "STALE", "action": "deferred_retry"}}
  ```
- `--retry-failed`：只补抓 `TRANSIENT_ERROR / BLOCKED` 车型
- Ctrl-C 中断也会落盘。重跑公示入口或用 `--all-missing` 补齐尚未访问的车型。
- `data_status`: `FRESH`（本次成功）/ `STALE`（历史成功+本次失败）/ `MISSING`

#### 5. 不污染正式数据（保鲜原则）

- `vehicle_details/*.md` 在详情和约定照片均通过检查后发布。原始页面缓存到 `data/raw_html/`，复跑优先复用，`--no-cache` 可主动核对官网详情。
- 失败时输出 `data_status=STALE + last_success`，标记 freshness

#### 6. 汇总日志

末尾输出：车型数 / 成功 / 暂时失败 / 明确不存在 / 被拦截 / 解析失败 / coverage / retry queue，并按品牌分组列出失败明细（`⚠ MIIT_TIMEOUT / attempts / last_success / action`），一眼判断是整体站点故障还是个别车型问题。

### 详情页表格结构

| 表格 | 内容 | 布局 | 解析方式 |
|------|------|------|----------|
| Table 0 | 基本信息（商标/型号/企业/地址） | 交错 th/td 对 | 成对提取 |
| Table 1 | 尺寸参数（外形/轴距/质量/轮胎/其它） | 交错 th/td 对 | 成对提取 |
| Table 2 | 底盘信息 | 表头 + 数据行 | th→td 映射 |
| Table 3 | 发动机参数（型号/企业/排量/功率） | 表头 + 数据行 | th→td 映射 |
| Table 4 | 意见反馈 | — | 跳过 |

注：纯电车型的 Table 3 实际描述驱动电机，`功率(kw)` 字段映射为 `驱动电机峰值功率`。

### 卡点

**照片 URL 重复**：每张照片在 HTML 中出现两次（`<a href>` + 内部 `<img src>`），通过匹配 `查看原图` 锚文本去重。

**部分车型缺选装照片**：如特斯拉 Model Y 焕新版只有 2 张照片，归档中缺少 `选装照片1.jpg` 属正常。

**`--all-missing` 判定**：按车型 `.md` 是否存在判定（`data/vehicle_details/`）。

## 管线 04/05：车船税 / 购置税目录解析

```bash
# 下载附件（批次公示页第4个附件：车船税第XX批车型清单）
curl -L -o 车型清单.doc -H "User-Agent: ..." -H "Referer: https://www.miit.gov.cn/jgsj/zbys/qcgy/art/2026/art_xxx.html" "https://www.miit.gov.cn/cms_files/filemanager/.../xxx.doc"
# 转纯文本
textutil -convert txt -output 车型清单.txt 车型清单.doc
# 解析（相对 --output 落在 data/vehicle_tax/ 下）
python3 MIIT/scripts/04_parse_vehicle_tax.py \
  --input data/vehicle_tax/车型清单_第89批车船税.txt \
  --output 车型清单_第89批车船税 --batch "第八十九批" --date "2026-08-07"
```

### Doc 解析要点

- `.doc` 是 OLE2 二进制格式，用 macOS `textutil` 转纯文本
- Word 表格单元格用 `\x07` 分隔，每行是一个表格
- 空单元格从上一行继承值（Word 合并单元格行为）

### 分类识别（410 批重构核心）

**不要按位置映射分类，要按表头列签名识别。** 各批次 section 顺序可能不同、也可能缺段（410 批就没有「汽柴油重型货车」段），按位置映射会让后续所有分类错位。

`_detect_section()` 根据数据行表头列（如 `动力蓄电池组总质量` 带"组"=纯电商用车、`通用名称+产品型号+发动机排量(ml)`=插混乘用车、`燃料电池系统额定功率`=燃料电池等）识别所属分类，天然兼容缺段/顺序变化。

### 覆盖范围（重要口径）

车船税目录**只收录申请了减免的车型**，纯电乘用车、燃油车通常不在其中。每批命中率取决于该批申报结构：

- 409 批：17 款 watchlist 车型中插混/增程全命中
- 410 批：17 款中仅 4 款命中（问界M8 增程×2、猛士X700×2），其余 13 款纯电/燃油缺失属正常

缺失车型的电池容量/续航/通用名称可走**减免车辆购置税的新能源汽车车型目录**（另一公告）或 `model_name_map.json` 命名映射补。

### 产出物

| 文件 | 用途 |
|------|------|
| `data/vehicle_tax/车型清单_第89批车船税.json` | 结构化数据，含按分类/schema/品牌索引 |
| `data/vehicle_tax/车型清单_第89批车船税.md` | 可阅读文档 |

### 关键字段映射

通用名称、电池容量（`动力蓄电池总能量_kWh`）、纯电续航（`纯电动续驶里程_km`）、整备质量（`整车整备质量_kg`）等字段供 06/07 使用。

## 管线 07：参数宽表（derived）

```bash
python3 MIIT/scripts/07_build_wide_table.py --batch 410   # → data/wide_tables/wide_table_410.{csv,md}
python3 MIIT/scripts/07_build_wide_table.py --batch 410 --output-dir 自定义目录
```

- 输出：`data/wide_tables/wide_table_{batch}.csv` + `.md`（含衍生指标汇总、供应商覆盖结构、垂直整合分类）
- 新批次只需在 `workflow/batches.yaml` 登记 scan / 车船税文件名
- 字段口径与衍生指标说明见 `data/wide_tables/README.md`

## 管线 06：统一 Dataset（canonical 事实层）

```bash
python3 MIIT/scripts/06_build_vehicle_dataset.py             # → data/vehicle_parameters/
python3 MIIT/scripts/06_build_vehicle_dataset.py --batch 410 --output-dir /tmp/x   # 单批隔离输出
make miit-dataset
```

- 从 `workflow/batches.yaml` 登记的全部批次构建两张规范表，**一车型一行**，身份 `vehicle_record_id = {batch_no}:{model_code}`
  - `product_master`：车型身份主表（batch_no/model_code/brand/manufacturer/product_name/common_name/detail_url/publish_date/source）
  - `vehicle_parameter`：车型参数事实表（尺寸/轴距/整备/电池/电芯·总成供应商/电机/容量·续航/增程器/衍生指标/质量标记）
- 与 07 宽表的区别：宽表按配置展开（一配置一行），统一 Dataset 一车型一行，多配置保留原始串 + `variant_count` 标记
- 字段契约见 `workflow/schemas/product_master.schema.json` / `vehicle_parameter.schema.json`
- 口径说明见 `data/vehicle_parameters/README.md`

## 管线 03+04/05+06：EIDC confirmed

```bash
python3 MIIT/scripts/03_fetch_eidc_batch.py --batch 408     # source 抓取/解析/归档
python3 MIIT/scripts/06_build_vehicle_dataset.py             # canonical（Gov + EIDC 统一）
python3 MIIT/scripts/validate_eidc_batch.py                   # 每批 fresh 验收
```

- 输入：`data/eidc/batch_{401..408}/product_list.json`（fresh，eidc_parser 全量解析，含 `source_section`）
- 流程：`normalize model_code → classify source record → passenger scope gate → tax/purchase enrichment → build_eidc_record → canonical`
- 写入：`product_master` / `vehicle_parameter`，`source=eidc, stage=confirmed`，`observation_id={batch}:{model_code}:confirmed`
- **canonical scope**：仅 `vehicle_category == passenger_vehicle`（`model_code valid AND passenger`）进入；非乘用车完整保留在 `data/eidc/` source archive
- 超大附件（32MB 完整版目录）：`eidc_doc_extract.py`（olefile FIB 文本区提取）→ 04/05 parser
- legacy 导入已随迁移删除（见 `data/eidc/migration_eidc_fresh_rebuild.json`）

## 管线 03'+04/05+06：MIIT 正式公告 confirmed（主源）

```bash
python3 MIIT/scripts/03_fetch_miit_formal_batch.py --batch 409            # 定位→下载→解析→归档
python3 MIIT/scripts/03_fetch_miit_formal_batch.py --batch 409 --discover # 只搜索定位公告页
python3 MIIT/scripts/03_fetch_miit_formal_batch.py --batch 409 --url <URL># 显式指定公告页
python3 MIIT/scripts/06_build_vehicle_dataset.py                          # canonical（Gov+MIIT formal+EIDC 统一）
```

- 来源：`miit.gov.cn` 装备工业一司 → **文件发布** 栏目 `/jgsj/zbys/wjfb/`（正式公告，非拟发布公示）。
- 流程：`discover/fetch formal page → parse metadata → download road .doc → doc→txt`
  `→ eidc_parser.parse_road_products → product_list.json`（source record contract 与 EIDC 同构）。
- 写入：`data/miit_formal/batch_{N}/`，`import_manifest.json` 记 `source=miit_gov, stage=confirmed`。
- 附件与 EIDC 同源（同为 `miit.gov.cn/cms_files` 的「道路机动车辆生产企业及产品（第N批）.doc」），
  **解析层完全复用** `eidc_parser`；`miit_formal_source` 只负责 gov 栏目发现/页面/元数据。
- **canonical scope**：仅 `vehicle_category == passenger_vehicle` 进入；非乘用车完整保留在 source archive。
- 与 EIDC 定位：**MIIT formal = primary final source；EIDC formal = fallback / historical support**。
  同批同时存在时 canonical 取 MIIT formal（`MIIT formal > EIDC formal > Gov proposed`）。

### 数据集分类与入库版本（401–414）

项目按批次走过的入库路径划分为 [两个数据集](../README.md#按入库路径划分的数据集)：401–408 批走 EIDC 正式公告附件入库路径，409–414 批走工信部公示采集及报告路径。第 409 批补入正式公告后仍归在工信部公示采集数据集。

| 批次 | source | stage | 说明 |
|------|--------|-------|------|
| 401–408 | eidc | confirmed | EIDC 正式公告（全部 fresh rebuild） |
| 409 | miit_gov | confirmed | 项目优先采用已入库的 MIIT 正式公告（2026-08-13），同时保留公示归档 |
| 410–414 | miit_gov | proposed | 当前主表采用已入库的工信部新车公示 |

## source / stage 语义与 canonical merge

**`stage` 描述业务事实状态，`source` 描述来源，二者解绑：**

| 观测 | source | stage |
|------|--------|-------|
| MIIT Gov 新车公示（拟发布） | `miit_gov` | `proposed` |
| MIIT Gov 正式公告（`/jgsj/zbys/wjfb/`） | `miit_gov` | `confirmed` |
| EIDC 正式公告（miit-eidc.org.cn） | `eidc` | `confirmed` |

**canonical 事实优先级（`06`，`vehicle_record_builder.OBSERVATION_PRIORITY`）：**

```
MIIT formal (miit_gov/confirmed)  >  EIDC formal (eidc/confirmed)  >  Gov proposed (miit_gov/proposed)
```

`06` 的 canonical 由两步组成：

1. **formal confirmation matching**（`apply_formal_confirmation`）：
   - **strict fallback**：对每个 Gov proposed variant，按优先级找第一个存在前缀匹配基码的
     confirmed source；MIIT formal 无匹配才回落 EIDC formal。
   - **保留 variant 粒度**：命中的 Gov 记录保留**完整申报型号**（`XMA6500KREEVA1`）与
     `vehicle_record_id`，仅升级 `stage=confirmed` / `source` / `observation_id`；
     **一条 formal base code 可确认多个 variant**。
   - **字段只补缺**：formal 基码行是族级事实，只填 variant 的空字段，**绝不覆盖** variant 的
     具体字段（`product_name` / `detail_url` / 尺寸 / 电池 / 供应商 等保留 Gov 值）。
   - **consume matched base only**：只消费被命中的基码（同 batch、同 `model_code`，跨 source），
     避免低优先级同基码行重复，同时不"抢走"其他 variant 仍需的基码。
   - **formal-only**：未被任何 variant 命中的 confirmed 行原样保留，使用 `batch:base_model_code` 身份。
2. **exact-key dedup**（`merge_rows_by_key`）：仅收敛**完全相同** `vehicle_record_id` 的多 confirmed
   源（如 MIIT formal 与 EIDC formal 同基码）。不承担 variant 行级合并。

> 低优先级证据**不删除**：source archive（`data/`）完整保留；canonical 只在上述两步内收敛。

## 管线 08/09：报告

### 单品牌车型对比（05）

```bash
python3 MIIT/scripts/08_generate_brand_report.py \
  --batch 409 --brand 小米 \
  --output-dir batch_409/brand_report \
  --batch-label "第409批"
```

### 分类车型对比（06）

```bash
python3 MIIT/scripts/09_generate_category_report.py --batch 410 --category 一线新能源
python3 MIIT/scripts/09_generate_category_report.py --batch 410 --all --output-dir batch_410/category_report
```

> 相对路径的 `--tax-json` / `--output-dir` 自动落在 `data/vehicle_tax` / `reports` 下。

### 分类报告结构

```
reports/batch_410/category_report/
├── index.html              ← 4 个分类导航
├── 一线新能源.html          ← 零跑
├── 二线新能源.html          ← 领克/魏牌
├── 华为五界三境.html        ← 问界/智界
└── 硬派方盒子.html          ← 爱咖/猛士
```

### 车型合并规则

通过 `group_models()` 将同一车型的不同配置变体合并到一个卡片中，**名称优先级**：

1. 车船税 `通用名称`（逗号分隔时取第一个名称）
2. `model_name_map.json` 本地映射（车船税缺失车型的命名补充）
3. 仅移除型号末尾的动力类型标记及随后纯数字的版本号，保留型号中的其余字母和数字。相同基码只有一个已知名称时才共享该名称。
4. 基码没有已知名称时使用基码。有多个已知名称时，未命名车型使用完整申报型号。

### 车型名称映射（workflow/model_name_map.json）

车船税不含纯电/燃油车型，其市场名称通过公开报道检索沉淀到本地映射表：

```json
{"models": {
  "FZ7000BEVB05K": {"name": "零跑B01", "confidence": "medium", "note": "4490mm 与B01申报吻合"},
  "CC6530DC21HABEV": {"name": "魏牌V9X", "confidence": "high", "note": "5299/2025/3150 与V9X完全吻合"}
}}
```

- 每条含 `name / confidence / note`（尺寸依据、报道来源）
- `confidence`: high=尺寸完全吻合+媒体命名 / medium=尺寸吻合 / low=待确认（兜底写 `{品牌}新车型(今日刚公示,无公开名称)`）
- 命名来源：车家号 / 网易 / 新浪 / 汽车之家 / 腾讯等公开报道，按型号+品牌搜索验证，用尺寸交叉确认

### 参数提取（report_common.extract_all_params）

**来源优先级**：`.md` 表格行 > 车船税 JSON > `.md` 的「其它」字段正则解析

| 参数 | 主要来源 | 回退来源 |
|------|----------|----------|
| 长/宽/高/轴距 | `外形尺寸(mm)` | `外形尺寸` |
| 申报动力形式 | `新能源类型` | `燃料种类` |
| 驱动电机 | `驱动电机峰值功率(kW)` | `功率(kw)` |
| 电池类型 | `储能装置种类` | 从「其它」正则提取 |
| 电芯及电池总成 | `电池单体/总成企业` | 从「其它」正则提取 |
| 电池容量/续航 | 车船税 JSON | — |
| 座位数 | `额定载客(人)` | `额定载客（含驾驶员）（座位数）` |
| 整备质量 | `整备质量(kg)` | `整备质量` / 车船税 |

## 统一配置（workflow/batches.yaml）

脚本只从 `batches.yaml` 读取批次信息，消灭"脚本 A 写一次 batch 信息 / 脚本 B 又写一次 / 文件名再隐含一次"：

```yaml
409:
  notice_date: 2026-07-07
  archive_date: 2026-07-13
  page_id: 49d24aca2b7f42e599691da4cc329220
  index: xcpgs409dwdwe233
  vehicle_tax_batch: 88
  scan_file: scan_batch_409.md
  tax_file: 车型清单_第88批车船税.json
```

## API 技术要点

### 反爬绕过

- 必须设置 `Referer`、`X-Requested-With`、`User-Agent` 三头
- 首次访问需先 GET index.html 做 cookie priming
- JSON 需紧凑序列化（`separators=(",", ":")`）
- 详情页可用 `requests` 直接抓取（加 Referer 即可）

### 频率限制

| 操作 | 间隔 |
|------|------|
| 品牌搜索（API） | 隐式（API 自带） |
| 详情页/照片抓取 | 0.8~1.5s 随机（脚本内） |
| 附件下载 | 建议 1s+ |

### 数据格式

- 搜索 API 返回 JSON，`data.html` 为 HTML 片段
- 详情页为静态 HTML，含 5 个有效 `<table>`
- 表格布局分两种：交错 th/td 对 / 表头+数据行
- 照片链接为 `/cms_files/filemanager/datainfo/cpgs/{hash}@{size}.jpg`
- 批次公示页在 `https://www.miit.gov.cn/jgsj/zbys/qcgy/` 栏目下，附件 4 为车船税 doc

## 历史勘探记录

> 以下记录了最初探索 MIIT 页面结构和 API 的过程，供参考。

### 页面结构发现

公告页 (`art_xxx.html`) 只是一个包装壳，真正的数据在一个 iframe 中：
`https://www.miit.gov.cn/datainfo/dljdclscqyjcpgg/xcpgs409dwdwe233/index.html`

### API 发现

通过 Playwright network_requests 定位到搜索请求，核心 API：
`/api-gateway/jpaas-publish-server/front/page/build/unit`

### 已解决的卡点

| 卡点 | 现象 | 解法 |
|------|------|------|
| API 403 | `requests.get()` 返回 403 | 加 Referer/X-Requested-With/UA 头 |
| 紧凑 JSON | 部分搜索字段 403 | `separators=(",", ":")` |
| 列数不对 | 解析结果为空 | 确认 6 列顺序 |
| 重复数据 | 同一品牌通过 CPSB+QYMC 搜出重复 | 按 `cpxh` 去重 |
| JSON 转义 | HTML 中 `\"` | `json.loads()` 还原 |
| 照片 URL 转义 | href 匹配不到 | 先还原 HTML |
| 其它字段 | 电池/电机信息隐藏在长文本中 | 正则提取 |
| Read timed out | 抓详情页超时且脚本卡死 | 失败分类 TRANSIENT_ERROR + 有限重试 + checkpoint，不再拖死整批 |
| 车船税解析错位 | 批次缺某分类段导致后续全错位 | 按表头列签名识别分类，不按位置映射 |
| 纯电/燃油车型无名称 | 车船税目录不含，报告显示空基名 | `model_name_map.json` 命名映射补 |

## 后续可扩展

- 多批次对比（409 vs 410）
- 新增车型 vs 改款车型自动标识
- 差异增量通知（飞书/webhook）
- 车船税 schema 自动推断
- 报告模板可配置（商用车 vs 乘用车）
- 纯电车型容量/续航：接入减免车辆购置税的新能源汽车车型目录
- `model_name_map.json` 自动更新（公示后跟踪媒体报道自动补充命名）

## 06 的跨批次车型身份索引

两张规范表继续按 `vehicle_record_id` 保留批次版本。06 同时输出 `vehicle_identity` 和 `vehicle_catalog`。按市场车型、完整型号、覆盖批次查询时使用这两张派生表。详情见[车型身份体系](docs/车型身份体系.md)。已有数据可执行 `make miit-identity` 单独刷新，公示和正式状态不变。
