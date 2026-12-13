"""Register a small, publicly verified batch of team and industry cards."""

from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys


sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src import research_subjects as store


def seed_cards():
    date = datetime.now(timezone(timedelta(hours=8))).date().isoformat()
    sustech = next((row['id'] for row in store.catalog() if row.get('externalId') == 'I3045169105'), None)
    return [
        {
            'id': 'coverage-sustech-lin-team', 'kind': 'team', 'name': '南方科技大学林龙扬课题组',
            'aliases': ['林龙扬课题组', '南科大林龙扬课题组'], 'city': '深圳', 'parentId': sustech,
            'affiliation': '南方科技大学深港微电子学院', 'reviewedOn': date, 'topics': ['pim'],
            'summary': '学院公开报道该课题组开展端侧智能视觉芯片、存内计算和成像研究。',
            'identitySources': ['institution'],
            'sources': {
                'institution': {'title': '南科大深港微电子学院成果报道', 'url': 'https://sme.sustech.edu.cn/index/news/neiye/id/884.html'},
                'article': {'title': 'ISSCC 论文 DOI', 'url': 'https://doi.org/10.1109/ISSCC49663.2026.11409209'},
            },
            'results': [{'title': '全模拟传感到推理的智能视觉 SoC', 'year': 2026,
                         'stage': '样片研究', 'role': '学院公开报道的课题组合作成果', 'sources': ['institution', 'article']}],
        },
        {
            'id': 'coverage-uestc-iot-ics-team', 'kind': 'team', 'name': '电子科技大学物联网智能芯片与系统团队',
            'aliases': ['物联网智能芯片与系统团队', '电子科大物联网智能芯片与系统团队'], 'city': '成都',
            'affiliation': '电子科技大学信息与通信工程学院', 'reviewedOn': date, 'topics': [],
            'summary': '学院公开登记的研究团队，开展面向智能感知与边缘应用的芯片与系统研究。',
            'identitySources': ['institution'],
            'sources': {
                'institution': {'title': '电子科大信通学院团队页', 'url': 'https://www.sice.uestc.edu.cn/kxyj/kytd/wlwgcx/wlwznxpyxttd.htm'},
                'bioaip': {'title': '电子科大信通学院 ISSCC 成果报道', 'url': 'https://www.sice.uestc.edu.cn/sice_en/info/1564/1009.htm'},
            },
            'results': [{'title': 'BioAIP：面向健康监测的可重构生物医学 AI 处理器', 'year': 2021,
                         'stage': '会议论文', 'role': '学院报道为周军团队成果', 'sources': ['bioaip']}],
        },
        {
            'id': 'coverage-empyrean', 'kind': 'institution', 'name': '北京华大九天科技股份有限公司',
            'aliases': ['华大九天', 'Empyrean'], 'city': '北京', 'reviewedOn': date, 'topics': [],
            'summary': '企业公开资料显示其开展模拟、数字及制造相关 EDA 软件和技术服务。',
            'identitySources': ['company'],
            'sources': {'company': {'title': '华大九天公开公司简介', 'url': 'https://www.empyrean.com.cn/company/about-us.html'}},
            'results': [],
        },
        {
            'id': 'coverage-jcet', 'kind': 'institution', 'name': '江苏长电科技股份有限公司',
            'aliases': ['长电科技', 'JCET'], 'city': '江阴', 'reviewedOn': date, 'topics': ['chiplet'],
            'summary': '公司披露的业务覆盖先进封装与测试，包括 SiP 和 XDFOI 系列相关技术。',
            'identitySources': ['report'],
            'sources': {'report': {'title': '长电科技半年度公开报告', 'url': 'https://static.cninfo.com.cn/finalpage/2026-08-21/1225487900.PDF#page=12'}},
            'results': [],
        },
    ]


if __name__ == '__main__':
    print(f'Added {store.register_reviewed_subjects(seed_cards(), [])} verified team or institution cards.')
