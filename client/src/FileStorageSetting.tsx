import React, { useEffect, useRef, useState } from 'react'
import { AccessibilityInfo, Keyboard, Platform, SafeAreaView, ScrollView, View } from 'react-native'
import { actions, ConfirmationBody, Field } from './AutomationControls'
import type { Request } from './client'
import { Choices } from './EditorChoices'
import { FocusTarget, Pending, Recovery } from './Feedback'
import {
    draftChanged, draftReady, fieldLabel, fieldProblem, isCredential, storageDraft, storageFields, storageKinds,
    storageNames, withoutCredentials, type FileStorage, type StorageDraft, type StorageKind,
} from './fileStorage'
import { StorageProblem } from './fileStorageHandlers'
import { ScreenModal, useSettings } from './ScreenNavigation'
import { useTheme } from './theme'
import { Button, Problem, Row, T, s } from './ui'
import { useEditorExit, type Guard } from './useEditorExit'
import { useLoaded } from './useLoaded'

const title = 'Storage'
const unfinished = 'Couldn’t finish this. Check your connection and try again.'
const busyWords = { test: 'Testing connection…', save: 'Testing and saving…', check: 'Reading storage…' }

type Props = { request: Request; manage: boolean; space: string }

export default function FileStorageSetting(props: Props) {
    const { panel, choose: show } = useSettings()
    if (!props.manage) {
        return null
    }
    return (
        <>
            <Row title={title} detail="Where new files are kept" press={() => show('storage')} />
            {panel === 'storage' && <Panel {...props} close={() => show()} />}
        </>
    )
}

