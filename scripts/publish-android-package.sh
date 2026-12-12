#!/usr/bin/env bash
# Shared runners can stay rate limited for every retry. Try the Central mirror once between direct attempts.
set -euo pipefail
log="$RUNNER_TEMP/android-publish.log"
for attempt in 1 2 3; do
  mirror=false
  if ((attempt == 2)); then mirror=true; fi
  if dotnet publish src/Drover.Native -f net11.0-android -c Release -warnaserror \
    -p:DroverNativeTargetFrameworks=net11.0-android "-p:DroverUseMavenMirror=$mirror" \
    "-p:AndroidPackageFormats=$PACKAGE_FORMAT" \
    "-p:ApplicationDisplayVersion=$DISPLAY_VERSION" "-p:ApplicationVersion=$VERSION_CODE" \
    -o artifacts/android 2>&1 | tee "$log"; then
    exit 0
  fi
  if ! grep -q 'error XA4236' "$log" || ((attempt == 3)); then
    exit 1
  fi
  echo "::warning::A Maven download failed (attempt $attempt); trying again in $((attempt * 60)) s"
  sleep $((attempt * 60))
done
