---
name: multi-repo-review
description: Discover Git repositories and worktrees under a workspace and open a read-only multi-repository diff panel. Use for unified local multi-repository changes, without restructuring repositories.
---

Use the bundled `open_workspace` MCP tool with absolute scan roots on the Git execution host. Default to the current workspace directory; preserve any user-specified roots. A workspace is not necessarily a repository. If the tool is unavailable, run `python3 <plugin-root>/review.py serve --root <workspace>` through the local executor and keep the process running. The script path resolves from this skill at `../../review.py`.

Open the returned URL in the current chat's browser side panel using the host's supported browser opening capability. Inspect actual page state before claiming success. If the host only queues an opening request, report it as queued. If the browser and Git run on different hosts, explain the need for an explicit loopback tunnel; do not translate filesystem paths by guessing or expose the service publicly. See the bundled `docs/INSTALL.md` for startup and tunnel details.

Use the panel for discovery, repository selection, comparison configuration and per-file diff. Read `coverage` and skip reasons; never describe a bounded/partial scan as all repositories found. A commit reference belongs to the selected worktree. The base mode is the explicit base commit to current HEAD, not a merge-base calculation. Commit mode compares the first parent to the selected commit. Unstaged includes untracked files; staged compares the index to HEAD (or the empty tree for an unborn branch).

If the native Review opener is available, it may open one discovered path with an explicit supported scope. It is a convenience, not repository registration or diff injection. This plugin does not track changes belonging to a chat and must not infer them from timestamps. No Git write operations are provided.
