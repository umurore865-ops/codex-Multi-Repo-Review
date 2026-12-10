import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

from multirepo.core import (Repository, ReviewError, ScanPolicy, comparison, discover,
                           file_diff, git, overview, probe, resolve, validate_repo)
from multirepo.server import Workspace


def run(path, *args):
    return subprocess.check_output(['git', '-C', str(path), *args], stderr=subprocess.PIPE).decode().strip()


def init(path, content='seed\n'):
    path.mkdir(parents=True, exist_ok=True)
    run(path, 'init', '-b', 'shared-name')
    run(path, 'config', 'user.name', 'Fixture')
    run(path, 'config', 'user.email', 'fixture@example.invalid')
    (path / 'file.txt').write_text(content)
    commit(path, 'initial')
    return path


def commit(path, message):
    run(path, 'add', '--all')
    run(path, 'commit', '-m', message)
    return run(path, 'rev-parse', 'HEAD')


class CoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='multi-review-')
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.root = init(self.base / 'space')

    def compare(self, path=None, mode='unstaged', reference=''):
        return comparison(probe(path or self.root), 'test-workspace', mode, reference)

    def test_root_nested_ignored_same_branch_and_overlapping_roots(self):
        (self.root / '.gitignore').write_text('ignored/\n')
        child = init(self.root / 'ignored' / 'arbitrary' / 'repo', 'different\n')
        other = init(self.root / 'elsewhere' / 'repo', 'other\n')
        scan = discover([str(self.root)], policy=ScanPolicy(maxDepth=6))
        paths = {r['path'] for r in scan['repositories']}
        self.assertEqual(paths, {str(self.root), str(child), str(other)})
        self.assertEqual({r['branch'] for r in scan['repositories']}, {'shared-name'})
        self.assertEqual(len({r['repositoryId'] for r in scan['repositories']}), 3)
        overlap = discover([str(self.root),str(child)])
        self.assertEqual(len(overlap['repositories']), 3)
        self.assertTrue(any(i['kind']=='duplicate_or_cycle' for i in overlap['issues']))

    def test_worktree_gitfile_identity_alias_and_move(self):
        linked = self.base / 'linked location'
        run(self.root, 'worktree', 'add', '-b', 'linked-branch', str(linked))
        self.assertTrue((linked / '.git').is_file())
        a, b = probe(self.root), probe(linked)
        self.assertEqual(a.repositoryId,b.repositoryId)
        self.assertNotEqual(a.id,b.id)
        alias = self.base / 'alias'; alias.symlink_to(linked, target_is_directory=True)
        self.assertEqual(probe(alias).id,b.id)
        self.assertEqual(len(discover([str(self.root)],manual=[str(linked),str(alias)])['repositories']),2)
        before = probe(self.root)
        moved = self.base / 'moved'; self.root.rename(moved)
        self.assertEqual(probe(moved).id,before.id)
        with self.assertRaises(ReviewError) as raised: validate_repo(before)
        self.assertEqual(raised.exception.code,'repository_unavailable')

    def test_submodule_gitfile(self):
        source = init(self.base/'source','submodule seed\n')
        run(self.root,'-c','protocol.file.allow=always','submodule','add',str(source),'modules/中文 模块')
        scan=discover([str(self.root)])
        sub=probe(self.root/'modules/中文 模块')
        self.assertTrue(Path(sub.path,'.git').is_file())
        self.assertIn(sub.id,{r['id'] for r in scan['repositories']})
        self.assertNotEqual(sub.repositoryId,probe(self.root).repositoryId)

    def test_commit_only_valid_in_one_repository(self):
        other=init(self.base/'independent','unique other\n')
        (self.root/'file.txt').write_text('unique commit\n')
        sha=commit(self.root,'unique commit')
        self.assertEqual(resolve(probe(self.root),sha),sha)
        with self.assertRaises(ReviewError) as raised: self.compare(other,'commit',sha)
        self.assertEqual(raised.exception.code,'invalid_reference')
        with self.assertRaises(ReviewError): self.compare(other,'base','--output=bad')
        self.assertEqual(self.compare(other,'base','HEAD')['state'],'empty')

    def test_staged_unstaged_untracked_committed_and_empty(self):
        self.assertEqual(self.compare()['state'],'empty')
        (self.root/'file.txt').write_text('staged\n'); run(self.root,'add','file.txt')
        (self.root/'file.txt').write_text('unstaged\n')
        (self.root/'未跟踪 空格.txt').write_text('新行\n')
        status=overview(probe(self.root))
        self.assertEqual((status['staged'],status['unstaged'],status['untracked']),(1,1,1))
        staged=self.compare(mode='staged'); unstaged=self.compare()
        self.assertEqual(len(staged['files']),1); self.assertEqual(len(unstaged['files']),2)
        s=file_diff(probe(self.root),staged,'0')['patch']
        u=file_diff(probe(self.root),unstaged,'0')['patch']
        self.assertIn('+staged',s); self.assertNotIn('+unstaged',s)
        self.assertIn('-staged',u); self.assertIn('+unstaged',u)
        untracked=next(f for f in unstaged['files'] if f['untracked'])
        self.assertIn('+新行',file_diff(probe(self.root),unstaged,untracked['id'])['patch'])
        sha=commit(self.root,'update')
        self.assertEqual(self.compare()['state'],'empty')
        change=self.compare(mode='commit',reference=sha)
        self.assertEqual(change['target'],sha)
        self.assertEqual(self.compare(mode='base',reference=sha)['state'],'empty')

    def test_root_commit_unborn_and_first_parent_merge(self):
        root=self.compare(mode='commit',reference='HEAD')
        self.assertEqual(root['base'],'EMPTY')
        self.assertIn('+seed',file_diff(probe(self.root),root,'0')['patch'])
        unborn=self.base/'unborn'; unborn.mkdir(); run(unborn,'init','-b','fresh')
        (unborn/'fresh').write_text('first\n'); run(unborn,'add','fresh')
        staged=self.compare(unborn,'staged')
        self.assertEqual(staged['base'],'EMPTY（未出生分支）')
        self.assertIn('+first',file_diff(probe(unborn),staged,'0')['patch'])
        run(self.root,'checkout','-b','side')
        (self.root/'side').write_text('side\n'); commit(self.root,'side')
        run(self.root,'checkout','shared-name')
        (self.root/'main').write_text('main\n'); first=commit(self.root,'main')
        run(self.root,'merge','--no-ff','side','-m','merge')
        result=self.compare(mode='commit',reference='HEAD')
        self.assertEqual(result['base'],first)
        self.assertEqual([f['path'] for f in result['files']],['side'])

    def test_rename_chinese_space_newline_binary_delete_add(self):
        name='中文 空格\n文件.txt'
        (self.root/name).write_text('a\nb\nc\n'); (self.root/'bin').write_bytes(b'\0old')
        (self.root/'gone').write_text('gone\n'); commit(self.root,'add fixtures')
        run(self.root,'mv',name,'改名 后.txt')
        (self.root/'gone').unlink(); (self.root/'bin').write_bytes(b'\0new')
        (self.root/'new').write_text('new\n'); sha=commit(self.root,'rename and binary')
        result=self.compare(mode='commit',reference=sha)
        rename=next(f for f in result['files'] if f['status'].startswith('R'))
        self.assertEqual(rename['oldPath'],name); self.assertEqual(rename['path'],'改名 后.txt')
        self.assertIn('rename from',file_diff(probe(self.root),result,rename['id'])['patch'])
        binary=next(f for f in result['files'] if f['path']=='bin')
        self.assertTrue(file_diff(probe(self.root),result,binary['id'])['binary'])
        self.assertEqual({f['status'][0] for f in result['files']},{'A','D','M','R'})

    def test_scan_budgets_depth_exclusion_cancel_permissions_and_links(self):
        nested=init(self.root/'a'/'b'/'deep','deep\n')
        limited=discover([str(self.root)],policy=ScanPolicy(maxDepth=0))
        self.assertEqual(limited['coverage'],'partial')
        self.assertTrue(any(i['kind']=='depth_limit' for i in limited['issues']))
        budget=discover([str(self.root)],policy=ScanPolicy(maxEntries=1))
        self.assertEqual(budget['stopReason'],'entry_budget')
        directories=discover([str(self.root)],policy=ScanPolicy(maxDirectories=1))
        self.assertEqual(directories['stopReason'],'directory_budget')
        excluded=discover([str(self.root)],policy=ScanPolicy(excludes=['a']))
        self.assertGreater(excluded['counts']['excluded'],0)
        self.assertNotIn(str(nested),{r['path'] for r in excluded['repositories']})
        cancelled=threading.Event(); cancelled.set()
        self.assertEqual(discover([str(self.root)],cancel=cancelled)['stopReason'],'cancelled')
        (self.root/'loop').symlink_to(self.root,target_is_directory=True)
        linked=discover([str(self.root)],policy=ScanPolicy(followSymlinks=True))
        self.assertTrue(any(i['kind']=='duplicate_or_cycle' for i in linked['issues']))
        blocked=self.root/'private'; blocked.mkdir(); blocked.chmod(0)
        try:
            unreadable=discover([str(self.root)])
            if os.geteuid()!=0:
                self.assertTrue(any(i['kind']=='unreadable' and i['path']==str(blocked) for i in unreadable['issues']))
        finally: blocked.chmod(0o700)

    def test_metadata_not_traversed_and_manual_invalid(self):
        scan=discover([str(self.root)],manual=[str(self.base/'missing')])
        self.assertGreater(scan['counts']['metadata'],0)
        self.assertEqual(scan['coverage'],'partial')
        visited=[]
        original=os.scandir
        def observe(path): visited.append(str(path)); return original(path)
        with patch('multirepo.core.os.scandir',side_effect=observe): discover([str(self.root)])
        self.assertFalse(any('/.git/' in p or p.endswith('/.git') for p in visited))
        visited.clear()
        with patch('multirepo.core.os.scandir',side_effect=observe):
            metadata=discover([str(self.root/'.git/objects')])
        self.assertEqual(visited,[])
        self.assertTrue(any(i['kind']=='git_metadata_root' for i in metadata['issues']))

    def test_large_diff_bounded_and_git_failures_distinct(self):
        (self.root/'large.txt').write_text(''.join(f'row {i:06d} data\n' for i in range(50000)))
        result=self.compare(); entry=next(f for f in result['files'] if f['path']=='large.txt')
        data=file_diff(probe(self.root),result,entry['id'],1024)
        self.assertTrue(data['truncated']); self.assertLessEqual(len(data['patch'].encode()),1100)
        with self.assertRaises(ReviewError) as raised: git(self.root,'not-a-git-subcommand')
        self.assertEqual(raised.exception.code,'git_failed')
        with self.assertRaises(ReviewError) as raised: git(self.root,'ls-files',limit=1)
        self.assertEqual(raised.exception.code,'result_too_large')

    def test_comparison_binding_and_per_repository_preferences(self):
        other=init(self.base/'another','other seed\n')
        a,b=probe(self.root),probe(other)
        result=self.compare(mode='commit',reference='HEAD')
        with self.assertRaises(ReviewError) as raised: file_diff(b,result,'0')
        self.assertEqual(raised.exception.code,'comparison_mismatch')
        ws=Workspace([str(self.base)],self.base/'state'); ws.repos={a.id:a,b.id:b}
        ws.call('compare',{'repository':a.id,'mode':'commit','reference':'HEAD'})
        self.assertEqual(ws.preferences_for(b.id),{'mode':'unstaged','reference':''})
        clone=Workspace([str(self.base)],self.base/'state')
        self.assertEqual(clone.preferences_for(a.id),{'mode':'commit','reference':'HEAD'})
        self.assertNotEqual(a.id,b.id)

    def test_environment_does_not_redirect_repository(self):
        other=init(self.base/'unrelated','different initial\n')
        with patch.dict(os.environ,{'GIT_DIR':str(other/'.git'),'GIT_WORK_TREE':str(other)}):
            self.assertEqual(probe(self.root).path,str(self.root))

    def test_worktree_root_preserves_leading_trailing_and_newline_spaces(self):
        unusual=init(self.base/' leading 中文\nspace ')
        self.assertEqual(probe(unusual).path,str(unusual))
        result=self.compare(unusual,'commit','HEAD')
        self.assertIn('+seed',file_diff(probe(unusual),result,'0')['patch'])

    def test_followed_link_outside_root_keeps_scan_paths_valid(self):
        outside=init(self.base/'outside'/'deep'/'repo','outside seed\n')
        (self.root/'linked').symlink_to(self.base/'outside',target_is_directory=True)
        scan=discover([str(self.root)],policy=ScanPolicy(followSymlinks=True))
        self.assertIn(str(outside),{r['path'] for r in scan['repositories']})
        alias=self.base/'workspace-alias'; alias.symlink_to(self.root,target_is_directory=True)
        via_alias=discover([str(alias)],policy=ScanPolicy(followSymlinks=True))
        self.assertIn(str(outside),{r['path'] for r in via_alias['repositories']})

    def test_git_external_diff_is_not_executed(self):
        marker=self.base/'external-ran'
        script=self.base/'external.sh'; script.write_text('#!/bin/sh\ntouch "'+str(marker)+'"\n'); script.chmod(0o700)
        run(self.root,'config','diff.external',str(script))
        (self.root/'file.txt').write_text('safe read\n')
        result=self.compare(); file_diff(probe(self.root),result,'0')
        self.assertFalse(marker.exists())

    def test_shallow_parent_is_not_misreported_as_root_commit(self):
        (self.root/'file.txt').write_text('second\n'); commit(self.root,'second')
        shallow=self.base/'shallow'
        run(self.base,'clone','--depth=1',self.root.as_uri(),str(shallow))
        with self.assertRaises(ReviewError) as raised: self.compare(shallow,'commit','HEAD')
        self.assertEqual(raised.exception.code,'missing_parent')

    def test_sha256_and_no_git_metadata_writes(self):
        repo=self.base/'sha256'; repo.mkdir()
        run(repo,'init','--object-format=sha256','-b','sha-branch')
        run(repo,'config','user.name','Fixture'); run(repo,'config','user.email','fixture@example.invalid')
        (repo/'seed').write_text('sha256\n'); sha=commit(repo,'sha256 seed')
        self.assertEqual(len(sha),64)
        before={str(p.relative_to(repo)):p.read_bytes() for p in (repo/'.git').rglob('*') if p.is_file()}
        result=self.compare(repo,'commit',sha); file_diff(probe(repo),result,'0'); overview(probe(repo))
        after={str(p.relative_to(repo)):p.read_bytes() for p in (repo/'.git').rglob('*') if p.is_file()}
        self.assertEqual(before,after)

    def test_mcp_stdio_real_comparison(self):
        requests=[{'jsonrpc':'2.0','id':1,'method':'initialize','params':{'protocolVersion':'2025-06-18','capabilities':{},'clientInfo':{'name':'fixture','version':'1'}}},
                  {'jsonrpc':'2.0','method':'notifications/initialized'},
                  {'jsonrpc':'2.0','id':2,'method':'tools/list'},
                  {'jsonrpc':'2.0','id':3,'method':'tools/call','params':{'name':'read_comparison','arguments':{'path':str(self.root),'mode':'commit','reference':'HEAD','file':'file.txt'}}}]
        process=subprocess.run([sys.executable,'review.py','mcp'],input=''.join(json.dumps(r)+'\n' for r in requests),text=True,capture_output=True,timeout=20,cwd=Path(__file__).resolve().parents[1])
        self.assertEqual(process.returncode,0,process.stderr)
        replies=[json.loads(line) for line in process.stdout.splitlines()]
        self.assertEqual(len(replies),3)
        self.assertEqual(replies[0]['result']['protocolVersion'],'2025-06-18')
        self.assertEqual(len(replies[1]['result']['tools']),3)
        self.assertFalse(replies[2]['result']['isError'])
        self.assertIn('+seed',replies[2]['result']['structuredContent']['diff']['patch'])


if __name__=='__main__': unittest.main()
