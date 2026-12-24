import sys,pathlib
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]/"src"))
from yichen_research.providers.social_free.free_state import retry_after
def test_huge_capped():
 assert retry_after({"Retry-After":"9999999999"})==3600
def test_small_unchanged():
 assert retry_after({"Retry-After":"120"})==120
if __name__=="__main__":
 test_huge_capped();test_small_unchanged();print("2/2 ok")
