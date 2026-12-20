// How the smoke runs the Python server: which interpreter, and exactly which settings each
// process receives. Nothing starts here, so npm test can check the separation offline.
import { randomBytes } from 'node:crypto'
import fs from 'node:fs/promises'
import path from 'node:path'

// The image compose.yaml runs, pinned to the same digest.
export const postgresImage =
    'pgvector/pgvector:0.8.2-pg17-bookworm@sha256:feb68f4f15446397d8cac7f4fe48fe4586de83160d1fc48b46283312d1a33966'

// `uv sync --locked` in backend/ makes this one. DROVER_SMOKE_PYTHON names another environment.
export function python(repository) {
    return process.env.DROVER_SMOKE_PYTHON || path.join(repository, 'backend/.venv/bin/python')
}

// Only what a process needs to run. The caller's environment can hold a real server's settings
// or a provider key, so it is never passed on.
function base() {
    const env = { PYTHONUNBUFFERED: '1', PYTHONDONTWRITEBYTECODE: '1' }
    for (const name of ['PATH', 'LANG', 'TMPDIR']) {
        if (process.env[name]) env[name] = process.env[name]
    }
    return env
}

function database(port, host = '127.0.0.1') {
    return {
        ...base(),
        Database__Host: host,
        Database__Port: String(port),
        Database__Database: 'postgres',
        Database__SslMode: 'Disable',
        Database__TimeoutSeconds: '15',
    }
}

// The one-off --initialize-database step alone holds the superuser and owner passwords.
export function databaseSettings({ port, passwords, host = '127.0.0.1' }) {
    return {
        ...database(port, host),
        Database__Password: passwords.superuser,
        Database__OwnerPassword: passwords.owner,
        Database__AppPassword: passwords.app,
    }
}

export function servingSettings({
    pgPort,
    appPassword,
    serverPort,
    keys,
    files,
    webRoot,
    dbHost = '127.0.0.1',
    bind = '127.0.0.1',
    openRegistration = false,
}) {
    const env = {
        ...database(pgPort, dbHost),
        Database__AppPassword: appPassword,
        DROVER_BIND: bind,
        DROVER_PORT: String(serverPort),
        DROVER_TICKET_KEYS_FILE: path.join(keys, 'tickets'),
        DROVER_VAULT_KEYS_FILE: path.join(keys, 'vault'),
        Files__Root: files,
        Runs__Workers: '1',
    }
    if (webRoot) env.NativeClient__Path = webRoot
    // The server refuses to start with registration open while private addresses are allowed.
    if (openRegistration) {
        env.Drover__Policy__Rules__OpenRegistration = 'true'
        env.Drover__Policy__Rules__AllowPrivateAddresses = 'false'
    }
    return env
}

// One key a line, readable by this account alone, as compose.yaml makes them.
export async function writeKeys(directory) {
    await fs.mkdir(directory, { mode: 0o700 })
    for (const name of ['tickets', 'vault']) {
        const key = randomBytes(32).toString('base64').replaceAll('+', '-').replaceAll('/', '_')
        await fs.writeFile(path.join(directory, name), `${key}\n`, { mode: 0o400 })
    }
}
