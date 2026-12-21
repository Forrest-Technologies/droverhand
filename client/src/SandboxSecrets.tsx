import React, { useEffect, useState } from 'react'
import { AppState, View } from 'react-native'
import type { Bot, Project, Request } from './client'
import { parseHosts } from './botSandbox'
import { CrewDialog } from './CrewActions'
import { Choices, useOptions } from './EditorChoices'
import type { SecretMetadata, SecretEvent, VaultRecord } from './sandboxManagementHandlers'
import { MaskedEntry } from './ScreenTarget'
import { useServiceAction } from './ServiceScreen'
import { useTheme } from './theme'
import { Button, Input, SettingSwitch, T, s } from './ui'

type Props = { request: Request; bot: Bot; bots: Bot[]; close: () => void }
const actions = {
    create: 'createSandboxSecret',
    rotate: 'rotateSandboxSecret',
    scope: 'changeSandboxScope',
    binding: 'changeSandboxBinding',
    description: 'describeSandboxSecret',
    remove: 'deleteSandboxSecret',
}
const labels = {
    create: 'Add secret', rotate: 'Replace value', scope: 'Change access', binding: 'Change delivery',
    description: 'Edit description', remove: 'Delete secret',
}
type Task = keyof typeof actions

function audience(item: SecretMetadata) {
    if (item.scope === 'space') return 'Every bot in this space'
    if (item.scope === 'project') return 'Project — ' + item.projectName
    return item.bots.map(bot => bot.name).join(', ')
}

export function SandboxSecrets({ request, bot, bots, close }: Props) {
    const c = useTheme()
    const list = useOptions<SecretMetadata[]>(request, 'sandboxSecrets', {})
    const [selected, select] = useState<SecretMetadata>()
    const [task, edit] = useState<Task>()
    const [vault, inspect] = useState(false)
    const [notice, say] = useState('')
    const { run, busy, feedback, report } = useServiceAction()
    function reset(message = '') {
        select(undefined)
        edit(undefined)
        inspect(false)
        say(message)
        report('')
        list.refresh()
    }
    function submit(args: Record<string, unknown>) {
        if (!task) return
        void run(task === 'remove' ? 'Deleting secret…' : 'Saving secret…',
            () => request(actions[task], { secret: selected?.id, ...args }),
            () => reset(task === 'remove' ? 'Secret deleted.' : 'Secret saved.'),
            'Couldn’t confirm the change. Check the saved list and history before trying again.')
    }
    const title = task ? labels[task] : vault ? 'Sandbox vault records' : selected ? 'Secret settings' : 'Sandbox secrets'
    return (
        <CrewDialog title={title} close={close} locked={busy} key={title}>
            {(selected || task || vault) && <Button title="Back to secrets" disabled={busy} press={() => reset()} />}
            {selected && <>
                <T kind="mono" select>{selected.name}</T>
                {task !== 'scope' && <T>{audience(selected)}</T>}
            </>}
            {feedback}
            {task ? (
                <SecretForm {...{ request, bots, bot, task, selected, busy, submit }} />
            ) : selected ? (
                <>
                    {!!selected.description && <T>{selected.description}</T>}
                    {selected.mode === 'raw' ? <T>Raw value in sandbox</T> : <>
                        <T>Brokered over HTTPS</T>
                        <T kind="mono" select>{selected.hosts.join('\n')}</T>
                        {selected.allowInBody && <T>Allowed in request bodies</T>}
                        {selected.allowInQuery && <T>Allowed in query strings</T>}
                    </>}
                    <T kind="sub">Created {new Date(selected.createdAt).toLocaleString()}</T>
                    {selected.rotatedAt && <T kind="sub">Last replaced {new Date(selected.rotatedAt).toLocaleString()}</T>}
                    {selected.lastUsedAt && <T kind="sub">Last used {new Date(selected.lastUsedAt).toLocaleString()}</T>}
                    <View style={[s.row, { flexWrap: 'wrap' }]}>
                        {(['rotate', 'scope', 'binding', 'description', 'remove'] as const).map(action => (
                            <Button key={action} title={labels[action]} press={() => edit(action)}>
                                <T kind="name" color={action === 'remove' ? c.error : c.ink}>{labels[action]}</T>
                            </Button>
                        ))}
                    </View>
                    <History request={request} secret={selected.id} />
                </>
            ) : vault ? <Vault request={request} /> : <>
                {!!notice && <View accessibilityLiveRegion="polite"><T>{notice}</T></View>}
                {list.notice}
                {list.data && <>
                    <Button title="Add secret" primary press={() => edit('create')} />
                    {!list.data.length && <T>No sandbox secrets in this space.</T>}
                    {list.data.map(item => (
                        <Button key={item.id} title={item.name + ', ' + audience(item)} style={s.item} press={() => select(item)}>
                            <View style={s.fill}>
                                <T one kind="mono">{item.name}</T>
                                <T kind="sub" one>{audience(item)}</T>
                            </View>
                            <T kind="sub">{item.mode === 'raw' ? 'Raw' : 'Brokered'}</T>
                        </Button>
                    ))}
                    <Button title="Check vault records" press={() => inspect(true)} />
                </>}
            </>}
        </CrewDialog>
    )
}

