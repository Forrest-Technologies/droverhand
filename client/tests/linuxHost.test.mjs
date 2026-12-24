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

test('numbers and letters on Linux read as the engine of the other apps writes them', async () => {
    const theirs = Number.prototype.toLocaleString
    const { toLocaleLowerCase, toLocaleUpperCase } = String.prototype
    try {
        const { numberText } = await import('../src/linuxText.ts')
        const digits = [
            undefined, { minimumFractionDigits: 2, maximumFractionDigits: 3 },
            { minimumFractionDigits: 2, maximumFractionDigits: 6 }, { minimumFractionDigits: 2, maximumFractionDigits: 8 },
        ]
        const values = [
            0, -0, 7, 999, 1000, 12_345, 1_234_567, -1234, 0.5, 1.25, 1234.5678, 0.000_123, -0.000_1, 0.000_000_04, 2 ** 53,
        ]
        // Halfway between two last digits, where the stored number is a little less or more.
        const halves = [0.0375, -0.0375, 0.0755, 1.0005, 999.9995, 0.000_000_5, 1.000_000_5, 0.000_000_015, 1.000_000_015]
        for (const value of [...values, ...halves]) {
            for (const options of digits) assert.equal(numberText(value, options), theirs.call(value, 'en-US', options))
        }
        assert.equal((1234).toLocaleString(), '1,234')
        assert.equal(numberText(NaN), 'NaN')
        assert.equal('ÄPFEL'.toLocaleLowerCase() + 'straße'.toLocaleUpperCase(), 'äpfelSTRASSE')
    } finally {
        Number.prototype.toLocaleString = theirs
        Object.assign(String.prototype, { toLocaleLowerCase, toLocaleUpperCase })
    }
})

test('the shared code asks the engine only for what the engine on Linux has', () => {
    // The engine there has no other part of Intl than these two, and linuxText.ts knows no other options.
    const files = readdirSync(new URL('../src/', import.meta.url), { recursive: true })
        .filter((name) => /\.tsx?$/.test(name) && !/\.(windows|web|native|ios|android|macos)\.tsx?$/.test(name))
    let asked = 0
    for (const name of files) {
        const code = read(name).replace(/^\s*\/\/.*$/gm, '')
        asked += code.match(/\bIntl\b/g)?.length ?? 0
        assert.doesNotMatch(code, /\bIntl\b(?!\.(?:Collator|DateTimeFormat)\b)/, name)
        assert.doesNotMatch(code, /formatToParts|style: '(?:currency|percent|unit)'|notation: '|imumSignificantDigits|minimumIntegerDigits|useGrouping|signDisplay/, name)
    }
    assert.ok(asked >= 4)
    assert.match(readFileSync(new URL('../index.linux.js', import.meta.url), 'utf8'), /import '\.\/src\/linuxText'\nimport App /)
})
