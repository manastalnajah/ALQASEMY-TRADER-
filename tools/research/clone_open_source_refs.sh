#!/usr/bin/env bash
set -euo pipefail

ROOT="$(git rev-parse --show-toplevel)"
DEST_ROOT="$ROOT/research/vendor"
mkdir -p "$DEST_ROOT"

clone_sparse() {
  local name="$1"
  local url="$2"
  local branch="$3"
  local commit="$4"
  shift 4
  local dest="$DEST_ROOT/$name"

  if [[ -e "$dest" ]]; then
    echo "Refusing to overwrite existing reference checkout: $dest" >&2
    return 1
  fi

  echo "Fetching $name at pinned revision $commit"
  mkdir -p "$dest"
  git -C "$dest" init -q
  git -C "$dest" remote add origin "$url"
  git -C "$dest" fetch --filter=blob:none --depth=1 origin "$commit"

  # Configure sparse paths BEFORE checkout to avoid downloading the full source tree.
  git -C "$dest" sparse-checkout init --cone
  git -C "$dest" sparse-checkout set "$@"
  git -C "$dest" checkout --detach FETCH_HEAD

  printf '%s\n' "$commit" > "$dest/UPSTREAM_PINNED_COMMIT"
  printf '%s\n' "$branch" > "$dest/UPSTREAM_BRANCH"
  # Keep a source snapshot in the parent repository, not a nested Git repository.
  rm -rf "$dest/.git"
  echo "Ready: $dest"
}

clone_sparse "lean" \
  "https://github.com/QuantConnect/Lean.git" "master" \
  "0ab297a8e6fe1f5468a13e4d4a4d4c7a47cd01f9" \
  "LICENSE" "Algorithm.Python" "Brokerages/Backtesting" "Common" "Engine" "Tests"

clone_sparse "freqtrade" \
  "https://github.com/freqtrade/freqtrade.git" "develop" \
  "11a3d48c9cbd99433ecf6206bb7b8e64eba84cbe" \
  "LICENSE" "freqtrade" "tests" "docs"

clone_sparse "jesse" \
  "https://github.com/jesse-ai/jesse.git" "master" \
  "58ff14ff58ba691b0733601f26a9b0e1f4f0e7d8" \
  "LICENSE" "jesse" "tests" "docs"

clone_sparse "hummingbot" \
  "https://github.com/hummingbot/hummingbot.git" "master" \
  "3351adad0a09f6a57a202219d3e52fe794672421" \
  "LICENSE" "hummingbot/connector" "hummingbot/core" "test"

echo
echo "Reference checkouts complete. No dependencies were installed and no bot was started."
