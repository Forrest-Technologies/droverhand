import test from 'node:test'
import assert from 'node:assert/strict'
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { sampleFiles } from '../integration/sample-files.mjs'

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')

test('the disposable server smoke stays opt-in and out of npm test', () => {
    const manifest = JSON.parse(fs.readFileSync(path.join(root, 'package.json'), 'utf8'))
    assert.equal(manifest.scripts.test, 'node --test tests/*.mjs')
    assert.equal(manifest.scripts.integration, 'node integration/run.mjs')
    assert.equal(manifest.scripts.check.includes('integration'), false)
    const smoke = fs.readFileSync(path.join(root, 'integration/run.mjs'), 'utf8')
    assert.match(smoke, /createApiTransport/)
    assert.match(smoke, /drover-1854-/)
    assert.match(smoke, /sample\.1854@example\.test/)
    assert.match(smoke, /createProject/)
    assert.match(smoke, /retryRun/)
    assert.match(smoke, /createRule/)
    assert.match(smoke, /tryRules/)
    assert.match(smoke, /createRoutine/)
    assert.match(smoke, /Europe\/Berlin/)
    assert.match(smoke, /cleanup/)
})

test('the sample file host keeps export bytes in memory', async () => {
    const files = sampleFiles()
    const bytes = new TextEncoder().encode('Sample 1854 export')
    await files.save({ name: 'sample-1854.md', contentType: 'text/markdown', bytes })
    assert.equal(files.saved.length, 1)
    assert.equal(files.saved[0].name, 'sample-1854.md')
    assert.equal(new TextDecoder().decode(files.saved[0].bytes), 'Sample 1854 export')
    assert.equal(await files.pick(), null)
})
