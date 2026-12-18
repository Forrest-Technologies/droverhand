const { mkdirSync, writeFileSync } = require('node:fs')
const { getDefaultConfig } = require('@react-native/metro-config')
const { runBuild } = require('metro')

async function bundle(platform) {
    if (!['ios', 'android'].includes(platform)) throw new Error('Choose ios or android')
    const config = getDefaultConfig(__dirname)
    config.watchFolders = [__dirname]
    config.maxWorkers = 4
    const { code, map } = await runBuild(config, { entry: 'index.js', sourceMap: true, sourceMapUrl: 'internal.map', dev: false, minify: true, platform })
    const allowed = require('../licenses/allowed.json')
    const lock = require('./package-lock.json').packages
    const inputs = new Set()
    for (const source of JSON.parse(map).sections.flatMap(section => section.map.sources)) {
        const parts = source.replace(__dirname + '/', '').split('/')
        if (!parts.includes('node_modules')) continue
        while (parts.length && !lock[parts.join('/')]) parts.pop()
        const key = parts.join('/')
        if (!key || !allowed.includes(lock[key].license)) throw new Error('Review dependency: ' + source)
        inputs.add(key)
    }
    if (!inputs.has('node_modules/react-native')) throw new Error('Missing runtime dependency graph')
    console.log(platform, inputs.size, 'runtime packages checked')
    mkdirSync('dist', { recursive: true })
    writeFileSync(`dist/${platform}.jsbundle`, code.split('\n//# sourceMappingURL=internal.map')[0])
}

bundle(process.argv[2]).catch(error => {
    console.error(error)
    process.exitCode = 1
})
