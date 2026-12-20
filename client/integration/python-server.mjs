// How the smoke runs the Python server: which interpreter, and exactly which settings each
// process receives. Nothing starts here, so npm test can check the separation offline.
import { randomBytes } from 'node:crypto'
import fs from 'node:fs/promises'
import path from 'node:path'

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

function database(port) {
    return {
        ...base(),
        Database__Host: '127.0.0.1',
        Database__Port: String(port),
        Database__Database: 'postgres',
        Database__SslMode: 'Disable',
        Database__TimeoutSeconds: '15',
    }
}

// The one-off --initialize-database step alone holds the superuser and owner passwords.
export function databaseSettings({ port, passwords }) {
    return {
        ...database(port),
        Database__Password: passwords.superuser,
        Database__OwnerPassword: passwords.owner,
        Database__AppPassword: passwords.app,
    }
}

export function servingSettings({ pgPort, appPassword, serverPort, keys, files }) {
    return {
        ...database(pgPort),
        Database__AppPassword: appPassword,
        DROVER_BIND: '127.0.0.1',
        DROVER_PORT: String(serverPort),
        DROVER_TICKET_KEYS_FILE: path.join(keys, 'tickets'),
        DROVER_VAULT_KEYS_FILE: path.join(keys, 'vault'),
        Files__Root: files,
        Runs__Workers: '1',
    }
}

// One key a line, readable by this account alone, as compose.yaml makes them.
export async function writeKeys(directory) {
    await fs.mkdir(directory, { mode: 0o700 })
    for (const name of ['tickets', 'vault']) {
        const key = randomBytes(32).toString('base64').replaceAll('+', '-').replaceAll('/', '_')
        await fs.writeFile(path.join(directory, name), `${key}\n`, { mode: 0o400 })
    }
}
