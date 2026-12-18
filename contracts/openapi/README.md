# HTTP contract v1

[v1.json](v1.json) is the checked-in boundary for client and server work. The first export comes from Drover.Server at `3604444d`, with 239 paths, 288 operations and 318 schemas. OpenAPI 3.2.0 is the document dialect. The independent API version in `info.version` begins at 1.0.0. The file name does not add a URL prefix.

## Compare an implementation

Run an isolated development server with a disposable database. Keep the schema endpoint disabled in production. From the repository root, with the example port adjusted for that server, run

```sh
curl -fsS http://127.0.0.1:8080/openapi/v1.json -o /tmp/drover-export.json
python3 contracts/openapi/snapshot.py /tmp/drover-export.json
python3 -B -m unittest discover -s contracts/openapi
```

The check ignores the deployment origin and JSON object ordering. Array order and all other differences trigger review. To propose an intentional change, pass `--write` to the snapshot command and inspect the diff. Never regenerate from production, a personal account or an arbitrary client fixture.

## Change policy

- Both sides pin the same reviewed Git revision. Generate client types from that artifact offline. Verify generator support for this dialect before selecting tooling.
- Review the contract diff with both owners before implementation. Version the server export and snapshot together. Use a patch for clarifications and a minor for backward-compatible additions. Test old client behavior, including unknown enum values.
- For removals, renames, stricter validation, type or authorization changes, keep v1 supported and propose v2 alongside it with migration, coexistence and retirement criteria. Never silently replace v1.
- Exact drift detection is an authoring check. A second server should prove wire compatibility with shared fixtures covering authentication, errors, tenancy, bot updates and conversations. It need not reproduce the first server's descriptive metadata.
- A 200 response on the run-events route does not specify the stream. Record SSE event shapes, cursor replay, duplicates and disconnects separately. The live call is a separate socket: its handshake, frames, interruption, mute, and audio-only fallback are in [contracts/voice](../voice/README.md) (#1842). Track CI drift enforcement and SSE coverage in #1843. No automatic compatibility verdict is implied by a matching snapshot.
