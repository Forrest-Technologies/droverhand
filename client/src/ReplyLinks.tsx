import React, { useState } from 'react'
import { FlatList, SafeAreaView, ScrollView, View } from 'react-native'
import { Modal } from './Modal'
import { openExternal } from './bridge'
import Copy from './Copy'
import { FoundWords, Marked, useCurrentMatch } from './findMarks'
import { isLink, linkPart } from './findText'
import { Button, T, s } from './ui'
import { useTheme } from './theme'

export type ReplyLink = { title: string; site: string; address: string }

/** `searched` for the links of a message, which find reads. They are listed here while one holds the current match. */
export default function ReplyLinks({ links, searched = false }: { links: ReplyLink[]; searched?: boolean }) {
    const c = useTheme()
    const match = useCurrentMatch()
    const words = (link: ReplyLink) => searched
        ? <Marked part={linkPart(links.indexOf(link))} text={link.title} /> : link.title
    const [visible, show] = useState(false),
        [entry, select] = useState<ReplyLink>()
    const [opening, setOpening] = useState(false),
        [error, report] = useState(false)
    function close() {
        show(false)
        report(false)
        select(undefined)
    }
    function back() {
        if (entry && links.length > 1) {
            select(undefined)
            report(false)
        } else close()
    }
    async function open() {
        if (!entry || opening) return
        setOpening(true)
        report(false)
        try {
            await openExternal(entry.address)
        } catch {
            report(true)
        } finally {
            setOpening(false)
        }
    }
    const first = links[0]
    const title =
        links.length === 1 ? 'Review link to ' + first.site : 'Review ' + links.length + ' links'
    return (
        <>
            <Button
                title={title}
                style={{ alignSelf: 'flex-start', maxWidth: '100%', paddingHorizontal: 0 }}
                press={() => {
                    select(links.length === 1 ? first : undefined)
                    show(true)
                }}
            >
                <T kind="name" color={c.live} one>
                    {title}
                </T>
            </Button>
            {searched && match && isLink(match.part) && links.map((link, index) => (
                <FoundWords key={index} part={linkPart(index)} text={link.title} />
            ))}
            {visible && (
                <Modal
                    visible
                    supportedOrientations={['portrait', 'landscape']}
                    presentationStyle="pageSheet"
                    onRequestClose={back}
                >
                    <SafeAreaView style={[s.fill, { backgroundColor: c.base }]}>
                        <View style={[s.bar, { borderColor: c.line }]}>
                            <Button
                                icon={entry && links.length > 1 ? '‹' : '×'}
                                title={entry && links.length > 1 ? 'Back to links' : 'Close link review'}
                                press={back}
                            />
                            <T kind="name">{entry ? 'Review link' : 'Links in this reply'}</T>
                        </View>
                        {entry ? (
                            <ScrollView
                                contentContainerStyle={s.page}
                                keyboardShouldPersistTaps="handled"
                            >
                                <T kind="name" select>
                                    {words(entry)}
                                </T>
                                <T kind="sub">Opening this link takes you outside the conversation.</T>
                                <T kind="name" one>
                                    {entry.site}
                                </T>
                                <ScrollView horizontal showsHorizontalScrollIndicator>
                                    <T kind="mono" select one>
                                        {entry.address}
                                    </T>
                                </ScrollView>
                                {entry.address.startsWith('http:') && (
                                    <T color={c.error}>This link uses unencrypted HTTP.</T>
                                )}
                                {error && (
                                    <View accessibilityRole="alert">
                                        <T color={c.error}>
                                            Couldn’t open this link. Copy the address to open it
                                            yourself.
                                        </T>
                                    </View>
                                )}
                                <Button primary disabled={opening} title="Open link" press={open} />
                                <Copy text={entry.address} label="Copy address" />
                            </ScrollView>
                        ) : (
                            <FlatList
                                data={links}
                                contentContainerStyle={s.page}
                                keyExtractor={(link) => link.address}
                                renderItem={({ item }) => (
                                    <Button
                                        title={'Review ' + item.title + ' at ' + item.site}
                                        style={{ alignItems: 'stretch', paddingVertical: 8 }}
                                        press={() => select(item)}
                                    >
                                        <T kind="name" one>
                                            {words(item)}
                                        </T>
                                        <T kind="mono" color={c.sub} one>
                                            {item.site}
                                        </T>
                                    </Button>
                                )}
                            />
                        )}
                    </SafeAreaView>
                </Modal>
            )}
        </>
    )
}
