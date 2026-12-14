#!/usr/bin/env bash
# Exercise the actual publish loop offline, including its pipe to tee.
set -eu
export PACKAGE_FORMAT=apk DISPLAY_VERSION=1.0 VERSION_CODE=1
export RUNNER_TEMP
RUNNER_TEMP=$(mktemp -d)
trap 'rm -rf "$RUNNER_TEMP"' EXIT

sleep() { :; }
dotnet() {
  local source=central
  [[ " $* " == *" -p:ApplicationDisplayVersion=$DISPLAY_VERSION "* &&
     " $* " == *" -p:ApplicationVersion=$VERSION_CODE "* ]] || return 2
  if [[ "$target" == companion ]]; then
    [[ "$2" == src/Drover.Companion && " $* " == *" -p:AndroidPackageFormats=apk "* &&
       " $* " == *" -o artifacts/android-companion "* ]] || return 2
  else
    [[ "$2" == src/Drover.Native && " $* " == *" -p:AndroidPackageFormats=$PACKAGE_FORMAT "* &&
       " $* " == *" -o artifacts/android "* ]] || return 2
  fi
  if [[ " $* " == *" -p:DroverUseMavenMirror=true "* ]]; then source=mirror; fi
  echo "$source" >> "$RUNNER_TEMP/attempts"
  if [[ "$scenario" == "$source" ]]; then return 0; fi
  if [[ "$scenario" == mirror ]]; then echo "error XA4236"; else echo "error $scenario"; fi
  return 1
}

export -f sleep dotnet

check() {
  local scenario=$1 expected=$2 attempts=$3 result=0
  : > "$RUNNER_TEMP/attempts"
  if [[ "$target" == companion ]]; then set -- companion; else set --; fi
  scenario="$scenario" bash scripts/publish-android-package.sh "$@" >/dev/null || result=$?
  [[ "$result" == "$expected" && $(paste -sd, "$RUNNER_TEMP/attempts") == "$attempts" ]] || {
    echo "Unexpected publish result for $scenario ($result)" >&2
    cat "$RUNNER_TEMP/attempts" >&2
    exit 1
  }
}

export target
for target in native companion; do
  if [[ "$target" == companion ]]; then unset PACKAGE_FORMAT; fi
  check central 0 central
  check CS0001 1 central
  check XA4236 1 central,mirror,central
  check mirror 0 central,mirror
done
target=native
export PACKAGE_FORMAT=aab
check mirror 0 central,mirror