function History({ request, secret }: { request: Request; secret: string }) {
    const list = useOptions<SecretEvent[]>(request, 'sandboxSecretHistory', { secret })
    return <>
        <T kind="name">Change history</T>
        {list.notice}
        {!list.data?.length && list.data && <T>No changes recorded.</T>}
        {list.data?.map((entry, index) => (
            <View key={index}>
                <T>{entry.actorName ?? 'Unknown actor'} — {entry.action.replace(/^sandbox_secret\./, '').replaceAll('_', ' ')}</T>
                <T kind="sub">{new Date(entry.at).toLocaleString()}</T>
            </View>
        ))}
    </>
}

function Vault({ request }: { request: Request }) {
    const list = useOptions<VaultRecord[]>(request, 'sandboxVaultRecords', {})
    return <>
        <T>These vault records show storage and use. The server does not link them to secret names.</T>
        {list.notice}
        {list.data?.length === 0 && <T>No sandbox records.</T>}
        {list.data?.map((item, index) => (
            <View key={index}>
                <T>{item.hasValue ? 'Stored' : 'No value'} — {item.isPrivate ? 'Private' : 'Space'}</T>
                <T kind="sub">Created {new Date(item.createdAt).toLocaleString()}</T>
                {item.lastUsedAt && <T kind="sub">Last used {new Date(item.lastUsedAt).toLocaleString()}</T>}
            </View>
        ))}
    </>
}

function Toggle({ label, value, change }: { label: string; value: boolean; change: (value: boolean) => void }) {
    return <View style={s.row}>
        <View style={s.fill}><T>{label}</T></View>
        <SettingSwitch accessibilityLabel={label} value={value} onValueChange={change} />
    </View>
}

