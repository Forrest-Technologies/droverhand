import assert from 'node:assert/strict'
import test from 'node:test'
import { groupParagraphs, replyBlocks, streamingReplyBlocks } from '../src/replyBlocks.ts'

const content = block => block.spans.map(span => span.text).join('')

test('reply headings, nested emphasis, lists and quotations become native blocks', () => {
    const blocks = replyBlocks([
        '## Where we left off',
        '### Week 2',
        '**Week 2 of *The World Was Waiting***',
        '*December 3*',
        '- **Eden:** First\n- **Sinai:** Second',
        '> What did we learn?',
    ].join('\n\n'))
    assert.deepEqual(blocks.map(content), [
        'Where we left off', 'Week 2', 'Week 2 of The World Was Waiting',
        'December 3', 'Eden: First', 'Sinai: Second', 'What did we learn?',
    ])
    assert.equal(blocks[0].kind, 'h2')
    assert.equal(blocks[1].kind, 'h3')
    assert.ok(blocks[2].spans[1].style.strong && blocks[2].spans[1].style.emphasis)
    assert.ok(blocks[3].spans[0].style.emphasis)
    assert.ok(blocks[4].spans[0].style.strong)
    assert.equal(blocks[5].marker, '•')
    assert.ok(blocks[6].quoted)
})

test('unfinished streaming syntax stays readable and updates as delimiters arrive', () => {
    assert.equal(content(replyBlocks('**ready')[0]), '**ready')
    assert.ok(replyBlocks('**ready**')[0].spans[0].style.strong)
    const code = '```ts\n**literal**'
    const [open] = replyBlocks(code)
    assert.equal(open.kind, 'pre')
    assert.equal(open.language, 'ts')
    assert.equal(content(open), '**literal**')
    assert.deepEqual(replyBlocks(code + '\n```'), [open])
    assert.deepEqual(replyBlocks(''), [])
})

test('tables, nested list items, escapes and inline code keep their meaning', () => {
    const [table, item, child] = replyBlocks(
        '| Day | Route |\n| --- | --- |\n| Monday | **Open** |\n\n3. `*code*`\n   - \\*literal\\*',
    )
    assert.ok(table.rows[1][1][0].style.strong)
    assert.equal(item.marker, '3.')
    assert.ok(item.spans[0].style.machine)
    assert.equal(content(child), '*literal*')
    assert.equal(child.depth, 2)
})

test('HTML stays literal regardless of tag case', () => {
    for (const source of ['<script>alert(1)</script>', '<SCRIPT>alert(1)</SCRIPT>']) {
        const [html] = replyBlocks(source)
        assert.equal(content(html), source)
    }
})

test('a link to a knowledge page names the page, and no other link does', () => {
    const links = source => replyBlocks(source)[0].spans.map(span => [span.text, span.page])
    assert.deepEqual(links('See [the **plan**](work/plan.md#dates).'),
        [['See ', undefined], ['the ', 'work/plan.md#dates'], ['plan', 'work/plan.md#dates'], ['.', undefined]])
    const page = '/knowledge/11111111-1111-4111-8111-111111111111/22222222-2222-4222-8222-222222222222'
    assert.deepEqual(links(`[Plan](${page})`), [['Plan', page]])
    for (const target of ['https://example.com/a.md', '//example.com/knowledge/a.md', '/settings', 'javascript:a.md', 'data:a.md', 'plan.txt'])
        assert.ok(links(`[Plan](${target})`).every(([, found]) => found === undefined), target)
})

test('remote images and unsafe link targets render only their labels', () => {
    const [paragraph] = replyBlocks('![map](https://example.test/image) [note](javascript:alert(1))')
    assert.equal(content(paragraph), 'map note')
})

test('incremental streaming markdown matches full parse across paragraphs, fences, lists and tables', () => {
    const full = [
        '## Detailed walkthrough',
        'First paragraph with enough prose to cross the incremental split threshold cleanly. '.repeat(4),
        '```ts\nfunction check() {\n\n  return 42\n}\n```',
        'Second paragraph with **strong** and `inline code` after the fenced block. '.repeat(3),
        '- First item\n- Second item',
        '| Col A | Col B |\n| --- | --- |\n| 1 | 2 |',
        'Closing summary paragraph at the end of the reply.',
    ].join('\n\n')
    const cache = { prefix: '', prefixBlocks: [] }
    for (let end = 20; end <= full.length; end += 37) {
        const slice = full.slice(0, end)
        assert.deepEqual(streamingReplyBlocks(slice, cache), replyBlocks(slice))
    }
    assert.deepEqual(streamingReplyBlocks(full, cache), replyBlocks(full))
    assert.ok(cache.prefix.length > 0)
})

test('a JSON block is laid out one value per line, and anything else stays as written', () => {
    const [json] = replyBlocks('```json\n{"name":"invoice","lines":[1,2]}\n```')
    assert.equal(content(json), '{\n  "name": "invoice",\n  "lines": [\n    1,\n    2\n  ]\n}')
    const [broken] = replyBlocks('```json\n{"name":\n```')
    assert.equal(content(broken), '{"name":')
    const [script] = replyBlocks('```js\nconst a={b:1}\n```')
    assert.equal(content(script), 'const a={b:1}')
    const [big] = replyBlocks('```json title="ids"\n{"id":12345678901234567890}\n```')
    assert.equal(content(big), '{\n  "id": 12345678901234567890\n}')
    assert.equal(big.language, 'json title="ids"')
    const [streaming] = replyBlocks('```json\n{"a":1}\n')
    assert.equal(content(streaming), '{"a":1}')
    const laid = '{\n  "a": 1\n}'
    for (const fenced of ['~~~json\n{"a":1}\n~~~', '```json\n{"a":1}\n`````', '```json\n{"a":1}\n   ```', '```json\n{"a":1}\n```  ',
        '```json\r\n{"a":1}\r\n```'])
        assert.equal(content(replyBlocks(fenced)[0]), laid, JSON.stringify(fenced))
})

test('Apple selection spans consecutive paragraphs and preserves the original Find indices', () => {
    const blocks = replyBlocks('## Trail\n\nThe **north** trail.\n\nThe *south* loop.\n\nLast stop.\n\n---\n\nNext.\n\nEnd.')
    const groups = groupParagraphs(blocks)
    assert.deepEqual(groups.map(({ index, paragraphs }) => [index, paragraphs.length]), [[0, 1], [1, 3], [4, 1], [5, 2]])
    assert.deepEqual(groups.flatMap(group => group.paragraphs), blocks)
    assert.equal(groups[1].paragraphs.map(content).join('\n\n'), 'The north trail.\n\nThe south loop.\n\nLast stop.')
    assert.ok(groups[1].paragraphs[0].spans[1].style.strong)
    assert.ok(groups[1].paragraphs[1].spans[1].style.emphasis)
})

test('native selection stops at links, list items, quotes, code, and table controls', () => {
    for (const middle of ['[Trail](trail.md)', '- item', '> quote', '```js\nconst open = true\n```', '| Trail |\n| --- |\n| South |']) {
        const blocks = replyBlocks('Before.\n\n' + middle + '\n\nAfter.')
        assert.deepEqual(groupParagraphs(blocks).map(group => group.index), [0, 1, 2], middle)
    }
    assert.deepEqual(groupParagraphs([]), [])
})
