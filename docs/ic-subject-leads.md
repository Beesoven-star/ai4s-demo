# 人和机构中的论文线索

在「人和机构 → 论文线索」选择核对结果。可按姓名、机构名称、别名或 OpenAlex 编号查找。初始列表只列待核项。点开一条记录，会先看到有疑点的论文及两边的原始署名。

## 这些数字怎么读

线索按作者或机构编号汇总。同一篇论文可以关联多条线索，同一作者也可能有多个编号。核对只回答这篇论文署了谁、发表时列了什么单位。现任职务、具体分工、技术能力和拜访优先级需要另查。

| 核对结果 | 含义 |
| --- | --- |
| 待核对 | 缺少依据或不同资料之间有冲突。若已有卡片，保留原卡，并提示尚存疑点。 |
| 已核署名 | 本批相关论文的姓名与单位可以核对，暂存为线索。 |
| 已关联卡片 | 核对通过且可以对应到原有卡片或本次新建的论文署名卡。 |

2026 年 12 月 17 日的首轮核对覆盖 4,930 条线索，其中 4,688 条作者记录、242 条机构记录。1,546 篇论文共涉及 10,514 条署名关系。2,986 条已核署名，305 条核对通过且关联卡片，1,639 条仍需补证。已有卡片但仍有疑点的 99 条计在待核对中。手工核对入库后，记录会转入已建档。新增、修改或移除论文依据后，对应线索需重新核对。

## 证据如何使用

- 数据来自 JSSC、TCAD 和 ISSCC 中有中国内地机构署名的题录。按 DOI、题名和会刊比对 [OpenAlex](https://openalex.org/) 与 [Crossref](https://www.crossref.org/)。两者可能引用相同的出版数据。
- 按作者逐一对照原始署名和单位，用 [ROR](https://ror.org/) 核对机构及其名称。不能把合作者的单位当作本人的单位，也不把院系、实验室和大学任意合并。
- 核对 [ORCID](https://orcid.org/) 公开成果中的论文 DOI。公开清单缺项不等于否认作者身份。遇到同名、重号或多编号时，只有公开姓名、单位及整组论文都能对应，才单独确认本批署名。保留原编号，不擅自合并个人档案。
- 仅凭同名不关联人物卡。新建作者署名卡需有至少 3 篇不同论文且存在唯一共同署名机构，至少 1 篇发表于 2025 年或之后，至少两篇的作者编号一致，至少一篇对应的 DOI 见于该编号的公开成果。新建机构署名卡需有至少 3 篇署名依据、有效机构登记及核实过的中文名称和所在地。新卡保留 3 篇论文作为 C 级线索，全量记录在核对明细中。不会直接提高拜访优先级。

## 本地复查

下次核对用新的日期目录。取得公开元数据的步骤只向外查询公开论文、机构和作者编号。个人资料只保存核对所需的署名和本批 DOI 对应的论文编号。中断后可用同一目录续查。若本地论文范围已变化，使用新目录，避免复用旧范围内的公开成果匹配结果。

```powershell
$day = Get-Date -Format 'yyyy-MM-dd'
$folder = ".runtime/lead-review-$day"
.venv/Scripts/python.exe scripts/fetch_subject_lead_metadata.py --metadata $folder
.venv/Scripts/python.exe scripts/fetch_subject_lead_metadata.py --metadata $folder --offline
.venv/Scripts/python.exe scripts/audit_subject_leads.py --metadata $folder --as-of $day --report "$folder/preview.json"
```

只读预览会列出每项结论、来源编号、署名、机构和拟新增的卡片。确认范围后使用以下命令写入。执行前创建并校验 SQLite 备份，卡片只新增，原卡及原始依据不改写。核对记录按线索编号更新。

```powershell
.venv/Scripts/python.exe scripts/audit_subject_leads.py --metadata $folder --as-of $day --report "$folder/applied.json" --apply
```

首轮快照在本地 `.runtime/lead-review-1217`，报告为 `applied.json`，写入前备份为 `before-apply-20261217-222039-577529.sqlite`。离线重复核对这一批时，选用该目录，核对日期设为 `2026-12-17`。
