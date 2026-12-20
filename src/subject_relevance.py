"""Conservative, item-level IC evidence check for public profile imports.

No faculty name, affiliation, venue, prior interest or card topic can qualify a
new work. Apply the same rules to project titles and publication notices.
"""
from functools import lru_cache
import re
import unicodedata

PROFILE_NOTE = '人和机构联网核对。'


def _pattern(english, chinese):
    return re.compile(r'(?<![a-z0-9])(?:' + english + r')(?![a-z0-9])|(?:' + chinese + ')', re.I)


# These expressions describe the technical object, not generic applications of AI.
FIELDS = (
    ('芯片验证与设计自动化', _pattern(
        r'rtl|verilog(?:-a)?|systemverilog|vhdl|testbenches?|risc[ -]?v|hardware description languages?|'
        r'logic synthesis|logic locking|circuit (?:design|optimization|synthesis|testing|simulation|timing)|'
        r'(?:analog|digital) ic (?:layout|design)|hardware verification|(?:rtl|processor) verification|'
        r'place(?:ment)? and rout(?:e|ing)|electronic design automation|high[ -]level synthesis|'
        r'layout versus schematic|hardware trojans?|static timing analysis|standard[ -]cell|'
        r'gate[ -]level|design for testability|register transfer level|verilator|floorplanning|netlists?|'
        r'timing.aware tier partitioning|rtl.to.gds|physical design automation',
        '寄存器传输级|处理器验证|硬件验证|芯片验证|硬件木马|电子设计自动化|版图设计|逻辑综合|布局布线|集成电路测试|可测性设计|芯片设计')),
    ('芯片架构与加速器', _pattern(
        r'vlsi|asic[s]?|fpga[s]?|microarchitectur\w*|microprocessor\w*|multiprocessor\w*|'
        r'systems?[ -]on[ -](?:a[ -])?chip|network[s]?[ -]on[ -]chip|on[ -]chip|many[ -]core|'
        r'multi[ -]core processors?|systolic arrays?|(?:ai|dnn|hardware|inference|transformer|neural network|llm) accelerators?|'
        r'(?:processor|accelerator|gpu|cpu|npu) (?:architectures?|design|cores?|microarchitecture)|'
        r'(?:out of order|superscalar) processor[s]?|instruction set architecture|reconfigurable computing',
        '可编程芯片|芯片架构|计算架构|计算机体系结构|芯片加速|硬件加速|专用处理器|处理器设计|片上系统|片上网络|片上互连|数字集成电路|微架构|智能芯片|计算芯片|加速芯片')),
    ('存储与存算协同', _pattern(
        r'sram|dram|ddr[2-9]|lpddr[2-9]|rram|reram|stt[ -]mram|mram|feram|hbm[2-5]e?|'
        r'hbm (?:controller|architectur\w*)|(?:d?cim|pim) (?:macro|core|architecture|accelerator)s?|'
        r'high[ -]bandwidth memor\w*|(?:processing|comput\w*|logic)[ -](?:in|near)[ -]memory|'
        r'(?:in|near)[ -]memory (?:comput\w*|processing|accelerat\w*)|(?:flash|nand|ferroelectric|nonvolatile|'
        r'non-volatile|resistive|phase.change|embedded|cache) memor\w*|memory (?:controller|hierarchy|architectur\w*)|'
        r'cache coherence|last[ -]level cache|memory[ -]centric architectur\w*|resistive switching devices?',
        '存内计算|近存计算|存算一体|存储器件|存储芯片|存储控制器|片上缓存|缓存一致性|存储架构|高带宽存储|内存控制器|存储层次')),
    ('模拟、混合信号与专用电路', _pattern(
        r'cmos|bicmos|analog[ -](?:to[ -]digital|integrated|circuit\w*)|digital[ -]to[ -]analog|'
        r'mixed[ -]signal|(?:sar|flash|pipelined|delta.sigma|time.interleaved) adcs?|'
        r'low.noise amplifiers?|phase.locked loops?|ring oscillators?|serdes|'
        r'power management ic|switched[ -]capacitor|integrated circuits?|integrated (?:radio|transceiver)|'
        r'low[ -]dropout regulator[s]?|operational (?:transconductance )?amplifier[s]?|'
        r'(?:readout|front[ -]end|interface|neuromorphic|rf|bias|integrated) circuits?',
        '数模转换器|模数转换器|射频集成|模拟电路|专用电路|芯片电路|混合信号|集成电路|读出电路|锁相环|电源管理芯片|射频芯片|时钟电路|传感器芯片')),
    ('半导体器件与制造', _pattern(
        r'mosfet\w*|finfet\w*|nanosheet fets?|gaa[ -]?fets?|tunnel fets?|transistors?|memristors?|'
        r'hemt[s]?|igbt[s]?|euv lithography|photolithography|wafer[ -](?:scale|level|fab\w*|map\w*|defect\w*|bonding|yield)|'
        r'semiconductor (?:device|manufactur\w*|process\w*|fab\w*|packaging|test\w*)|'
        r'(?:silicon carbide|gan|sic|silicon) (?:devices?|diodes?|wafers?)|'
        r'optical proximity correction|backend.of.line|back.end.of.line|negative bias temperature instability',
        '半导体器件|半导体工艺|晶体管|半导体制造|集成工艺|芯片制造|晶圆|光刻胶|光刻机|光刻工艺|栅极|功率器件|器件工艺|忆阻器')),
    ('封装、互连与光电集成', _pattern(
        r'chiplets?|through[ -]silicon vias?|interposers?|micro[ -]?bumps?|(?:3[ -]?d|2\.5d|stacked)[ -](?:ic[s]?|chip[s]?|integration)|'
        r'chip[ -]to[ -]chip|die[ -]to[ -]die|silicon photoni\w*|integrated photoni\w*|'
        r'photonic integrated|co[ -]?packaged optics|(?:photonic|optical) interconnects?|'
        r'(?:integrated|electronic|chip[ -]scale|semiconductor|advanced ic) packaging|ucie',
        '芯粒|硅光|光电集成|三维集成|先进封装|芯片封装|共封装光学|光互连|硅通孔|芯片互连|光子芯片|异构集成|晶圆级封装')),
    ('芯片供电与散热', _pattern(
        r'power delivery networks?|(?:chip|processor|ic|gpu|die)[ -](?:cooling|thermal management|power delivery)|'
        r'power distribution networks? (?:in|for) (?:vlsi|chip\w*|ic[s]?)',
        '芯片散热|芯片热管理|芯片供电|片上供电|集成电路热|芯片功耗')),
)
# An ambiguous application title needs a specific chip implementation or research
# contribution in its abstract. Timing general software on a GPU is insufficient.
SUPPORT = _pattern(
    r'hardware|processor[s]?|accelerat(?:or|ion)s?|silicon|chip[s]?|circuits?|interconnects?|'
    r'cache[s]?|memory bandwidth|in[ -]memory|near[ -]memory|cpu[s]?|gpu[s]?|npu[s]?|instruction[s]?|'
    r'eda|soc|pim|cim|hbm|dma|mmio|pcie|uvm|hardware.in.the.loop|embedded systems?|'
    r'formal verification|functional verification|place(?:ment)?|routing|synthesis|clock\w*|'
    r'timing|transceivers?|regulators?|adc[s]?|dac[s]?|pll[s]?|power amplifiers?|'
    r'oscillators?|modulators?|photodetectors?|waveguides?|semiconductor\w*|lithogra\w*|'
    r'integrated|architectur\w*|wear leveling|thermal management|memory systems?|'
    r'voltage reference|(?:g|m)hz|(?:gb|mb)/s|(?:gs|ms)/s|(?:\d+\.?\d*)[ -]?nm',
    '芯片|电路|专用硬件|硬件设计|模拟集成|半导体|微电子|硅基|射频|硬件实现|计算单元|存储系统|处理器|硬件平台|计算加速器')
