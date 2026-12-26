import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import {
    applePhoneSentence,
    botAccessText,
    botChoiceChanged,
    botChoiceConfirmation,
    botOptions,
    companionRelease,
    computerDetail,
    computerStatusText,
    connectorBotArgs,
    expiredCodeSentence,
    filterBotOptions,
    initialBotChoice,
    lastSeenText,
    nameList,
    pairingCommand,
    pairingExpired,
    pairingExpiryLabel,
    pairingMinutesLeft,
    permissionLabels,
    phonePairingText,
    removeConfirmation,
    screenText,
    toggleBotChoice,
} from '../src/computerScreen.ts'

const ids = {
    computer: '22222222-2222-4222-8222-222222222222',
    scout: '33333333-3333-4333-8333-333333333333',
    atlas: '44444444-4444-4444-8444-444444444444',
    nova: '55555555-5555-4555-8555-555555555555',
    echo: '66666666-6666-4666-8666-666666666666',
}

const now = Date.parse('2026-12-20T12:00:00Z')

function computer(extras = {}) {
    return {
        id: ids.computer,
        name: 'Study desktop',
        platform: 'linux',
        version: '1.2.0',
        folders: [{ name: 'site', path: '/home/sample/site' }],
        agents: [],
        allowRoutines: false,
        allowShared: false,
        connected: false,
        lastSeenAt: '2026-12-20T10:00:00Z',
        pairedAt: '2026-12-19T00:15:00Z',
        screen: null,
        onlyChosenBots: false,
        chosenBots: [],
        ...extras,
    }
}

test('the pairing command is built from the signed-in origin and one-time code', () => {
    assert.equal(
        pairingCommand('https://drover.example/', 'ABCD-EFGH-JKLM'),
        'drover-connector https://drover.example ABCD-EFGH-JKLM',
    )
    assert.equal(
        pairingCommand(' http://127.0.0.1:64225/// ', ' SAMP-LE12-CODE '),
        'drover-connector http://127.0.0.1:64225 SAMP-LE12-CODE',
    )
})

test('a phone gets its address and code in one copy, and the page that has its app', () => {
    assert.equal(
        phonePairingText('https://drover.example/', ' ABCD-EFGH-JKLM '),
        'https://drover.example ABCD-EFGH-JKLM',
    )
    assert.equal(phonePairingText('https://host/path', 'ABCD-EFGH-JKLM'), '')
    const read = (path) => readFileSync(new URL(path, import.meta.url), 'utf8')
    const screen = read('../src/Computers.tsx')
    assert.match(screen, /<Copy text=\{phoneText\} label="Copy address and code" \/>/)
    assert.match(screen, /openExternal\(companionRelease\)/)
    assert.ok(read('../../README.md').includes(companionRelease))
    assert.ok(read('../../src/Drover.Chromium/popup.html').includes(companionRelease))
    // The words the screen tells a person to look for are the ones on the companion's button.
    assert.match(screen, /“Paste from clipboard” fills in both/)
    assert.match(
        read('../../companion/android/app/src/main/kotlin/com/forresttechnologies/drover/companion/ui/PairingScreen.kt'),
        /"Paste from clipboard"/,
    )
})

test('adding a computer says that bots cannot control an iPhone or iPad', () => {
    assert.match(applePhoneSentence, /can’t control an iPhone or iPad/)
    assert.match(readFileSync(new URL('../src/Computers.tsx', import.meta.url), 'utf8'), /\{applePhoneSentence\}/)
})

test('copyable commands exclude shell syntax and non-origin URLs', () => {
    for (const origin of ['https://host/path', 'https://host&more', 'https://user@host', 'https://host\nwhoami']) {
        assert.equal(pairingCommand(origin, 'ABCD-EFGH-JKLM'), '')
    }
    assert.equal(pairingCommand('https://host', 'ABCD-EFGH-JKLM; echo'), '')
})

test('a pairing code expires at its time and an expired code says its sentence', () => {
    const expiresAt = '2026-12-20T12:10:00Z'
    assert.equal(pairingExpired(expiresAt, now), false)
    assert.equal(pairingExpired(expiresAt, now + 10 * 60_000), true)
    assert.equal(pairingExpired('not-a-date', now), true)
    assert.equal(pairingMinutesLeft(expiresAt, now), 10)
    assert.equal(pairingMinutesLeft(expiresAt, now + 9 * 60_000 + 1), 1)
    assert.equal(pairingMinutesLeft(expiresAt, now + 10 * 60_000), null)
    assert.equal(pairingExpiryLabel(expiresAt, now), 'Code expires in 10 minutes.')
    assert.equal(pairingExpiryLabel(expiresAt, now + 9 * 60_000 + 1), 'Code expires in 1 minute.')
    assert.equal(pairingExpiryLabel(expiresAt, now + 10 * 60_000), expiredCodeSentence)
    assert.equal(
        expiredCodeSentence,
        'That code has run out. Add the computer again for a new one.',
    )
})

