const { mkdirSync, writeFileSync } = require('node:fs')
const { dirname, isAbsolute, join, relative, resolve, sep } = require('node:path')
const { getDefaultConfig } = require('@react-native/metro-config')
const { withDesktopPlatforms } = require('basalt-core/metro-config')
const { runBuild } = require('metro')

const client = resolve(__dirname, '..')
const host = join(__dirname, 'node_modules')

// Shared source sits outside this package. Its bare imports must still load this
// package's React and React Native, never the pair in client/node_modules.
function resolveRequest(context, name, platform) {
    const shared = !name.startsWith('.') && !isAbsolute(name) && !context.originModulePath.startsWith(host)
    const origin = shared ? { ...context, originModulePath: join(__dirname, 'index.js') } : context
    return context.resolveRequest(origin, name, platform)
}

function checkLicenses(sources) {
    const allowed = require('../../licenses/allowed.json')
    const lock = require('./package-lock.json').packages
    const inputs = new Set()
    for (const source of sources) {
        const parts = relative(__dirname, source).split(sep)
        if (!parts.includes('node_modules')) continue
        while (parts.length && !lock[parts.join('/')]) parts.pop()
        const key = parts.join('/')
        if (!key || !allowed.includes(lock[key].license)) throw new Error('Review dependency: ' + source)
        inputs.add(key)
    }
    for (const name of ['react-native', 'basalt-core']) {
        if (!inputs.has('node_modules/' + name)) throw new Error('Missing runtime dependency: ' + name)
    }
    return [...inputs].sort()
}

async function bundle(out) {
    const base = getDefaultConfig(__dirname)
    base.watchFolders = [client]
    base.maxWorkers = 4
    base.resolver.platforms = ['linux']
    base.resolver.useWatchman = false
    base.resolver.resolveRequest = resolveRequest
    base.resolver.blockList = [
        /[/\\]client[/\\](node_modules|browser|apple|android|windows)[/\\].*/,
        /[/\\]client[/\\]linux[/\\](native|build|dist)[/\\].*/,
    ]
    const config = withDesktopPlatforms(base, { platforms: ['linux'] })
    const { code, map } = await runBuild(config, {
        entry: join(client, 'index.linux.js'),
        platform: 'linux',
        dev: false,
        minify: true,
        sourceMap: true,
        sourceMapUrl: 'internal.map',
    })
    const sources = JSON.parse(map).sections.flatMap((section) => section.map.sources)
    const foreign = sources.find((source) => /\.windows\.tsx$/.test(source))
    if (foreign) throw new Error('A Windows component is in the Linux app: ' + foreign)
    const packages = checkLicenses(sources)
    mkdirSync(dirname(out), { recursive: true })
    writeFileSync(out, code.split('\n//# sourceMappingURL=internal.map')[0])
    writeFileSync(join(dirname(out), 'packages.json'), JSON.stringify({ packages }, null, 2) + '\n')
    console.log('linux', packages.length, 'runtime packages checked')
}

bundle(resolve(process.argv[2] ?? join(__dirname, 'dist/drover.jsbundle'))).catch((error) => {
    console.error(error)
    process.exitCode = 1
})
