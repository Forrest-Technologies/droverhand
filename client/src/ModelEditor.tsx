import React from 'react'
import { View } from 'react-native'
import {
    type ModelContext,
    type ModelProjection,
    readReaderValue,
    readersNotKnown,
    noReaders,
} from './botModel'
import type { ModelSettings, ScreenReader } from './botDefinition'
import { Button, SettingSwitch, T, s } from './ui'
import type { Request } from './client'
import { Choices } from './EditorChoices'
import { readerRows } from './modelChoice'
import ModelPicker from './ModelPicker'
import { useTheme } from './theme'

export type Tuning = Partial<Pick<ModelSettings, 'reasoningEffort' | 'structuredOutput' | 'webSearch' | 'imageReader'>> & {
    screenReader?: ScreenReader | null
}

export default function ModelEditor({
    request,
    projection,
    context,
    reset,
    change,
    disabled,
    retry,
}: {
    request: Request
    projection: ModelProjection
    context: ModelContext
    reset: (connection: string, model: string) => void
    change: (edit: Tuning) => void
    disabled: boolean
    retry: () => void
}) {
    const c = useTheme()
    const { reasoningEffort, webSearch, structuredOutput, imageReader, screenReader, followsSpaceDefault } = projection
    const defaults = context.spaceDefault
    return (
        <>
            {followsSpaceDefault && (
                <T kind="sub" color={c.live}>
                    Matches the space default
                </T>
            )}
            {followsSpaceDefault === false && defaults?.modelConnectionId && defaults.model && (
                <Button
                    title="Use space default"
                    disabled={disabled}
                    press={() => reset(defaults.modelConnectionId!, defaults.model!)}
                    style={s.item}
                >
                    <View style={s.fill}>
                        <T kind="name" color={c.intent}>
                            Use space default
                        </T>
                        <T kind="sub" one>
                            {defaults.model}
                        </T>
                    </View>
                </Button>
            )}
            {projection.unknownNotice && <T kind="sub">{projection.unknownNotice}</T>}
            {reasoningEffort.shown && (
                <Choices
                    title="Reasoning effort"
                    items={reasoningEffort.options.map((option) => ({
                        ...option,
                        label: option.label.charAt(0).toUpperCase() + option.label.slice(1),
                    }))}
                    value={reasoningEffort.value ?? ''}
                    disabled={disabled}
                    choose={(value) => change({ reasoningEffort: value || null })}
                />
            )}
            {webSearch.shown && (
                <Choices
                    title="Built-in web search"
                    items={webSearch.options}
                    value={webSearch.value}
                    disabled={disabled}
                    choose={(value) => change({ webSearch: value })}
                />
            )}
            {structuredOutput.shown && (
                <View style={s.row}>
                    <View style={s.fill}>
                        <T kind="name">Structured output</T>
                    </View>
                    <SettingSwitch
                        accessibilityLabel="Structured output"
                        value={structuredOutput.value}
                        disabled={disabled}
                        onValueChange={(value) => change({ structuredOutput: value })}
                    />
                </View>
            )}
            {imageReader.shown && (
                <>
                    <T kind="sub">
                        {context.readers == null
                            ? 'Couldn’t load chat image readers.'
                            : imageReader.options.length === 1
                              ? 'Connect a model that can read images to describe pictures in chat.'
                              : 'When the bot can’t see pictures, each new chat picture goes to this model for a description. Each call may cost extra.'}
                    </T>
                    {imageReader.options.length > 1 && (
                        <ModelPicker
                            label="Chat image reader"
                            request={request}
                            rows={readerRows(imageReader.options, context.readers, 'Off')}
                            value={imageReader.valueKey}
                            disabled={disabled}
                            choose={(value) => {
                                const reader = readReaderValue(value)
                                change({ imageReader: reader && { connectionId: reader.modelConnectionId, model: reader.model } })
                            }}
                        />
                    )}
                </>
            )}
            {screenReader.shown &&
                (!projection.unknownModel || screenReader.value) &&
                (screenReader.locked || screenReader.needsScreen ? (
                    <T kind="sub">
                        {screenReader.locked
                            ? 'This space keeps screens off.'
                            : 'A screen reader needs a sandbox with a desktop.'}
                    </T>
                ) : (
                    <>
                        <T kind="sub">
                            {!screenReader.readersKnown
                                ? readersNotKnown
                                : screenReader.options.length === 1
                                  ? noReaders
                                  : screenReader.hint}
                        </T>
                        {screenReader.options.length > 1 && (
                            <ModelPicker
                                label="Screen reader"
                                request={request}
                                rows={readerRows(screenReader.options, context.readers)}
                                value={screenReader.valueKey}
                                disabled={disabled}
                                choose={(value) => change({ screenReader: readReaderValue(value) })}
                            />
                        )}
                    </>
                ))}
            {(!defaults || context.readers === null) && (
                <Button title="Retry unavailable model settings" press={retry} />
            )}
        </>
    )
}
