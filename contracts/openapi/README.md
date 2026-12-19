# HTTP contract v1

[v1.json](v1.json) is the checked-in boundary for client and server work. The first export comes from Drover.Server at `3604444d`, with 239 paths, 288 operations and 318 schemas. OpenAPI 3.2.0 is the document dialect. The independent API version in `info.version` begins at 1.0.0. The file name does not add a URL prefix.

## Compare an implementation

Run an isolated development server with a disposable database. Keep the schema endpoint disabled in production. From the repository root, with the example port adjusted for that server, run

```sh
curl -fsS http://127.0.0.1:8080/openapi/v1.json -o /tmp/drover-export.json
python3 contracts/openapi/snapshot.py /tmp/drover-export.json
npm ci --prefix client --ignore-scripts --no-audit --no-fund
python3 -B -m unittest discover -s contracts/openapi
```

The check ignores the deployment origin and JSON object ordering. Array order and all other differences trigger review. A removed operation, parameter, response, or schema, a newly required input, or a narrower type fails on its own, before the byte compare, and `--write` refuses to store that break. To propose an intentional change, pass `--write` and inspect the diff. A breaking change stays on v1 only when both owners pass `--allow-breaking`; otherwise keep v1 and propose v2. Never regenerate from production, a personal account or an arbitrary client fixture.

`typegen.py` checks that this document stays inside the OpenAPI 3.2 constructs the export actually uses, writes a strict TypeScript view of it, and typechecks that view with the client compiler. Schema gaps the generator has to fill in: `spaceId` and `botId` are often missing from `parameters` because middleware binds them; `JsonElement` is an empty schema; the document has no security schemes and no enums; and some 200 responses, including both Server-Sent Event routes, have no response body schema. Those routes are specified in [sse/fixtures.json](sse/fixtures.json), not by the OpenAPI response. A 3.1 projection is only for a document that uses none of the 3.2-only keywords.

## Change policy

- Both sides pin the same reviewed Git revision. Generate client types from that artifact offline. Verify generator support for this dialect before selecting tooling.
- Review the contract diff with both owners before implementation. Version the server export and snapshot together. Use a patch for clarifications and a minor for backward-compatible additions. Test old client behavior, including unknown enum values.
- For removals, renames, stricter validation, type or authorization changes, keep v1 supported and propose v2 alongside it with migration, coexistence and retirement criteria. Never silently replace v1.
- Exact drift detection is an authoring check. A second server should prove wire compatibility with shared fixtures covering authentication, errors, tenancy, bot updates and conversations. It need not reproduce the first server's descriptive metadata.
- A 200 response on the run-events route does not specify the stream. Record SSE event shapes, cursor replay, duplicates and disconnects in [sse/fixtures.json](sse/fixtures.json). `Last-Event-ID` wins over `?after=`. A header that is present but not a sequence of zero or more is refused, including an empty value; the query is not a fallback. Omitting both starts at zero. A negative query is refused. The in-process test host drops an empty header, so the server test presents that value the way Kestrel does.
- The live call is a separate socket: its handshake, frames, interruption, mute, and audio-only fallback are in [contracts/voice](../voice/README.md) (#1842).
- CI runs these contract tests on every pull request. The server tests compare a fresh Development export with v1 and keep the schema route disabled in Production and Staging. No automatic compatibility verdict is implied by a matching snapshot.
