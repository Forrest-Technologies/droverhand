import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync, readdirSync } from 'node:fs'

const read = (name) => readFileSync(new URL(`../src/${name}`, import.meta.url), 'utf8')

test('a Linux dialog, which is drawn elsewhere, gets every context of the place that opened it', () => {
    const dialog = read('Modal.linux.tsx')
    // Only a button gives this one to its own words, and no button holds a dialog.
    const own = ['Disabled']
    const contexts = readdirSync(new URL('../src/', import.meta.url))
        .filter((name) => /\.tsx?$/.test(name) && !/\.(windows|web|native|ios|android|macos)\.tsx?$/.test(name))
        .flatMap((name) => [...read(name).matchAll(/const (\w+) = (?:React\.)?createContext[<(]/g)].map((found) => found[1]))
    assert.ok(contexts.length >= 4)
    for (const name of contexts.filter((name) => !own.includes(name))) {
        assert.ok(dialog.includes(`React.useContext(${name})`) && dialog.includes(`<${name}.Provider value=`), name)
    }
    assert.match(read('App.tsx'), /<Workspace [^\n]*\n\s*<DialogShade \/>\n\s*<\/SafeAreaView>/)
})
