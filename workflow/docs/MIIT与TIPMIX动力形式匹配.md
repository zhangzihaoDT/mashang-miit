# MIIT × TIPMIX 车型与动力形式匹配

## 用途与口径

将 `data/vehicle_parameters/pilot_parameters.csv` 中的 MIIT 车型申报，与平级 `mashang-service` 的 TP&MIX-ways `model_monthly.parquet` 对照，识别已有上险记录的车型-动力组合。

统计单位是车型与动力形式组合，以 `vehicle_id + energy_type` 为唯一键。同车型、同动力的多条申报合并为一行。TIPMIX 只纳入 `model_monthly` 中实际存在的行；不使用品牌表或聚合到品牌级。

动力形式语义映射由 [`../miit_tipmix_matching.yaml`](../miit_tipmix_matching.yaml) 维护。增程优先映射到 TIPMIX `增程型电动`，不可因二者都属于新能源而映射到 `插电式混合动力`。HEV 源值包括 `混合动力(HEV)`，映射到 `非插电式混合动力`。

车型名称匹配先做 NFKC、大小写、空白及常见标点归一。品牌要求一致，仅应用配置里的显式别名（当前问界 → AITO、爱咖 → iCAR）。精确命中要求 MIIT 车型名称等于 TIPMIX `model` 或 `sub_model`；同品牌和动力形式下只有前缀或包含关系的名称列为待复核候选。候选不自动算命中，不做跨品牌猜测。

## 执行

在 MIIT 仓库根目录运行。默认使用平级 mashang-service 的 `.venv`（需要 `pandas` 和 `pyarrow` 读取 Parquet）：

```bash
make miit-tipmix-match
```

默认读取：

- `data/vehicle_parameters/pilot_parameters.csv`
- `../mashang-service/dataset/TP&MIX-ways/parquet/model_monthly.parquet`
- `workflow/miit_tipmix_matching.yaml`

可以使用 `--miit`、`--tipmix`、`--rules`、`--data-dir`、`--report-dir` 覆盖路径；直接运行脚本时请使用装有 `pandas`、`pyarrow` 和 `PyYAML` 的 Python：

```bash
../mashang-service/.venv/bin/python scripts/match_miit_tipmix.py --data-dir data/cross_source_matches/miit_tipmix --report-dir reports/miit_tipmix_match
```

脚本只读两边数据及规则。中间表写到 `data/cross_source_matches/miit_tipmix/`，浏览报告写到 `reports/miit_tipmix_match/`：

- `data/cross_source_matches/miit_tipmix/vehicle_energy_match.csv`：逐车型与动力形式组合的精确、待复核或未匹配结果及候选，是供下游读取的中间表。
- `data/cross_source_matches/miit_tipmix/manifest.json`：规则版本、来源路径、SHA-256、映射和计数摘要。
- `miit_tipmix_match.md`：便于人工浏览的明细报告。

中间表为精确匹配行提供 `tipmix_cumulative_sales`（TIPMIX 快照内截至最新月的累计上险量）、`tipmix_latest_month_sales`（最新月上险量）和 `tipmix_sales_through_month`（数据截止月）。按精确命中的 TIPMIX 品牌、车型、子车型和燃料组合汇总月度原始行，每个组合只计入一次。待复核和未匹配行的销量留空。精确匹配车型在最新月没有记录时，当月销量也留空。

数据范围由输入资产决定。MIIT 或 TP&MIX-ways 有增量，或规则变更后，重新运行命令即可刷新表。表以唯一 `vehicle_id + energy_type` 为键，每次从最新快照重算后原子替换，新增组合会进入表，已变化或消失的组合不会留下重复/陈旧行；manifest 的输入 SHA-256 可用于确认所用快照。当前规模很小，采用完整重算来实现安全的增量刷新。该步骤不属于 canonical 数据集构建，不修改 MIIT 身份表或 TP&MIX-ways 数据。

## 当前本地快照基线

2026-12-08 本地运行结果：85 个车型与动力形式组合，其中 12 个精确匹配、8 个待复核、65 个未匹配。结果文件由脚本生成，不应手工改动；基线会随两边数据快照更新而变化。
