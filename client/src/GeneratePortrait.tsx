import React, { useEffect, useRef, useState } from 'react'
import { Image, View } from 'react-native'
import { sizeWords } from './attachmentBounds'
import {
    canGenerateBotPictures, defaultPictureModel, defaultPictureOptionCount, effectivePictureOptionLimit,
    maxPictureDescriptionLength, perOptionByteLimit, type BotPictureOffer, type GeneratedBotPictureBatch,
} from './botPictureOptions'
import { failure, type Request } from './client'
import { CrewDialog } from './CrewActions'
import { Choices } from './EditorChoices'
import { useTheme } from './theme'
import { Button, Input, Problem, SettingSwitch, T, s } from './ui'

type Props = {
    bot: string
    request: Request
    connections: () => void
    close: () => void
    stage: (uri: string) => void
}

export default function GeneratePortrait({ bot, request, connections, close, stage }: Props) {
    const c = useTheme()
    const [offer, setOffer] = useState<BotPictureOffer>()
    const [attempt, retry] = useState(0)
    const [description, describe] = useState('')
    const [count, setCount] = useState(0)
    const [index, select] = useState(0)
    const [transparent, toggle] = useState(false)
    const [batch, show] = useState<GeneratedBotPictureBatch>()
    const [error, report] = useState('')
    const [pending, wait] = useState<'generating' | 'choosing'>()
    const active = useRef<AbortController | null>(null)

    useEffect(() => {
        const controller = new AbortController()
        active.current = controller
        const signal = controller.signal
        report('')
        request<BotPictureOffer>('botPictureOptions', { bot, signal }).then(
            result => {
                if (signal.aborted) return
                setOffer(result)
                setCount(defaultPictureOptionCount(result))
                const model = defaultPictureModel(result)
                if (model) select(result.imageModels.indexOf(model))
            },
            error => { if (!signal.aborted) report(failure(error)) },
        )
        return () => controller.abort()
    }, [bot, request, attempt])

    const selected = offer?.imageModels[index]
    const limit = effectivePictureOptionLimit(offer)
    async function generate() {
        const signal = active.current?.signal
        if (!selected || pending || !signal || signal.aborted) return
        report('')
        wait('generating')
        try {
            const result = await request<GeneratedBotPictureBatch>('generateBotPictures', {
                bot, signal, description, count, connectionId: selected.connectionId, model: selected.model,
                transparentBackground: transparent,
            })
            if (!signal.aborted && result.botId === bot) show(result)
        } catch (error) {
            if (!signal.aborted) report(failure(error))
        } finally {
            if (!signal.aborted) wait(undefined)
        }
    }
    async function choose(optionId: string) {
        const signal = active.current?.signal
        if (pending || !signal || signal.aborted) return
        wait('choosing')
        try {
            const result = await request<{ uri: string }>('chooseGeneratedPortrait', { bot, optionId })
            if (!signal.aborted) stage(result.uri)
        } catch (error) {
            if (!signal.aborted) {
                report(failure(error))
                wait(undefined)
            }
        }
    }
    function cancel() {
        active.current?.abort()
        close()
    }
    function content() {
        if (!offer) return error
            ? <Problem text={error} retry={() => retry(attempt + 1)} />
            : <T>Checking image models…</T>
        if (!offer.generationAllowed || !limit) return <T>Picture generation is turned off here. Choose a picture from your device instead.</T>
        if (!canGenerateBotPictures(offer)) return (
            <>
                <T>Connect an image model to generate pictures for this bot.</T>
                <Button title="Open connections" press={() => {
                    cancel()
                    connections()
                }} />
            </>
        )
        if (pending === 'generating') return (
            <>
                <T kind="name">Generating pictures…</T>
                <T kind="sub">Close to stop waiting. The provider may still charge for this request.</T>
            </>
        )
        if (batch) return (
            <>
                <T>Choose a picture to preview. Save the bot to share it with the space.</T>
                <View style={[s.row, { flexWrap: 'wrap', justifyContent: 'space-between', alignItems: 'flex-start' }]}>
                    {batch.options.map((option, position) => (
                        <PortraitOption key={option.id} uri={option.uri} note={option.note} number={position + 1}
                            disabled={!!pending} choose={() => choose(option.id)} />
                    ))}
                </View>
                {!!error && <Problem text={error} />}
                <Button title="Edit description" disabled={!!pending} press={() => {
                    report('')
                    show(undefined)
                }} />
            </>
        )
        return (
            <>
                <View style={s.group}>
                    <T kind="name">Describe the picture</T>
                    <Input label="Picture description" placeholder="" multiline value={description} onChangeText={describe}
                        maxLength={maxPictureDescriptionLength} style={{ minHeight: s.button.minHeight * 2 }} />
                    <T kind="sub">{description.length} of {maxPictureDescriptionLength} characters</T>
                </View>
                <Choices title="Image model" items={offer.imageModels.map((model, i) => ({
                    value: String(i), label: model.displayName, detail: model.connectionName,
                }))} value={String(index)} choose={value => select(Number(value))} disabled={false} />
                <View style={s.row}>
                    <View style={s.fill}>
                        <T kind="name">Pictures</T>
                        <T kind="sub">Up to {limit}, {sizeWords(perOptionByteLimit(offer))} each</T>
                    </View>
                    {limit > 1 && <Button title="Fewer pictures" disabled={count <= 1} press={() => setCount(count - 1)}><T>−</T></Button>}
                    <T kind="name">{count}</T>
                    {limit > 1 && <Button title="More pictures" icon="+" disabled={count >= limit} press={() => setCount(count + 1)} />}
                </View>
                <View style={s.row}>
                    <View style={s.fill}><T>Transparent background</T></View>
                    <SettingSwitch accessibilityLabel="Transparent background" value={transparent} onValueChange={toggle} />
                </View>
                <T kind="sub">The image model receives this description and may charge per picture.</T>
                {!!error && <Problem text={error} />}
                <Button primary title="Generate pictures" disabled={!description.trim()} press={generate} />
            </>
        )
    }
    return (
        <CrewDialog title="Generate a picture" close={cancel} locked={pending === 'choosing'}>
            {content()}
        </CrewDialog>
    )
}

function PortraitOption({ uri, note, number, disabled, choose }: {
    uri: string
    note: string | null
    number: number
    disabled: boolean
    choose: () => void
}) {
    const c = useTheme()
    const [broken, fail] = useState(false)
    const label = 'Use picture ' + number
    return (
        <Button title={label} disabled={disabled || broken} press={choose}
            style={[s.group, { width: '47%', paddingHorizontal: 0 }]}>
            {broken ? <T color={c.error}>Couldn’t read picture {number}.</T> : (
                <>
                    <Image source={{ uri }} onError={() => fail(true)}
                        style={{ width: '100%', aspectRatio: 1, borderRadius: s.button.borderRadius, backgroundColor: c.card }} />
                    <T center kind="name">{label}</T>
                    {!!note && <T kind="sub">{note}</T>}
                </>
            )}
        </Button>
    )
}
