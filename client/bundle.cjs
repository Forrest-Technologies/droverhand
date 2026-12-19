const { dirname, resolve } = require('node:path')
const { mkdirSync, writeFileSync } = require('node:fs')
const { getDefaultConfig } = require('@react-native/metro-config')
const { runBuild } = require('metro')

const nativeDefaults = {
    ios: { entry: 'index.apple.js', appleHost: true },
    android: { entry: 'index.android.js', appleHost: false },
}

function parseArgs(argv) {
    const platform = argv[0]
    const defaults = nativeDefaults[platform]
    let entry = defaults ? defaults.entry : 'index.js'
    let out
    let appleHost = defaults ? defaults.appleHost : false
    let packagesOut
    let entrySet = false
    for (let i = 1; i < argv.length; i++) {
        if (argv[i] === '--entry' && argv[i + 1]) {
            entry = argv[++i]
            entrySet = true
        } else if (argv[i] === '--out' && argv[i + 1]) {
            out = argv[++i]
        } else if (argv[i] === '--packages-out' && argv[i + 1]) {
            packagesOut = argv[++i]
        } else if (argv[i] === '--apple-host') {
            appleHost = true
        } else {
            throw new Error(`Unknown argument: ${argv[i]}`)
        }
    }
    // An explicit Apple live entry still needs the Apple resolver. A rollback
    // entry such as index.js does not.
    if (platform === 'ios' && entry === 'index.apple.js') appleHost = true
    if (entrySet && entry === 'index.js') appleHost = false
    return { platform, entry, out, appleHost, packagesOut }
}

function applyAppleHost(config) {
    const previous = config.resolver.resolveRequest
    const bridge = resolve(__dirname, 'src/bridge.apple.ts')
    const liveAvatar = resolve(__dirname, 'src/LiveAvatar.apple.tsx')
    config.resolver.resolveRequest = (context, moduleName, platform) => {
        if (moduleName === './bridge' || moduleName.endsWith('/bridge')) {
            return { type: 'sourceFile', filePath: bridge }
        }
        // Metro's iOS platforms are ios/native, not apple. Map the screen import here.
        if (moduleName === './LiveAvatar' || moduleName.endsWith('/LiveAvatar')) {
            return { type: 'sourceFile', filePath: liveAvatar }
        }
        if (previous) return previous(context, moduleName, platform)
        return context.resolveRequest(context, moduleName, platform)
    }
}

async function bundle({ platform, entry, out, appleHost, packagesOut }) {
    if (!['ios', 'android'].includes(platform)) throw new Error('Choose ios or android')
    const config = getDefaultConfig(__dirname)
    config.watchFolders = [__dirname]
    config.maxWorkers = 4
    if (appleHost) applyAppleHost(config)
    const { code, map } = await runBuild(config, {
        entry,
        sourceMap: true,
        sourceMapUrl: 'internal.map',
        dev: false,
        minify: true,
        platform,
    })
    const allowed = require('../licenses/allowed.json')
    const lock = require('./package-lock.json').packages
    const inputs = new Set()
    for (const source of JSON.parse(map).sections.flatMap((section) => section.map.sources)) {
        const parts = source.replace(__dirname + '/', '').split('/')
        if (!parts.includes('node_modules')) continue
        while (parts.length && !lock[parts.join('/')]) parts.pop()
        const key = parts.join('/')
        if (!key || !allowed.includes(lock[key].license)) throw new Error('Review dependency: ' + source)
        inputs.add(key)
    }
    if (!inputs.has('node_modules/react-native')) throw new Error('Missing runtime dependency graph')
    console.log(platform, entry, inputs.size, 'runtime packages checked')
    const target = out ? resolve(out) : resolve(__dirname, `dist/${platform}.jsbundle`)
    mkdirSync(dirname(target), { recursive: true })
    writeFileSync(target, code.split('\n//# sourceMappingURL=internal.map')[0])
    if (packagesOut) {
        const packagesTarget = resolve(packagesOut)
        mkdirSync(dirname(packagesTarget), { recursive: true })
        writeFileSync(packagesTarget, JSON.stringify({ packages: [...inputs].sort() }, null, 2) + '\n')
    }
}

bundle(parseArgs(process.argv.slice(2))).catch((error) => {
    console.error(error)
    process.exitCode = 1
})
