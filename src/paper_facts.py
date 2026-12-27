"""Conservative, task-independent observations from a single original page."""
from __future__ import annotations

import re

from src import experiment_readings as readings, judgment_support as support
from src.paper_text import MAX_LENGTH, blocks, safe, sentences

LABELS = {'measured': '原文明示测量', 'experiment': '论文报告值，实测方式待核', 'simulation': '仿真或建模',
          'mixed': '论文包含仿真，需核对数据口径',
          'unsectioned': '无章节标题的实验段落，仅供复核',
          'estimate': '估算或理论值', 'method': '方法与操作', 'setup': '实验条件', 'table': '表格行待核'}
_SIM = re.compile(r'仿真|模拟(?:器|值|实验|结果|测试|数据|环境|测量|得到|计算|生成|输出)|'
                  r'(?:通过|来自|基于|采用|源于)(?:数值|计算机|软件|模型)?模拟|建模|'
                  r'\b(?:in silico|simulat\w*|modeled|modelled|emulat\w*|'
                  r'cycle[- ]accurate|post[- ](?:layout|synthesis)|synthe[sz]is report)\b', re.I)
_EST = re.compile(r'理论|估算|估计|推算|推测值|预测值|\b(?:theoretical(?:ly)?|estimat\w*|projected|'
                  r'idealized|analytical model|predicted|extrapolat\w*|upper bound|lower bound)\b', re.I)
_SCOPE_SETTING = re.compile(
    r'\b(?:we|this (?:work|study)) (?:also |further )?(?:use|used|adopt|test|evaluate|run|compare|select|'
    r'configure|implement|train|validate|benchmark)(?:d|s|ed)?\b|(?:本研究|本文|我们)(?:在|通过|使用|采用|选用|依托)|'
    r'(?:实验|测试)(?:平台|环境|设备|对象|条件)[为是：]|'
    r'\b(?:testbench|experimental setup|evaluation platform|dataset|benchmarks?)\s*[:.]', re.I)
_NOT = re.compile(r'可能|有望|假设|旨在|拟(?:议|采用)|计划|目标值|预期|预计|门槛|未能|未测|没有测|尚未|'
                  r'(?:需要|要求)(?:达到|满足|保证)|若.{0,60}则|[\?？]|'
                  r'(?:并未|没有|不曾|未曾|不再)(?:进行|完成|做|执行|验证|开展|获得)|'
                  r'\b(?:not measured|no measurements?|never|did not|was not|were not|future work|could|'
                  r'(?:did|used|performed|conducted|reported|completed|included|provided|achieved) no|'
                  r'couldn.t|will|aims?|goals?|desir(?:ed|able)|should|would|may|must|might|expected|'
                  r'hypothet\w*|requires?|assum(?:e|es|ed|ing)|if|planned|is designed to)\b', re.I)
_OTHERS = re.compile(r'已有研究|文献\s*[\[［]|相关工作|前人|有研究|他人|其他研究|'
                     r'\b(?:previous (?:works?|studies)|prior (?:art|works?|studies)|existing (?:works?|studies)|'
                     r'other (?:authors|researchers)|et al\.?|reported (?:by|in)|taken from|according to)\b|'
                     r'\[\s*\d+(?:\s*[-–,]\s*\d+)*\s*\]', re.I)
_BASE = re.compile(r'基线|基准值|对照组|相比|相较|优于|相对|与.{1,36}比[较对]|\b(?:compared?|versus|vs\.?|'
                   r'baseline|faster than|outperforms?|relative to|speedup|over the|control group)\b', re.I)
_CHANGE = re.compile(
    r'\bfrom\s+[+−~-]?\d(?:[^;。!?]{0,90}?)\s+to\s+[+−~-]?\d|'
    r'(?:由|从)\s*[+−~-]?\d[^；。！？]{0,50}?(?:变为|提高到|提高至|降至|降低到|增加至|增长到|升至|到|至)\s*[+−~-]?\d|'
    r'\d(?:\.\d+)?\s*[\w%µμ. /]*\s*(?:→|->|⇒)\s*[+−~-]?\d', re.I)
