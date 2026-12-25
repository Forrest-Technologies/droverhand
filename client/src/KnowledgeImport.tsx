import React, { useState } from 'react'
import { FlatList, View } from 'react-native'
import { failure, type Request } from './client'
import { importCounts, counted, type ImportKept, type ImportReview, type ReviewedPage } from './knowledge'
import { chooseFolder } from './knowledgeFolder'
import { Badge, Sheet } from './KnowledgePieces'
import type { ChosenFolder } from './knowledgeHandlers'
import { useServiceAction } from './ServiceScreen'
import { layout, useTheme } from './theme'
import { Button, Icon, Problem, SettingSwitch, T, s } from './ui'

type Props = {
    request: Request
    /** The base to keep the pages in. A bot that kept nothing yet gets one now. */
    base: () => Promise<string>
    close: () => void
    kept: (result: ImportKept, base: string) => void
}

const changed = 'This import is not what you reviewed. Review it again.'

/** Brings in pages from outside: choose them, see all of them, then keep exactly what was seen. */
export default function KnowledgeImport({ request, base, close, kept }: Props) {
    const c = useTheme()
    const [found, show] = useState<{ base: string; review: ImportReview; closed: number }>()
    const [replace, setReplace] = useState(false)
    const [problem, report] = useState('')
    const { busy, feedback, run } = useServiceAction()
    function look(pick?: () => Promise<Record<string, unknown> | null>) {
        report('')
        void run('Reading the files.', async () => {
            const more = pick ? await pick() : {}
            if (!more) return null
            const at = await base()
            const review = await request<ImportReview | null>('reviewKnowledgeImport', { base: at, ...more })
            const closed = 'folder' in more ? (more.folder as ChosenFolder).closed : more.again ? found?.closed : 0
            return review && { base: at, review, closed: closed ?? 0 }
        }, answer => {
            if (!answer) return
            show(answer)
            setReplace(false)
        }, reason => {
            show(undefined)
            report(failure(reason))
            return ''
        })
    }
    function keep() {
        if (!found) return
        report('')
        void run('Importing the pages.', () => request<ImportKept>('importKnowledge',
            { base: found.base, reviewed: found.review.reviewed, replace }), result => kept(result, found.base), reason => {
            report(failure(reason))
            return ''
        })
    }
    const review = found?.review
    const usable = review && !review.problem ? review : undefined
    const counts = usable && importCounts(usable, replace)
    const none = counts?.nothing
    const closedFolders = !!found?.closed && <T kind="sub">{found.closed === 1 ? '1 folder could not be opened, so its pages are missing.'
        : `${found.closed.toLocaleString()} folders could not be opened, so their pages are missing.`}</T>
    const choices = (
        <View style={[s.row, { flexWrap: 'wrap' }]}>
            <Button title="Choose archive" mark="File" disabled={busy} press={() => look()} />
            {chooseFolder && <Button title="Choose folder" mark="Projects" disabled={busy} press={() => look(async () => {
                const folder = await chooseFolder!()
                return folder && { folder }
            })} />}
        </View>
    )
    return (
        <Sheet title="Import pages" close={close} busy={busy} footer={counts && (
            <View style={[s.inset, s.bar, { flexDirection: 'column', alignItems: 'stretch', borderTopWidth: layout.line, borderBottomWidth: 0, borderColor: c.line }]}>
                {!!counts.replaces && <View style={s.row}>
                    <View style={s.fill}><T>Replace {counted(counts.replaces, 'page')} that {counts.replaces === 1 ? 'is' : 'are'} here already</T></View>
                    <SettingSwitch accessibilityLabel={`Replace ${counted(counts.replaces, 'page')} that ${counts.replaces === 1 ? 'is' : 'are'} here already`}
                        value={replace} disabled={busy} onValueChange={setReplace} />
                </View>}
                {none && <T>Every page of this import is here already.</T>}
                {feedback}
                {!!problem && <Problem text={problem} />}
                <View style={[s.row, { flexWrap: 'wrap' }]}>
                    {none ? <Button title="Close" press={close} /> : <>
                        {problem === changed ? <Button primary title="Review again" disabled={busy} press={() => look(async () => ({ again: true }))} />
                            : <Button primary title={`Import ${counted(counts.kept, 'page')}`} disabled={busy || !counts.kept} press={keep} />}
                        <Button title="Cancel" disabled={busy} press={close} />
                    </>}
                </View>
            </View>
        )}>
            {usable ? (
                <FlatList data={usable.pages} keyExtractor={(page, index) => index + page.path} style={s.fill}
                    contentContainerStyle={{ padding: layout.space }}
                    renderItem={({ item }) => <Reviewed page={item} />}
                    ListFooterComponent={usable.otherFiles || closedFolders ? <View style={{ paddingTop: layout.inset, gap: layout.tiny }}>
                        {closedFolders}
                        {!!usable.otherFiles && <T kind="sub">{usable.otherFiles === 1 ? '1 other file is left out.' : `${usable.otherFiles.toLocaleString()} other files are left out.`}</T>}
                    </View> : undefined} />
            ) : (
                <View style={s.page}>
                    <T>{chooseFolder ? 'Choose a .zip archive or a folder of Markdown files.' : 'Choose a .zip archive of Markdown files.'}</T>
                    <T kind="sub">Nothing is kept until you have looked at it.</T>
                    {feedback}
                    {!!(problem || review?.problem) && <Problem text={problem || review!.problem!} />}
                    {closedFolders}
                    {choices}
                </View>
            )}
        </Sheet>
    )
}

const words = { new: 'New', replaces: 'Replaces a page', same: 'No change' } as const

function Reviewed({ page }: { page: ReviewedPage }) {
    const c = useTheme()
    const [open, show] = useState(false)
    const name = [page.title || page.path, page.path, page.problem ?? words[page.change]].join(', ')
    return (
        <View style={{ borderBottomWidth: layout.line, borderColor: c.line }}>
            <Button title={name} expanded={open} press={() => show(!open)}
                style={[s.row, { justifyContent: 'flex-start', alignItems: 'flex-start', paddingHorizontal: 0, paddingVertical: layout.gap }]}>
                <View style={{ transform: [{ rotate: open ? '90deg' : '0deg' }], paddingVertical: layout.tiny }}>
                    <Icon name="Next" size={layout.smallIcon} color={c.sub} />
                </View>
                <View style={[s.fill, { gap: layout.tiny }]}>
                    <T kind="name" lines={2}>{page.title || page.path}</T>
                    <T kind="sub" lines={2}>{page.path}</T>
                    {!!page.problem && <T kind="sub" color={c.error}>{page.problem}</T>}
                </View>
                {!page.problem && <Badge color={page.change === 'replaces' ? c.warning : undefined}>{words[page.change]}</Badge>}
            </Button>
            {open && <View style={{ paddingLeft: layout.section, paddingBottom: layout.inset, gap: layout.gap }}>
                <T kind="mono" select>{page.text}</T>
                {page.cut && <T kind="sub">The rest is not shown here.</T>}
            </View>}
        </View>
    )
}
