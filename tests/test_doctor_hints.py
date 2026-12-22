import subprocess,sys,pathlib,json
ROOT=pathlib.Path(__file__).resolve().parents[1]/"skills"/"yichen-research"
def test_hints_key_present():
 r=subprocess.run([sys.executable,"scripts/run.py","--tier","free","doctor"],cwd=ROOT,capture_output=True,text=True)
 assert r.returncode==0,r.stdout+r.stderr
 rep=json.loads(r.stdout);assert isinstance(rep.get("hints"),list),rep.keys()
 if not rep["free_tier"]["yt_dlp"]:assert any("yt-dlp" in h for h in rep["hints"])
if __name__=="__main__":
 test_hints_key_present();print("1/1 ok")