_MEASURED = re.compile(r'实测|测得|实际测量|测量(?:结果|表明|显示|值为)|实机测试|现场测试(?:显示|表明)|'
                       r'\b(?:we (?:directly )?measur(?:e|ed)|(?:is|was|are|were) measured|'
                       r'measured (?:at|on|with|using|by|to be|[a-z-]{3,30}\b)|'
                       r'measurements? (?:show\w*|indicate\w*|reveal\w*|yield\w*)|on[- ](?:chip|board|device) tests?)\b', re.I)
_DONE = re.compile(r'(?:完成|复现|验证|测试|测量|证明|实现|部署|构建|搭建)(?:了|成功)|'
                   r'(?:测试用例|测试项|样品|样本|试件|被试|试验|检查项|基准测试)(?:均|全部|都)(?:顺利|成功|正确)?通过(?!率)|'
                   r'\b(?:successfully\s+\w+|proves?|demonstrates?|verifies|validated|shows? that|'
                   r'(?:completes?|establishes?|achieves?) (?:an? |the |full |complete |formal )*'
                   r'(?:verification|proof|equivalence|validation|reproduction|comparison|deployment)|'
                   r'(?:tests?|checks?|benchmarks?) (?:pass(?:ed)?|succeed(?:ed)?))\b', re.I)
_OBSERVE = re.compile(r'测试(?:结果|表明|显示)|结果(?:为|显示|表明)|达到|测得|实测|验证了|'
                      r'\b(?:report(?:ed|s)?|demonstrat(?:e|ed|es)|obtain(?:ed|s)?|achiev(?:e|es|ed)|'
                      r'reach(?:ed|es)|yield(?:ed|s)?|observ(?:e|ed)|results? (?:show|indicate|demonstrate))\b', re.I)
_ACTION = re.compile(r'实现了|开展了|搭建了|完成了|通过了|评估了|验证了|证明了|部署在|实现并|'
                     r'(?:我们|实验|试验|本文|本研究|本项目)(?:中|还|也|已)?(?:设计|执行|搭建|构建|运行|测试|编写)了|'
                     r'\b(?:we|our (?:team|work|study|system|prototype)|this (?:work|study|paper))\s+(?:also |'
                     r'further |then |successfully |have |first |formally |systematically |fully |experimentally )*'
                     r'(?:validat|implement|deploy|run|ran|design|develop|use|test|build|built|execut|perform|'
                     r'evaluat|demonstrat|prov|verif|compil|compar|releas|achiev|collect|reproduc|benchmark|conduct)\w*\b|'
                     r'\b(?:(?:was|were|is|are) (?:formally |successfully )?(?:verified|tested|implemented|'
                     r'evaluated|deployed|performed|collected|proven|measured|validated))\b', re.I)
_SETUP = re.compile(r'实验(?:环境|设置|配置)|测试(?:条件|设置|平台|环境|设备)|在.{1,60}(?:条件|平台|环境)下|'
                    r'(?:验证|试验)(?:装置|平台|环境|设置|对象)|(?:连续|重复)\s*\d+\s*次|'
                    r'采用.{1,42}(?:仪|机|平台|数据集|进行|测试)|(?:使用|基于|选用|设置为|样本量|重复测试)|'
                    r'\b(?:we (?:use[d]?|set|ran|run|perform(?:ed)?|adopt(?:ed)?|conduct(?:ed)?)|'
                    r'experimental (?:setup|platform)|test(?:ed)? (?:on|with|using|at|under)|'
                    r'(?:implemented|evaluated|executed|deployed|measured|performed|run|ran|conducted) (?:on|in|with|at|under|using)|'
                    r'(?:with|at|under|using) (?:an? |the )?[\w.-]{0,25}\s*\d|batch size|sample size|'
                    r'(?:was|were|is|are) (?:set to|configured|used)|(?:clock|sampling) frequency)\b', re.I)