function SecretForm({ request, bots, bot, task, selected, busy, submit }: Omit<Props, 'close'> & {
    task: Task
    busy: boolean
    selected?: SecretMetadata
    submit: (args: Record<string, unknown>) => void
}) {
    const c = useTheme()
    const [name, rename] = useState('')
    const [description, describe] = useState(selected?.description ?? '')
    const [scope, choose] = useState(selected?.scope ?? 'bots')
    const [botIds, assign] = useState(selected?.bots.map(item => item.id) ?? [bot.id])
    const [projectId, pick] = useState(selected?.projectId ?? '')
    const [mode, bind] = useState<string>(selected?.mode ?? 'brokered')
    const [hosts, enter] = useState(selected?.hosts.join('\n') ?? '')
    const [allowInQuery, query] = useState(selected?.allowInQuery ?? false)
    const [allowInBody, body] = useState(selected?.allowInBody ?? false)
    const [confirmed, confirm] = useState(false)
    const [entry, clear] = useState(0)
    useEffect(() => {
        const listener = AppState.addEventListener('change', state => {
            if (state !== 'active') clear(n => n + 1)
        })
        return () => listener.remove()
    }, [])
    const access = task === 'scope' || task === 'create'
    const delivery = task === 'binding' || task === 'create'
    const projects = useOptions<Project[]>(request, 'projects', access && scope === 'project' ? {} : null)
    const raw = mode === 'raw'
    const names = parseHosts(hosts)
    const problem =
        task === 'create' && !/^[A-Z_][A-Z0-9_]{0,63}$/.test(name.trim()) ? 'Use up to 64 capital letters, digits or underscores. Start with a letter or underscore.'
        : access && scope === 'bots' && (!botIds.length || botIds.length > 200) ? 'Choose 1 to 200 bots.'
        : access && scope === 'project' && !projects.data?.some(item => item.id === projectId) ? 'Choose a project.'
        : delivery && !raw && (!names.length || names.length > 20 || names.some(host => !host.includes('.') || /[:/]/.test(host)))
            ? 'Enter 1 to 20 public host names without paths or ports.'
        : (access || delivery) && raw && !confirmed ? 'Confirm raw access to continue.'
        : ''
    function save(value?: string) {
        if (problem) return
        submit({
            name: name.trim(), description, scope, botIds, projectId, mode, hosts: names,
            allowInQuery, allowInBody, confirmRawMode: confirmed, value,
        })
    }
    if (busy) return null
    if (task === 'remove') return <>
        <T>This permanently deletes the saved value for everyone above. Revoke it at its source if it may have been copied.</T>
        <Button title="Confirm deletion" press={() => save()}><T kind="name" color={c.error}>Confirm deletion</T></Button>
    </>
    return (
        <>
            {task === 'create' && <>
                <T kind="name">Environment variable</T>
                <Input label="Variable name" value={name} autoCorrect={false} autoCapitalize="characters" onChangeText={rename} />
            </>}
            {(task === 'description' || task === 'create') && <>
                <T kind="name">Description</T>
                <T kind="sub">Visible to space members. Leave out private information.</T>
                <Input label="Description" maxLength={200} value={description} onChangeText={describe} />
            </>}
            {access && <>
                <Choices title="Who can use it" items={[
                    { value: 'bots', label: 'Chosen bots' },
                    { value: 'space', label: 'Every bot' },
                    ...(!raw ? [{ value: 'project', label: 'One project' }] : []),
                ]} value={scope} choose={next => { choose(next); confirm(false) }} disabled={false} />
                {scope === 'bots' && <Choices title="Bots" value={botIds} disabled={false}
                    items={bots.map(item => ({ value: item.id, label: item.name, detail: '@' + item.handle }))}
                    choose={id => {
                        confirm(false)
                        assign(botIds.includes(id) ? botIds.filter(value => id !== value) : [...botIds, id])
                    }} />}
                {scope === 'project' && <>
                    {projects.notice}
                    {projects.data?.length === 0 && <T>Create a project first.</T>}
                    {!!projects.data?.length && <Choices title="Project" value={projectId} choose={pick}
                        items={projects.data.map(item => ({ value: item.id, label: item.name }))} disabled={false} />}
                </>}
            </>}
            {delivery && <>
                {scope === 'project' ? <T>Project secrets require brokered delivery.</T> : (
                    <Choices title="Delivery" items={[
                        { value: 'brokered', label: 'Brokered' }, { value: 'raw', label: 'Raw value' },
                    ]} value={mode} choose={next => { bind(next); confirm(false) }} disabled={false} />
                )}
                {!raw && <>
                    <T>Send over HTTPS to these hosts only. A wildcard such as *.example.com includes subdomains.</T>
                    <Input label="Allowed hosts" value={hosts} multiline autoCorrect={false} autoCapitalize="none" onChangeText={enter} />
                    <Toggle label="Allow in request bodies" value={allowInBody} change={body} />
                    <Toggle label="Allow in query strings" value={allowInQuery} change={query} />
                    {allowInQuery && <T>Query strings can appear in logs.</T>}
                </>}
            </>}
            {raw && (access || delivery) && <>
                <T>Programs in the sandbox can read the real value and send it anywhere the network allows.</T>
                <Toggle label="Allow raw access" value={confirmed} change={confirm} />
            </>}
            {problem ? <T kind="sub">{problem}</T> : task === 'rotate' || task === 'create' ? <>
                <T kind="name">Secret value</T>
                <T kind="sub">Write only. You won’t see this value again.</T>
                <MaskedEntry key={entry} label="Secret value" title={task === 'create' ? 'Save secret' : labels.rotate}
                    primary send={save} />
            </> : <Button primary title="Save changes" press={() => save()} />}
        </>
    )
}
