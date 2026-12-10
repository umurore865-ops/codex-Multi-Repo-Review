"""Read-only acceptance runner; sample names/paths are supplied, never assumed."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from multirepo.core import Repository, ReviewError, ScanPolicy, comparison, discover, file_diff, overview

parser=argparse.ArgumentParser()
parser.add_argument('--root',action='append',required=True)
parser.add_argument('--policy',required=True)
parser.add_argument('--output',required=True)
args=parser.parse_args()
policy=ScanPolicy.parse(json.loads(Path(args.policy).read_text()))
reports=[]
for root in args.root:
    root_path=Path(root).resolve()
    scan=discover([str(root_path)],policy=policy)
    report={'sample':root_path.name,'coverage':scan['coverage'],'counts':scan['counts'],
            'stopReason':scan['stopReason'],'elapsed':scan['elapsed'],'policy':scan['policy'],'repositories':[]}
    for raw in scan['repositories']:
        repo=Repository(**raw)
        record={'path':str(Path(repo.path).relative_to(root_path)), 'repositoryId':repo.repositoryId,
                'worktreeId':repo.id,'gitFile':Path(repo.path,'.git').is_file(),'modes':{}}
        try: record['overview']=overview(repo)
        except ReviewError as exc: record['overviewError']=exc.json()
        for mode in ('unstaged','staged','commit','base'):
            try:
                c=comparison(repo,'real-acceptance',mode,'HEAD' if mode in ('commit','base') else '')
                outcome={'state':c['state'],'files':len(c['files'])}
                # Do not copy business diffs or unrelated untracked contents to the report.
                if mode=='commit' and c['files']:
                    diff=file_diff(repo,c,c['files'][0]['id'])
                    outcome.update(diffBytes=len(diff['patch'].encode()),truncated=diff['truncated'],binary=diff['binary'])
                record['modes'][mode]=outcome
            except ReviewError as exc: record['modes'][mode]={'error':exc.code}
        report['repositories'].append(record)
    reports.append(report)
    print(json.dumps({'sample':report['sample'],'worktrees':len(report['repositories']),
                      'repositories':len({r['repositoryId'] for r in report['repositories']}),
                      'coverage':report['coverage'],'elapsed':report['elapsed']}),flush=True)
Path(args.output).write_text(json.dumps({'readOnly':True,'samples':reports},ensure_ascii=False,indent=2))
