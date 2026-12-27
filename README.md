# AI4S 科研信息工作台

这是集成电路科研信息工作台的完整源码。已有公开页面位于 [GitHub Pages](https://beesoven-star.github.io/ai4s-demo/)。本地运行可使用采集、资料整理、技术专题和模型设置。

- **热点与技术观察**提供本周简报、今日观察、技术跟踪和双榜单。热点关注度榜按独立媒体覆盖统计，提供近 7 天和近 30 天窗口。近 30 天榜单最多显示前 50 条。
- **技术专题与评价**汇集进展、原始资料和评价，按证据情况生成定性结论或评分。
- **每日发现**支持新闻及文献的采集、筛选、详情阅读，以及收藏和阅读记录。
- **标准进展**汇总 UCIe、PCIe 和 JEDEC HBM、DDR 的正式版本、发布状态与历史记录。本地服务定期核对官方来源，公开版展示最近发布的快照。
- **在研问题**可以收录相关性分析中的候选问题并查看匹配资料。公开版问题保存在当前浏览器，使用公开文献和新闻快照。

## 任务研判

- **[任务部署与攻关](docs/ic-planning.md)**　分别查看在研任务、已有研究的延伸方向和前沿问题。打开建议可查阅选题依据、验证方法和验收指标，确认后再拟定任务。
- **[任务匹配](docs/ic-team-matching.md)**　按任务目标和指标检索论文、项目及队伍成果，在指标对照表中查看推荐依据。安装本地检索依赖和模型后，可用 Haystack 补充多指标检索。排名变化不会直接改变证据等级。
- **[论文与成果核查](docs/paper-evidence.md)**　从指标回查论文中的实验条件、实测结果和作者贡献。复用成果时，按新任务重新核对条件。论文署名只能说明参与关系，实际分工需要另有依据。详见[成果与附件采集](docs/work-collection.md)。
- **[调研对象筛选](docs/visit-feedback.md)**　按方向、任务或指标筛选，查看调研理由和具体问题。勾选对象后可导出拜访清单和会见材料。
- **人和机构**　在能力卡中查看科研成果、[项目经历](docs/ic-projects.md)和公开出处。[论文署名线索](docs/ic-subject-leads.md)单独核对。

仓库包含公开示例。个人任务、联系记录、模型密钥、本地数据库和模型权重均不随源码分发。联网分析需自行配置模型服务。配置后，采集或任务变动会触发本地检查，必要时自动调用模型更新建议，可能消耗 API 额度。若仅需手动研判，启动前设置 `DNEWS_PLANNING_AUTO=0`。

## 公开演示与源码下载

[公开演示](https://beesoven-star.github.io/ai4s-demo/)使用已筛选的公开快照。可打开 [RTL](https://beesoven-star.github.io/ai4s-demo/#/task-matching/rtl) 和 [HBM](https://beesoven-star.github.io/ai4s-demo/#/task-matching/hbm) 示例，查看指标对照和[调研对象](https://beesoven-star.github.io/ai4s-demo/#/visit-screening)。选定的承担队伍保存在当前浏览器，拜访清单使用临时选择。新建任务、更新证据和实时匹配需要启动本地服务。

在 GitHub 上下载时请选择 `codex/workbench-source` 分支。使用 Git 可以直接运行以下命令。

```sh
git clone --branch codex/workbench-source --single-branch https://github.com/Beesoven-star/ai4s-demo.git
cd ai4s-demo
```

## 在本地运行

使用 Python 3.12 或更新版本和 Node.js 22。在仓库根目录执行以下步骤。

### Windows PowerShell

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
npm.cmd --prefix web ci
npm.cmd --prefix web run build
.\.venv\Scripts\python.exe .\scripts\ic_preview_server.py
```

### macOS 或 Linux

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
npm --prefix web ci
npm --prefix web run build
.venv/bin/python scripts/ic_preview_server.py
```

如需本地语义检索和重排序，请在同一虚拟环境中安装 `requirements-team-matching.txt`，运行 `python scripts/install_team_models.py` 下载模型，再运行 `python scripts/install_team_models.py --verify` 校验。详见[本地部署与复核](docs/ic-team-matching.md#本地部署与复核)。

打开 [本地工作台](http://127.0.0.1:8001/)。首次启动会创建自己的资料库。可在「每日发现」的「采集管理」查看来源、调整时间或手动采集。需要自动整理简报、新闻和论文要点、技术专题及评价时，在「设置」中配置自己的模型 API。

本地服务运行期间，默认每天北京时间 08:00 采集新闻和论文，新闻约每三小时补查一次。关闭服务会停止本地定时任务。库文件、密钥、收藏和工作文档由各使用者在本地保存。

## 检查安装与匹配流程

- 在已安装依赖的 Python 环境运行 `python -m pytest -q`。安装前端依赖后，运行 `npm --prefix web run verify:pages`、`npm --prefix web run verify:judgment`、`npm --prefix web run verify:experiments` 和 `npm --prefix web run verify:visits`，可核对公开数据、指标、实验记录和拜访清单。
- 需要批量读取 PDF 时，按[论文证据说明](docs/paper-evidence.md)安装 `requirements-paper-evidence.txt`。检索和模型对比工具的环境及复现步骤见[匹配实验说明](scripts/matching_compare/README.md)。
- 公开快照不包含本地数据库。重建自己的任务对照时请先准备本地资料，保留原始文献与指标作为核对依据。

## 代码与说明

- `src/` 包含后端、采集和整理任务。
- `web/` 包含前端与公开展示样本。使用 `npm --prefix web run build:pages` 构建静态展示。
- `resources/` 包含公开来源配置、专题目录和展示所需的固定资料。
- [集成电路自动观察流程](docs/ic-observation-workflow.md)说明采集、发布、跟踪和评价逻辑。
- [技术观察记录](docs/ic-technology-briefing.md)保存首版选材和评价口径。

项目沿用 [MIT 许可证](LICENSE)。
