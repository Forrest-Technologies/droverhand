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

test('a component that opens a dialog leaves the focus in it to the dialog', () => {
    // An effect of its own runs before a Linux dialog is drawn, so it finds no control yet.
    const effect = /Effect\(\(\) => \{(?:(?!\n {4}\}).)*?(?:focusControl\(|\.focus\()/s
    assert.match('    React.useLayoutEffect(() => {\n        focusControl(back.current)\n    }, [])', effect)
    for (const name of readdirSync(new URL('../src/', import.meta.url)).filter((name) => name.endsWith('.tsx'))) {
        for (const component of read(name).split('\n}\n')) {
            if (/<(?:Inspector|ScreenModal|Modal)\b/.test(component)) assert.doesNotMatch(component, effect, name)
        }
    }
    for (const name of ['About.tsx', 'MessagePanel.tsx']) assert.match(read(name), /<WhenDrawn run=\{\w+\} after=/)
})