COMBINATION = _pattern(
    r'chip[s]?|(?:hardware|processor|memory|cache|circuit|chip|accelerator)[ -]aware|'
    r'comput(?:ing|e) accelerators?|hardware[ -]software (?:co[ -]?)?design|'
    r'cpu[ -]gpu|processor design|hardware (?:architecture|implementation)|'
    r'cache (?:replacement|partitioning|hierarch\w*|prefetch\w*)|hardware prefetch\w*|'
    r'silicon (?:chip|prototype)|hardware security|hardware verification|(?:cpu|gpu|dram|memory) scheduling|'
    r'hardware description|printed circuit boards?|tape[ -]?out|fabricated (?:in|using)|'
    r'power[ -]performance[ -]area|power, performance,? and area|clock cycles?|'
    r'chip[ -]level|die area|memory access latency|(?:cpu|gpu) (?:cores?|caches?)|'
    r'transistor[ -]level|(?:\d+)[ -]?nm (?:technology|process)|(?:\d+\.?\d*)\s*(?:tops?|pj)/(?:w|op|bit)|'
    r'digital (?:circuits?|design)|arithmetic circuits?|analog design|hardware circuits?',
    '芯片|集成电路|数字电路|器件建模|模拟芯片|处理器架构|处理器设计|光刻|硬件电路|芯片级|晶圆制造|硬件电路设计')
