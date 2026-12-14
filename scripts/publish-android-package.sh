#!/usr/bin/env bash
# Shared runners can stay rate limited for every retry. Try the Central mirror once between direct attempts.
set -euo pipefail
case "${1:-native}" in
  native)
    project=src/Drover.Native
    output=artifacts/android
    options=(-p:DroverNativeTargetFrameworks=net11.0-android "-p:AndroidPackageFormats=$PACKAGE_FORMAT")
    ;;
  companion)
    project=src/Drover.Companion
    output=artifacts/android-companion
    options=(-p:AndroidPackageFormats=apk)
    ;;
  *) echo "Unknown Android publish target" >&2; exit 2 ;;
esac
log="$RUNNER_TEMP/android-publish.log"
for attempt in 1 2 3; do
  mirror=false
  if ((attempt == 2)); then mirror=true; fi
  if dotnet publish "$project" -f net11.0-android -c Release -warnaserror \
    "${options[@]}" "-p:DroverUseMavenMirror=$mirror" \
    "-p:ApplicationDisplayVersion=$DISPLAY_VERSION" "-p:ApplicationVersion=$VERSION_CODE" \
    -o "$output" 2>&1 | tee "$log"; then
    exit 0
  fi
  if ! grep -q 'error XA4236' "$log" || ((attempt == 3)); then
    exit 1
  fi
  echo "::warning::A Maven download failed (attempt $attempt); trying again in $((attempt * 60)) s"
  sleep $((attempt * 60))
done
