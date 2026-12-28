import assert from 'node:assert/strict'
import test from 'node:test'
import { colorLimit, cutAt, fenceLanguage, highlight, indentJson, languageName, layOutJson, layoutDepth, layoutGrowth } from '../src/syntax.ts'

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

test('keys are found after their word in YAML, CSS and markup', () => {
    assert.deepEqual(kinds('name: drover\nhost:\nok: yes', 'yaml'), [['property', 'name'], ['property', 'host'], ['property', 'ok'], ['keyword', 'yes']])
    assert.deepEqual(kinds('a { margin-top: 4px }', 'css'), [['property', 'margin-top'], ['number', '4px']])
    assert.deepEqual(kinds('<a href="/x">', 'html'), [['keyword', '<a'], ['property', 'href'], ['string', '"/x"']])
})

test('long words and unclosed quotes stay fast in every language', () => {
    const inputs = ['a'.repeat(colorLimit), 'a-'.repeat(colorLimit / 2), '"' + 'a'.repeat(colorLimit), "'a".repeat(colorLimit / 2),
        '/*' + ' '.repeat(colorLimit), '1.'.repeat(colorLimit / 2), '$a'.repeat(colorLimit / 2),
        '1'.repeat(colorLimit) + 'x', '${'.repeat(colorLimit / 2), '.' + '1'.repeat(colorLimit) + 'q']
    for (const language of Object.keys(samples)) for (const code of inputs) {
        const started = performance.now()
        assert.equal(highlight(code, language).map(token => token.text).join(''), code)
        assert.ok(performance.now() - started < 500, language + ' took too long')
    }
})

test('JSON is laid out with every key, string and number kept as written', () => {
    assert.equal(layOutJson('{"id":12345678901234567890,"2":"b","1":"a","p":1.50,"e":1e3,"d":1,"d":2}'),
        '{\n  "id": 12345678901234567890,\n  "2": "b",\n  "1": "a",\n  "p": 1.50,\n  "e": 1e3,\n  "d": 1,\n  "d": 2\n}')
    assert.equal(layOutJson('{"a":[],"b":{ },"s":"x, y: {z}\\" ]"}'), '{\n  "a": [],\n  "b": {},\n  "s": "x, y: {z}\\" ]"\n}')
    assert.equal(layOutJson('[1,[2,3]]'), '[\n  1,\n  [\n    2,\n    3\n  ]\n]')
    assert.equal(layOutJson('{"a":'), '{"a":')
    assert.equal(layOutJson('not json'), 'not json')
})

test('a fence names its language by the first word of its info string', () => {
    assert.equal(fenceLanguage('ts title="a.ts"'), 'ts')
    assert.equal(fenceLanguage('  '), undefined)
    assert.equal(languageName('json file'), 'JSON')
    assert.deepEqual(kinds('return 1', 'ts title="a.ts"'), [['keyword', 'return'], ['number', '1']])
})

test('a cut never splits a character in two', () => {
    assert.equal(cutAt('ab\u{1F600}', 3), 'ab')
    assert.equal(cutAt('abc', 3), 'abc')
    assert.equal(cutAt('abcd', 3), 'abc')
})

test('JSON layout handles escapes, empties, scalars and stops at deep nesting', () => {
    assert.equal(layOutJson('{"a":"x\\\\","b":"q\\"r"}'), '{\n  "a": "x\\\\",\n  "b": "q\\"r"\n}')
    assert.equal(layOutJson('[[],{}, [ ] ]'), '[\n  [],\n  {},\n  []\n]')
    assert.equal(layOutJson(' 42 '), '42')
    assert.equal(layOutJson('{"u":"\\u0041","t":true,"n":null,"x":-1.2E-3}'), '{\n  "u": "\\u0041",\n  "t": true,\n  "n": null,\n  "x": -1.2E-3\n}')
    const nested = depth => '['.repeat(depth) + '"' + 'x'.repeat(4000) + '"' + ']'.repeat(depth)
    assert.notEqual(layOutJson(nested(layoutDepth)), nested(layoutDepth))
    assert.equal(layOutJson(nested(layoutDepth + 1)), nested(layoutDepth + 1))
    const deep = '['.repeat(10_000) + '1' + ']'.repeat(10_000)
    const started = performance.now()
    assert.equal(layOutJson(deep), deep)
    assert.ok(performance.now() - started < 500)
})

test('JSON layout never grows far past the original, and text that is not JSON never hangs it', () => {
    const wide = '['.repeat(layoutDepth - 1) + '1,'.repeat(50_000) + '1' + ']'.repeat(layoutDepth - 1)
    const started = performance.now()
    assert.equal(layOutJson(wide), wide)
    assert.ok(performance.now() - started < 500)
    const normal = JSON.stringify({ rows: Array.from({ length: 200 }, (_, id) => ({ id, name: 'row ' + id })) })
    const laid = layOutJson(normal)
    assert.notEqual(laid, normal)
    assert.ok(laid.length <= normal.length * layoutGrowth + 4096)
    assert.equal(indentJson('{"a":"open'), '{"a":"open')
})
