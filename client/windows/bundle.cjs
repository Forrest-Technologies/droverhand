const { mkdirSync, writeFileSync } = require('node:fs')
const { dirname, isAbsolute, join, relative, resolve, sep } = require('node:path')
const { getDefaultConfig } = require('@react-native/metro-config')
const { runBuild } = require('metro')

const client = resolve(__dirname, '..')
const host = join(__dirname, 'node_modules')
const replacements = [
    [join(__dirname, 'View.js'), /[/\\]react-native-windows[/\\]Libraries[/\\]Components[/\\]View[/\\]View\.windows\.js$/],
    [join(__dirname, 'Text.js'), /[/\\]react-native-windows[/\\]Libraries[/\\]Text[/\\]Text\.windows\.js$/],
    [join(__dirname, 'ScrollViewNativeComponent.js'), /[/\\]react-native-windows[/\\]Libraries[/\\]Components[/\\]ScrollView[/\\]ScrollViewNativeComponent\.windows\.js$/],
]

// Shared source sits outside this package. Its bare imports must still load this
// package's React and React Native, never the newer pair in client/node_modules.
function resolveRequest(context, name, platform) {
    const bare = !name.startsWith('.') && !isAbsolute(name)
    const shared = !context.originModulePath.startsWith(host)
    const target = name.replace(/^react-native(?=\/|$)/, 'react-native-windows')
    const origin = bare && shared ? { ...context, originModulePath: join(__dirname, 'index.js') } : context
    const found = context.resolveRequest(origin, target, platform)
    const [filePath] = replacements.find(([, original]) => found.type === 'sourceFile' && original.test(found.filePath)) ?? []
    return filePath && context.originModulePath !== filePath ? { type: 'sourceFile', filePath } : found
}

function checkLicenses(map) {
    const allowed = require('../../licenses/allowed.json')
    const lock = require('./package-lock.json').packages
    const inputs = new Set()
    for (const source of JSON.parse(map).sources) {
        const parts = relative(__dirname, source).split(sep)
        if (!parts.includes('node_modules')) continue
        while (parts.length && !lock[parts.join('/')]) parts.pop()
        const key = parts.join('/')
        if (!key || !allowed.includes(lock[key].license)) throw new Error('Review dependency: ' + source)
        inputs.add(key)
    }
    if (!inputs.has('node_modules/react-native-windows')) throw new Error('Missing runtime dependency graph')
    return [...inputs].sort()
}

async function bundle(out, entry = join(client, 'index.windows.js')) {
    const config = getDefaultConfig(__dirname)
    config.watchFolders = [client]
    config.maxWorkers = 4
    config.resolver.platforms = ['windows']
    config.resolver.useWatchman = false
    config.resolver.resolveRequest = resolveRequest
    config.resolver.blockList = [
        /[/\\]client[/\\](node_modules|browser|apple|android)[/\\].*/,
        /[/\\]client[/\\]windows[/\\](app|dist)[/\\].*/,
    ]
    config.serializer.getModulesRunBeforeMainModule = () => [
        require.resolve('react-native-windows/Libraries/Core/InitializeCore'),
    ]
    config.serializer.getPolyfills = () => require('react-native-windows/rn-get-polyfills')()
    const { code, map } = await runBuild(config, {
        entry,
        platform: 'windows',
        dev: false,
        minify: true,
        sourceMap: true,
        sourceMapUrl: 'internal.map',
    })
    for (const [filePath] of replacements) {
        if (!JSON.parse(map).sources.includes(filePath)) throw new Error(filePath + ' did not replace the original')
    }
    const packages = checkLicenses(map)
    mkdirSync(dirname(out), { recursive: true })
    writeFileSync(out, code.split('\n//# sourceMappingURL=internal.map')[0])
    writeFileSync(join(dirname(out), 'packages.json'), JSON.stringify({ packages }, null, 2) + '\n')
    console.log('windows', packages.length, 'runtime packages checked')
}

const [out = join(__dirname, 'dist/index.windows.bundle'), entry] = process.argv.slice(2)
bundle(resolve(out), entry && resolve(entry)).catch((error) => {
    console.error(error)
    process.exitCode = 1
})
