import sys,pathlib
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]/"src"))
from yichen_research.providers.social_free.http_utils import PublicTransportError,_decompress_body
from yichen_research.providers.social_free.discovery import classify
def test_timeout_classification():
 assert classify(PublicTransportError("x",is_timeout=True)).code=="public_timeout"
 assert classify(PublicTransportError("x")).code!="public_timeout"
def test_corrupt_gzip_unified():
 try:
  _decompress_body(b"not-gzip",{"content-encoding":"gzip"},1024)
  raise AssertionError("should raise")
 except PublicTransportError:pass
if __name__=="__main__":
 test_timeout_classification();test_corrupt_gzip_unified();print("2/2 ok")
