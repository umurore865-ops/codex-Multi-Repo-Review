"""Run explicitly on a host that permits loopback sockets: python3 tests/http_smoke.py."""
import http.client
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from urllib.parse import urlsplit

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from test_review import init  # imported below through tests dir on sys.path


with tempfile.TemporaryDirectory(prefix='multi-review-http-') as temporary:
    base=Path(temporary); repo=init(base/'workspace')
    # Exercise exactly the process launch used by the MCP tool, including child lifetime.
    env=dict(os.environ,PLUGIN_DATA=str(base/'state'))
    requests=[{'jsonrpc':'2.0','id':1,'method':'initialize','params':{'protocolVersion':'2025-06-18','capabilities':{},'clientInfo':{'name':'http-smoke','version':'1'}}},
              {'jsonrpc':'2.0','method':'notifications/initialized'},
              {'jsonrpc':'2.0','id':2,'method':'tools/call','params':{'name':'open_workspace','arguments':{'roots':[str(repo)]}}}]
    result=subprocess.run([sys.executable,'review.py','mcp'],input=''.join(json.dumps(r)+'\n' for r in requests),text=True,capture_output=True,timeout=20,env=env,cwd=Path(__file__).resolve().parents[1])
    reply=json.loads(result.stdout.splitlines()[-1])
    assert not reply['result']['isError'],reply
    descriptor=reply['result']['structuredContent']; url=urlsplit(descriptor['url'])
    token=url.fragment
    def call(operation,data=None,credential=token,origin=None,host=None):
        connection=http.client.HTTPConnection('127.0.0.1',url.port,timeout=20)
        headers={'Content-Type':'application/json','X-Workspace-Token':credential}
        if origin: headers['Origin']=origin
        if host: headers['Host']=host
        connection.request('POST','/api/'+operation,json.dumps(data or {}),headers)
        response=connection.getresponse(); body=json.loads(response.read()); connection.close()
        return response.status,body
    try:
        assert call('info')[0]==200
        assert call('info',credential='wrong')[0]==401
        assert call('info',origin='https://untrusted.invalid')[0]==403
        assert call('info',host='untrusted.invalid')[0]==403
        job=call('scan',{'policy':{'maxDepth':3},'manual':[]})[1]['jobId']
        for _ in range(100):
            status=call('scan-status',{'jobId':job})[1]
            if status['state']!='running': break
            time.sleep(.05)
        assert status['state']=='done',status
        repository=status['result']['repositories'][0]['id']
        code,comparison=call('compare',{'repository':repository,'mode':'commit','reference':'HEAD'})
        assert code==200,comparison
        code,diff=call('diff',{'repository':repository,'comparison':comparison['id'],'file':'0'})
        assert code==200 and '+seed' in diff['patch'],diff
        assert call('compare',{'repository':repository,'mode':'commit','reference':'not-a-real-ref'})[1]['error']['code']=='invalid_reference'
        assert call('diff',{'repository':repository,'comparison':'expired','file':'0'})[1]['error']['code']=='comparison_expired'
        assert (base/'state/preferences.json').exists()
        print('PASS MCP panel launch after stdio exit; token, Host, Origin; scan → commit → diff; invalid ref; expired comparison; preferences')
    finally:
        call('stop')