IRRELEVANT = re.compile(
    r'\b(?:lab[ -]on[ -](?:a[ -])?chip|organ[s]?[ -]on[ -](?:a[ -])?chip|microfluid\w*|'
    r'chip[ -]seq|chromatin immunoprecipitation|gene expression|food packaging|wood chips?|'
    r'episodic memory|working memory|long short[ -]term memory|shape memory|immune memory|'
    r'batter(?:y|ies)|quantum circuits?|electrochemical impedance|power grids?|photovoltai\w*|'
    r'short[ -]circuit (?:current|fault|ratio)|brain circuits?|integrated care|solar cells?|'
    r'electrical discharge machining|antibody[ -]drug conjugate\w*|state of charge|'
    r'cancer|clinical trial[s]?|stroke patients?|parkinson\w*|alzheimer\w*)\b|'
    r'微流控|器官芯片|光伏电池|医学诊断|临床试验|招标|教学改革|教育改革|人才培养|教学课程|产业政策|产业集群|专利计量|文献计量|产业链韧性', re.I)
NON_TECH = re.compile(r'^(?:editorial|erratum|correction (?:to|of)|retraction|preface|guest editorial|'
                      r'table of contents|index of authors|call for|in memoriam|publisher.s note)\b|'
                      r'\b(?:patent analysis|bibliometric|stock market|trade polic\w*|supply chain|'
    r'industrial policy|teaching methods?|curriculum|export controls?|smart (?:window )?(?:curtains?|'
    r'irrigation|parking|street lamps?|door locks?|trash bins?)|intelligent curtains?)\b|'
    r'招标|教学改革|教育改革|人才培养|教学课程|产业政策|产业集群|专利计量|文献计量|产业链韧性|产业经济|供应链风险|'
    r'\b(?:dna synthesis|dna sequencing|chemical synthesis|enzyme assay|enzymatic dna)\b', re.I)


def _normalize(text):
    return re.sub(r'[‐‑–—−]', '-', unicodedata.normalize('NFKC', text or '')).strip()


@lru_cache(maxsize=6144)
def subject_field(title, abstract=''):
    """Return a subject label only if this item itself has a technical IC anchor."""
    title, abstract = _normalize(title), _normalize(abstract)[:4200]
    if not title or NON_TECH.search(title):
        return ''
    if (re.search(r'\b(?:metal.integrated suspended line|waveguide singlet|filtering antenna array)\b',
                  title+' '+abstract, re.I)
            and not re.search(r'\b(?:on.chip|cmos|integrated circuit|packag\w+|interposer|sic mosfet)\b',
                              title+' '+abstract,re.I)):
        return ''
    # A board-level power converter can use semiconductor devices without
    # contributing any chip, device, package or on-chip supply technology.
    if (re.search(r'\b(?:dc[ -]dc|ac[ -]dc|switched[ -]capacitor|traction|vehicle) (?:power )?'
                  r'(?:converter|inverter)|\b(?:mild hybrid|electric vehicle|on[ -]board charger)',title,re.I)
            and re.search(r'board[ -]level|vehicle|traction|battery charger',title+' '+abstract,re.I)
            and not re.search(r'\b(?:integrated circuits?|power management ic|monolithic|on[ -]chip|'
                              r'cmos|bicmos|bcd (?:process|technology)|chip[ -]scale|die[ -]area)\b',title+' '+abstract,re.I)):
        return ''
    direct = next((label for label, regex in FIELDS if regex.search(title)), '')
    if IRRELEVANT.search(title) and not (direct and re.search(
            r'\b(?:cmos|fpga|asic|soc|rtl|vlsi|sram|mosfet|risc-v|integrated circuit)\b|集成电路|晶体管', title, re.I)):
        return ''
    if direct:
        return direct
    if not SUPPORT.search(title):
        return ''
    deep = next((label for label, regex in FIELDS if regex.search(abstract)), '')
    if deep:
        return deep
    if COMBINATION.search(title) and (not abstract or COMBINATION.search(abstract)):
        return '芯片与硬件实现'
    if abstract and COMBINATION.search(abstract) and len({m.group().casefold() for m in SUPPORT.finditer(title)}) >= 2:
        return '芯片与硬件实现'
    return ''


