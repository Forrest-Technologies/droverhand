import React, { useEffect, useRef, useState } from 'react'
import { View } from 'react-native'
import { Choices, useOptions } from './EditorChoices'
import { extensionFields } from './extensionForm'
import type { ExtensionPreview, ExtensionSummary } from './extensions'
import { sentence } from './ruleDraft'
import { RemoveService, ServiceScreen, type ServiceProps, useServiceAction } from './ServiceScreen'
import SkillImport from './SkillImport'
import { useTheme } from './theme'
import { Button, Input, Row, SettingSwitch, T, s } from './ui'

type DetailProps = Omit<ServiceProps, 'tabs'> & { back: () => void }
type SkillLinks = { openSkill?: (id: string) => void }

export default function Extensions({ request, space, manage, tabs, openSkill }: ServiceProps & SkillLinks) {
    const list = useOptions<ExtensionSummary[]>(request, 'extensions', {})
    const [item, select] = useState<ExtensionSummary>()
    const [adding, add] = useState(false)
    function back() {
        select(undefined)
        add(false)
        list.refresh()
    }
    if (item) return <Installed {...{ item, request, space, manage, back, openSkill }} />
    if (adding && manage) return <Preview {...{ request, space, manage, back }} imported={value => {
        add(false)
        select(value)
    }} />
    return (
        <ServiceScreen {...{ space, tabs }} refresh={list.refresh}>
            <T kind="chatName">Installed extensions</T>
            {list.loading ? <T>Loading extensions…</T> : list.notice}
            {list.data && <>
                {!list.data.length && <T>{manage ? 'Preview a file to see the tools, themes, rules and skills it offers.'
                    : 'Ask an owner or admin to import an extension.'}</T>}
                {manage && <Button title="Add extension" primary mark="Plus" style={s.listAction} press={() => add(true)} />}
                {list.data.map(entry => <Row key={entry.id} title={entry.name} detail={entry.packageId}
                    press={() => select(entry)} />)}
            </>}
        </ServiceScreen>
    )
}

function Preview({ request, space, back, imported }: DetailProps & { imported: (item: ExtensionSummary) => void }) {
    const [text, enter] = useState('')
    const [preview, review] = useState<ExtensionPreview>()
    const { busy, feedback, run } = useServiceAction()
    const current = useRef<AbortController | null>(null)
    useEffect(() => () => current.current?.abort(), [])
    function read(file: boolean) {
        const controller = new AbortController()
        current.current = controller
        const signal = controller.signal
        void run('Reading extension…', () => request<ExtensionPreview | null>('previewExtension',
            file ? { source: 'file', signal } : { package: text, signal }), result => {
            if (!result) return
            enter('')
            review(result)
        }, 'Couldn’t preview the extension. Choose a version 2 JSON file up to 256 KB or paste its contents.')
    }
    function install(value: ExtensionPreview) {
        void run('Importing extension…', () => request<ExtensionSummary>('importExtension',
            { reviewId: value.reviewId, confirmed: true }), imported,
            'Couldn’t confirm the import. Check the installed list before previewing again.')
            .finally(() => review(undefined))
    }
    return (
        <ServiceScreen space={space} title={preview ? 'Review extension' : 'Add extension'}
            back={busy && preview ? undefined : back}>
            {feedback}
            {preview ? <>
                {!!preview.fileName && <T kind="mono" one>{preview.fileName}</T>}
                <Contents item={preview} />
                {preview.canImport ? <>
                    <T>Import for this space? Nothing runs, connects or changes a bot’s access.</T>
                    <Button title="Confirm import" primary disabled={busy} press={() => install(preview)} />
                </> : <T>This extension is already installed. Go back to see it.</T>}
            </> : <>
                <T>Choose a JSON file up to 256 KB or paste its contents. Leave out passwords and keys.</T>
                <Button title="Choose extension file" disabled={busy} press={() => read(true)} />
                <Input label="Extension JSON" multiline value={text} onChangeText={enter} editable={!busy}
                    autoCorrect={false} autoCapitalize="none" style={[s.mono, { maxHeight: s.rail.width }]} />
                <Button title="Preview extension" primary disabled={!text.trim() || busy} press={() => read(false)} />
            </>}
        </ServiceScreen>
    )
}

