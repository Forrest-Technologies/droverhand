// Optional provenance check against a separately downloaded Unicode data file.
const assert = require('node:assert/strict')
const { createHash } = require('node:crypto')
const { readFileSync } = require('node:fs')
const aliases = readFileSync(process.argv[2])
assert.equal(createHash('sha256').update(aliases).digest('hex'),
    '64e9a5f76f7a1e8b5a47d6a1f9a26522a251208f5276bdfa1559dac7cf2e827a')
const rows = aliases.toString().split('\n').map(line =>
    line.split('#')[0].split(';').map(field => field.trim()))
const mappings = require('unicode-match-property-value-ecmascript/data/mappings.js')
for (const [property, kind, count] of [
    ['General_Category', 'gc', 80], ['Script', 'sc', 346], ['Script_Extensions', 'sc', 346],
]) {
    const table = mappings.get(property)
    assert.equal(table.size, count)
    for (const [alias, canonical] of table) {
        assert.ok(rows.some(([type, short, long, ...others]) =>
            type === kind && long === canonical && [short, long, ...others].includes(alias)),
        property + ' ' + alias)
    }
    console.log(property, count, 'verified')
}
