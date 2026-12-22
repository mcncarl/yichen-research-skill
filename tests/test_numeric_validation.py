import subprocess,sys,pathlib,json,tempfile,os
ROOT=pathlib.Path(__file__).resolve().parents[1]/"skills"/"yichen-research"
def cli(*a):
 r=subprocess.run([sys.executable,"scripts/run.py","--tier","free",*a],cwd=ROOT,capture_output=True,text=True);return r.returncode,r.stdout+r.stderr
def test_limit_zero_plan_rejected():
 rc,out=cli("search","--query","x","--limit","0","--plan");assert rc==2 and "Limit must be positive" in out,out
def test_aggregate_negative_rejected():
 with tempfile.NamedTemporaryFile("w",suffix=".json",delete=False) as f:f.write('{"items":[]}');p=f.name
 rc,out=cli("aggregate",p,"--token-budget","-5");assert rc==2 and "non-negative" in out,out
if __name__=="__main__":
 test_limit_zero_plan_rejected();test_aggregate_negative_rejected();print("2/2 ok")
