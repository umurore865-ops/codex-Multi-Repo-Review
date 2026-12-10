import assert from 'node:assert/strict';
import {patchLines,fileTree} from '../ui/diff.mjs';
const rows=patchLines('diff --git a/f b/f\n--- a/f\n+++ b/f\n@@ -4,2 +4,3 @@\n same\n-old\n+new\n+extra\n\\ No newline at end of file');
assert.deepEqual(rows.slice(4,8).map(r=>[r.kind,r.old,r.next]),[['context',4,4],['del',5,''],['add','',5],['add','',6]]);
assert.equal(rows.at(-1).kind,'meta');
const tree=fileTree([{id:'0',path:'中文 空格/a.txt'},{id:'1',path:'root'}]);
assert.equal(tree.dirs.get('中文 空格').files[0].id,'0');
assert.equal(tree.files[0].path,'root');
console.log('PASS unified line numbering, no-newline marker, nested Chinese paths');
