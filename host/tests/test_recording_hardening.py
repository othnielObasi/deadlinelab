import json
import pytest
from dlab.recording import load_recording
from dlab.results import ResultFormatError
from test_eligibility import rows, load
from dlab.eligibility import assess

@pytest.mark.parametrize('line', ['{"meta":{"kind":"recording","version":1,"version":2}}', '{"meta":{"kind":"recording","cycles_per_sec":NaN}}'])
def test_ambiguous_json(tmp_path,line):
    p=tmp_path/'bad.dlr'; p.write_text(line+'\n')
    with pytest.raises(ResultFormatError): load_recording(p)

def test_oversize_line(tmp_path):
    p=tmp_path/'bad.dlr'; p.write_text(' '* (1024*1024+1))
    with pytest.raises(ResultFormatError): load_recording(p)

def test_oversize_payload(tmp_path):
    data=rows(); data[2].update(p='00'*1025,len=1025,full=1025)
    with pytest.raises(ResultFormatError): load(tmp_path,data)

def test_missing_loss_accounting(tmp_path):
    data=rows(); del data[-1]['summary']['client']['dropped']
    assert not assess(load(tmp_path,data),{'service'}).eligible

def test_concurrent_lifecycle(tmp_path):
    data=rows(); data[2]['tid']=2; data[3]['tid']=2
    assert not assess(load(tmp_path,data),{'service'}).eligible

def test_cross_thread_detach(tmp_path):
    data=rows(); data.insert(-1,dict(data[3],seq=3,t=3,k='detach',tid=2)); data[-1]['summary']['client']['events']=4
    assert not assess(load(tmp_path,data),{'service'}).eligible
