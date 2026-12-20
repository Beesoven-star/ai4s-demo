from src import judgment_search, indicator_retrieval as ir


def test_balanced():
    rows=[dict(title='FPGA H2C throughput 12 GB/s') for _ in range(20)]
    rows.extend([dict(title='FPGA CRC checksum'),dict(title='DMA latency 10 ns')])
    ranked=ir.balance(rows,[dict(label=l) for l in ['吞吐量','数据完整性','时延']],3)
    assert ranked[1:]==rows[-2:]


def test_separate_queries(monkeypatch):
    seen=[]
    def lookup(q):
        seen.append(q)
        return []
    monkeypatch.setattr(judgment_search,'_lookup',lookup)
    judgment_search.enrich(dict(title='PCIe FPGA DMA',question='confidential'),
        [dict(label=l) for l in ('主机到板卡吞吐量','板卡到主机吞吐量','小块传输时延','数据完整性')],{})
    assert sorted(seen)==sorted(['PCIE FPGA DMA'+q for q in ('',' throughput',' latency',' data integrity')])


def test_local_reference_only_matches_true_direction():
    task=dict(title='PCIe Gen4 FPGA DMA',question='')
    work=dict(excerpt='H2C 最大带宽为 6.91 GBps',grade='B',title='FPGA DMA',reason='PCIe Gen3',date='2024',url='https://example.org')
    def ref(label):
        return ir.local_reference(task,dict(id='k',label=label),work)
    hit=ref('主机到板卡平均吞吐量')
    assert hit['differentGeneration'] and '峰值不能替代平均值' in hit['conditionGaps']
    for label in ['板卡到主机吞吐量','数据完整性','P99 时延']:
        assert not ref(label)
    work['grade']='C'
    assert not ref('吞吐量')
