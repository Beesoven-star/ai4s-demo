# 按专题补充国内论文证据

从项目根目录在装有项目依赖的 Python 环境中执行。使用独立运行目录保存每次检索的清单、元数据和审计记录。目录包含本地姓名及证据，只用于本地核对。

```powershell
$env:DNEWS_RESEARCH_DOMAIN = 'ic'
$env:DNEWS_DISCOVERY_DB = "$PWD/news-data/discovery-ic.sqlite"
python scripts/run_ic_gap_review.py .runtime/gap-next --target 10 --limit 10 --apply
```

不加 `--apply` 时只做试算。新运行目录会汇总已建档国内作者尚未关联的论文，并对 A/B 级单位不足目标值的专题主动搜索。每个专题先查 OpenAlex，检索失败时查 Crossref。搜索只发送公开的检索词，逐篇按 DOI 查询并读取公开出版页和开放论文。检索短语位于 `QUERIES`，新增专题时同步维护。预设数值可按需调整。

传入 `--csv` 时只核对指定清单，列顺序与 `expand_ic_campus.py --queue` 一致。同一运行目录重新执行会复用清单和已经取得的记录，补抓缺失来源。加 `--offline` 仅使用缓存。若需查询新的论文请改用新目录。脚本不自动设定执行时间。

只有出版方与 OpenAlex 的 DOI、题名、作者及国内署名匹配才允许关联。院系从 `resources/ic_gap_units.json` 读取已核名映射。新增个人要求不同 DOI 至少两篇、同一具体单位、姓名、作者标识和 ORCID 一致，并检查已建档同名及冲突记录。已有作者无出版方 ORCID 时需有历史署名或具体院系印证。只核实署名时按 C 级记录。预印本用 DataCite、OpenAlex 和论文首页的姓名与单位标记互证。

`manifest.json` 是固定任务，`errors.json` 记录未成功的元数据请求，`search-errors.json` 记录专题搜索异常。预览看 `preview.csv`，首次入库看 `result.csv`，每次有写入时保留 `committed-*.json` 及写入前 SQLite 备份。复跑零变更时结果另存 `unchanged.csv`。不要同时对同一运行目录启动多个进程。

## 实验结果与测试条件

安装 requirements.txt 中的 pypdfium2 后，联网运行会获取开放论文、出版方摘要与索引摘要。experiments.json 按 DOI 保存候选句、页码、材料类型和复核状态。索引摘要仅用于发现线索或复核已经人工查过的出版页。

原文中唯一且明确的自述结果可按严格句式提取平台、配置、数值及单位。多条件、跨句和表格结果要复核原文，在 resources/ic_experiment_reviews.json 登记条件、数值锚点、实验范围、定位和原文指纹。复跑时校验题名、DOI、原文版本和锚点。证据通过且国内主体匹配后可写入 B 级。已有同一 DOI、同题名的唯一 C 级记录可原位补充。脚本不会授予 A 级或自动判定任务指标达标。

本地新建任务和能力卡通过 benchmarks 读取条件和边界。任务对照的相关实验按来源去重。作者 ORCID 只用于核实身份。试算后检查 CSV 中的本轮写入等级，实验复核列仅表示论文层面的核对结果。
