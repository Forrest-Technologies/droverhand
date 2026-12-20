import test from 'node:test'
import assert from 'node:assert/strict'
import { spawnSync } from 'node:child_process'
import fs from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')
const androidLive = fs.readFileSync(path.join(root, 'integration/android-live.mjs'), 'utf8')
const integrationReadme = fs.readFileSync(path.join(root, 'integration/README.md'), 'utf8')
const networkSecurity = fs.readFileSync(
    path.join(root, 'android/app/src/main/res/xml/network_security_config.xml'),
    'utf8',
)

test('the Android live smoke stays opt-in and uses the Python server bootstrap', () => {
    const manifest = JSON.parse(fs.readFileSync(path.join(root, 'package.json'), 'utf8'))
    assert.equal(manifest.scripts.test, 'node --test tests/*.mjs')
    assert.equal(manifest.scripts.check.includes('android-live'), false)
    assert.equal(manifest.scripts.check.includes('integration'), false)

    assert.match(androidLive, /python-server\.mjs/)
    assert.match(androidLive, /databaseSettings/)
    assert.match(androidLive, /servingSettings/)
    assert.match(androidLive, /writeKeys/)
    assert.match(androidLive, /postgresImage/)
    assert.match(androidLive, /--initialize-database/)
    assert.match(androidLive, /--worker/)
    assert.match(androidLive, /createApiTransport/)
    assert.match(androidLive, /liveAndroidTransport/)
    assert.match(androidLive, /drover-1840-/)
    assert.match(androidLive, /Sample-1840-\$\{secret\(\)\}/)
    assert.doesNotMatch(androidLive, /dotnet|Drover\.Server|ASPNETCORE|DataProtection__KeyPath|seedSampleSpace/)
    assert.doesNotMatch(androidLive, /POSTGRES_PASSWORD=\$\{/)
    assert.doesNotMatch(androidLive, /adb|emulator|simctl|idb|gradlew/)
    assert.doesNotMatch(integrationReadme, /still start the retired \.NET server|Drover\.Server/)
})

test('the Android live smoke preserves loopback isolation, cleanup, and Android TLS trust', () => {
    assert.match(androidLive, /127\.0\.0\.1/)
    assert.match(androidLive, /reservedPort = 8080/)
    assert.match(androidLive, /assertLoopbackOrigin/)
    assert.match(androidLive, /assertRefusesCleartextRemote/)
    assert.match(androidLive, /http:\/\/example\.test/)
    assert.match(androidLive, /SIGINT/)
    assert.match(androidLive, /SIGTERM/)
    assert.match(androidLive, /docker', \['rm', '-f', '-v', container\]/)
    assert.match(androidLive, /fs\.rm\(work, \{ recursive: true, force: true \}/)
    assert.doesNotMatch(androidLive, /0\.0\.0\.0/)
    assert.doesNotMatch(androidLive, /localhost:8080/)
    assert.doesNotMatch(androidLive, /console\.log\([^)]*password/)
    assert.doesNotMatch(androidLive, /console\.log\([^)]*setupCode/)

    // Android's shipped network security config must keep cleartext off and trust system CAs only.
    assert.match(networkSecurity, /cleartextTrafficPermitted="false"/)
    assert.match(networkSecurity, /<certificates src="system" \/>/)
    assert.doesNotMatch(networkSecurity, /cleartextTrafficPermitted="true"|src="user"|domain-config/)
})

test('both device harnesses fail closed before starting Docker when Python is unavailable', () => {
    const missing = path.join(os.tmpdir(), `drover-missing-python-${process.pid}`)
    for (const script of ['integration/duo-host.mjs', 'integration/android-live.mjs']) {
        const result = spawnSync(process.execPath, [path.join(root, script)], {
            cwd: path.resolve(root, '..'),
            env: {
                PATH: process.env.PATH ?? '',
                TMPDIR: os.tmpdir(),
                DROVER_SMOKE_PYTHON: missing,
            },
            encoding: 'utf8',
            timeout: 15_000,
        })
        assert.notEqual(result.status, 0, `${script} must exit non-zero when Python is missing`)
        assert.match(result.stderr, /No Python environment/)
    }
})