test('a computer row says connected or last seen in words', () => {
    assert.equal(computerStatusText({ connected: true, lastSeenAt: null }, now), 'Connected')
    assert.equal(
        computerStatusText({ connected: false, lastSeenAt: '2026-12-20T10:00:00Z' }, now),
        'Last seen 2 hours ago',
    )
    assert.equal(
        computerStatusText({ connected: false, lastSeenAt: '2026-12-20T11:59:30Z' }, now),
        'Last seen just now',
    )
    assert.equal(
        computerStatusText({ connected: false, lastSeenAt: '2026-12-20T11:59:00Z' }, now),
        'Last seen 1 minute ago',
    )
    assert.equal(
        computerStatusText({ connected: false, lastSeenAt: '2026-12-19T11:00:00Z' }, now),
        'Last seen 1 day ago',
    )
    assert.equal(lastSeenText(null, now), 'Not seen yet')
    assert.equal(lastSeenText('bad', now), 'Last seen time unknown')
})

test('a row shows folders, agents, screen availability and shared or routine permissions', () => {
    assert.equal(computerDetail(computer()), 'Linux, version 1.2.0')
    assert.equal(computerDetail(computer({ platform: 'macos', version: null })), 'macOS')
    assert.equal(screenText(null), 'Does not offer its screen right now.')
    assert.equal(
        screenText({ width: 1920, height: 1080, platform: 'linux' }),
        'Offers its screen to bots: 1920 × 1080 on Linux.',
    )
    assert.deepEqual(
        permissionLabels(computer()).map(({ label, allowed }) => [label, allowed]),
        [
            ['Routines not allowed', false],
            ['Shared conversations not allowed', false],
        ],
    )
    assert.deepEqual(
        permissionLabels(computer({ allowRoutines: true, allowShared: true })).map(
            ({ label, allowed }) => [label, allowed],
        ),
        [
            ['Routines allowed', true],
            ['Shared conversations allowed', true],
        ],
    )
})

test('which bots may use a computer is said in words', () => {
    assert.equal(botAccessText(computer()), 'Every bot can use it.')
    assert.equal(
        botAccessText(computer({ onlyChosenBots: true })),
        'No bot can use it until you choose one.',
    )
    const chosen = (...names) => computer({ onlyChosenBots: true, chosenBots: names.map((name, i) => ({ id: `id-${i}`, name })) })
    assert.equal(botAccessText(chosen('Scout')), 'Only Scout can use it.')
    assert.equal(botAccessText(chosen('Scout', 'Atlas')), 'Only Scout and Atlas can use it.')
    assert.equal(
        botAccessText(chosen('Scout', 'Atlas', 'Nova')),
        'Only Scout, Atlas and Nova can use it.',
    )
    assert.equal(
        botAccessText(chosen('Scout', 'Atlas', 'Nova', 'Echo', 'Ivy')),
        'Only Scout, Atlas, Nova and 2 more can use it.',
    )
    assert.equal(nameList([]), '')
})

test('choosing bots toggles a list, compares the saved choice and sends the whole list', () => {
    const before = computer({
        onlyChosenBots: true,
        chosenBots: [{ id: ids.scout, name: 'Scout' }],
    })
    const initial = initialBotChoice(before)
    assert.deepEqual(initial, { onlyChosenBots: true, botIds: [ids.scout] })
    assert.equal(botChoiceChanged(before, initial), false)
    assert.equal(botChoiceChanged(before, { ...initial, botIds: [ids.scout, ids.atlas] }), true)
    assert.equal(botChoiceChanged(before, { ...initial, onlyChosenBots: false }), true)
    assert.equal(botChoiceChanged(before, { onlyChosenBots: true, botIds: [ids.scout] }), false)

    const added = toggleBotChoice(initial, ids.atlas)
    assert.deepEqual(added.botIds, [ids.scout, ids.atlas])
    const removed = toggleBotChoice(added, ids.scout)
    assert.deepEqual(removed.botIds, [ids.atlas])

    assert.deepEqual(connectorBotArgs(ids.computer, { onlyChosenBots: true, botIds: [] }), {
        connectorId: ids.computer,
        onlyChosenBots: true,
        botIds: [],
        confirmed: true,
    })
    assert.deepEqual(connectorBotArgs(ids.computer, initial), {
        connectorId: ids.computer,
        onlyChosenBots: true,
        botIds: [ids.scout],
        confirmed: true,
    })
})

