#!/usr/bin/env bash
# Delete contents of Firefox-style cache folders (cache2/entries) under common profile roots.
# Dry-run by default. Use --yes to perform deletion.
set -euo pipefail

usage() {
  cat <<EOF
Usage: $(basename "$0") [OPTIONS] [ROOT_DIRS...]
Find 'cache2/entries' directories under ROOT_DIRS (or defaults) and delete their contents.

Options:
  -n, --dry-run    (default) Only list found paths and sizes
  -y, --yes        Delete contents (no further prompt)
  -h, --help       Show this help

Defaults (used when no ROOT_DIRS provided):
  $HOME/.local/share/firefoxpwa
  $HOME/.mozilla/firefox
  $HOME/.librewolf

Examples:
  # Dry-run (default)
  bash ./scripts/delete-cache.sh

  # Delete (non-interactive)
  bash ./scripts/delete-cache.sh --yes

  # Target a custom path
  bash ./scripts/delete-cache.sh /some/other/firefox-root
EOF
}

DRY_RUN=1
ASSUME_YES=0

# Parse simple flags
ARGS=()
while [ $# -gt 0 ]; do
  case "$1" in
    -n|--dry-run) DRY_RUN=1; shift;;
    -y|--yes) ASSUME_YES=1; DRY_RUN=0; shift;;
    -h|--help) usage; exit 0;;
    --) shift; break;;
    -*) printf 'Unknown option: %s\n' "$1" >&2; usage; exit 2;;
    *) ARGS+=("$1"); shift;;
  esac
done

# Default roots if none provided
if [ ${#ARGS[@]} -eq 0 ]; then
  ROOTS=(
    "${HOME}/.local/share/firefoxpwa"
    "${HOME}/.mozilla/firefox"
    "${HOME}/.librewolf"
  )
else
  ROOTS=("${ARGS[@]}")
fi

# Collect candidate 'cache2/entries' directories
CANDIDATES=()
for root in "${ROOTS[@]}"; do
  if [ -d "$root" ]; then
    # find all cache2/entries directories under this root (case-insensitive name match)
    while IFS= read -r -d $'\0' p; do
      CANDIDATES+=("$p")
    done < <(find "$root" -type d -iname 'cache2' -print0 2>/dev/null | \
             xargs -0 -I{} find "{}" -maxdepth 1 -type d -iname 'entries' -print0 2>/dev/null || true)
  fi
done

if [ ${#CANDIDATES[@]} -eq 0 ]; then
  printf 'No "cache2/entries" directories found under the provided roots.\n'
  exit 0
fi

printf 'Found %d cache2/entries directory(ies):\n\n' "${#CANDIDATES[@]}"
for d in "${CANDIDATES[@]}"; do
  if command -v du >/dev/null 2>&1; then
    du -sh "$d" 2>/dev/null || printf '%s\n' "$d"
  else
    printf '%s\n' "$d"
  fi
done

if [ "$DRY_RUN" -eq 1 ] && [ "$ASSUME_YES" -eq 0 ]; then
  printf '\nDry-run: no changes made. Re-run with --yes to delete contents of these directories.\n'
  exit 0
fi

# If not assumed yes, ask for confirmation
if [ "$ASSUME_YES" -eq 0 ]; then
  printf '\nDelete ALL contents inside the listed "cache2/entries" directories? [y/N]: '
  read -r yn
  case "$yn" in
    [yY]|[yY][eE][sS]) ;;
    *) printf 'Aborted by user.\n'; exit 0;;
  esac
fi

# Delete contents safely (only children, preserve the 'entries' dir itself)
for d in "${CANDIDATES[@]}"; do
  printf 'Clearing: %s\n' "$d"
  # remove all immediate children (files and directories) but keep the entries dir
  # use -mindepth 1 -maxdepth 1 to avoid descending deeper than necessary
  find "$d" -mindepth 1 -maxdepth 1 -exec rm -rf -- '{}' + 2>/dev/null || true
done

printf '\nDone.\n'