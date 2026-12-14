import json
import pytest
from dlab.recording import load_recording, inspect
from dlab.eligibility import assess
from dlab.results import ResultFormatError


def rows():
    def event(seq, kind, payload=b'', priority=-1):
        return dict(c='client', seq=seq,t=seq,pid=1,tid=1,k=kind,id=4,st=0,len=len(payload),full=len(payload),p=payload.hex(),priority=priority)
    return [{'meta':{'kind':'recording','version':2,'components':['client']}},event(0,'name_open',b'service'),event(1,'send',b'\x00\x02',12),event(2,'send_done'),{'summary':{'client':{'events':3,'dropped':0,'opened':True}}}]


def load(tmp_path, data):
    p=tmp_path/'test.dlr';p.write_text('\n'.join(map(json.dumps,data)));return load_recording(p)


def test_eligible(tmp_path):
    rec=load(tmp_path,rows());assert assess(rec,{'service'}).eligible
    assert not assess(rec,set()).eligible

@pytest.mark.parametrize('field,value',[('priority',-1),('full',3),('id',9)])
def test_reject_send(tmp_path,field,value):
    data=rows();data[2][field]=value;assert not assess(load(tmp_path,data),{'service'}).eligible

@pytest.mark.parametrize('field,value',[('priority',True),('priority',256),('seq',1.5),('pid',-1)])
def test_invalid_event(tmp_path,field,value):
    data=rows();data[2][field]=value
    with pytest.raises(ResultFormatError):load(tmp_path,data)


def test_count_mismatch(tmp_path):
    data=rows();data[-1]['summary']['client']['events']=2;assert not inspect(load(tmp_path,data)).complete


def test_version(tmp_path):
    data=rows();data[0]['meta']['version']=3
    with pytest.raises(ResultFormatError):load(tmp_path,data)


def test_duplicate_meta(tmp_path):
    data=rows();data.insert(1,data[0])
    with pytest.raises(ResultFormatError):load(tmp_path,data)


def test_inflight_detach(tmp_path):
    data=rows();data[3]['k']='detach';assert not assess(load(tmp_path,data),{'service'}).eligible
