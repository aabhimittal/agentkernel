import pytest, sqlite3, threading, subprocess, sys, pathlib, random, time, signal
SRC=str(pathlib.Path(__file__).parents[1]/"src/agentkernel"); sys.path.insert(0,SRC)
from kernel import *
@pytest.fixture
def s(tmp_path): return EventStore(tmp_path/"e.db")
def test_append_only(s):
    s.append("r","p","X",{})
    for q in ("UPDATE events SET type='Y'","DELETE FROM events"):
        with pytest.raises(sqlite3.IntegrityError): s.db.execute(q)
def test_cas(tmp_path):
    c=CAS(tmp_path/"c"); h=c.put(b"a"); assert c.put(b"a")==h and c.get(h)==b"a"
    (tmp_path/"c"/h).write_bytes(b"b")
    with pytest.raises(IOError): c.get(h)
def test_dag():
    check_dag([{"id":"a","deps":[]},{"id":"b","deps":["a"]}])
    with pytest.raises(ValueError): check_dag([{"id":"a","deps":["b"]},{"id":"b","deps":["a"]}])
    with pytest.raises(ValueError): check_dag([{"id":"a","deps":["z"]}])
def test_ready_needs_verified(s):
    for t in ({"id":"a","deps":[]},{"id":"b","deps":["a"]}): s.append("r","k","TaskAdded",t)
    assert ready(fold(s.read("r")))==["a"]
    s.append("r","k","TaskStatus",{"id":"a","status":"DONE"}); assert ready(fold(s.read("r")))==[]
    s.append("r","k","TaskStatus",{"id":"a","status":"VERIFIED"}); assert ready(fold(s.read("r")))==["b"]
def test_caps():
    c=[{"op":"fs:read","scope":"/w/src"}]
    assert allowed(c,"fs:read","/w/src/a.py")
    for t in ("/w/src/../.env","/w/src-secret/x"): assert not allowed(c,"fs:read",t)
    assert not allowed(c,"fs:write","/w/src/a.py")
    with pytest.raises(Denied): attenuate(c,[{"op":"fs:read","scope":"/w"}])
def test_budget_race(tmp_path):
    p=tmp_path/"b.db"; EventStore(p); ok=[]; no=[]
    def w(i):
        try: reserve(EventStore(p),"r",f"p{i}",300,1000); ok.append(i)
        except OverBudget: no.append(i)
    th=[threading.Thread(target=w,args=(i,)) for i in range(8)]
    [t.start() for t in th]; [t.join() for t in th]
    assert len(ok)==3 and len(no)==5
def test_stuck_survives_restart_and_ignores_progress(tmp_path):
    c=[{"op":"exec","scope":"pytest"}]; h={"exec":("worktree",lambda t,a:(False,"boom"))}
    for i in range(3): Dispatcher(EventStore(tmp_path/"e"),"r",h).call("p",c,str(i),"exec","pytest",[],"tree1")
    d=Dispatcher(EventStore(tmp_path/"e"),"r",h)
    with pytest.raises(Stuck): d.call("p",c,"3","exec","pytest",[],"tree1")
    d.call("p",c,"4","exec","pytest",[],"tree2")
def T(i,deps=(),w="/w"): return {"id":i,"deps":list(deps),"caps":[{"op":"fs:write","scope":w}],"budget_micro_usd":100}
def test_overlap():
    check_overlap([T("a",w="/w/a"),T("b",w="/w/b")]); check_overlap([T("a"),T("b",["a"])])
    with pytest.raises(ValueError): check_overlap([T("a",w="/w"),T("b",w="/w/x")])
def test_loop_retries_then_fails(s):
    s.append("r","k","TaskAdded",T("a")); s.append("r","k","TaskAdded",T("b",["a"]))
    st=run_loop(s,"r",lambda p,t:50,lambda t:False,1000)
    assert st["tasks"]["a"]["status"]=="FAILED" and st["tasks"]["b"]["status"]=="PENDING" and st["spent"]==100
CHILD="""
import sys,time; sys.path.insert(0,sys.argv[1]); from kernel import *
d=sys.argv[2]; s=EventStore(d+"/e.db")
def push(t,a): open(d+"/pushes","a").write(t+chr(10)); time.sleep(.01); return True,"ok"
D=Dispatcher(s,"r",{"push":("external",push)})
def drv(pid,t):
    time.sleep(.01); D.call(pid,[{"op":"push","scope":t["id"]}],pid,"push",t["id"],[]); time.sleep(.01); return 50
st=run_loop(s,"r",drv,lambda t:True,10**9,max_tries=99)
"""
def test_kill9(tmp_path):
    random.seed(1); human=dup=0
    for n in range(50):
        d=tmp_path/str(n); d.mkdir(); s=EventStore(d/"e.db")
        for i in "abc": s.append("r","k","TaskAdded",T(i))
        p=subprocess.Popen([sys.executable,"-c",CHILD,SRC,str(d)]); time.sleep(random.uniform(.04,.2)); p.kill(); p.wait()
        subprocess.run([sys.executable,"-c",CHILD,SRC,str(d)],check=True)
        st=fold(s.read("r")); assert not st["open_calls"] and not st["reserved"]
        assert {t["status"] for t in st["tasks"].values()} <= {"VERIFIED","NEEDS_HUMAN"}
        human+=sum(t["status"]=="NEEDS_HUMAN" for t in st["tasks"].values())
        pushes=(d/"pushes").read_text().split() if (d/"pushes").exists() else []
        dup+=len(pushes)-len(set(pushes))
    print("human",human,"dup",dup); assert dup==0
def test_replay(s):
    s.append("r","p","Reserved",{"micro_usd":5}); s.append("r","p","Settled",{"micro_usd":4})
    assert fold(s.read("r"))==fold(s.read("r")) and fold(s.read("r"))["spent"]==4
