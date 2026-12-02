#!/bin/sh
set -eu
# Prepare a blank device to run the update command. Public script: it holds no
# personal data, host names, e-mail addresses or private repository names.
# Run 1: install missing git, gh and Python 3.12+ with one sudo call, then ask for gh auth login.
# Run 2 (signed in): clone 000-0-ai if absent, install the newest published update-v* release
# at its exact tag, then start update. update clones the other core repositories.

die() {
  echo "bootstrap: $*" >&2
  exit 1
}

APPS=${APPS_ROOT:-$HOME/Apps}
OS_RELEASE=${BOOTSTRAP_OS_RELEASE:-/etc/os-release}
ID=$(sed -n 's/^ID=//p' "$OS_RELEASE" 2>/dev/null | tr -d '"' | head -n 1)
ARCH=$(uname -m)

PM=
case "$ARCH" in
  x86_64 | aarch64)
    case "$ID" in
      debian | ubuntu) PM=apt ;;
      fedora | rhel | fedora-asahi-remix) PM=dnf ;;
    esac
    ;;
esac
if [ -z "$PM" ]; then
  echo "bootstrap: skipped. Device ID=$ID on $ARCH is not a supported device. Nothing was changed."
  exit 0
fi

# Prints the first suitable interpreter (3.12 or newer) and returns 1 when there is none.
find_python() {
  for p in python3.14 python3.13 python3.12 python3; do
    if command -v "$p" >/dev/null 2>&1 && "$p" -c 'import sys; sys.exit(sys.version_info < (3, 12))' 2>/dev/null; then
      echo "$p"
      return 0
    fi
  done
  return 1
}

# Asks the configured repositories whether they offer gh. It never adds a repository.
gh_offered() {
  if [ "$PM" = apt ]; then
    apt-cache show gh >/dev/null 2>&1
  else
    dnf -q info gh >/dev/null 2>&1
  fi
}

echo "Run 1: checking git, gh and Python 3.12+ on $ID ($ARCH)"
set --
command -v git >/dev/null 2>&1 || set -- "$@" git
if ! command -v gh >/dev/null 2>&1; then
  gh_offered || die "GitHub CLI (gh) is not offered by this device's configured package repositories. Install it from the official GitHub CLI installation page, then run the command again. Nothing was changed."
  set -- "$@" gh
fi
if ! find_python >/dev/null; then
  if [ "$PM" = apt ]; then set -- "$@" python3; else set -- "$@" python3.12; fi
fi

if [ $# -gt 0 ]; then
  command -v sudo >/dev/null 2>&1 || die "sudo is not installed. Install git, gh and Python 3.12 or newer yourself ($*), then run the command again."
  echo "Run 1: installing $* with one sudo call from the configured repositories"
  if [ "$PM" = apt ]; then
    sudo sh -c 'apt-get update && apt-get install -y "$@"' sh "$@"
  else
    sudo dnf install -y "$@"
  fi
fi

if ! command -v gh >/dev/null 2>&1 || ! gh auth status >/dev/null 2>&1; then
  echo "Run: gh auth login"
  echo "Then run the same command again."
  exit 0
fi

PY=$(find_python) || die "Python 3.12 or newer is not available from the configured repositories. Ubuntu 22.04 and Debian 12 are not supported."
OWNER=${BOOTSTRAP_OWNER:-$(gh api user --jq .login)}
AI="$APPS/000-0-ai"

echo "Run 2: core repository 000-0-ai"
if [ ! -e "$AI" ]; then
  mkdir -p "$APPS"
  gh repo clone "$OWNER/000-0-ai" "$AI"
fi

RELEASES=$(gh release list -R "$OWNER/000-0-ai" --exclude-drafts --exclude-pre-releases --limit 200 --json tagName --jq '.[].tagName')
VERSION=$(printf '%s\n' "$RELEASES" | sed -n 's/^update-v\([0-9][0-9]*\.[0-9][0-9]*\.[0-9][0-9]*\)$/\1/p' | sort -t. -k1,1n -k2,2n -k3,3n | tail -n 1)
[ -n "$VERSION" ] || die "no published update-v* release was found in 000-0-ai."
TAG="update-v$VERSION"

# Fetch tags only when the newest tag is not already here, so an existing clone is left alone.
git -C "$AI" rev-parse -q --verify "refs/tags/$TAG" >/dev/null 2>&1 || git -C "$AI" fetch --tags --quiet
echo "Installing the updater from the exact tag $TAG"
"$PY" "$AI/local-bin/install-update.py" --release-tag "$TAG"

UPDATE="$HOME/.local/bin/update"
[ -x "$UPDATE" ] || die "update is not installed at $UPDATE."
echo "Starting update"
exec "$UPDATE"
