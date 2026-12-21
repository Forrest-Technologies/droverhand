import React, { useEffect, useRef, useState } from 'react'
import { View } from 'react-native'
import { fileSharing, type Bot, type Request, type Thread } from './client'
import type { IncomingShare, ShareReview } from './fileSharing'
import type { StoredAttachment } from './attachmentBounds'
import { CrewDialog } from './CrewActions'
import { bytes } from './project'
import { useTheme } from './theme'
import { Button, Face, Icon, Input, Problem, T, s } from './ui'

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
    const dialog = !review ? null : (
        <CrewDialog title="Review share" close={close}>
            {'reading' in review ? <T>Reading shared content…</T> :
                'problem' in review ? <Problem text={review.problem} /> : (
                <Recipients key={revision} share={review} {...{ request, space, open, deliver, close }} />
            )}
        </CrewDialog>
    )
    return { dialog, delivery }
}

function Recipients({ share, request, space, open, deliver, close }: {
    share: IncomingShare
    request: Request
    space: string
    open(thread: Thread, bots: Bot[]): boolean
    deliver(value: DraftDelivery): void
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
    const [failed, fail] = useState('')
    const [attempt, retry] = useState(0)
    const opening = useRef(false)
    const [expanded, expand] = useState(false)
    useEffect(() => {
        report('')
        request<Bot[]>('bots').then(rows => {
            if (share.current()) setBots(rows.slice().sort((a, b) => a.name.localeCompare(b.name)))
        }).catch(() => report('Couldn’t load your crew. Try again.'))
    }, [attempt])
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
            deliver({
                thread: target.id,
                fail,
                add(count, commit) {
                    void share.add(target.id, count, update, files => {
                        commit(share.text, files)
                        close()
                    }).catch(error => {
                        if (share.current()) fail((error instanceof Error && error.message ||
                            'Couldn’t add the files.') + ' Share again to retry.')
                    })
                },
            })
        } catch {
            opening.current = false
            update('')
            report('Couldn’t open this chat. Choose a bot and try again.')
        }
    }
    if (failed) return <Problem text={failed} />
    if (status) return (
        <View accessibilityLiveRegion="polite" style={s.group}>
            <T kind="name">{chosen?.name}</T>
            <T>{status}</T>
        </View>
    )
    return (
        <>
            <View style={[s.panel, { backgroundColor: c.card }]}>
                {!!share.text && <T select>{expanded || share.text.length <= 240
                    ? share.text : share.text.slice(0, 240) + '…'}</T>}
                {share.text.length > 240 && (
                    <Button title={expanded ? 'Show less' : 'Read full text'} press={() => expand(!expanded)} />
                )}
                {share.files.map((file, index) => (
                    <View key={index} style={s.row}>
                        <Icon name="File" color={c.sub} />
                        <View style={s.fill}><T lines={2}>{file.name}</T></View>
                        <T kind="sub">{bytes(file.size)}</T>
                    </View>
                ))}
            </View>
            <View>
                <T kind="name">Choose a bot in {space}</T>
                <T kind="sub">
                    {share.files.length ? 'Files upload when you add them to the draft. ' : ''}
                    You can edit the main chat draft before sending.
                </T>
            </View>
            {!bots && !problem && <T>Loading your crew…</T>}
            {available?.length === 0 && <T>Create or resume a bot in Crew, then share again.</T>}
            {available && available.length > 5 && (
                <Input label="Find a bot" value={query} onChangeText={text => {
                    search(text)
                    choose(undefined)
                }} />
            )}
            {!!available?.length && !matches?.length && <T>No matching bots. Try a different name.</T>}
            {matches?.map(bot => (
                <Button key={bot.id} title={bot.name + ', ' + bot.handle} active={chosen === bot}
                    style={s.item} press={() => choose(bot)}>
                    <Face bot={bot} />
                    <View style={s.fill}>
                        <T kind="name" lines={2}>{bot.name}</T>
                        <T kind="sub" one>{bot.handle}</T>
                    </View>
                    {chosen === bot && <T kind="sub" color={c.live}>Selected</T>}
                </Button>
            ))}
            {!!problem && <Problem text={problem} retry={!bots ? () => retry(n => n + 1) : undefined} />}
            {!!matches?.length && <Button primary title="Add to draft" disabled={!chosen} press={add} />}
        </>
    )
}