_PARAMS = re.compile(r'(?:连续|重复|累计)\s*\d+(?:,\d{3})*\s*次|'
                     r'(?:队列深度|批大小|块大小|采样率|温度|时长|样本量|频率|电压|分辨率|'
                     r'\b(?:queue depth|batch size|block size|sample size|sampling rate|temperature|'
                     r'frequency|voltage|resolution|duration|input length))\s*'
                     r'(?:(?:为|是|设为|of|is|was|=|:|：)\s*){0,2}\d+(?:[.,]\d+)*'
                     r'(?:\s?(?:[kMGT]?Hz|[mu]?V|°C|[kmKMG]?i?[bB]|[mμun]?s|秒|次|tokens?))?', re.I)
_ENV = re.compile(r'(?<![\w.])\d+(?:\.\d+)?\s?(?:°C|℃|[mkμu]?V|[kMGT]?Hz|[kKMGTP]?i?[Bb]|'
                  r'rpm|[kM]?Pa|nm|[μµu]m|次|分钟|秒|小时)\b(?!\s*[/·])')
_VALID = re.compile(r'[a-zA-Z]{3,}|[\u3400-\u9fff]{3,}')
_MODELS = re.compile(r'\b(?:simulat(?:or|ions?)|simulated|[a-z]+-level simulation)\b|仿真', re.I)
_SIM_SETUP = re.compile(r'(?:\bwe\b.{0,85}\b(?:simulat(?:or|e|ed|ions?)|emulator)\b|'
                       r'(?:using|based on|with|on|via)\s+.{0,65}\b(?:simulator|simulation framework)\b|'
                       r'(?:使用|通过|构建|采用).{0,40}(?:仿真|模拟器)|仿真(?:工具|环境|平台|设置))', re.I)
_DEBRIS = re.compile(r'(?-i:(?:\s[A-Z0-9]){5,})|[∈∫∏∑√∇ℝ]|(?-i:(?:[a-z][A-Z]){4})|'
                     r'(?:\b\d+\.\d+\s+){3,}|\b(?:fig(?:ure)?|table|tab)\.?\s*\d+(?:\s*[\.:])\s+', re.I)


def unique(values):
    return list(dict.fromkeys(v for v in values if v))


def _params(text, readings_):
    found = [m[0] for rx in (_PARAMS, _ENV, readings._COUNTS) for m in rx.finditer(text)]
    found += [v['text'] for v in readings_ if v.get('kind') == 'context']
    # A unit prefix in a rate (e.g. GB in GB/s) is not a separate capacity.
    found = [p for p in found if not any(v['text'].startswith(p+'/') for v in readings_)]
    return [p for p in unique(found) if not any(p in q and p != q for q in found)][:10]


_EXTRA_VALUE = re.compile(
    r'(?<![a-zA-Z\d.])(?:[−\-+]?\d+(?:\.\d+)?(?:\s*(?:±|[-–])\s*\d+(?:\.\d+)?)?)'
    r'\s*(?P<unit>(?:[munpμµkMG]?A|[mμµ]?K|[mkμµ]?W/cm[²2]|[μµmn]?m/s(?:[²2])?|'
    r'dB/cm|cm|°C|℃|[kmM]?Pa|[npμµm]?F|[kM]?Ω|rpm|[nμµmk]?g|[GMk]?Hz/V))'
    r'(?![a-zA-Z\d²³^/·]|\.\d|\s*[/·])')
_SETTING_VALUE = re.compile(
    r'\b(?:interval|window|duration|clock(?! frequency (?:is|was))|pulse|period|configured|pitch|dimension|cross.section|'
    r'input voltage|duty cycle|design|bandpass|resolution limit|detection limit|noise floor)\b|设定|设置|工艺|脉冲|采样间隔|标称|电源电压', re.I)
