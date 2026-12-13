"""Register the 2026-12-10 A03 RTL verification and HBM evidence review."""

from contextlib import closing
from datetime import datetime
from pathlib import Path
import sqlite3
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src import research_subjects as store


REVIEWED_ON = '2026-12-10'
THEOREMV = 'https://arxiv.org/html/2611.36857v1'
TOKENSTACK = 'https://arxiv.org/html/2605.05639v2'


def source(title, url):
    return {'title': title, 'url': url}


def result(title, year, role, stage, *sources):
    return {'title': title, 'year': year, 'role': role, 'stage': stage, 'sources': list(sources)}


def card(card_id, kind, name, aliases, city, topics, summary, sources, results, *, affiliation=None):
    return {
        'id': f'review-rtl-hbm-{card_id}', 'kind': kind, 'name': name, 'aliases': aliases,
        'city': city, 'topics': topics, 'summary': summary, 'identitySources': list(sources),
        'sources': sources, 'results': results, 'reviewedOn': REVIEWED_ON,
        **({'affiliation': affiliation} if affiliation else {}),
    }


CARDS = [
    card('xiangshan', 'team', '香山处理器团队', ['香山团队', '北京开源芯片研究院', 'XiangShan', 'DiffTest'], '北京', ['rtl'],
         '建设和维护香山 RISC-V 处理器的开源功能验证基础设施。项目由中科院计算所牵头发起，后由北京开源芯片研究院围绕香山联合开发。',
         {'project': source('北京开源芯片研究院香山项目页', 'https://www.bosc.ac.cn/xs'),
          'report': source('香山双周报第 109 期', 'https://docs.xiangshan.cc/zh-cn/latest/blog/2026/08/19/biweekly-109/')},
         [result('香山 DiffTest 与 NEMU 参考模型', 2026, '团队建立逐指令体系结构状态比对框架，用于处理器功能回归和问题定位。', '开源工程实践', 'report')],
         affiliation='北京开源芯片研究院联合开发项目'),
    card('hkustgz-lyu', 'team', '香港科技大学（广州）Yangdi Lyu 团队', ['港科大广州 Lyu 团队', 'SnapFuzz', 'FineGrainedFuzz'], '广州', ['rtl'],
         '开展处理器 RTL 模糊测试、符号执行和半形式验证。团队页面列出 Rocket、BOOM、香山等开源 RISC-V 测试对象。',
         {'team': source('港科大（广州）团队研究方向', 'https://personal.hkust-gz.edu.cn/yangdilyu/research.html'),
          'publications': source('港科大（广州）团队公开成果目录', 'https://personal.hkust-gz.edu.cn/yangdilyu/publications.html'),
          'code': source('FineGrainedFuzz 团队代码仓库', 'https://github.com/HKUSTGZ-MICS-LYU/FineGrainedFuzz')},
         [result('Fine-Grained Code Analysis for Processor Fuzzing', 2026, '团队在 DATE 发表面向处理器的细粒度代码分析方法并开源代码。', '公开论文与开源实验', 'publications', 'code'),
          result('SnapFuzz：基于 RTL 快照的处理器模糊测试', 2026, '团队将 RTL 快照用于处理器仿真测试，成果目录标注 ICCD 2026。', '会议录用与公开研究介绍', 'publications', 'team')],
         affiliation='香港科技大学（广州）微电子学域'),
    card('ustc', 'institution', '中国科学技术大学', ['中国科大', '中科大', 'USTC'], '合肥', ['rtl'],
         '参与 QiMeng-TheoremV 合作研究，公开评估包括开源浮点单元、卷积数据通路和 RISC-V 核的形式等价证明。',
         {'paper': source('QiMeng-TheoremV 预印本及作者单位', THEOREMV)},
         [result('QiMeng-TheoremV：RTL 与参考模型的形式等价证明', 2026, '第一作者列有中国科学技术大学和中科院计算所处理器芯片全国重点实验室双署名，另有中国科大合著者。', '预印本与开源基准评估', 'paper')]),
    card('jishou-cee', 'institution', '吉首大学通信与电子工程学院', ['吉首大学'], '吉首', ['rtl'],
         '公开成果覆盖 RISC-V SoC 级验证平台，结合 Verilator 软件验证和 FPGA 硬件验证。',
         {'paper': source('《信息技术与信息化》论文正文', 'https://www.sdie.org.cn/staticjt/upload/file/20251028/1761643011389722.pdf#page=1')},
         [result('基于 RISC-V 处理器的软硬件联合验证平台设计与实现', 2024, '论文所列作者均署名该学院，正文记录仿真和 FPGA 验证。', '仿真与 FPGA 原型', 'paper')]),
    card('univista', 'institution', '上海合见工业软件集团股份有限公司', ['合见工软', 'UniVista', 'UVS+'], '上海', ['rtl', 'hbm'],
         '公开产品覆盖数字 RTL 仿真、回归测试管理及高速存储接口 IP，可分别作为验证工具和接口对接的候选。',
         {'uvs': source('合见工软 UVS+ 产品页及发布记录', 'https://www.univista-isg.com/site/product_detail/441'),
          'ip': source('合见工软 2026 年高速接口 IP 公开披露', 'https://www.univista-isg.com/site/news_detail/599')},
         [result('UVS+ 数字仿真器', 2025, '公司发布自研数字仿真器，产品页列有 Verilog、SystemVerilog 和 UVM 支持。', '厂商产品发布', 'uvs'),
          result('HBM4E/3E 存储接口 IP', 2026, '公司在公开产品矩阵中列出 HBM4E/3E 接口 IP；该条记录覆盖接口层。', '厂商产品矩阵披露', 'ip')]),
    card('xepic', 'institution', '芯华章', ['X-EPIC', 'GalaxSim', 'GalaxFV'], '南京', ['rtl'],
         '数字验证 EDA 工具企业。公开资料覆盖数字仿真、FPGA 验证及高层等价检查。',
         {'directory': source('南京航空航天大学资源中心企业与产品资料', 'https://icc.nuaa.edu.cn/2025/0414/c20017a372583/page.htm'),
          'benchmark': source('QiMeng-TheoremV 公开基准与对照结果', f'{THEOREMV}#S4')},
         [result('GalaxSim 与 EpicElf', 2025, '南京航空航天大学资源中心公开目录分别列为数字仿真器和 FPGA 验证工具。', '高校公开工具目录', 'directory'),
          result('GalaxFV 高层等价检查', 2026, '第三方论文使用该工具作 C/C++ 与 Verilog 等价检查基线，附各样例结果及适用范围。', '预印本中的工具评估', 'benchmark')]),
    card('ime-cas', 'institution', '中国科学院微电子研究所', ['中科院微电子所', '微电子所', 'IME CAS', '焦斌斌团队'], '北京', ['hbm', 'chiplet'],
         '微系统技术实验室焦斌斌团队公开了高密度低应力硅通孔（TSV）实验成果，属于 HBM 相关的三维互连工艺。',
         {'institute': source('中科院微电子所成果与团队归属', 'https://ime.cas.cn/kygz/kydt/202404/t20240426_7133192.html'),
          'paper': source('Engineering 原始论文', 'https://doi.org/10.1016/j.eng.2023.11.023')},
         [result('高密度低应力 TSV 结构与阵列', 2024, '焦斌斌团队提出并实验验证 TSV 结构。公开数据适用于该 TSV 样件的材料、工艺和测试条件。', '工艺样件实验', 'institute', 'paper')]),
    card('yongjiang-wan', 'team', '甬江实验室万青团队', ['甬江实验室', '万青团队', '功能材料与器件异构集成研究中心'], '宁波', ['hbm', 'chiplet'],
         '公开成果涉及精密减薄和超精密 TSV。可核实的样件为 TSV 工艺结构，整栈 HBM 的运行指标尚无对应证据。',
         {'team': source('甬江实验室团队负责人介绍', 'https://www.ylab.ac.cn/Content/2024/06-21/1634503131.html'),
          'demo': source('甬江实验室超精密 TSV 样件公告', 'https://www.ylab.ac.cn/Content/2026/03-02/1116335307.html')},
         [result('厚度 15 μm、孔径 2.6 μm 的 TSV 原型样件', 2026, '实验室公告明确由万青团队开展该工艺研发并公布样件。', '实验室披露工艺原型', 'demo')],
         affiliation='甬江实验室功能材料与器件异构集成研究中心'),
    card('innosilicon', 'institution', '芯动科技', ['Innosilicon', '芯动'], '', ['hbm'],
         '公开产品包括 HBM3E/4 PHY 和控制器 IP，证据覆盖接口与控制器层。',
         {'ip': source('芯动科技 HBM3E/4 PHY 与控制器产品页', 'https://www.innosilicon.com.cn/ip-solution/hbm3e%264'),
          'news': source('芯动科技 2026 年 ICCAD 展示报道', 'https://www.innosilicon.com.cn/news/41')},
         [result('HBM3E/4 PHY 与控制器 IP', 2026, '厂商列出接口及控制器产品，并在当年展会报道中披露相关展示。', '厂商产品披露', 'ip', 'news')]),
    card('hygon', 'institution', '海光信息技术股份有限公司', ['海光信息', '海光', 'Hygon'], '北京', ['hbm'],
         '年度报告披露 UMC IP 支持 HBM 和 DDR，能确认到控制器支持的标准范围。',
         {'report': source('海光信息 2025 年年度报告第 25 页', 'https://static.cninfo.com.cn/finalpage/2026-04-08/1225083088.PDF#page=25')},
         [result('UMC 内存控制器 IP 支持 HBM', 2026, '2026 年披露的年报列明其 UMC IP 支持主流 HBM 等内存标准。', '公司年报披露', 'report')]),
    card('metax', 'institution', '沐曦集成电路（上海）股份有限公司', ['沐曦股份', '沐曦', 'MetaX', '曦云 C500', '曦云 C600'], '上海', ['hbm'],
         '在 GPU 产品层集成 HBM，公开规格可用于选取系统验证平台。',
         {'product': source('沐曦曦云 C500 官方产品页', 'https://www.metax-tech.com/prod.html?cid=107&id=21'),
          'filing': source('沐曦股份招股说明书，业务与技术章节', 'https://static.sse.com.cn/stock/disclosure/announcement/c/202510/002078_20251017_QMON.pdf')},
         [result('曦云 C500 的 64 GB HBM2e 配置', 2023, '招股说明书披露，2023 年推出的曦云 C500 GPU 采用 64 GB HBM2e 显存。', 'GPU 产品及规格披露', 'product', 'filing'),
          result('曦云 C600 的 HBM3e 配置', 2025, '2025 年招股说明书列明 HBM3e、已回片并点亮；阶段为该文件报告时点。', '招股书披露样片点亮', 'filing')]),
    card('biren', 'institution', '壁仞科技', ['壁仞', 'Biren Technology', 'BR100'], '上海', ['hbm', 'chiplet'],
         '公开技术报告披露 GPU 封装集成 HBM 的设计规格。',
         {'slides': source('壁仞科技 Hot Chips 34 BR100 演讲规格页', 'https://www.hc34.hotchips.org/assets/program/conference/day1/GPU%20HPC/HC2022.BirenTech.MikeHong.LingjieXu.v01.pdf#page=3')},
         [result('BR100 GPU 的 64 GB HBM2E 配置', 2022,
                 '演讲列出 64 GB HBM2E。规格表的 2.3 TB/s 为外部 I/O 带宽，HBM 实际带宽需单独核实。',
                 '会议公开规格', 'slides')]),
    card('sjtu', 'institution', '上海交通大学', ['上海交大', '上交大', 'SJTU', 'HMA-Serve'], '上海', ['hbm'],
         '公开研究涉及 GDDR/HBM 异构加速器上的大模型推理调度，研究层级为系统软件与现有加速器。',
         {'paper': source('HMA-Serve 预印本与实验章节', 'https://arxiv.org/html/2606.29986v1')},
         [result('HMA-Serve：异构显存加速器协同推理', 2026, '第一作者及多名作者署名上海交通大学，与 UltraRISC 合著；使用 GDDR 设备做预填充和 HBM GPU 做解码。', '预印本与系统实验', 'paper')]),
]

