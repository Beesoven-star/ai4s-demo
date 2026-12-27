# AI4S 工作台的任务匹配对照实验

## 在隔离副本重建任务

工作台已将 Haystack 接入多指标检索。以下复核走实际的建项、证据核对、队伍对照和调研筛选流程。原有多引擎实验仍保留独立的基线。两种入口均不会把本轮核对意见作为检索输入。

使用新目录运行。可以给每次 `recreate` 传入相同的一组 `--task`。默认使用当时任务库的全部有效任务。

```powershell
$py = '.venv/Scripts/python.exe'
$root = '.runtime/rebuild-' + (Get-Date -Format 'yyyyMMdd-HHmmss')
& $py -m scripts.matching_compare.snapshot "$root/snapshot"
& $py -m scripts.matching_compare.recreate "$root/snapshot" "$root/on" --with-survey
& $py -m scripts.matching_compare.recreate "$root/snapshot" "$root/off" --without-haystack
& $py -m scripts.matching_compare.recreate "$root/snapshot" "$root/original" --existing
$seed = $env:PYTHONHASHSEED
try {
    $env:PYTHONHASHSEED = '83'
    & $py -m scripts.matching_compare.recreate "$root/snapshot" "$root/repeat"
} finally {
    $env:PYTHONHASHSEED = $seed
}
```

每次运行会给工作台一份可写的临时副本，检查任务目标、指标顺序、条件和负责人，再按新编号重建和核查。实际任务数据库保存在各次运行的 `tasks.sqlite`，库内也保留原任务。不会修改正式库或创建拜访记录。指定 `--existing` 则仅核对原任务，不生成新数据库。临时副本与完整结果包含本机资料，请只在本机使用。

重建后的 `results.json` 含公开材料、分工原文、候选名单和逐指标结果。启用 `--with-survey` 后还会校验调研筛选与可加入清单的每一对主体、成果。比较时把“有可追溯成果”“有独立队伍”“有调研线索”分开。范围、原始数据库或复跑输出不同，发布校验会失败。

如有修改前在同一批源数据上保存的重建结果，执行下列命令可生成 HTML 和 CSV。若仅比较当前版本的开关，用前三次运行的 `results.json` 即可，无需伪造历史数据。

```powershell
& $py -m scripts.matching_compare.integration_report "$root/on" "$root/off" "$root/repeat" "$root/before" "$root/report" --existing "$root/original"
```

报告的 `--existing` 参数可单独比较原任务和新任务的依据、队伍、调研对象及对应成果。原任务可以优先保留已登记的工作，精读顺序和参考段落允许不同。单项任务不启用补充检索，会检验回退结果与关闭渠道时一致。若依赖不可用或检索出错，则停止发布，以免将故障当成实验结果。

可选的 `--notes` 只在生成报告时读取。每条说明的键由任务范围、指标、条件和所引原句计算，证据发生变化时需要重新核对。原始实验的快照有代码指纹保护，切换代码版本后需在相同输入上另建快照。

## 比较多种检索方法

在项目根目录运行。入口为 `python -m scripts.matching_compare.run`。程序按工作台现行任务、目标、指标及继承条件自动构造整任务与逐指标查询。默认使用 IC 工作台当前全部任务，可多次指定 `--task`。若换其他业务领域，需要适配工作台的数据库和候选导出层。评测在独立目录中完成。结果解释见[对照口径与限制](PROTOCOL.md)。

### 首次配置独立的评测环境

以下按 Windows x64、CPython 3.12.6、CPU 编写。主环境继续使用项目现有依赖和本地 E5、BGE 模型。可用 `& $py scripts/install_team_models.py --verify` 验证。若在空环境初始化工作台，先安装项目的 `requirements.txt` 与 `requirements-team-matching.txt`，再运行 `scripts/install_team_models.py`。第三方依赖单独安装，以免覆盖工作台的 tokenizers 与 NumPy。首次准备时需要获取公开代码、依赖和模型，正式评分不发送任务或资料库到外部。