_UNCERTAIN = re.compile(
    r'^(?:\d+\s*(?:mm|nm|mW)\s|quantity\s|[a-z][.)]\s)|'
    r'\b(?:fitting|scaled to|nominal|estimated|simulated|modeled|using the measured|'
    r'measured (?:interval|area|signal is used|data|execution interval|at different)|'
    r'reference value|set to|calibrated to|is assumed|reported (?:in|on)|in the literature|'
    r'noise floor|measurement floor|detection (?:floor|limit)|limit of detection|at or below|no measured)\b|'
    r'\b(?:to|with|and|using|at|or|in|for|of|from|by|on|a|the)$|设定为|标称|理论|检出限|检测下限|噪声基底|测量下限|^.{0,12}表\s*\d', re.I)
_MEASUREMENT_INTRO = re.compile(
    r'\b(?:measure(?:d|ments?)?|measuring)\b|实测|测得|实际测量|测量(?:结果|表明|显示|值为)', re.I)


def _observed(text, value):
    """A measurement verb must govern a reported amount, not a device setting."""
    if value['kind'] not in ('amount', 'range', 'percent', 'subset') or _UNCERTAIN.search(text):
        return False
    pos = text.find(value['text'])
    if pos < 0 or text.count(value['text']) != 1:
        return False
    prefix = text[:pos].rsplit(';', 1)[-1].rsplit('；', 1)[-1]
    evidence = list(_MEASUREMENT_INTRO.finditer(prefix))
    if not evidence:
        # A postposed instrument phrase can describe the immediately preceding
        # result. Do not award a later quantity inside the instrument settings.
        after = text[pos+len(value['text']):]
        return bool(re.match(r'^\s*[,，]\s*(?:measured (?:using|with|via)|由.{1,25}测得)', after, re.I))
    tail = prefix[evidence[-1].end():]
    after = text[pos+len(value['text']):pos+len(value['text'])+38]
    if (len(tail) > 121 or _SETTING_VALUE.search(tail) or
            re.search(r'^\s*(?:unit|device|equipment|instrument|apparatus|apparatuses|conditions?|setup)\b|'
                      r'\b(?:oscilloscope|termination|load resistor|away from|within|latter case|'
                      r'connected through|at three locations|prior to|placed|positioned|located)\b', tail, re.I)
            or re.search(r'^\s*(?:termination|resistor|away from|from the (?:edge|center|probe))\b', after, re.I) or
            re.search(r'(?:\bat|\bunder|\bwith|\busing|\bat a frequency of|温度为|偏压为)\s*$', tail, re.I) or
            re.search(r'^(?:[- ]*(?:supply|pulse|interval|clock|input|bias|duty cycle|sample size|configuration)\b)', after, re.I) or
            re.search(r'\b(?:predicted|assumed|expected|maximum possible)\b|[!?。;；]', tail, re.I)):
        return False
    return not re.search(r'\b(?:measured|measure)\s+\d+\s+[\w-]+\s+with\b', prefix, re.I)


# Many units are common both as a set point and as a result. Preserve the
# default classification unless the text explicitly names the measured variable.
_OUTPUT = re.compile(
    r'(?:\bmeasured\s+(?:the |an? )?(?:(?!(?:at|with|in|using|under|from|to|for|on)\b)[\w-]+\s+){0,3}'
    r'(?:frequency|voltage|temperature|intensity|roughness|linewidth|speed|pressure|displacement|'
    r'wavelength|length|thickness|distance|resolution|diameter)\s*'
    r'(?:(?:was|is|of|to be|=|≈|about|approximately|~|∼)\s*){1,4}|'
    r'(?:实测|测得|测量得到)(?:的|其)?[\u3400-\u9fff]{0,6}(?:频率|电压|温度|亮度|压力|波长|厚度|位移|长度|粗糙度|直径)'
    r'\s*(?:(?:为|是|约|=|≈)\s*){0,3})$', re.I)


