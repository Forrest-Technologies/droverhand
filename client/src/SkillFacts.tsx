import React from 'react'
import { View } from 'react-native'
import { failure, type Request } from './client'
import { useOptions } from './EditorChoices'
import { Disclosure } from './Feedback'
import { useServiceAction } from './ServiceScreen'
import {
    fileSize, importedLine, keysNeeded, originLine, toolTitle, type BotSkills, type SkillDetail, type SkillFile,
} from './skills'
import { useTheme } from './theme'
import { Button, T, s } from './ui'

/** Where a skill came from, how far bots trust it, and what else belongs to it. */
export function SkillFacts({ skill }: { skill: SkillDetail }) {
    const { origin, trusted, missingKeys, files } = skill
    const from = originLine(origin)
    const imported = importedLine(origin)
    if (!from && trusted && !missingKeys.length && !files.length) return null
    return (
        <View style={s.group}>
            {!!from && <T select>{from}</T>}
            {!!imported && <T kind="sub">{imported}</T>}
            <Commit id={origin.commit} />
            {!trusted && <T kind="sub">Bots read this skill as reference material, not as instructions.</T>}
            <NeededKeys keys={missingKeys} />
            {!!files.length && (
                <Disclosure title={`Other files (${files.length})`}>
                    {files.map(file => <FileLine key={file.path} file={file} />)}
                </Disclosure>
            )}
        </View>
    )
}

export function Commit({ id }: { id: string | null }) {
    if (!id) return null
    return <T kind="sub" select>Commit <T kind="mono">{id}</T></T>
}

export function FileLine({ file }: { file: SkillFile }) {
    return (
        <View>
            <T kind="mono" select>{file.path}</T>
            <T kind="sub">{fileSize(file.size)}</T>
        </View>
    )
}

/** A bot is not told of a skill whose key it lacks. */
export function NeededKeys({ keys, bot }: { keys: string[]; bot?: string }) {
    const c = useTheme()
    if (!keys.length) return null
    return (
        <View>
            <T kind="sub" color={c.warning}>{keysNeeded(keys)}</T>
            <T kind="sub">
                {bot ?? 'A bot'} cannot use this skill until it has {keys.length === 1
                    ? 'a sandbox secret with this name' : 'sandbox secrets with these names'}.
            </T>
        </View>
    )
}

type MissingProps = { request: Request; bot: { id: string; name: string }; tools: string[]; refresh: () => void }

/** Switching an imported skill on grants nothing, so this offers what the bot lacks. The skill stays on without it. */
export function MissingTools({ request, bot, tools, refresh }: MissingProps) {
    const c = useTheme()
    const { busy, feedback, run } = useServiceAction()
    if (!tools.length) return null
    return (
        <View style={s.group}>
            <View>
                <T kind="sub" color={c.warning}>
                    {bot.name} does not have {tools.length === 1 ? 'this tool' : 'these tools'}: {tools.map(toolTitle).join(', ')}.
                </T>
                {tools.includes('skill.run_script') && <T kind="sub">A script also needs the tool Run a command.</T>}
            </View>
            {feedback}
            <Button title={'Add as Ask for ' + bot.name} label="Add as Ask" mark="Plus" disabled={busy} style={s.listAction}
                press={() => run('Adding…', () => addAsAsk(request, bot.id, tools).finally(refresh), () => {}, failure)} />
        </View>
    )
}

async function addAsAsk(request: Request, bot: string, names: string[]) {
    const tools = await request<{ toolId: string; name: string }[]>('tools', { bot })
    for (const name of names) {
        const tool = tools.find(tool => tool.name === name)
        if (!tool) throw new Error(`This server does not offer the tool ${toolTitle(name)}.`)
        await request('grant', { bot, tool: tool.toolId, grant: 'ask' })
    }
}

/** What one bot still needs for a skill that is on for it. */
export function BotNeeds({ request, bot, skill }: Pick<MissingProps, 'request' | 'bot'> & { skill: string }) {
    const held = useOptions<BotSkills>(request, 'botSkills', { bot: bot.id })
    const current = (held.data ?? held.previous)?.skills.find(row => row.id === skill)
    if (!current) return held.loading ? null : held.notice
    return <>
        <NeededKeys keys={current.missingKeys} bot={bot.name} />
        <MissingTools {...{ request, bot }} tools={current.missingTools} refresh={held.refresh} />
    </>
}
