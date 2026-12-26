import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { createRequire } from 'node:module'
import * as sharing from '../src/desktopSharing.ts'

const ts = createRequire(import.meta.url)('typescript')

/** One pass of the card with stand-ins for React and the controls, so no app and no screen is needed. */
function draw(state) {
    const sent = []
    const effects = []
    const react = {
        createElement: (type, props, ...children) => ({ type, props: { ...props }, children: children.flat(9) }),
        Fragment: 'Fragment',
        useState: (value) => [value, () => undefined],
        useRef: (value) => ({ current: value }),
        useEffect: (effect) => void effects.push(effect),
        useSyncExternalStore: (_subscribe, get) => get(),
    }
    const named = (name) => name
    const modules = {
        react: { ...react, default: react },
        'react-native': { StyleSheet: { create: (value) => value, hairlineWidth: 1 }, View: 'View', ScrollView: 'ScrollView', SafeAreaView: 'SafeAreaView' },
        './ui': { Button: 'Button', Problem: 'Problem', SettingSwitch: 'SettingSwitch', T: 'T', s: {} },
        './theme': { layout: {}, feedback: { recheck: 1000 }, useTheme: () => ({}) },
        './Feedback': { Pending: 'Pending' },
        './ScreenNavigation': { Inspector: 'Inspector' },
        './client': { failure: named },
        './desktopSharing': sharing,
    }
    const load = (path) => {
        const source = readFileSync(new URL(path, import.meta.url), 'utf8')
        const { outputText } = ts.transpileModule(source, {
            compilerOptions: { module: ts.ModuleKind.CommonJS, jsx: ts.JsxEmit.React, esModuleInterop: true, target: ts.ScriptTarget.ES2022 },
        })
        const exported = {}
        new Function('require', 'exports', outputText)((name) => {
            assert.ok(modules[name], name)
            return modules[name]
        }, exported)
        return exported
    }
    modules['./ComputerSetup'] = load('../src/ComputerSetup.tsx')
    const card = load('../src/ThisComputer.tsx')
    const desktop = {
        subscribe: () => () => undefined,
        get: () => ({ phase: 'ready', notice: '', person: null, folders: [], screen: null, setup: null, ...state }),
        open: () => sent.push('open'),
        check: () => sent.push('check'),
        allow: (permission) => sent.push(permission),
    }
    const found = []
    const walk = (node) => {
        if (!node || typeof node !== 'object') return
        if (typeof node.type === 'function') return walk(node.type(node.props))
        found.push(node)
        node.children.forEach(walk)
    }
    walk(react.createElement(card.ThisComputer, { desktop, request: undefined, origin: 'https://drover.example', changed: () => undefined }))
    const control = (type, name) => found.find((node) => node.type === type && (node.props.title ?? node.props.accessibilityLabel) === name)
    return { sent, effects, control, text: found.flatMap((node) => node.children.filter((child) => typeof child === 'string')).join('\n') }
}

const wayland = { reason: 'Your desktop uses Wayland.', fix: null }

test('the card says what stands in the way before anyone starts and keeps the screen off', () => {
    const free = draw({ block: null })
    assert.equal(free.control('SettingSwitch', 'Screen').props.disabled, false)
    assert.match(free.text, /Bots ask in the chat first/)

    const blocked = draw({ block: wayland })
    assert.equal(blocked.control('SettingSwitch', 'Screen').props.disabled, true)
    assert.equal(blocked.control('SettingSwitch', 'Screen').props.value, false)
    assert.equal(blocked.control('SettingSwitch', 'Mouse and keyboard').props.disabled, true)
    assert.match(blocked.text, /uses Wayland/)
    assert.equal(blocked.control('Button', 'Turn on accessibility'), undefined)
    // Folders still work.
    assert.equal(blocked.control('Button', 'Add a folder').props.disabled, false)

    assert.match(draw({ phase: 'unpaired', block: wayland }).text, /uses Wayland/)
})

test('a reason that the app can put right has one button for it', () => {
    for (const phase of ['ready', 'unpaired']) {
        const { control, sent } = draw({ phase, block: { reason: 'It is off.', fix: 'accessibility' } })
        control('Button', 'Turn on accessibility').props.press()
        assert.deepEqual(sent, ['accessibility'])
    }
})

test('the computer is asked again only while a reason shows', (context) => {
    context.mock.timers.enable({ apis: ['setInterval'] })
    const checks = (state) => {
        const { effects, sent } = draw(state)
        const ends = effects.map((effect) => effect())
        context.mock.timers.tick(3000)
        ends.forEach((end) => end?.())
        context.mock.timers.tick(3000)
        return sent.filter((command) => command === 'check').length
    }
    assert.equal(checks({ block: wayland }), 4)
    assert.equal(checks({ block: null }), 1)
    assert.equal(checks({ phase: 'sharing', block: wayland }), 0)
})

test('a helper from before the check shows the card as it was', () => {
    const { control, text } = draw({})
    assert.equal(control('SettingSwitch', 'Screen').props.disabled, false)
    assert.match(text, /Bots ask in the chat first/)
    assert.equal(control('Button', 'Turn on accessibility'), undefined)
})

test('a start says that the first one downloads a component', () => {
    assert.match(draw({ phase: 'starting' }).text, /downloads a component, which can take a few minutes/)
})