def _outputs(text, amounts, params):
    seen = set()
    for val in amounts:
        amount = val['text']
        if amount in seen:
            continue
        seen.add(amount)
        if val['kind'] != 'context' and not any(amount in p for p in params):
            yield val
            continue
        if not _OUTPUT.search(text[:text.find(amount)]) or _UNCERTAIN.search(text):
            continue
        # Do not strip a range, condition or comparison from an observation.
        candidate = {**val, 'kind': 'amount'} if val['kind'] == 'context' else val
        if _observed(text, candidate):
            params[:] = [p for p in params if amount not in p]
            yield candidate


def _values(text):
    yield from readings._amounts(text, '')
    yield from readings._subsets(text)
    for m in _EXTRA_VALUE.finditer(text):
        yield {'text': m[0], 'unit': m['unit'], 'kind': 'range' if re.search(r'±|\d\s*[-–]', m[0]) else 'amount'}


def statement(text, section, heading='', *, simulated=False):
    """All amounts and settings are verbatim spans. A grid never becomes a result."""
    if (not 12 <= len(text) <= MAX_LENGTH or section in ('skip', 'contributions')
            or not _VALID.search(text) or not safe(text) or _NOT.search(text)):
        return None
    if _OTHERS.search(text):
        # Authors can cite the data/tool they use. Such sentences can describe
        # the setup only. A cited quantity is not a result of this work.
        if (not re.search(r'^(?:we (?:use|evaluate|test|adopt|run)|我们(?:使用|评估|采用))', text, re.I)
                or section not in ('setup', 'results') or readings._AMOUNT.search(text)):
            return None
        return dict(kind='setup', values=[], conditions=[], metrics=[], comparative=False)
    if section == 'grid':
        if len(text) > 200 or not (readings._METRIC.search(text) or readings._AMOUNT.search(text)):
            return None
        return dict(kind='table', values=[], conditions=[], metrics=[], comparative=False)
    if _DEBRIS.search(text):
        return None
    measured = bool(_MEASURED.search(text))
    setup = bool(_SETUP.search(text) or section == 'setup')
    operation = bool(_ACTION.search(text) or _DONE.search(text))
    reported = bool(measured or _OBSERVE.search(text) or readings._READING.search(text)
                    or readings._REPORT.search(text) or support._OBSERVED.search(text))
    if not (reported or setup or operation):
        return None
    amounts = list(_values(text)) if re.search(r'\d', text) else []
    params = _params(text, amounts)
    values = list(_outputs(text, amounts, params)) if reported else []
    if values:
        values.sort(key=lambda v: text.find(v['text']))
    metrics = unique(m[0] for m in readings._METRIC.finditer(text))[:8]
    if not (values or operation or (setup and (params or _SETUP.search(text)))):
        return None
    if (not values and not operation and not params and
            not (section in ('setup', 'results') or _SETUP.match(text))):
        return None
    if _EST.search(text) and not re.search(r'约?为理论.{0,16}的?\s*\d+\s*[%％]|of (?:the )?theoretical', text, re.I):
        kind = 'estimate'
    elif _SIM.search(text) or section == 'simulation' or _MODELS.search(heading) or simulated:
        kind = 'simulation'
    elif values:
        # A pulse, a nominal rate or an instrument setting in the same sentence
        # as "measured" cannot by itself document an experimental result.
        for v in values:
            if (measured and _observed(text, v)
                    and not re.search(r'\b(?:faster|higher|lower|less|more) (?:than|for)\b', text, re.I)):
                v['observed'] = True
        kind = 'measured' if any(v.get('observed') for v in values[:14]) else 'experiment'
    elif setup and (params or not operation) and not (reported and _DONE.search(text)):
        kind = 'setup'
    else:
        kind = 'method'
    if kind in ('estimate', 'simulation') and not (operation or values or params):
        return None
    return dict(kind=kind, values=values[:14], conditions=params, metrics=metrics,
                comparative=bool(_BASE.search(text) or _CHANGE.search(text) or any(v['kind'] in ('ratio', 'change') for v in values)))


