import assert from 'node:assert/strict'
import test from 'node:test'
import { stripMarkdown, wordsToFind } from '../src/snippet.ts'

const marks = (text, ...words) => words.map(word => ({ start: text.indexOf(word), length: word.length }))
const found = ({ text, matches }) => matches.map(({ start, length }) => text.slice(start, start + length))

test('Strips bold code and links while preserving match offsets', () => {
    const snippet = 'See **postgres** in [the guide](https://example.com) and `index`'
    const plain = stripMarkdown(snippet, marks(snippet, 'postgres', 'index'))
    assert.equal(plain.text, 'See postgres in the guide and index')
    assert.deepEqual(found(plain), ['postgres', 'index'])
})

test('the other marks go too, and code keeps the marks inside it', () => {
    const snippet = '# Plan\n~~Old~~ __new__ `a**b` [x] 3 * 4'
    const plain = stripMarkdown(snippet, marks(snippet, 'Plan', 'new', 'a**b', '3 * 4'))
    assert.equal(plain.text, 'Plan Old new a**b [x] 3 * 4')
    assert.deepEqual(found(plain), ['Plan', 'new', 'a**b', '3 * 4'])
})

test('a match around a mark or inside an address moves or goes', () => {
    const snippet = 'a **bold** word at [here](https://bold.example)'
    const plain = stripMarkdown(snippet, [{ start: 2, length: 8 }, { start: snippet.indexOf('bold.'), length: 4 }])
    assert.deepEqual(found(plain), ['bold'])
    assert.deepEqual(stripMarkdown('**', [{ start: 0, length: 2 }]), { text: '', matches: [] })
})

test('find gets the words as they stand together in the message', () => {
    const text = 'The backups of the server backup job'
    assert.equal(wordsToFind(' Server  Backup ', { text, matches: marks(text, 'server') }), 'Server  Backup')
    assert.equal(wordsToFind('backup job server', { text, matches: marks(text, 'backups', 'server', 'backup job') }), 'server backup job')
    const apart = 'one server and backup job'
    assert.equal(wordsToFind('job backup', { text: apart, matches: marks(apart, 'server', 'backup', 'job') }), 'backup job')
    assert.equal(wordsToFind('anything', { text, matches: [] }), 'anything')
})