test('bot options are alphabetical, keep missing chosen bots and search by name or detail', () => {
    const crew = [
        { id: ids.scout, name: 'Scout', handle: 'scout', purpose: 'Plans work' },
        { id: ids.atlas, name: 'Atlas', handle: 'atlas', purpose: '' },
    ]
    const options = botOptions(
        computer({ chosenBots: [{ id: ids.nova, name: 'Nova' }] }),
        crew,
    )
    assert.deepEqual(
        options.map(({ name, detail, missing }) => [name, detail, missing]),
        [
            ['Atlas', 'atlas', undefined],
            ['Nova', 'Not in the current bot list.', true],
            ['Scout', 'Plans work', undefined],
        ],
    )
    assert.deepEqual(filterBotOptions(options, 'PLANS').map(({ name }) => name), ['Scout'])
    assert.deepEqual(filterBotOptions(options, 'nOvA').map(({ name }) => name), ['Nova'])
    assert.deepEqual(filterBotOptions(options, '  ').length, 3)
    assert.deepEqual(filterBotOptions(options, 'nothing'), [])
})

test('destructive access changes confirm in plain words, including zero chosen bots', () => {
    const options = [
        { id: ids.scout, name: 'Scout' },
        { id: ids.atlas, name: 'Atlas' },
    ]
    assert.equal(
        botChoiceConfirmation('Study desktop', { onlyChosenBots: false, botIds: [] }, options),
        'Let every bot use Study desktop? Bots allowed by their tools can then use its folders.',
    )
    assert.equal(
        botChoiceConfirmation('Study desktop', { onlyChosenBots: true, botIds: [] }, options),
        'Save Study desktop with no chosen bots? No bot will be able to use it until you choose one.',
    )
    assert.equal(
        botChoiceConfirmation(
            'Study desktop',
            { onlyChosenBots: true, botIds: [ids.scout, ids.atlas] },
            options,
        ),
        'Only Scout and Atlas can use Study desktop. Other bots will lose access, and work already using this computer may stop.',
    )
    assert.equal(
        removeConfirmation('Study desktop'),
        'Remove Study desktop? Bots lose access to this device and its shared resources. Work waiting for it stops.',
    )
})

test('the Computers screen uses the shared handlers, origin, tokens and accessible controls', () => {
    const screen = readFileSync(new URL('../src/Computers.tsx', import.meta.url), 'utf8')
    const app = readFileSync(new URL('../src/App.tsx', import.meta.url), 'utf8')
    assert.match(app, /'Computers'/)
    assert.match(app, /tab === 'Computers' \?[\s\S]*<Computers request=\{request\} space=\{space\.name\} origin=\{address\} \/>/)
    assert.ok(app.includes('key={JSON.stringify([address, person.userId, person.account, space.id])}'))
    assert.match(screen, /request<ConnectorComputer\[\]>\('connectors'\)/)
    assert.match(screen, /request<ConnectorPairing>\('createConnectorPairing'\)/)
    assert.match(screen, /request<ConnectorComputer>\(\s*'setConnectorBots'/)
    assert.match(screen, /request\('removeConnector', \{ connectorId: computer\.id, confirmed: true \}\)/)
    assert.doesNotMatch(screen, /fetch\(/)
    assert.doesNotMatch(screen, /#[0-9a-fA-F]{3,8}\b/)
    assert.match(screen, /pairingCommand\(origin, pairing\.code\)/)
    assert.match(screen, /label="Copy the command"/)
    assert.match(screen, /setPairing\(undefined\)/)
    assert.match(screen, /setPairing\(\{ \.\.\.pairing, code: '' \}\)/)
    assert.match(screen, /title="Reload your computers"/)
    assert.match(screen, /title="Add a computer"/)
    assert.match(screen, /title=\{`Remove \$\{computer\.name\}`\}/)
    assert.match(screen, /title=\{`Confirm removing \$\{computer\.name\}`\}/)
    assert.match(screen, /title=\{`Choose the bots that can use \$\{computer\.name\}`\}/)
    assert.match(screen, /accessibilityLabel="Only chosen bots can use this computer"/)
    assert.match(screen, /title="Clear bot search"/)
    assert.match(screen, /title="Review bot access"/)
    assert.match(screen, /title=\{`Confirm bot access for \$\{choosing\.name\}`\}/)
    assert.match(screen, /Loading your computers…/)
    assert.match(screen, /No computers yet\. Pair an Android phone, computer or browser to get started\./)
    assert.match(screen, /accessibilityLiveRegion="polite"/)
})