_MODEL_NUMBER = re.compile(
    r'(?<![A-Za-z0-9_.-])[A-Za-z][A-Za-z0-9]*(?:[.×-][A-Za-z0-9]+)*(?![A-Za-z0-9_-])')
_CONFIGURATION = re.compile(
    r'采用|选用|使用|平台|设备|系统|原型|芯片|基准|加速器|处理器|仪器|传感器|配置|测试对象|实验对象|'
    r'\b(?:use[sd]?|using|test(?:ed|s)?|evaluat(?:e|es|ed)|with|on|platform|workloads?|benchmarks?|'
    r'datasets?|models?|architecture|prototype|device|detector|sensors?|instruments?|processor|hardware|'
    r'accelerator|core|configurations?)\b', re.I)
_EXCLUDED = re.compile(
    r'未(?:能|采用|使用|选择|提供)|不支持|尚未|计划|拟采用|建议|无法|不具备|'
    r'\b(?:not|cannot|unavailable|lack\w*|without|rather than|instead of|plan to|future work|would|could)\b', re.I)


def _equipment(text):
    """Verbatim model/version cues in affirmative experimental clauses only."""
    for clause in re.split(r'[;；，。!?]|,\s+(?=[A-Za-z])', text):
        if not _CONFIGURATION.search(clause) or _EXCLUDED.search(clause):
            continue
        for m in _MODEL_NUMBER.finditer(clause):
            name = m[0]
            if (4 <= len(name) <= 40 and re.search('[0-9]', name) and
                    (re.search('[A-Za-z]{2,}', name) or re.fullmatch(r'[A-Z]\d{3,}', name)) and
                    not re.fullmatch(r'(?:fig|table|sec|ref|eq|v|p|log|x|e)\.?\d+', name, re.I) and
                    not re.search(r'\b(?:fig(?:ure)?|table|section|equation)\s*$', clause[:m.start()], re.I)):
                yield name


_BODY_EVIDENCE = re.compile(
    r'\b(?:experimental (?:setup|conditions?|[\w -]{0,22}accuracy|results?|measurements?)|'
    r'(?:we|our team) (?:experimentally |directly )?(?:measured|tested|evaluated|benchmarked|recorded)|'
    r'(?:test|testing) (?:accuracy|set|conditions?|platform)|in silico|measurement results?)\b|'
    r'(?:实测|实验|测试)(?:数据|结果|条件|装置|表明|显示)|我们(?:测得|测试了)', re.I)


def _unsectioned(paragraph, page, seen):
    """Allow navigation to unlabelled body paragraphs, never a positive comparison.

    Only pages well beyond the byline and a multi-sentence block with
    experiment language are considered. Skip explicit abstracts, introductions,
    prior studies, references, captions, and truncated snippets.
    """
    if page < 3 or len(paragraph) < 280 or not _BODY_EVIDENCE.search(paragraph):
        return
    for text in sentences(paragraph):
        if (text in seen or not _BODY_EVIDENCE.search(text) or _OTHERS.search(text)
                or not re.search(r'[。.!]$', text) or not re.search(r'\d', text)):
            continue
        row = statement(text, 'body')
        if not row or not (row['values'] or row['conditions']):
            continue
        for amount in row['values']:
            amount.pop('observed', None)
        seen.add(text)
        row.update(kind='unsectioned', section='unsectioned', heading='', quote=text, page=page)
        yield row