EVIDENCE = [
    ('ict-cas', {'a03-tokenstack-coauthor': source('TokenStack 预印本的作者单位与仿真章节', TOKENSTACK)},
     result('TokenStack：异构 HBM-PIM 架构与运行时', 2026,
            '合著者李雪琦署名中科院计算所，与北大等单位合作。论文性能来自周期级仿真。',
            '体系结构仿真', 'a03-tokenstack-coauthor'), REVIEWED_ON),
    ('coverage-jcet', {'a03-jcet-xdfoi': source('长电科技 2026 年半年度报告第 12 页', 'https://static.cninfo.com.cn/finalpage/2026-08-21/1225487900.PDF#page=12')},
     result('XDFOI 芯粒高密度多维异构集成平台', 2026,
            '半年报披露公司自研平台已规模量产，并列出先进存储封装能力；该证据覆盖 Chiplet/先进封装平台。',
            '公司半年报披露平台量产', 'a03-jcet-xdfoi'), REVIEWED_ON),
]
TOPICS = {'ict-cas': ['hbm'], 'trial-beihang': ['hbm']}


if __name__ == '__main__':
    database = store.database_path().resolve(strict=True)
    backup = store.ROOT / '.runtime' / f'a03-rtl-hbm-before-{datetime.now():%Y%m%d-%H%M%S-%f}.sqlite'
    backup.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(f'{database.as_uri()}?mode=ro', uri=True)) as origin, \
            closing(sqlite3.connect(backup)) as destination:
        origin.backup(destination)
    count = store.register_reviewed_subjects(CARDS, EVIDENCE, path=database, card_topics=TOPICS)
    print(f'Added {count} reviewed A03 cards. Backup: {backup}')