```powershell
$root = '.runtime/matching-compare'
$py = '.venv/Scripts/python.exe'
& $py -m venv "$root/venv"
$ext = "$root/venv/Scripts/python.exe"
& $ext -m pip install -r scripts/matching_compare/requirements-compare.txt
& $ext -m pip check
git clone https://github.com/openreview/openreview-expertise.git "$root/openreview-expertise"
git -C "$root/openreview-expertise" checkout --detach 6cdce79e97bc924350e12d825f59f902019f0159
& $ext -m scripts.matching_compare.get_models "$root/weights"
& $ext -m scripts.matching_compare.get_models "$root/weights" --translation
```

- [OpenReview Expertise 固定版本](https://github.com/openreview/openreview-expertise/tree/6cdce79e97bc924350e12d825f59f902019f0159/expertise/models) 直接使用官方 `EnsembleModel`，本地装载 SPECTER2 August 2023 与 SciNCL。模型清单、版本与校验值见 [models.json](models.json)。只导入模型代码，不需要 OpenReview 服务账号。
- Haystack 2.31.1 采用内存文档库、BM25Okapi、E5 与 [DocumentJoiner](https://docs.haystack.deepset.ai/docs/documentjoiner)。附加的多方案合并使用同一组件的等权倒数排名融合。关键词分词适配只复用工作台既有词表。
- [Helsinki-NLP 自动英译](https://huggingface.co/Helsinki-NLP/opus-mt-zh-en) 仅用于附加语言排查，见 [translation.json](translation.json)。固定相同文档，翻译查询，保留自动译文。未按案例修改术语。

### 在同一份资料上对照

先用本地工作台准备资料、队伍和待查任务。公开演示的网页文件不能代替原始数据库。以下命令会读取当前任务，保存输入快照，再用同一份快照复跑。只测部分任务时，两次命令均附加相同的 `--task 任务ID`，可重复使用。每批实验使用新的结果目录。

```powershell
$root = '.runtime/matching-compare'
$py = '.venv/Scripts/python.exe'
& $py -m scripts.matching_compare.run "$root/new-01" --timing
& $py -m scripts.matching_compare.run "$root/new-02" --snapshot "$root/new-01-snapshot" --cold --second "$root/new-01" --timing
& $py -m scripts.matching_compare.run "$root/new-02" --check-only --second "$root/new-01"
```

最后一条命令只复核已有结果并生成报告。默认输出在结果目录下的 `report/匹配方案对照.html`，可用 `--out` 更改。可选的 `--notes` 仅供生成报告使用。原文证据、机构归属和实验条件需分别核对，检索排名本身不证明任务达标。

## 复核路径

| 模块 | 检查内容 |
| --- | --- |
| `snapshot`、`prepare` | 读取 SQLite 一致快照，校验源码、资源和模型，导出任务与材料。单独保留队伍与成果的精确绑定、题目和参照。 |
| `vectors`、`haystack_local`、`expertise`、`translate` | 对每种材料视图复用同一批输入。外部引擎只用公开材料和查询，不读取评分参照。 |
| `workbench`、`metrics` | 调用原检索函数并在子进程单换一项组件。按国内队伍首篇成果、国内成果、优先排序和首次精读分别计数。输出 `evaluation.json` 和 `controls.json`。 |
| `affinity_check`、`batch_check` | 从两路模型向量复算原始余弦、归一化和队伍分数，再逐个问题重放官方评分。 |
| `expand`、`sensitivity`、`fusion`、`source_order`、`latency` | 查询扩展、历史标记、等权融合、材料顺序与可选耗时对照。独立于 10 组主试验，不用诊断结果修正主试验。 |
| `verify`、`publish` | 重算名次、证据资格和汇总，检查随机对照与复跑差异。生成 `validation.json`、去掉方案名和分数的 `reading-pool.json`、`published.json` 和离线网页。 |

只在本地保留数据库快照、缓存、候选与核对明细。它们位于 Git 忽略的 `.runtime` 下，不应直接放入公开仓库。应用版本、资源或任务内容改变后使用新的快照。准备替换前，建议对未参与开发的新任务封存标签，按各方法前列候选的并集做独立盲评，分开记录新增合格队伍、引用与指标不符、漏掉既有可对照队伍以及核实成本。

```powershell
& $py -m pytest -q tests/test_matching_compare.py tests/test_team_retrieval.py tests/test_judgment_team_fit.py tests/test_judgment_team_search.py tests/test_indicator_retrieval.py
```