function Contents({ item, connecting, addSkill }: {
    item: ExtensionPreview | ExtensionSummary
    connecting?: boolean
    addSkill?: (part: number) => void
}) {
    const c = useTheme()
    const { parts, connection } = item
    const tools = connection && ('tools' in connection ? connection.tools : connection.suggestedTools)
    const connected = connection && 'connectionId' in connection && connection.connectionId
    return <>
        <View>
            <T kind="chatName">{item.name}</T>
            <T kind="mono" one>{item.packageId}</T>
        </View>
        {!!item.description && <T>{item.description}</T>}
        {connection && <View style={[s.panel, { backgroundColor: c.panel }]}>
            <T kind="chatName" select>{connection.host}</T>
            <T kind="mono" select>{connection.url}</T>
            <T>{connection.name} uses {connection.auth === 'header' ? 'a request header'
                : connection.auth === 'oauth' ? 'sign-in' : 'no authentication'}.</T>
            {!!connection.headerName && <T kind="mono" one>{connection.headerName}</T>}
            {connection.isLocal && <T color={c.error}>This address is local or uses an insecure connection.</T>}
            {connection.dependsOnSettings && <T>The final address depends on the settings you enter.</T>}
            {!connection.available ? <T>Tool connections are turned off on this server.</T>
                : 'connectionId' in connection && !connecting && <T>{!connected ? 'Not connected'
                    : connection.status === 'ready' ? 'Connected' : connection.status === 'failed'
                        ? 'Connection failed. Review the server in Tools.' : connection.status === 'disabled'
                            ? 'Disabled' : 'Pending'}</T>}
            {!!connected && connection.auth === 'oauth' && <T>Sign in from Tools to use this server.</T>}
            {!!tools?.length && <T kind="name">Suggested tools</T>}
            {tools?.map(tool => <View key={tool.name}>
                <T kind="mono" one>{tool.name}</T>
                <T kind="sub">{tool.why}</T>
                {!!connected && 'toolId' in tool && !tool.toolId && <T>Not listed by the server</T>}
            </View>)}
        </View>}
        {!connecting && <>
            {!!parts.settings.length && <T kind="name">Connection settings</T>}
            {parts.settings.map(field => <View key={field.key}>
                <T>{field.label}</T>
                <T kind="sub">{field.type === 'secret' ? 'Secret' : field.type}</T>
                {'filledSettings' in item && field.type !== 'secret' && !!item.filledSettings[field.key] &&
                    <T kind="mono" one>{item.filledSettings[field.key]}</T>}
            </View>)}
            {!!parts.themes.length && <T kind="name">Themes</T>}
            {parts.themes.map(theme => <View key={theme.id}>
                <T>{theme.name}</T>
                <T kind="sub">{theme.intent}</T>
            </View>)}
            {!!parts.rules.length && <T kind="name">Rule templates</T>}
            {parts.rules.map((rule, index) => <View key={index}>
                <T>{rule.name}</T>
                <T kind="sub">{sentence(rule)}</T>
            </View>)}
            {!!parts.skills.length && <T kind="name">Skills</T>}
            {parts.skills.map((skill, part) => <View key={part} style={s.group}>
                <View>
                    <T>{skill.name}</T>
                    <T kind="sub">{skill.description}</T>
                </View>
                {addSkill && <Button title={'Add ' + skill.name + ' to Skills'} label="Add to Skills" mark="Plus"
                    style={s.listAction} press={() => addSkill(part)} />}
            </View>)}
        </>}
    </>
}