def extract(pages):
    result = []
    seen = set()
    setup = None
    for page, section, heading, block in blocks(pages):
        if section in ('skip', 'contributions'):
            if section == 'skip' and not heading:
                result.extend(_unsectioned(block, page, seen))
            continue
        fragment = [block] if section == 'grid' else sentences(block)
        simulated = False
        for s in fragment:
            # A scope describes the experiment, never an observation. A
            # methods paragraph may name a published benchmark by citation.
            if (section in ('setup', 'results', 'simulation', 'body') and 20 <= len(s) <= MAX_LENGTH
                    and safe(s) and _SCOPE_SETTING.search(s) and not _DEBRIS.search(s)
                    and not re.search(r'\b(?:propos\w* to|prior work|et al|future work)\b|计划|拟开展|将来|已有研究', s, re.I)
                    and s not in seen and (_OTHERS.search(s) or _NOT.search(s) or not _ACTION.search(s))):
                if not statement(s, section, heading, simulated=simulated):
                    seen.add(s)
                    result.append(dict(page=page, quote=s, section=section, heading=heading[:100],
                                       kind='setup', values=[], conditions=[], metrics=[], comparative=False,
                                       scopeOnly=True))
            if (not setup and safe(s) and 15 < len(s) < MAX_LENGTH and _SIM_SETUP.search(s)
                    and section in ('results', 'simulation', 'setup') and not _NOT.search(s)):
                setup = {'page': page, 'quote': s}
            if _MODELS.search(s) and not _OTHERS.search(s):
                simulated = True
            if not s or s in seen:
                continue
            row = statement(s, section, heading, simulated=simulated)
            if not row:
                continue
            seen.add(s)
            result.append(dict(page=page, quote=s, section=section, heading=heading[:100], **row))
    for row in result:
        if row['kind'] == 'setup':
            row['conditions'] = unique([*row['conditions'], *_equipment(row['quote'])])[:12]
    if setup:
        for row in result:
            if row['kind'] in ('experiment', 'measured'):
                row['kind'] = 'mixed'
                for value in row['values']:
                    value.pop('observed', None)
                row['simulationContext'] = setup
    return result


_LIMITS = re.compile(r'\b(?:limitations?|threats to validity|scope and limitations|constraints and limitations)\b|局限|适用范围|限制条件', re.I)
_FAILURE = re.compile(
    r'\b(?:failed (?:to|the|on)|fails? (?:to|the|on)|failure (?:of|to)|found (?:an? |several )?'
    r'(?:bug|counterexample)|uncover(?:ed|s)? (?:an? )?(?:\w+ ){0,3}(?:bug|counterexample)|'
    r'cannot support|does not support|not supported|restricted to|limited to|can only handle)\b|'
    r'发现.{0,12}(?:反例|缺陷|失效|错误)|未能通过|无法支持|尚不支持|仅适用于|只适用于|不适用于', re.I)


def limitations(pages):
    """Keep counterevidence visible and out of the positive evidence pool."""
    seen = set()
    result = []
    for page, section, heading, block in blocks(pages):
        scope = bool(_LIMITS.search(heading))
        if section in ('contributions', 'grid') or section == 'skip' and not scope:
            continue
        for s in sentences(block):
            if (not 24 <= len(s) <= 470 or s in seen or not safe(s) or _DEBRIS.search(s)
                    or _OTHERS.search(s) or not _VALID.search(s) or re.search(
                        r'^(?:we (?:plan|will|aim)|future work|未来工作|后续计划)|\b(?:others|prior studies)\b', s, re.I)):
                continue
            failure = bool(_FAILURE.search(s))
            if not failure and not scope:
                continue
            seen.add(s)
            result.append(dict(page=page, quote=s, label='失败或限制线索' if failure else '适用范围与局限'))
    # Reserve space for findings as well as the authors' stated limitations.
    return [r for label in ('失败或限制线索', '适用范围与局限')
            for r in [s for s in result if s['label']==label][:3]]
