import sys,pathlib
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]/"src"))
from yichen_research.cli import build_parser,_normalize_search_legacy
def parse(a):
 p=build_parser();x=p.parse_args(a);_normalize_search_legacy(x,p);return x
def test_legacy_platform_query():
 a=parse(["--tier","free","search","youtube","AI video"]);assert a.platform=="youtube" and a.query==["AI video"]
def test_legacy_query_only():
 a=parse(["search","hello world"]);assert a.query==["hello world"]
def test_modern_unchanged():
 a=parse(["search","--query","x","--platform","youtube"]);assert a.query==["x"] and a.platform=="youtube"
if __name__=="__main__":
 test_legacy_platform_query();test_legacy_query_only();test_modern_unchanged();print("3/3 ok")
