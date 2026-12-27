#!/bin/bash
# Send committed Git objects over SSH. Only the Mini checkout may fast-forward.
set -euo pipefail

die() { echo "$*" >&2; exit 1; }
usage() { die "用法: $0 {push|pull|status} <本机Git目录> [远端项目名]"; }
[[ $# == 2 || $# == 3 ]] || usage
action=$1
case "$action" in push|pull|status) ;; *) usage ;; esac
target=${TSAGENT_MINI_SSH_HOST:-aelia-mini}
base=${TSAGENT_MINI_PROJECTS_DIR:-'$HOME/Projects'}
[[ $target =~ ^[A-Za-z0-9_][A-Za-z0-9_@.-]*$ ]] || die "无效的 SSH 目标"
cd -P -- "$2"
[[ -e .git && $(git rev-parse --is-inside-work-tree) == true ]] || die "请选择 Git 仓库根目录"
commit=$(git rev-parse --verify --quiet 'HEAD^{commit}') || die "本机仓库至少需要一次提交"
branch=$(git branch --show-current)
[[ $action == pull || -n $branch ]] || die "请先切换到本机分支"
name=${3-${PWD##*/}}
[[ $name =~ ^[A-Za-z0-9_][A-Za-z0-9_.-]*$ && $name != *..* ]] || die "非法远端项目名，请使用字母、数字、下划线、连字符或单个点"
export GIT_SSH_COMMAND="ssh -o StrictHostKeyChecking=yes"

mini_repo() {
  # SSH sends a shell command, not an argv. Quote the path and Git ref for that shell.
  local args
  printf -v args '%q ' "$1" "$base" "$name" "$branch" "$commit"
  ssh -o StrictHostKeyChecking=yes "$target" "bash -s -- $args" <<'MINI'
set -euo pipefail
die() { echo "$*" >&2; exit 1; }
action=$1 base=$2 name=$3 branch=$4 commit=$5
case "$base" in
  '$HOME/'*|'~/'*) base="$HOME/${base#*/}" ;;
  /*) ;;
  *) die 'Mini 项目根目录必须是绝对路径或以 $HOME/ 开头' ;;
esac
repo="$base/$name"
[[ ! -L $repo ]] || die "Mini 项目目录不能是符号链接"
if [[ $action == push && ! -e $repo/.git ]]; then
  mkdir -p "$repo"
  [[ -z $(ls -A "$repo") ]] || die "Mini 目录已有文件，不能初始化为同步仓库"
  git init -q "$repo"
fi
[[ -e $repo/.git ]] || die "Mini 上没有该 Git 仓库，请先 push"
cd -P -- "$repo"
case "$action" in
  pull) pwd -P; exit ;;
  status)
    ref="refs/heads/$branch"
    if git show-ref --verify --quiet "$ref"; then
      git log -1 --format="Mini    %h %s" "$ref"
      if [[ $(git rev-parse "$ref") == "$commit" ]]; then echo '提交一致'; else echo '提交不同'; fi
    else
      echo "Mini 暂无对应分支 $branch"
    fi
    git for-each-ref --sort=-committerdate --format='mini/%(refname:strip=2) %(objectname:short) %(subject)' refs/heads/item/
    exit ;;
esac
dirty=$(git status --porcelain --untracked-files=normal --ignore-submodules=none)
[[ -z $dirty ]] || die "Mini 仓库有未提交改动，已停止同步"
if [[ $action == push ]]; then pwd -P; exit; fi

[[ $(git rev-parse --verify "refs/remotes/mac/$branch") == "$commit" ]] || die "Mini 收到的提交已变化，请重新同步"
if git show-ref --verify --quiet "refs/heads/$branch"; then
  git merge-base --is-ancestor "refs/heads/$branch" "$commit" &&
    git merge-base --is-ancestor HEAD "$commit" || die "Mini 分支已分叉或领先，请先执行 pull 并比较提交"
  git checkout -q --no-overwrite-ignore "$branch"
  git merge --ff-only --no-overwrite-ignore "$commit"
else
  git checkout -q --no-overwrite-ignore -b "$branch" "$commit"
fi
echo "Mini 项目目录: $PWD"
MINI
}

case "$action" in
  status)
    echo "分支 $branch"
    git log -1 --format="本机    %h %s" "$commit"
    mini_repo status ;;
  push)
    dirty=$(git status --porcelain --untracked-files=normal --ignore-submodules=none)
    if [[ -n $dirty ]]; then echo "仅同步已提交内容，未提交改动留在本地" >&2; fi
    remote=$(mini_repo push)
    git push --no-follow-tags --recurse-submodules=no "$target:$remote" "$commit:refs/remotes/mac/$branch" ||
      die "推送失败。若历史已分叉，请先用 mini_git.sh pull 取回 Mini 分支进行比较。"
    mini_repo checkout ;;
  pull)
    remote=$(mini_repo pull)
    git fetch --no-tags --no-recurse-submodules --no-write-fetch-head "$target:$remote" 'refs/heads/*:refs/remotes/mini/*'
    git for-each-ref --sort=-committerdate --format='%(refname:strip=2) %(objectname:short) %(subject)' refs/remotes/mini/
    try_ref=$(git for-each-ref --count=1 --sort=-committerdate --format='%(refname)' refs/remotes/mini/item/)
    if [[ -z $try_ref ]]; then
      try_ref=$(git for-each-ref --count=1 --sort=-committerdate --format='%(refname)' refs/remotes/mini/)
    fi
    if [[ -n $try_ref ]]; then
      printf 'git -C %q diff HEAD %q --\n' "$PWD" "$try_ref"
      printf 'git -C %q worktree add --detach %q %q\n' "$PWD" "$PWD-try" "$try_ref"
    fi ;;
esac
