"""Read-only OSV audit of exact lockfiles; no install, build, auth or model calls.

Only public registry package names and versions leave the machine. Missing or
truncated responses fail closed as incomplete, never as a clean audit.
"""
import argparse
import datetime
import json
import pathlib
import time
try:
    import tomllib
except ModuleNotFoundError:
    import tomli as tomllib
import urllib.error
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parents[1]

def inventory():
    packages = {}
    for p in tomllib.loads((ROOT/'desktop/src-tauri/Cargo.lock').read_text())['package']:
        if p.get('source', '').startswith('registry+'):
            packages[('crates.io', p['name'], p['version'])] = {'scope': 'cargo_locked'}
    lock = json.loads((ROOT/'desktop/package-lock.json').read_text())
    for path, p in lock.get('packages', {}).items():
        if not path or 'node_modules/' not in path or not p.get('version') or p.get('link'):
            continue
        name = p.get('name') or path.rsplit('node_modules/', 1)[1]
        if not p.get('resolved', '').startswith('https://registry.npmjs.org/'):
            continue
        packages[('npm', name, p['version'])] = {'scope': 'development' if p.get('dev') else 'runtime'}
    return sorted(packages.items())

def post(payload):
    for attempt in range(2):
        try:
            req = urllib.request.Request('https://api.osv.dev/v1/querybatch',
                json.dumps(payload).encode(), {'Content-Type':'application/json', 'User-Agent':'NexusBro-lockfile-security-review/1.0'})
            with urllib.request.urlopen(req, timeout=20) as response:
                raw = response.read(8*1024*1024+1)
            if len(raw)>8*1024*1024: raise ValueError('oversized response')
            return json.loads(raw)
        except urllib.error.HTTPError as error:
            if error.code not in (429, 500, 502, 503, 504) or attempt: raise
        except (TimeoutError, urllib.error.URLError):
            if attempt: raise
        time.sleep(2)

def audit():
    rows = inventory()
    result = {'at':datetime.datetime.now(datetime.timezone.utc).isoformat(),
        'source':'https://google.github.io/osv.dev/post-v1-querybatch/',
        'complete':False,'packages':len(rows),'findings':[], 'notes':[
        'A matching advisory is not proof of an exploitable application path.',
        'Cargo.lock includes target-specific, optional and build dependencies.',
        'CEF/Chromium native binaries and git/local packages are outside this registry scan.']}
    for start in range(0,len(rows),250):
        chunk=rows[start:start+250]
        queries=[{'package':{'ecosystem':k[0],'name':k[1]},'version':k[2]} for k,_ in chunk]
        pending=list(enumerate(queries))
        for page in range(10):
            if not pending: break
            data=post({'queries':[q for _,q in pending]})['results']
            if len(data)!=len(pending):raise ValueError('result cardinality mismatch')
            following=[]
            for (index,query),answer in zip(pending,data):
                key,meta=chunk[index]
                for v in answer.get('vulns',[]):
                    result['findings'].append({'ecosystem':key[0],'name':key[1],'version':key[2],**meta,'id':v['id'],'modified':v.get('modified')})
                if answer.get('next_page_token'):
                    following.append((index,{**query,'page_token':answer['next_page_token']}))
            pending=following
        if pending:raise ValueError('pagination incomplete')
    result['complete']=True
    return result

if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--out',required=True);args=parser.parse_args()
    target=pathlib.Path(args.out);target.parent.mkdir(parents=True,exist_ok=True)
    target.write_text(json.dumps({'complete':False,'reason':'not completed'}))
    result=audit();target.write_text(json.dumps(result,indent=2)+'\n')
    print(json.dumps({'complete':result['complete'],'packages':result['packages'],'advisoryMatches':len(result['findings'])}))