# Secondary routing for already screened works only. Never use a person's
# other publications, prior card topic, venue, task or affiliation as a label.
# Prefer specific devices or applications over generic technology mentions.
RELATED_TERMS = tuple((topic,re.compile(r'(?<![a-z0-9])(?:'+terms+r')(?![a-z0-9])',re.I))
    for topic,terms in (
        ('rtl',r'rtl (?:test|debug|verification)|hardware (?:design )?code (?:fault|bug)|'
               r'(?:traces? of soc designs?|systemc tlm|logic verification|assertion.based hardware verification)'),
        ('hardware-security',r'physically unclonable|pufs?|logic locking|fault.tolerant|soft.error tolerant|'
                             r'reliable integrated circuits?|silicon lifetime|upset.tolerant|single.event effect hardening'),
        ('chiplet',r'interposers?|microbumps?|through.substrate vias?|ball grid arrays?|3.d stacked (?:integrated circuits?|chips?)|'
                   r'chiplet.package|monolithic 3d stacked|stacked chips?'),
        ('pim',r'near[ -]memory (?:computation|processing|computing)|in[ -]memory[ -]computing|computing[ -]in[ -]memory|'
               r'logic[ -]in[ -]memory|(?:sram|memristor)[ -]based cim|memristor crossbar arrays?'),
        ('memory-devices',r'last[ -]level cache|high.density searching|cache miss latency|content addressable memory|'
                          r'(?:diode|gate|gan|transistor) memor\w*|memory window|multilevel memor\w*|'
                          r'(?:semiconductor|nonvolatile|ferroelectric|flash) memor\w*|transistor .*? for memory'),
        ('sensing-embedded',r'ecg classification processor|semg.based|temperature sensor|hall sensor|stimulator|'
                            r'readout circuit|direct tof|avalanche diodes?|neuromodulation soc|'
                            r'keyword spotting (?:system|processor)|terahertz detector|fmcw radar|'
                            r'ferroelectric optoelectronic transistors?|wearable ecg'),
        ('power-thermal',r'on.chip (?:voltage|power)|voltage droop|low.dropout regulator|on.chip digital soft.start|'
                         r'(?:power.tracking )?supply modulator|active rectifier|electrothermal migration|'
                         r'(?:p.gan gate|power) hemt|on.chip tunable negative power supply'),
        ('eda-physical',r'analog routing|global routing|track assignment|timing sensitivity|detailed placement|'
                        r'parasitic extraction|floorplanning|multiplier synthesis|standard cell layout|circuit timing prediction'),
        ('analog',r'cmos (?:lo source|signal generator|rectifier|(?:(?:electronic )?synaptic )?circuits?)|'
                  r'voltage reference|clock duty.cycle|'
                  r'offset calibration|front.end circuit|integrated rectifier|'
                  r'afe circuit|oscillators?|on.chip antenna|antenna.on.chip|on.chip .*?antenna|'
                  r'(?:dual.band|thz) radiator|vco|lna|vga|Δ.Σ modulators?|'
                  r'(?:ook|delta.sigma) modulator|transceivers?|analog (?:demultiplexer|integrated circuit\w*|neural.network)|'
                  r'pam.4 (?:transmitter|wideband amplifier)|on.chip wilkinson|charge.trapping transistors?|'
                  r'voltage.mode transmitter|pipelined adcs?|digital.to.analog converter|analog.to.digital converter|'
                  r'bandwidth enhanced afe|cmos signal|on.chip offset'),
        ('ai-accelerators',r'processors?|networks?.on.chip|switching noc|processing unit|reconfigurable spatial architectures?|'
                           r'multi.core architectures?|training processor|algorithm.hardware co.design\w*|'
                           r'hardware architecture|training accelerator|accelerat\w+ (?:with|using) fpga|'
                           r'fpga.based hardware|hardware implementation|computing hardware|tensor accelerator'),
        ('process',r'hemts?|transistors?|semiconductor devices?|nanosheet\w*|hemt devices?|'
                   r'(?:trench|sic|power) mosfets?|fefets?|all.around devices?'),
    ))


def topic_evidence(title,abstract):
    """Find a technical anchor only when the ordinary directory classifier abstains."""
    if not abstract or not subject_field(title,abstract):
        return None
    for content in (_normalize(title),_normalize(abstract)[:4200]):
        for topic,terms in RELATED_TERMS:
            if match:=terms.search(content):
                return topic,match.group(0)[:96]
    return None


def prune(batch):
    """Reject out-of-scope content before the model and at the database boundary."""
    removed = 0
    for group in ('publications', 'projects', 'notices'):
        passed = []
        for row in batch[group]:
            if subject_field(row['title'], row.get('abstract', '')):
                passed.append(row)
            else:
                removed += 1
        batch[group] = passed
    if removed:
        batch['stats']['offTopic'] = batch['stats'].get('offTopic', 0) + removed
