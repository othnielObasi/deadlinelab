import json
import pytest
from dlab.recording import load_recording
from dlab.results import ResultFormatError

@pytest.mark.parametrize('version,priority', [(1,None),(2,12)])
def test_payload_metadata(tmp_path, version, priority):
    p = tmp_path / 'run.dlr'
    event = dict(c='client',seq=0,t=1,pid=1,tid=1,k='send',id=2,st=0,len=2,full=3,p='0102')
    if priority is not None:
        event['priority'] = priority
    p.write_text('\n'.join(map(json.dumps,[{'meta':{'kind':'recording','version':version}},event])))
    e = load_recording(p).events[0]
    assert e.sender_priority == priority and not e.payload_complete
    event['full'] = 2
    p.write_text('\n'.join(map(json.dumps,[{'meta':{'kind':'recording','version':version}},event])))
    assert load_recording(p).events[0].payload_complete
    event['len'] = 1
    p.write_text('\n'.join(map(json.dumps,[{'meta':{'kind':'recording','version':version}},event])))
    with pytest.raises(ResultFormatError):
        load_recording(p)