function Panel({ request, space, close }: Props & { close: () => void }) {
    const c = useTheme()
    const loaded = useLoaded('file storage', () => request<FileStorage>('fileStorage'))
    const [reread, keep] = useState<FileStorage>()
    const [edited, edit] = useState<StorageDraft>()
    const [busy, work] = useState<'test' | 'save' | 'check'>()
    const [problem, report] = useState('')
    const [message, confirm] = useState('')
    const [asking, ask] = useState(false)
    // The last save may or may not have happened.
    const [doubt, doubted] = useState(false)
    // The server refused this person. Nothing more is sent until a read is allowed again.
    const [denied, deny] = useState(false)
    const scroll = useRef<React.ComponentRef<typeof ScrollView>>(null)
    // Only the newest operation of an open panel may change what is on the screen.
    const latest = useRef(0)
    const pending = useRef(false)
    const guard: Guard = useRef(null)
    const saved = reread ?? loaded.value
    const draft = edited ?? storageDraft(saved)
    const dirty = !!saved && !!edited && draftChanged(edited, saved)
    const { leave, discard } = useEditorExit(guard, dirty, !!busy, close, () => ask(true))
    useEffect(() => () => {
        latest.current += 1
    }, [])
    // The outcome and its actions end the page. Bring them into view once they are laid out.
    useEffect(() => {
        const words = message || problem
        if (!words) {
            return
        }
        if (message && Platform.OS === 'ios') {
            AccessibilityInfo.announceForAccessibility(message)
        }
        const frame = requestAnimationFrame(() => scroll.current?.scrollToEnd({ animated: false }))
        return () => cancelAnimationFrame(frame)
    }, [message, problem])

    function back() {
        if (asking) {
            ask(false)
        } else {
            leave()
        }
    }
    function change(next: StorageDraft | undefined) {
        if (pending.current) {
            return
        }
        edit(next)
        if (!denied) {
            report('')
        }
        confirm('')
    }
    async function run(action: 'test' | 'save' | 'check', send: (current: () => boolean) => Promise<void>) {
        if (pending.current || (action !== 'check' && (denied || !draftReady(draft)))) {
            return
        }
        pending.current = true
        const mine = ++latest.current
        Keyboard.dismiss()
        work(action)
        report('')
        confirm('')
        try {
            await send(() => latest.current === mine)
        } finally {
            if (latest.current === mine) {
                pending.current = false
                work(undefined)
            }
        }
    }
    function refused(error: unknown) {
        if (error instanceof StorageProblem && error.status === 403) {
            deny(true)
            edit(withoutCredentials(draft))
        }
        report(wordsFor(error))
    }
    function check() {
        void run('check', async current => {
            try {
                const read = await request<FileStorage>('fileStorage')
                if (!current()) {
                    return
                }
                keep(read)
                doubted(false)
                deny(false)
                confirm(doubt
                    ? 'Storage read again. This can’t show whether new credentials were saved.'
                    : 'Storage read again.')
            } catch (error) {
                if (current()) {
                    refused(error)
                }
            }
        })
    }
    function test() {
        void run('test', async current => {
            try {
                await request('testFileStorage', { storage: draft })
                if (!current()) {
                    return
                }
                edit(withoutCredentials(draft))
                confirm(draft.kind === 'local'
                    ? 'This server’s storage works.'
                    : 'Connection works. Enter the credentials again to save. Saving tests them once more.')
            } catch (error) {
                if (current()) {
                    refused(error)
                }
            }
        })
    }
    function save() {
        void run('save', async current => {
            let written: FileStorage | undefined
            let failure: unknown
            try {
                written = await request<FileStorage>('saveFileStorage', { storage: draft })
            } catch (error) {
                failure = error
            }
            if (!current()) {
                return
            }
            if (written) {
                keep(written)
                edit(undefined)
                doubted(false)
            } else if (failure instanceof StorageProblem && failure.status === 403) {
                refused(failure)
                return
            } else if (!(failure instanceof StorageProblem) || failure.unconfirmed) {
                doubted(true)
            }
            // Read again after every attempt: a lost answer does not say whether the server kept the change.
            let read: FileStorage | undefined
            try {
                read = await request<FileStorage>('fileStorage')
            } catch (error) {
                if (current() && error instanceof StorageProblem && error.status === 403) {
                    refused(error)
                    return
                }
            }
            if (!current()) {
                return
            }
            if (read) {
                keep(read)
            }
            if (written) {
                confirm(read ? 'Storage saved.' : 'Storage saved, but it couldn’t be read back. Close and reopen to check.')
            } else {
                report(wordsFor(failure))
            }
        })
    }

    const unchanged = draft.kind === 'local' && saved?.kind === 'local'
    function content() {
        if (!saved) {
            if (loaded.waiting) {
                return <Pending>Loading storage…</Pending>
            }
            return <Recovery text={wordsFor(loaded.problem)} action={{ title: 'Try again', press: loaded.retry }} />
        }
        return (
            <>
                <T>Changes apply to new uploads. Existing files keep their current location and sharing.</T>
                <T kind="sub">Keep previous storage available while it holds files.</T>
                <Current storage={saved} doubt={doubt} />
                <Choices title="Keep new files in" value={draft.kind} disabled={!!busy}
                    items={storageKinds.map(kind => ({ value: kind, label: storageNames[kind] }))}
                    choose={kind => {
                        if (kind !== draft.kind) {
                            change(storageDraft(saved, kind as StorageKind))
                        }
                    }} />
                {storageFields[draft.kind].map(field => {
                    const secret = isCredential(field)
                    const wrong = fieldProblem(draft.kind, field, draft[field])
                    return (
                        <View key={draft.kind + field} style={s.group}>
                            <Field label={fieldLabel(draft.kind, field)} value={draft[field]}
                                editable={!busy && !(denied && secret)}
                                secureTextEntry={secret} autoComplete="off" importantForAutofill="no"
                                autoCapitalize="none" autoCorrect={false} spellCheck={false}
                                keyboardType={field === 'endpoint' ? 'url' : 'default'}
                                onChangeText={value => change({ ...draft, [field]: value })} />
                            {!!wrong && <Problem text={wrong} />}
                        </View>
                    )
                })}
                {draft.kind !== 'local' && draft.kind === saved.kind && (
                    <T kind="sub">To replace credentials for the same address, enter the new ones and save.</T>
                )}
                <View accessibilityLiveRegion="polite">
                    {busy && <Pending focus>{busyWords[busy]}</Pending>}
                    {!!message && (
                        <FocusTarget key={message} label={message}>
                            <T color={c.success}>{message}</T>
                        </FocusTarget>
                    )}
                    {!!problem && <Recovery text={problem} />}
                </View>
                <View style={actions}>
                    {(doubt || denied) && <Button title="Check again" disabled={!!busy} press={check} />}
                    {dirty && <Button title="Reset changes" disabled={!!busy} press={() => change(undefined)} />}
                    <Button title="Test connection" disabled={!!busy || denied || !draftReady(draft)} press={test} />
                    <Button title="Save" primary disabled={!!busy || denied || unchanged || !draftReady(draft)}
                        press={save} />
                </View>
            </>
        )
    }

    return (
        <ScreenModal visible accessibilityLabel={title} supportedOrientations={['portrait', 'landscape']}
            onRequestClose={back}>
            <SafeAreaView style={[s.fill, { backgroundColor: c.base }]}>
                {asking ? (
                    <ConfirmationBody title="Discard this draft?" summary="Your storage changes haven’t been saved."
                        action="Discard draft" danger busy={false} cancel={() => ask(false)} confirm={discard} />
                ) : (
                    <>
                        <View style={[s.bar, { borderColor: c.line }]}>
                            <Button title="Close storage" icon="×" disabled={!!busy} press={back} />
                            <View style={s.fill}>
                                <T kind="name">{title}</T>
                                <T one kind="sub">{space}</T>
                            </View>
                        </View>
                        <ScrollView ref={scroll} contentContainerStyle={[s.page, c.settings?.page]}
                            automaticallyAdjustKeyboardInsets keyboardShouldPersistTaps="handled">
                            {content()}
                        </ScrollView>
                    </>
                )}
            </SafeAreaView>
        </ScreenModal>
    )
}

function Current({ storage, doubt }: { storage: FileStorage; doubt: boolean }) {
    const c = useTheme()
    return (
        <View testID="CurrentStorage" style={[s.panel, { backgroundColor: c.panel }]}>
            <T kind="sub">{doubt ? 'Last read storage, unconfirmed' : 'Current storage'}</T>
            <T kind="name">{storageNames[storage.kind]}</T>
            {storageFields[storage.kind].map(field => field !== 'accessKey' && field !== 'secret' && (
                <View key={field}>
                    <T kind="sub">{fieldLabel(storage.kind, field)}</T>
                    <T kind="mono" select>{storage[field]}</T>
                </View>
            ))}
            {doubt && <T color={c.warning}>Your last save may not show here, including new credentials.</T>}
        </View>
    )
}

function wordsFor(error: unknown): string {
    return error instanceof StorageProblem ? error.message : unfinished
}
