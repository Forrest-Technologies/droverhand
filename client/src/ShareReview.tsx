import React, { useEffect, useRef, useState } from 'react'
import { Keyboard, View } from 'react-native'
import { fileSharing, type Bot, type Request, type Thread } from './client'
import type { IncomingShare, ShareReview } from './fileSharing'
import type { StoredAttachment } from './attachmentBounds'
import { CrewDialog } from './CrewActions'
import { Pending, Recovery } from './Feedback'
import { bytes } from './project'
import { useTheme } from './theme'
import { Button, Face, Icon, Input, T, s } from './ui'

export type DraftDelivery = {
    thread: string
    add(count: number, commit: (text: string, files: StoredAttachment[]) => void): void
    fail(message: string): void
}

export function useShareReview(request: Request, space: string, open: (thread: Thread, bots: Bot[]) => boolean) {
    const [review, setReview] = useState<ShareReview>()
    const [delivery, deliver] = useState<DraftDelivery>()
    const [revision, refresh] = useState(0)
    useEffect(() => fileSharing()?.watch(true, next => {
        deliver(undefined)
        refresh(n => n + 1)
        setReview(next)
    }), [])
    function close() {
        if (review && 'discard' in review) review.discard()
        setReview(undefined)
        deliver(undefined)
    }
    if (!review) return { dialog: null, delivery }
    const dialog = 'reading' in review ? (
        <CrewDialog title="Review share" close={close} cancelTitle="Cancel share">
            <Pending slow="Still reading from the other app. You can cancel and share again.">Reading shared content…</Pending>
        </CrewDialog>
    ) : 'problem' in review || (!review.text.trim() && !review.files.length) ? (
        <CrewDialog title="Review share" close={close}>
            <Recovery text={'problem' in review ? review.problem : 'Nothing to add. Share text or a file from the other app.'} />
        </CrewDialog>
    ) : (
        <Recipients key={revision} share={review} {...{ request, space, open, deliver, close }} />
    )
    return { dialog, delivery }
}

function Preview({ share }: { share: IncomingShare }) {
    const c = useTheme()
    const [expanded, expand] = useState(false)
    const summary = share.text.slice(0, 240).replace(/[\uD800-\uDBFF]$/, '')
    const long = summary.length < share.text.length
    return (
        <View style={[s.panel, { backgroundColor: c.card }]}>
            {!!share.text && <T select>{long && !expanded ? summary + '…' : share.text}</T>}
            {long && (
                <Button title={expanded ? 'Show less' : 'Read full text'} expanded={expanded} press={() => expand(!expanded)} />
            )}
            {share.files.map((file, index) => (
                <View key={index} style={s.row}>
                    <Icon name="File" color={c.sub} />
                    <View style={s.fill}>
                        <T select>{file.name}</T>
                        <T kind="sub">{file.size ? bytes(file.size) : 'Size unknown'}</T>
                    </View>
                </View>
            ))}
        </View>
    )
}

function Recipients({ share, request, space, open, deliver, close }: {
    share: IncomingShare
    request: Request
    space: string
    open(thread: Thread, bots: Bot[]): boolean
    deliver(value?: DraftDelivery): void
    close(): void
}) {
    const c = useTheme()
    const [bots, setBots] = useState<Bot[]>()
    const [query, search] = useState('')
    const available = bots?.filter(bot => bot.status !== 'paused')
    const matches = available?.filter(bot =>
        (bot.name + ' ' + bot.handle).toLowerCase().includes(query.trim().toLowerCase()))
    const [chosen, choose] = useState<Bot>()
    const [problem, report] = useState('')
    const [status, update] = useState('')
    const [failed, setFailed] = useState('')
    const [attempt, retry] = useState(0)
    const opening = useRef(false)
    useEffect(() => {
        report('')
        request<Bot[]>('bots').then(rows => {
            if (share.current()) setBots(rows.slice().sort((a, b) => a.name.localeCompare(b.name)))
        }).catch(() => report('Couldn’t load your crew.'))
    }, [attempt])
    function fail(message: string) {
        if (!share.current()) return
        deliver(undefined)
        share.discard()
        setFailed(message)
    }
    async function add() {
        if (!bots || !chosen || opening.current || !share.current()) return
        opening.current = true
        report('')
        update('Opening the main chat…')
        try {
            const target = await request<Thread>('open', { bot: chosen.id })
            if (!share.current()) return
            if (!target.isMain || target.botId !== chosen.id || !target.id) throw new Error()
            if (!open(target, bots)) {
                fail('Finish editing, then share again from the other app.')
                return
            }
            update('Waiting for your draft…')
            deliver({
                thread: target.id,
                fail,
                add(count, commit) {
                    void share.add(target.id, count, update, files => {
                        commit(share.text, files)
                        close()
                    }).catch(() => fail(share.files.length
                        ? 'Couldn’t add the files. Check the file limits and share again from the other app.'
                        : 'Couldn’t add the text. Check your draft and share again from the other app.'))
                },
            })
        } catch {
            opening.current = false
            update('')
            report('Couldn’t open this chat. Choose a bot and try again.')
        }
    }
    if (failed || status) return (
        <CrewDialog title="Review share" close={close} cancelTitle={failed ? undefined : 'Cancel share'}>
            <T kind="name">{chosen?.name}</T>
            {failed ? <Recovery text={failed} /> : (
                <Pending focus slow="Still waiting. You can cancel without changing your draft.">{status}</Pending>
            )}
        </CrewDialog>
    )
    const footer = !!matches?.length && (
        <View style={s.group}>
            {chosen && <T kind="name" one>Main chat with {chosen.handle}</T>}
            <T kind="sub">
                {share.files.length ? 'Files upload when you add them. ' : ''}
                This adds to your draft without sending it.
            </T>
            <Button primary title="Add to draft" disabled={!chosen} press={add} />
        </View>
    )
    return (
        <CrewDialog title="Review share" close={close} footer={footer}>
            <Preview share={share} />
            <T kind="name">Choose a bot in {space}</T>
            {!bots && !problem && <Pending>Loading your crew…</Pending>}
            {available?.length === 0 && <T>Create or resume a bot in Crew, then share again.</T>}
            {available && available.length > 5 && (
                <Input label="Find a bot" value={query} onChangeText={text => {
                    search(text)
                    choose(undefined)
                    report('')
                }} />
            )}
            {!!available?.length && !matches?.length && (
                <View accessibilityLiveRegion="polite"><T>No matching bots. Try a different name.</T></View>
            )}
            {matches?.map(bot => (
                <Button key={bot.id} title={bot.name + ', ' + bot.handle} active={chosen === bot}
                    style={s.item} press={() => {
                        Keyboard.dismiss()
                        choose(bot)
                        report('')
                    }}>
                    <Face bot={bot} />
                    <View style={s.fill}>
                        <T kind="name" lines={2}>{bot.name}</T>
                        <T kind="sub" one>{bot.handle}</T>
                    </View>
                    {chosen === bot && <T kind="sub" color={c.intent}>Selected</T>}
                </Button>
            ))}
            {!!problem && <Recovery text={problem} action={!bots ? {
                title: 'Try again', press: () => retry(n => n + 1),
            } : undefined} />}
        </CrewDialog>
    )
}
