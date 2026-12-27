import assert from 'node:assert/strict'
import test from 'node:test'
import { colorLimit, highlight, languageName } from '../src/syntax.ts'

const kinds = (code, language) => highlight(code, language).filter(token => token.kind !== 'plain')
    .map(token => [token.kind, token.text])

const samples = {
    json: '{"name": "invoice", "total": 12.5, "paid": false, "note": null}',
    ts: 'const total: number = 3 // the count\nexport function sum(a, b) { return `${a}` + "b" }',
    python: '@cached\ndef total(items):\n    """Adds them."""\n    return sum(items)  # every one\n',
    bash: 'if [ -n "$HOME" ]; then echo ${USER} \'hi\'; fi # done',
    sql: "SELECT id, 'a''b' FROM bots WHERE x = 1 -- the bot",
    yaml: 'name: drover\nreplicas: 2\nenabled: true # on',
    html: '<a href="/x" class=\'y\'>Go</a><!-- end -->',
    css: '@media (min-width: 800px) { a { color: #fff; margin: 4px } }',
    go: 'func main() { fmt.Println("hi") /* say it */ }',
}

test('joining the pieces gives back the code exactly, in every language', () => {
    for (const [language, code] of Object.entries(samples))
        assert.equal(highlight(code, language).map(token => token.text).join(''), code, language)
    assert.equal(highlight('', 'json').length, 0)
})

test('JSON keys, strings, numbers and literals each have their own kind', () => {
    assert.deepEqual(kinds('{"a": "b", "n": -1.5e3, "t": true, "z": null}', 'json'), [
        ['property', '"a"'], ['string', '"b"'], ['property', '"n"'], ['number', '-1.5e3'],
        ['property', '"t"'], ['keyword', 'true'], ['property', '"z"'], ['keyword', 'null'],
    ])
})

test('comments, strings and keywords are found in code, and words inside them are not', () => {
    assert.deepEqual(kinds('return "if" // else', 'ts'), [['keyword', 'return'], ['string', '"if"'], ['comment', '// else']])
    assert.deepEqual(kinds('select 1 from t', 'SQL'), [['keyword', 'select'], ['number', '1'], ['keyword', 'from']])
    assert.deepEqual(kinds('x1 = 2', 'python'), [['number', '2']])
    assert.deepEqual(kinds('echo $HOME ${USER}', 'sh'), [['keyword', 'echo'], ['property', '$HOME'], ['property', '${USER}']])
})

test('a language that is not known, or none, is drawn plain', () => {
    assert.deepEqual(highlight('if (x) return 1', 'brainfork'), [{ text: 'if (x) return 1', kind: 'plain' }])
    assert.deepEqual(highlight('if (x) return 1'), [{ text: 'if (x) return 1', kind: 'plain' }])
    assert.deepEqual(highlight('if (x) return 1', 'text'), [{ text: 'if (x) return 1', kind: 'plain' }])
})

test('a block past the color limit draws the rest plain and keeps every character', () => {
    const code = '"a" '.repeat(colorLimit)
    const tokens = highlight(code, 'json')
    assert.equal(tokens.map(token => token.text).join(''), code)
    assert.equal(tokens.at(-1).kind, 'plain')
    assert.ok(tokens.at(-1).text.length >= code.length - colorLimit)
})

test('a fence names its language in words a person reads', () => {
    assert.equal(languageName('ts'), 'TypeScript')
    assert.equal(languageName('JSON'), 'JSON')
    assert.equal(languageName('cs'), 'C#')
    assert.equal(languageName('fortran'), 'fortran')
    assert.equal(languageName(' '), undefined)
    assert.equal(languageName(), undefined)
})
