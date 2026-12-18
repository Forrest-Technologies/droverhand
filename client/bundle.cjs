const { dirname, resolve } = require('node:path')
const { existsSync, mkdirSync, writeFileSync } = require('node:fs')
const { getDefaultConfig } = require('@react-native/metro-config')
const { runBuild } = require('metro')

function parseArgs(argv) {
    const platform = argv[0]
    let entry = 'index.js'
    let out
    let appleHost = false
    for (let i = 1; i < argv.length; i++) {
        if (argv[i] === '--entry' && argv[i + 1]) {
            entry = argv[++i]
        } else if (argv[i] === '--out' && argv[i + 1]) {
            out = argv[++i]
        } else if (argv[i] === '--apple-host') {
            appleHost = true
        } else {
            throw new Error(`Unknown argument: ${argv[i]}`)
        }
    }
    return { platform, entry, out, appleHost }
}

function applyAppleHost(config) {
    const previous = config.resolver.resolveRequest
    const appleFetch = resolve(__dirname, 'src/appleFetch.ts')
    const appleFetchAbsent = resolve(__dirname, 'src/appleFetchAbsent.ts')
    const bridge = resolve(__dirname, 'src/bridge.apple.ts')
    config.resolver.resolveRequest = (context, moduleName, platform) => {
        if (moduleName === './bridge' || moduleName.endsWith('/bridge')) {
            return { type: 'sourceFile', filePath: bridge }
        }
        if (
            (moduleName === './src/appleFetch' || moduleName === './appleFetch' || moduleName.endsWith('/appleFetch')) &&
            !existsSync(appleFetch)
        ) {
            return { type: 'sourceFile', filePath: appleFetchAbsent }
        }
        if (previous) return previous(context, moduleName, platform)
        return context.resolveRequest(context, moduleName, platform)
    }
}

async function bundle({ platform, entry, out, appleHost }) {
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
}

bundle(parseArgs(process.argv.slice(2))).catch((error) => {
    console.error(error)
    process.exitCode = 1
})