function Installed({ item, request, space, manage, back, openSkill }: DetailProps & SkillLinks & { item: ExtensionSummary }) {
    const [entry, set] = useState(item)
    const [editing, edit] = useState(false)
    const [adding, add] = useState<number>()
    const { busy, feedback, run } = useServiceAction()
    const server = entry.connection
    if (editing && manage) return <Connect {...{ request, space, manage }} item={entry} back={() => edit(false)}
        connected={value => { set(value); edit(false) }} />
    if (adding !== undefined && manage) return <SkillImport {...{ request, space, openSkill }}
        source={{ extension: entry.id, part: adding }} back={() => add(undefined)} backTitle="Back to the extension" />
    return (
        <ServiceScreen space={space} title="Extension details" back={busy ? undefined : back}>
            <Contents item={entry} addSkill={manage && !busy ? add : undefined} />
            {feedback}
            {manage && <>
                {server?.available && !server.connectionId && <Button title="Set up tool server" primary
                    disabled={busy} press={() => edit(true)} />}
                <RemoveService title="Remove extension" disabled={busy}
                    warning={'Remove ' + entry.name + '? Its tool connection, credentials, tools and grants will be deleted. Its themes, rule templates and skills will no longer be offered. Rules already on bots and skills already added stay.'}
                    remove={() => run('Removing extension…', () => request('removeExtension', { extension: entry.id }),
                        back, 'Couldn’t remove the extension. Reload and try again.')} />
            </>}
        </ServiceScreen>
    )
}

function Connect({ request, space, item, back, connected }: DetailProps & {
    item: ExtensionSummary
    connected: (item: ExtensionSummary) => void
}) {
    const [settings, set] = useState(() => extensionFields(item))
    const [header, enter] = useState('')
    const [local, allow] = useState(false)
    const { busy, feedback, run } = useServiceAction()
    const server = item.connection
    if (!server?.available || server.connectionId) return null
    function submit() {
        enter('')
        set(extensionFields(item, settings))
        allow(false)
        void run('Connecting server…', () => request<ExtensionSummary>('connectExtension', {
            extension: item.id, settings, acceptLocalAddress: local,
            ...(server?.asksForHeader ? { headerValue: header } : {}),
        }), connected, 'Couldn’t connect. Check the settings and any local address, then re-enter secrets.')
    }
    const variableAddress = server.dependsOnSettings || item.parts.settings.some(field => field.type !== 'secret')
    const ready = (!server.asksForHeader || header.trim()) && (!server.isLocal || local)
        && Object.values(settings).every(value => value.trim())
    return (
        <ServiceScreen space={space} title="Set up tool server" back={busy ? undefined : back}>
            <Contents item={item} connecting />
            {variableAddress && <T>Settings may change the destination. Only enter credentials in secret fields. Other values are visible to space members.</T>}
            {item.parts.settings.map(field => {
                const value = settings[field.key]
                function change(next: string) {
                    set({ ...settings, [field.key]: next })
                    allow(false)
                }
                return <View key={field.key} style={s.group}>
                    {field.type === 'choice' ? <Choices title={field.label} value={value} disabled={busy}
                        items={field.choices.map(option => ({ value: option, label: option }))} choose={change} />
                        : field.type === 'toggle' ? <View style={s.row}>
                            <View style={s.fill}><T>{field.label}</T></View>
                            <SettingSwitch accessibilityLabel={field.label} disabled={busy} value={value === 'true'}
                                onValueChange={next => change(String(next))} />
                        </View> : <>
                            <T kind="name">{field.label}{field.type === 'secret' ? ' (secret)' : ''}</T>
                            <Input label={field.label} value={value} onChangeText={change} editable={!busy}
                                secureTextEntry={field.type === 'secret'} autoComplete="off" autoCorrect={false}
                                keyboardType={field.type === 'number' ? 'decimal-pad' : 'default'} autoCapitalize="none" />
                        </>}
                    {!!field.help && <T kind="sub">{field.help}</T>}
                </View>
            })}
            {server.asksForHeader && <Input label="Secret header value" value={header} onChangeText={enter}
                secureTextEntry autoComplete="off" editable={!busy} autoCapitalize="none" autoCorrect={false} />}
            {(server.isLocal || variableAddress) && <View style={s.row}>
                <View style={s.fill}><T>Allow a local or insecure address</T></View>
                <SettingSwitch accessibilityLabel="Allow a local or insecure address" disabled={busy}
                    value={local} onValueChange={allow} />
            </View>}
            {feedback}
            <T kind="sub">This contacts the server to list tools. Grant access separately in Crew.</T>
            <Button title="Connect tool server" primary disabled={busy || !ready} press={submit} />
        </ServiceScreen>
    )
}
