import React, { useState } from 'react'
import { View, useWindowDimensions } from 'react-native'
import { Button, Icon, Input, T, s } from './ui'
import { editor as e, enamel, shell, useTheme } from './theme'
import { characterName, colors, expressions, families, label, officeLooks, presets, randomCharacter, tilts, type Character } from './character'
import CharacterArt from './CharacterArt'
import Expressions from './Expressions'
import type { Bot } from './client'

export type LookDraft = { picture?: string | null; symbol: string; character?: Character }

type Props = {
    bot: Bot
    draft: LookDraft
    originalIndex: number
    preview: (size: number) => React.ReactNode
    change: (draft: LookDraft) => void
    revert?: () => void
    choose: () => void
    generate: () => void
    choosing: boolean
    locked: boolean
    broken: boolean
    protectedLook: boolean
}

const modes = ['Character', 'Picture', 'Symbol'] as const
const row = { flexDirection: 'row', flexWrap: 'wrap', gap: e.small } as const
const cell = { flexGrow: 1, flexBasis: e.familyWidth, paddingHorizontal: e.small, paddingVertical: e.small }
const symbols = ['🌿', '🛠️', '🪐', '🧭', '🦊', '🔭']

export default function LookEditor({
    bot, draft, originalIndex, preview, change, revert, choose, generate, choosing, locked, broken, protectedLook,
}: Props) {
    const c = useTheme()
    const [width, measure] = useState(0)
    const { fontScale } = useWindowDimensions()
    const wide = width / fontScale >= e.split
    const { character, symbol, picture } = draft
    const active = picture || (picture === undefined && bot.fileId) ? 'Picture' : symbol.trim() ? 'Symbol' : 'Character'
    const [mode, browse] = useState<typeof modes[number]>(active)
    const [randomized, remember] = useState<{ before: LookDraft; after: LookDraft; edited: boolean }>()
    const undo = randomized?.after === draft ? randomized : undefined
    const current = active === 'Character' ? character : undefined
    const base = character ?? (c.quiet ? officeLooks : [presets.beacon, presets.fox, presets.sprout])[originalIndex]
    function design(next?: Character) {
        change({ character: next, symbol: '', picture: null })
    }
    function selectSymbol(value: string) {
        change({ character, picture: null, symbol: value })
    }
    const picked = (selected: boolean) => ({
        ...cell,
        backgroundColor: selected ? c.over : c.panel,
        borderWidth: e.line,
        borderColor: selected ? c.intent : 'transparent',
    })
    if (protectedLook) return (
        <>
            <View style={s.center}>{preview(e.preview)}</View>
            <T>{bot.sheetFileId ? 'This bot uses a saved animation.' : 'This bot has a live avatar. Its still look is protected.'}</T>
        </>
    )
    return (
        <View onLayout={event => measure(event.nativeEvent.layout.width)}
            style={{ gap: e.space, flexDirection: wide ? 'row' : 'column' }}>
            <View style={[s.panel, s.center, {
                backgroundColor: c.panel,
                flexDirection: wide ? 'column' : 'row',
                flexWrap: 'wrap',
                width: wide ? e.stage : '100%',
                alignSelf: 'flex-start',
                gap: wide ? e.space : e.gap,
            }]}>
                {preview(wide ? e.largePreview : e.preview)}
                <View style={wide ? { width: '100%', gap: e.gap } : { flexGrow: 1, flexBasis: e.tabWidth, gap: e.small }}>
                    <View accessibilityLiveRegion="polite">
                        <T kind="chatName" center>{current ? characterName(current) : active === 'Character' ? 'Original drawing' : active}</T>
                    </View>
                    {mode === 'Character' && (
                        <Button title="Randomize" disabled={locked} style={[s.row, { backgroundColor: c.card }]}
                            press={() => {
                                const after = { character: randomCharacter(base), symbol: '', picture: null }
                                remember({ before: draft, after, edited: !!revert })
                                change(after)
                            }}>
                            <Icon name="Refresh" size={e.compact} color={c.ink} />
                            <T>Randomize</T>
                        </Button>
                    )}
                    {(undo || revert) && (
                        <View style={[row, { justifyContent: 'center' }]}>
                            {undo && <Button title="Undo randomize" disabled={locked} style={{ paddingHorizontal: e.small }}
                                press={() => {
                                    change(undo.before)
                                    remember(undefined)
                                }}><T color={c.intent}>Undo</T></Button>}
                            {revert && (!undo || undo.edited) && <Button title="Revert look" disabled={locked} style={{ paddingHorizontal: e.small }}
                                press={() => {
                                    revert()
                                    remember(undefined)
                                    browse(bot.fileId ? 'Picture' : bot.emoji ? 'Symbol' : 'Character')
                                }}><T color={c.intent}>Revert</T></Button>}
                        </View>
                    )}
                </View>
            </View>
            <View style={[wide && s.fill, { gap: wide ? e.space : e.inset }]}>
                <View style={row}>
                    {modes.map(value => (
                        <Button key={value} title={value} disabled={locked} active={mode === value}
                            press={() => browse(value)}
                            style={[cell, { flexBasis: e.tabWidth, borderBottomWidth: e.line, borderRadius: 0,
                                borderColor: mode === value ? c.intent : c.line }]}>
                            <T color={mode === value ? c.intent : c.sub}>{value}</T>
                        </Button>
                    ))}
                </View>
                {broken && <T color={c.error}>Couldn’t read that picture. Choose a different file.</T>}
                {mode === 'Picture' ? (
                    <>
                        <T kind="sub">Pictures are cropped to a square. Save to share with the space.</T>
                        <Button title={choosing ? 'Choosing…' : 'Choose picture'} disabled={locked}
                            style={{ backgroundColor: c.panel }} press={choose} />
                        <Button title="Generate a picture" disabled={locked} press={generate} />
                    </>
                ) : mode === 'Symbol' ? (
                    <>
                        <T kind="name">Bot symbol</T>
                        <View style={row}>
                            {symbols.map(value => (
                                <Button key={value} title={value} active={active === 'Symbol' && symbol === value}
                                    disabled={locked} press={() => selectSymbol(value)} />
                            ))}
                        </View>
                        <Input label="Custom symbol" maxLength={16} autoCorrect={false} autoCapitalize="none"
                            value={active === 'Picture' ? '' : symbol} editable={!locked} onChangeText={selectSymbol} />
                    </>
                ) : (
                    <>
                        <View style={s.group}>
                            <T kind="name">Family</T>
                            <View style={row}>
                                {families.map(family => {
                                    const next = character ? { ...character, family } : presets[family]
                                    const selected = current?.family === family
                                    return (
                                        <Button key={family} title={'Family, ' + label(family)} disabled={locked}
                                            active={selected} style={picked(selected)} press={() => design(next)}>
                                            <CharacterArt look={next} size={e.option} decorative />
                                            <T kind="sub" color={selected ? c.intent : c.ink}>{label(family)}</T>
                                        </Button>
                                    )
                                })}
                            </View>
                        </View>
                        <View style={s.group}>
                            <View style={s.row}>
                                <T kind="name">Color</T>
                                {current && <T kind="sub">{label(current.color)}</T>}
                            </View>
                            <View style={row}>
                                {colors.map(color => (
                                    <Button key={color} title={'Color, ' + label(color)} disabled={locked}
                                        active={current?.color === color} style={{ ...cell, minWidth: e.target, flexBasis: e.target }}
                                        press={() => design({ ...base, color })}>
                                        <View style={[s.center, { width: e.swatch, height: e.swatch, borderRadius: e.swatch / 2,
                                            backgroundColor: shell[color].mid, borderBottomWidth: e.small, borderColor: shell[color].deep }]}>
                                            {current?.color === color && <T kind="name" color={enamel.visor}>✓</T>}
                                        </View>
                                    </Button>
                                ))}
                            </View>
                        </View>
                        <View style={s.group}>
                            <T kind="name">Expression</T>
                            <View style={row}>
                                {expressions.map(expression => (
                                    <Button key={expression} title={'Expression, ' + label(expression)} disabled={locked}
                                        active={current?.expression === expression} style={picked(current?.expression === expression)}
                                        press={() => design({ ...base, expression })}>
                                        <CharacterArt look={{ ...base, expression }} size={e.eyeSample} decorative visorOnly />
                                        <T kind="sub" color={c.ink}>{label(expression)}</T>
                                    </Button>
                                ))}
                            </View>
                        </View>
                        <View style={s.group}>
                            <T kind="name">Head tilt</T>
                            <View style={row}>
                                {tilts.map(tilt => (
                                    <Button key={tilt} title={'Head tilt, ' + label(tilt)} disabled={locked}
                                        active={current?.tilt === tilt} style={picked(current?.tilt === tilt)}
                                        press={() => design({ ...base, tilt })}>
                                        <T>{label(tilt)}</T>
                                    </Button>
                                ))}
                            </View>
                        </View>
                        {character && active !== 'Character' && (
                            <Button title={'Use ' + characterName(character)} disabled={locked} press={() => design(character)} />
                        )}
                        {!!(bot.fileId || bot.emoji || bot.character) && (active !== 'Character' || current) && (
                            <Button title="Use original drawing" disabled={locked} press={() => design()} />
                        )}
                        {active === 'Character' && <Expressions bot={{ ...bot, character }} />}
                    </>
                )}
            </View>
        </View>
    )
}
