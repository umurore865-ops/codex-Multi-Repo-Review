// Parse only unified hunk line numbers; Git owns rename, quoting and binary logic.
export function patchLines(patch) {
  let oldLine = null, newLine = null, inHunk = false;
  return patch.split('\n').map(text => {
    const hunk = /^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@/.exec(text);
    if (hunk) {
      oldLine = Number(hunk[1]); newLine = Number(hunk[2]); inHunk = true;
      return {text, kind: 'hunk', old: '', next: ''};
    }
    if (text.startsWith('diff --git ') || text.startsWith('diff --cc ')) inHunk = false;
    if (inHunk && text.startsWith('+')) return {text, kind: 'add', old: '', next: newLine++};
    if (inHunk && text.startsWith('-')) return {text, kind: 'del', old: oldLine++, next: ''};
    if (inHunk && text.startsWith(' ')) return {text, kind: 'context', old: oldLine++, next: newLine++};
    return {text, kind: 'meta', old: '', next: ''};
  });
}

export function fileTree(files) {
  const root = {dirs: new Map(), files: []};
  for (const file of files) {
    const parts = file.path.split('/');
    let node = root;
    for (const part of parts.slice(0, -1)) {
      if (!node.dirs.has(part)) node.dirs.set(part, {dirs: new Map(), files: []});
      node = node.dirs.get(part);
    }
    node.files.push(file);
  }
  return root;
}
