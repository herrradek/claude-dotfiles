#!/usr/bin/env zsh
# Safe "push branch -> MR -> SHA-pinned merge -> sync main" for the owner's PERSONAL repos in one
# GitLab namespace. Never for a team project: there, merging is a human act.
# Every step checks its result; the local branch is deleted only after GitLab says "merged".
# Configuration (no defaults, the script refuses to run when one is unset):
#   MR_MERGE_HOST       GitLab host name, e.g. gitlab.example.com
#   MR_MERGE_NAMESPACE  the owner's personal namespace, e.g. alice (only <namespace>/* projects are merged)
set -u

usage() {
  cat <<'EOF'
MR_MERGE_HOST=gitlab.example.com MR_MERGE_NAMESPACE=alice \
  mr_merge.sh <local-repo-path> <gitlab-project> <branch> <title>

  local-repo-path  e.g. ~/work/widget
  gitlab-project   must be $MR_MERGE_NAMESPACE/<name>, e.g. alice/widget
  branch           local branch to push and merge into main
  title            MR title (conventional commit style)

Steps: push branch -> confirm remote head == local head -> create MR (or reuse the open one)
-> wait until mergeable (max 2 min) -> re-read MR sha, require == local head -> merge with sha
-> require state merged -> fetch, fast-forward local main -> delete local branch.
Stops at the first failed step and prints which one. Exit 0 only on a verified merge.
EOF
}

[[ "${1:-}" == (help|-h|--help) || $# -ne 4 ]] && { usage; [[ $# -eq 4 ]]; exit $?; }
REPO=${~1}; PROJ=$2; BR=$3; TITLE=$4
HOST=${MR_MERGE_HOST:-}; NS=${MR_MERGE_NAMESPACE:-}
[[ -n "$HOST" ]] || { print -u2 "refusing: MR_MERGE_HOST is not set (see: mr_merge.sh help)"; exit 2; }
[[ -n "$NS" ]] || { print -u2 "refusing: MR_MERGE_NAMESPACE is not set (see: mr_merge.sh help)"; exit 2; }
[[ "$PROJ" == "$NS"/* ]] || { print -u2 "refusing: only $NS/* personal projects"; exit 2; }
[[ "$BR" != (main|master) ]] || { print -u2 "refusing: branch is $BR"; exit 2; }
P="projects/${PROJ//\//%2F}"
gl() { (cd "$REPO" && glab api --hostname "$HOST" "$@"); }
jget() { python3 -c "import json,sys;d=json.load(sys.stdin);print(d$1 if isinstance(d,dict) else '')"; }
fail() { print -u2 "mr_merge: FAILED at: $*"; exit 1; }

LOCAL=$(git -C "$REPO" rev-parse --verify "refs/heads/$BR") || fail "local branch $BR not found"
git -C "$REPO" -c credential.helper= -c credential.helper='!glab auth git-credential' \
  push -u origin "$BR" >/dev/null 2>&1 || fail "push $BR"
REMOTE=$(gl "$P/repository/branches/${BR//\//%2F}" | jget '["commit"]["id"]') || fail "read remote branch"
[[ "$REMOTE" == "$LOCAL" ]] || fail "remote head $REMOTE != local $LOCAL"

IID=$(gl "$P/merge_requests?state=opened&source_branch=$BR" | python3 -c 'import json,sys;l=json.load(sys.stdin);print(l[0]["iid"] if l else "")')
if [[ -z "$IID" ]]; then
  IID=$(gl -X POST "$P/merge_requests" -f source_branch="$BR" -f target_branch=main \
        -f title="$TITLE" -f remove_source_branch=true | jget '["iid"]') || fail "create MR"
fi
[[ -n "$IID" ]] || fail "no MR iid"

st=""
for _ in {1..24}; do
  st=$(gl "$P/merge_requests/$IID" | jget '["detailed_merge_status"]')
  [[ "$st" == mergeable ]] && break
  sleep 5
done
[[ "$st" == mergeable ]] || fail "MR !$IID not mergeable (status: $st)"

SHA=$(gl "$P/merge_requests/$IID" | jget '["sha"]')
[[ "$SHA" == "$LOCAL" ]] || fail "MR !$IID head $SHA != local $LOCAL"
STATE=$(gl -X PUT "$P/merge_requests/$IID/merge" -f sha="$SHA" | jget '.get("state")')
[[ "$STATE" == merged ]] || fail "merge MR !$IID (state: $STATE)"

git -C "$REPO" -c credential.helper= -c credential.helper='!glab auth git-credential' \
  fetch -q --prune origin || fail "fetch after merge (merge itself is done)"
# Where is main checked out? If in any worktree (this one or another), fast-forward it there;
# git refuses to fetch into a branch that is checked out somewhere.
MAINWT=$(git -C "$REPO" worktree list --porcelain | awk '/^worktree /{w=substr($0,10)} /^branch refs\/heads\/main$/{print w; exit}')
if [[ -n "$MAINWT" ]]; then
  git -C "$MAINWT" merge --ff-only -q origin/main || fail "fast-forward main in $MAINWT (merge itself is done)"
else
  git -C "$REPO" fetch -q origin main:main || fail "update main ref (merge itself is done)"
fi
git -C "$REPO" branch -d "$BR" >/dev/null 2>&1 || git -C "$REPO" branch -D "$BR" >/dev/null 2>&1
print "MR !$IID merged at $(git -C "$REPO" rev-parse --short origin/main) (head ${LOCAL[1,8]})"
