# Sandbox images

Two images, both built on the operator's own machine and never pulled from a registry at run time.

| Folder | Image | Used for |
| --- | --- | --- |
| `base` | `drover-sandbox:local` | Every Docker sandbox |
| `desktop` | `drover-sandbox-desktop:local` | A Docker sandbox with a screen |

Both carry the same developer toolchains, so a bot does not download them into its home folder: Python 3 (pip, venv, pipx), build-essential, the .NET SDK 10 and 11, Node.js LTS with corepack (pnpm, yarn), Rust through rustup, the GitHub CLI, and the usual command line tools. Each Dockerfile's header lists them. Everything from outside Debian is pinned by an `ARG` for its version and checked against its publisher's checksum, for amd64 and arm64. To move to a new version, change the version and both checksums in both Dockerfiles; the toolchain steps are kept the same in both so the images can share the build cache for those layers.

## Docker

`docker compose up --build` builds both (the services `sandbox-image` and `sandbox-desktop-image`) and starts the server after they finish. To build one by itself:

```
docker compose build sandbox-desktop-image
```

Set `Drover__Sandbox__Docker__DesktopImage` to the name of another image to use your own, or to an empty value to turn screens off. An image of your own needs the programs `sandbox-images/desktop/Dockerfile` lists under "Used by the engine", a user named `user` (uid 1000), and a `bash`.

## E2B

The Dockerfile in `desktop` is written to be built as an E2B template too, which would give an E2B account a desktop that DroverHand owns instead of the public `desktop` template. That path has not been run: building a template needs an E2B API key and none was available when this was written, so there are no tested commands here. What exists and works today is `scripts/e2b-build-desktop-template.py`, which rebuilds E2B's public desktop image in your account at 2 vCPU and 2 GB and is the default of `Drover__Sandbox__E2B__DesktopTemplate`. An E2B template built from this Dockerfile would be named in the same setting. Check the template's user and the `DISPLAY=:0` environment before relying on it.
