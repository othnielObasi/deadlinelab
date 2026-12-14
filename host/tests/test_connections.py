from dlab.recording import Event, label_connections
import struct

def ev(seq, kind, payload=b'', pid=1, tid=1, full=None):
    return Event('client',seq,seq,pid,tid,kind,4,0,len(payload),len(payload) if full is None else full,payload)

def test_reuse_and_inflight_reply():
    events=[ev(0,'name_open',b'first'),ev(1,'send'),ev(2,'detach'),ev(3,'name_open',b'second'),ev(4,'send_done'),ev(5,'send')]
    label_connections(events)
    assert events[1].destination == events[4].destination == ('name_open','first')
    assert events[5].destination == ('name_open','second')
    assert events[5].connection_generation == 2

def test_unknown_truncated_and_process_isolation():
    events=[ev(0,'name_open',b'x',full=3),ev(1,'send'),ev(2,'name_open',b'valid'),ev(3,'send',pid=2),ev(4,'detach'),ev(5,'send')]
    label_connections(events)
    assert all(events[i].destination is None for i in (1,3,5))

def test_direct_attach():
    events=[ev(0,'attach',struct.pack('<IIIII',1,2,3,4,5)),ev(1,'pulse')]
    label_connections(events)
    assert events[1].destination == ('attach',1,2,3,4,5)
