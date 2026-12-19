// Reproducible opt-in static web build for the shared App and browser transport.
// Scratch react-native-web stays outside client/package.json. This is not part of
// npm test, npm run check, native defaults, or a shipping workflow.
import assert from 'node:assert/strict'
import { spawnSync } from 'node:child_process'
import { createHash } from 'node:crypto'
import fs from 'node:fs/promises'
import os from 'node:os'
import path from 'node:path'
import { createRequire } from 'node:module'
import { fileURLToPath } from 'node:url'

export const client = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')
export const repository = path.resolve(client, '..')
export const scratchSource = path.join(client, 'browser/scratch')
export const scratchPackages = {
    react: '19.3.0',
    'react-dom': '19.3.0',
    'react-native-web': '0.21.2',
}
export const metroWorkers = 1

const require = createRequire(path.join(client, 'package.json'))
const invoked = process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)

if (invoked) {
    try {
        const out = parseOut(process.argv.slice(2))
        const built = await buildStaticWeb({ out })
        console.log(`Static web build wrote ${built.out}`)
        console.log(`app.js sha256 ${built.manifest.files['app.js']}`)
    } catch (error) {
        console.error(error instanceof Error ? error.stack ?? error.message : error)
        process.exitCode = 1
    }
}

export function parseOut(argv) {
    let out = path.join(client, 'dist/browser')
    for (let i = 0; i < argv.length; i++) {
        if (argv[i] === '--out' && argv[i + 1]) {
            out = path.resolve(argv[++i])
            continue
        }
        throw new Error(`Unknown argument: ${argv[i]}`)
    }
    return out
}

export async function buildStaticWeb({ out, scratch } = {}) {
    const target = out ?? path.join(client, 'dist/browser')
    const ownedScratch = !scratch
    const work = ownedScratch ? await fs.mkdtemp(path.join(os.tmpdir(), 'drover-1844-web-')) : null
    const scratchDir = scratch ?? path.join(work, 'scratch')
    try {
        if (ownedScratch) await installScratch(scratchDir)
        await fs.mkdir(target, { recursive: true })
        const bundle = path.join(target, 'app.js')
        await bundleBrowser(scratchDir, bundle)
        const page = html()
        await fs.writeFile(path.join(target, 'index.html'), page)
        const notices = spawnSync('python3', [path.join(client, 'audit/npm_notices.py')])
        if (notices.error) throw notices.error
        assert.equal(notices.status, 0, notices.stderr.toString())
        await fs.writeFile(path.join(target, 'THIRD-PARTY-NOTICES.txt'), notices.stdout)
        const manifest = await writeManifest(target)
        return { out: target, manifest }
    } finally {
        if (work) await fs.rm(work, { recursive: true, force: true })
    }
}

export async function installScratch(scratch) {
    await fs.mkdir(scratch, { recursive: true })
    await fs.copyFile(path.join(scratchSource, 'package.json'), path.join(scratch, 'package.json'))
    await fs.copyFile(path.join(scratchSource, 'package-lock.json'), path.join(scratch, 'package-lock.json'))
    const installed = spawnSync(
        'npm',
        ['ci', '--ignore-scripts', '--no-audit', '--no-fund', '--omit=dev'],
        { cwd: scratch, encoding: 'utf8' },
    )
    assert.equal(installed.status, 0, installed.stderr || installed.stdout)
    await fs.rm(path.join(scratch, 'node_modules/react'), { recursive: true, force: true })
    await assertScratchLicenses(scratch)
}

export async function assertScratchLicenses(scratch) {
    const allowed = new Set(JSON.parse(await fs.readFile(path.join(repository, 'licenses/allowed.json'), 'utf8')))
    const pending = [path.join(scratch, 'node_modules')]
    while (pending.length) {
        const directory = pending.pop()
        let entries = []
        try {
            entries = await fs.readdir(directory, { withFileTypes: true })
        } catch {
            continue
        }
        for (const entry of entries) {
            const next = path.join(directory, entry.name)
            if (entry.isDirectory()) {
                if (entry.name === '.bin') continue
                pending.push(next)
                continue
            }
            if (entry.name !== 'package.json') continue
            const manifest = JSON.parse(await fs.readFile(next, 'utf8'))
            if (!manifest.name) continue
            const license = licenseOf(manifest.license)
            assert.equal(allowed.has(license), true, `Review scratch dependency: ${manifest.name}@${manifest.version} ${license}`)
        }
    }
}

export function html() {
    return `<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>DroverHand</title>
<style>html,body,#root{height:100%;margin:0}#root{display:flex;flex-direction:column}#root>div{flex:1;min-height:100%}</style>
</head>
<body>
<div id="root"></div>
<script src="/app.js"></script>
</body>
</html>
`
}

export async function bundleBrowser(scratch, out) {
    const { getDefaultConfig } = require('@react-native/metro-config')
    const { runBuild } = require('metro')
    const config = getDefaultConfig(client)
    config.watchFolders = [client, scratch]
    config.maxWorkers = metroWorkers
    config.resolver.nodeModulesPaths = [path.join(client, 'node_modules'), path.join(scratch, 'node_modules')]
    const clientReact = path.join(client, 'node_modules/react')
    config.resolver.extraNodeModules = {
        'react-native-web': path.join(scratch, 'node_modules/react-native-web'),
        'react-dom': path.join(scratch, 'node_modules/react-dom'),
        react: clientReact,
    }
    const web = path.join(scratch, 'node_modules/react-native-web/dist/index.js')
    const previous = config.resolver.resolveRequest
    config.resolver.resolveRequest = (context, moduleName, platform) => {
        if (moduleName === 'react-native') return { type: 'sourceFile', filePath: web }
        if (moduleName === 'react' || moduleName.startsWith('react/')) {
            return context.resolveRequest(
                { ...context, originModulePath: path.join(client, 'index.browser.js') },
                moduleName,
                platform,
            )
        }
        if (previous) return previous(context, moduleName, platform)
        return context.resolveRequest(context, moduleName, platform)
    }
    const { code } = await runBuild(config, {
        entry: 'index.browser.js',
        sourceMap: false,
        dev: false,
        minify: false,
        platform: 'web',
    })
    assert.equal(code.includes('pilotRequest'), false)
    assert.equal(code.includes('NativeModules.Drover'), false)
    assert.equal(/\beval\(/.test(code), false)
    assert.equal(code.includes('createBrowserFileOperations'), true)
    await fs.writeFile(out, code)
    return code
}

async function writeManifest(target) {
    const files = {}
    for (const name of ['index.html', 'app.js', 'THIRD-PARTY-NOTICES.txt']) {
        const bytes = await fs.readFile(path.join(target, name))
        files[name] = createHash('sha256').update(bytes).digest('hex')
    }
    const manifest = {
        entry: 'index.browser.js',
        workers: metroWorkers,
        packages: scratchPackages,
        files,
    }
    await fs.writeFile(path.join(target, 'manifest.json'), JSON.stringify(manifest, null, 2) + '\n')
    return manifest
}

function licenseOf(license) {
    if (typeof license === 'string') return license
    if (license && typeof license === 'object' && typeof license.type === 'string') return license.type
    return ''
}
