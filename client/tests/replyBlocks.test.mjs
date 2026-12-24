import assert from 'node:assert/strict'
import test from 'node:test'
import { replyBlocks } from '../src/replyBlocks.ts'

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
