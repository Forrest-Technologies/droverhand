// The runner runs in a Linux container and is tested on Linux and macOS. Profiles depend on Unix file modes (0700),
// which Windows does not have, so the runner says it does not run there.
[assembly: System.Runtime.Versioning.UnsupportedOSPlatform("windows")]
