import {patchLines, fileTree} from './diff.mjs';
const $ = id => document.getElementById(id);
const token = location.hash.slice(1) || sessionStorage.getItem('multi-repo-token') || '';
sessionStorage.setItem('multi-repo-token', token);
// Keep credentials out of browser history and referrers.
history.replaceState(null, '', location.pathname);
let info, active, jobId, renderVersion = 0, scanRunning = false, fileVersion = 0;
let rows = [], visibleLines = 1500, currentFile, currentPatch;
const repositories = new Map();
const labels = {unstaged:'未暂存', staged:'已暂存', commit:'提交', base:'基准 → HEAD'};
const reasons = {cancelled:'已取消',time_budget:'达到时间预算',directory_budget:'达到目录预算',entry_budget:'达到条目预算'};
const issueNames = {depth_limit:'达到深度限制',unreadable:'目录不可访问',symlink_skipped:'符号链接未跟随',duplicate_or_cycle:'重复路径或链接循环',manual_invalid:'补充路径无效',invalid_repository:'仓库无法验证',git_metadata_root:'跳过 Git 元数据根路径'};

function el(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (className) node.className = className;
  return node;
}
async function api(operation, data = {}) {
  const response = await fetch('/api/' + operation, {method:'POST', headers:{'Content-Type':'application/json', 'X-Workspace-Token':token}, body:JSON.stringify(data)});
  const result = await response.json();
  if (!response.ok || result.error) {
    const error = new Error(result.error?.message || '无法连接查看服务，请重新启动。');
    error.code = result.error?.code;
    error.details = result.error?.details;
    throw error;
  }
  return result;
}
function errorText(error) {
  const reason = error.details?.reason;
  return `${error.message}${reason ? '\n' + reason : ''}${error.code ? '\n状态：' + error.code : ''}`;
}
function message(text, error = false) {
  $('message').textContent = text; $('message').className = error ? 'error' : '';
}
function prefs(repo) { return repo.preference || {mode:'unstaged',reference:''}; }
function lines(value) { return value.split('\n').map(s => s.trim()).filter(Boolean); }
function policy() {
  return {maxDepth:Number($('depth').value), maxDirectories:Number($('directories').value), maxEntries:Number($('entries').value), maxSeconds:Number($('seconds').value), excludes:lines($('excludes').value), followSymlinks:$('symlinks').checked};
}
function saveScanSettings() {
  localStorage.setItem('scan:' + info.workspaceId, JSON.stringify({manual:$('manual').value,policy:policy()}));
}
function restoreScanSettings() {
  try {
    const settings = info.scanSettings || JSON.parse(localStorage.getItem('scan:' + info.workspaceId));
    if (!settings) return;
    $('manual').value = Array.isArray(settings.manual) ? settings.manual.join('\n') : settings.manual || '';
    const p = settings.policy;
    if (!p) return;
    for (const [id, key] of [['depth','maxDepth'],['directories','maxDirectories'],['entries','maxEntries'],['seconds','maxSeconds']]) if (p[key] !== undefined) $(id).value = p[key];
    $('excludes').value = (p.excludes || []).join('\n'); $('symlinks').checked = p.followSymlinks || false;
  } catch { /* A broken browser preference never hides server state. */ }
}
function setInfo(data) {
  info = data;
  $('host').textContent = `Git 主机：${data.hostName} · 工作区：${data.roots.join('  /  ')}`;
  $('roots').value = data.roots.join('\n');
}
function installRepos(data) {
  const previous = new Map(repositories);
  repositories.clear();
  for (const repo of data.repositories) {
    const old = previous.get(repo.id);
    repositories.set(repo.id, {...repo, preference:data.preferences?.[repo.id] || old?.preference || {mode:'unstaged',reference:''}, summary:old?.summary});
  }
}
async function scan() {
  if (scanRunning) return;
  scanRunning = true;
  $('refresh').disabled = true; $('cancel').hidden = false;
  $('scan-status').className = 'loading'; $('scan-status').textContent = '正在扫描仓库边界…';
  ++renderVersion; ++fileVersion; $('file-section').hidden = true; currentFile = null;
  const scanEpoch = renderVersion;
  $('load-status').textContent = '';
  for (const repo of repositories.values()) { repo.result = null; repo.error = null; repo.loading = false; }
  try {
    saveScanSettings();
    jobId = (await api('scan', {policy:policy(),manual:lines($('manual').value)})).jobId;
    let job;
    do {
      job = await api('scan-status',{jobId});
      const p = job.progress;
      if (job.state === 'running') {
        $('scan-status').textContent = `扫描中 · ${p.counts?.directories || 0} 个目录 · ${p.repositories?.length || 0} 个工作目录 · ${p.elapsed || 0} 秒`;
        await new Promise(resolve => setTimeout(resolve, 250));
      }
    } while (job.state === 'running');
    if (job.state === 'failed') { const e = new Error(job.error.message); e.code = job.error.code; throw e; }
    const r = job.result;
    const fresh = await api('info'); setInfo(fresh); installRepos(fresh);
    const partial = r.coverage === 'partial';
    $('scan-status').className = partial ? 'warning' : 'success';
    $('scan-status').textContent = `${repositories.size} 个已登记工作目录 · ${partial ? '扫描覆盖不完整' : '已扫描本次策略范围'} · ${r.counts.directories} 个目录 · ${r.elapsed} 秒${r.stopReason ? ' · ' + reasons[r.stopReason] : ''}`;
    $('coverage-detail').textContent = [`扫描根路径：${r.roots.join('；')}`,`覆盖情况：${partial ? '不完整；请检查跳过原因或增加预算' : '已完成本次策略范围（不包含主动排除范围）'}`,`目录 ${r.counts.directories}；条目 ${r.counts.entries}；主动排除 ${r.counts.excluded}；Git 元数据 ${r.counts.metadata}`,`深度限制 ${r.policy.maxDepth}；时间预算 ${r.policy.maxSeconds} 秒；排除规则：${r.policy.excludes.join('、') || '无'}`,`跳过或异常 ${r.counts.issueCount} 项${r.issuesTruncated ? '；仅展示前 200 项' : ''}`, ...r.issues.map(i=>`${issueNames[i.kind] || i.kind}：${i.path}${i.reason ? ' · ' + i.reason : ''}`)].join('\n');
    active = repositories.has(active) ? active : repositories.keys().next().value;
    scanRunning = false; $('refresh').disabled = false; $('cancel').hidden = true;
    renderRepos();
    if (active) selectRepo(active); else { $('comparison-controls').hidden = true; message(partial ? '扫描未覆盖全部指定范围。检查覆盖详情、增加预算或手动补充路径。' : '本次扫描范围内未发现工作目录。可调整扫描根路径或手动补充。'); }
    // Two readers keep the UI useful without launching one Git process per repo at once.
    const queue = [...repositories.values()];
    const total = queue.length; let loaded = 0;
    await Promise.all([0,1].map(async () => { while (queue.length && scanEpoch === renderVersion) { const repo = queue.shift(); if (!repo) break; await Promise.all([loadOverview(repo), loadComparison(repo)]); if (scanEpoch === renderVersion) $('load-status').textContent = `已读取仓库状态与文件列表 ${++loaded} / ${total}；文件 diff 点击后加载。`; } }));
  } catch(error) { $('scan-status').className = 'error'; $('scan-status').textContent = errorText(error); }
  finally { if (scanEpoch === renderVersion) { scanRunning = false; $('refresh').disabled = false; $('cancel').hidden = true; } }
}
async function loadOverview(repo) {
  const epoch = renderVersion;
  try { const result = await api('overview',{repository:repo.id}); if (epoch !== renderVersion) return; repo.summary = result; }
  catch(error) { if (epoch !== renderVersion) return; repo.summaryError = errorText(error); }
  renderRepos();
}
async function loadComparison(repo, force = false) {
  if (repo.loading) return;
  if (repo.result && !force) return;
  const version = (repo.version || 0) + 1; repo.version = version;
  const epoch = renderVersion;
  repo.loading = true; repo.error = null; renderRepos();
  if (repo.id === active) showComparison(repo);
  const preference = {...prefs(repo)};
  try {
    const result = await api('compare',{repository:repo.id,...preference});
    if (repo.version !== version || epoch !== renderVersion) return;
    repo.result = result;
  } catch(error) { if (repo.version === version && epoch === renderVersion) { repo.error = error; repo.result = null; } }
  finally {
    if (epoch !== renderVersion) return;
    if (repo.version === version) repo.loading = false;
    renderRepos(); if (repo.id === active) showComparison(repo);
  }
}
function selectRepo(id) {
  const repo = repositories.get(id); if (!repo) return;
  active = id; ++fileVersion; currentFile = null; $('file-section').hidden = true;
  $('comparison-controls').hidden = false;
  $('repo-name').textContent = repo.path.split('/').filter(Boolean).at(-1) || repo.path;
  $('repo-path').textContent = repo.path;
  $('branch').textContent = `${repo.branch} · ${repo.head?.slice(0,8) || '尚无提交'}`;
  $('mode').value = prefs(repo).mode; $('reference').value = prefs(repo).reference; modeChanged();
  showComparison(repo); renderRepos();
  if (!repo.result && !repo.loading && !repo.error) loadComparison(repo);
}
function modeChanged() { $('reference-label').hidden = !['commit','base'].includes($('mode').value); }
function showComparison(repo) {
  const r = repo.result;
  $('direction').textContent = r ? `${r.base}  →  ${r.target}` : '';
  $('scope-note').textContent = r ? `${r.mode === 'commit' ? '指定提交相对于第一父提交；根提交相对于空树。' : r.mode === 'base' ? '两端提交直接比较；不自动计算 merge-base。' : '索引和工作目录按读取时状态展示，不是聊天快照。'}  清单读取：${new Date(r.readAt * 1000).toLocaleString()}` : '';
  if (repo.error) message(errorText(repo.error),true);
  else if (repo.loading) message('正在读取此仓库的文件清单…');
  else if (r?.state === 'empty') message('此比较范围没有差异。扫描覆盖情况独立显示在上方。');
  else if (r) message(`${r.files.length} 个变更条目。选择左侧文件按需载入逐行差异。`);
  else message('尚未载入此仓库的比较。');
}
function renderTree(tree, parent, repo) {
  for (const [name,node] of [...tree.dirs].sort(([a],[b])=>a.localeCompare(b))) {
    const details = el('details'); details.open = true;
    details.append(el('summary',name,'folder')); renderTree(node,details,repo); parent.append(details);
  }
  for (const file of tree.files.sort((a,b)=>a.path.localeCompare(b.path))) {
    const button = el('button',undefined,'file' + (active === repo.id && currentFile?.id === file.id ? ' selected' : ''));
    const name = file.path.split('/').at(-1) || file.path;
    button.append(el('span',file.status,'status status-' + file.status[0].replace('?','U')),el('span',name));
    button.title = file.oldPath ? `${file.oldPath} → ${file.path}` : file.path;
    button.addEventListener('click',()=> { if (active !== repo.id) selectRepo(repo.id); loadFile(repo,file); });
    parent.append(button);
  }
}
function renderRepos() {
  const container = $('repositories'); container.replaceChildren();
  const search = $('search').value.toLocaleLowerCase(), filter = $('filter').value;
  for (const repo of repositories.values()) {
    const group = el('section',undefined,'repo-group' + (active === repo.id ? ' active' : ''));
    const button = el('button',undefined,'repo-button');
    button.append(el('strong',repo.path.split('/').filter(Boolean).at(-1) || repo.path),el('span',repo.branch,'muted'));
    button.addEventListener('click',()=>selectRepo(repo.id)); group.append(button,el('div',repo.path,'repo-location'));
    if (repo.state === 'not_seen') group.append(el('div','此次扫描未覆盖或路径已失效；刷新并检查覆盖详情。','warning compact'));
    const s = repo.summary;
    group.append(el('div',s ? `暂存 ${s.staged} · 未暂存 ${s.unstaged} · 未跟踪 ${s.untracked}${s.conflicts ? ' · 冲突 ' + s.conflicts : ''}` : repo.summaryError || '状态概览待读取','repo-summary'));
    group.append(el('div',`${labels[prefs(repo).mode]} · ${repo.loading ? '载入中…' : repo.error ? repo.error.message : repo.result?.state === 'empty' ? '无差异' : repo.result ? repo.result.files.length + ' 个条目' : '待读取'}`,'repo-summary'));
    if (repo.result) {
      const repoMatches = repo.path.toLocaleLowerCase().includes(search);
      const matches = repo.result.files.filter(f=>(repoMatches || f.path.toLocaleLowerCase().includes(search) || (f.oldPath || '').toLocaleLowerCase().includes(search)) && (filter === 'all' || f.status.startsWith(filter)));
      const details = el('details'); details.open = active === repo.id || !!search;
      details.append(el('summary',`变更文件 ${matches.length}`));
      renderTree(fileTree(matches.slice(0,500)), details, repo);
      if (matches.length > 500) details.append(el('p','仅展示前 500 个匹配文件；请继续搜索缩小范围。','warning'));
      group.append(details);
    }
    container.append(group);
  }
}
async function loadFile(repo,file,limit=200000) {
  const result = repo.result; if (!result) return;
  const version = ++fileVersion; currentFile = file; currentPatch = null; visibleLines = 1500;
  $('file-section').hidden = false; $('file-name').textContent = file.oldPath ? `${file.oldPath} → ${file.path}` : file.path;
  $('diff').querySelector('tbody').replaceChildren(); $('diff-note').textContent = '正在读取此文件差异…';
  $('more-lines').hidden = $('more-bytes').hidden = true; renderRepos();
  try {
    const data = await api('diff',{repository:repo.id,comparison:result.id,file:file.id,limit});
    if (version !== fileVersion || active !== repo.id || repo.result?.id !== result.id) return;
    currentPatch = data; rows = patchLines(data.patch); renderDiff();
    $('diff-note').className = data.truncated ? 'warning' : 'muted';
    $('diff-note').textContent = `${data.binary ? '二进制文件：仅展示 Git 的差异说明。 ' : ''}${data.combined ? '合并冲突：展示 Git combined diff 原文，不标注双列行号。 ' : ''}${data.truncated ? `差异在 ${data.limit.toLocaleString()} 字节处截断；后续内容尚未载入。 ` : ''}${!data.patch ? '读取时已无差异或文件状态发生变化，请刷新清单。 ' : ''}${data.encoding || ''}`;
    $('more-bytes').hidden = !data.truncated || limit >= 2000000;
  } catch(error) { if (version === fileVersion) { $('diff-note').className = 'error'; $('diff-note').textContent = errorText(error); } }
}
function renderDiff() {
  const tbody = $('diff').querySelector('tbody'), fragment = document.createDocumentFragment();
  for (const row of rows.slice(0,visibleLines)) {
    const tr = el('tr',undefined,row.kind);
    tr.append(el('td',String(row.old),'gutter'),el('td',String(row.next),'gutter'),el('td',row.text,'code'));
    fragment.append(tr);
  }
  tbody.replaceChildren(fragment); $('more-lines').hidden = rows.length <= visibleLines;
  $('more-lines').textContent = `显示更多行（${Math.min(visibleLines,rows.length)} / ${rows.length}）`;
}
$('settings-button').onclick = ()=> { $('settings').hidden = !$('settings').hidden; };
$('apply-settings').onclick = async ()=> {
  try {
    const data = await api('configure',{roots:lines($('roots').value)}); setInfo(data); repositories.clear(); active = null;
    $('settings').hidden = true; await scan();
  } catch(error) { $('scan-status').textContent = errorText(error); $('scan-status').className = 'error'; }
};
$('refresh').onclick = scan;
$('cancel').onclick = async ()=> { try { await api('cancel',{jobId}); $('scan-status').textContent = '已请求取消；正在结束当前 Git 读取…'; } catch(error) { $('scan-status').textContent = errorText(error); } };
$('mode').onchange = modeChanged;
$('compare-form').onsubmit = async event=> {
  event.preventDefault(); const repo = repositories.get(active); if (!repo || repo.loading) return;
  repo.preference = {mode:$('mode').value,reference:$('reference').value}; repo.result = null; repo.error = null;
  ++fileVersion; currentFile = null; $('file-section').hidden = true;
  await loadComparison(repo,true);
};
$('search').oninput = renderRepos; $('filter').onchange = renderRepos;
$('reload-file').onclick = ()=> { const repo = repositories.get(active); if (repo && currentFile) loadFile(repo,currentFile); };
$('more-bytes').onclick = ()=> { const repo = repositories.get(active); if (repo && currentFile) loadFile(repo,currentFile,2000000); };
$('more-lines').onclick = ()=> { visibleLines += 2000; renderDiff(); };
$('stop').onclick = async ()=> { try { await api('stop'); $('scan-status').textContent = '本次查看服务已停止；重新运行插件即可打开。'; for (const b of document.querySelectorAll('button')) b.disabled = true; } catch(error) { message(errorText(error),true); } };
try { setInfo(await api('info')); restoreScanSettings(); await scan(); }
catch(error) { $('scan-status').className = 'error'; $('scan-status').textContent = errorText(error); }
