#!/usr/bin/env bash
# Prints docs_only=true when a pull request changes ONLY planning documents, else docs_only=false.
# The lint job runs it (ci.yml). "true" makes the slow jobs skip: they test code, and no code changed.
#
# On a pull request GitHub checks out a merge commit: HEAD^1 is main, HEAD is main + the branch.
# So the difference between the two is exactly what the pull request changes.
#
# It must never guess "true". If git fails, "set -e" stops the script, lint fails, and the PR is blocked.
set -euo pipefail

# --no-renames: a file moved from backend/ to docs/ also shows its old place, so it counts as code.
changed=$(git diff --name-only --no-renames HEAD^1 HEAD)

docs_only=true
[ -n "$changed" ] || docs_only=false # nothing changed: run everything
while IFS= read -r file; do
  case "$file" in
    docs/* | _bmad-output/*) ;; # a planning document
    *) docs_only=false ;;
  esac
done <<<"$changed"

echo "docs_only=$docs_only"
