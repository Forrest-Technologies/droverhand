import React from 'react'
import { View } from 'react-native'
import type { Bot, Project, Request } from './client'
import { baseChoices, type KnowledgeBases } from './knowledge'
import { Select } from './KnowledgePieces'
import { TextLink } from './LookupCard'
import { layout } from './theme'
import { Problem, T } from './ui'
import { useLoaded } from './useLoaded'

const failed = 'DroverHand could not load the knowledge bases.'

function useBases(request: Request, bots: Bot[]) {
    const { value, problem, retry } = useLoaded('knowledge', () => request<KnowledgeBases>('knowledge'))
    return { choices: value && baseChoices(value.bases, bots).filter(choice => choice.base), problem, retry }
}

/** The base whose pages the bots of a project see first. A server without knowledge bases gives no value for it. */
export function ProjectKnowledge({ project, bots, request, open }: {
    project: Project
    bots: Bot[]
    request: Request
    open: (base: string) => void
}) {
    const { choices, problem, retry } = useBases(request, bots)
    const base = project.knowledgeBaseId
    const name = choices?.find(choice => choice.id === base)?.name
    return (
        <View>
            <T kind="name">Knowledge base</T>
            {!base ? <T>None</T> : problem ? <Problem text={failed} retry={retry} />
                : name ? <TextLink title={name} press={() => open(base)} /> : choices && <T>This knowledge base is not here.</T>}
        </View>
    )
}

export function ProjectKnowledgeChoice({ project, bots, request, choose }: {
    project: Project
    bots: Bot[]
    request: Request
    choose: (base: string | null) => void
}) {
    const { choices, problem, retry } = useBases(request, bots)
    const chosen = choices?.find(choice => choice.id === project.knowledgeBaseId)
    const team = bots.filter(bot => !project.botIds?.length || project.botIds.includes(bot.id))
    const read = chosen?.base?.bots.some(row => team.some(bot => bot.id === row.botId))
    return (
        <View style={{ gap: layout.small }}>
            <T kind="name">Knowledge base</T>
            {problem ? <Problem text={failed} retry={retry} /> : (
                <Select title="Knowledge base" value={project.knowledgeBaseId ?? 'none'} disabled={!choices}
                    choices={[{ id: 'none', name: 'None' }, ...choices ?? []].map(({ id, name }) => ({ id, name }))}
                    choose={id => choose(id === 'none' ? null : id)} />
            )}
            <T kind="sub">Bots that can use it see its pages first in this project.</T>
            {chosen && !read && <View accessibilityLiveRegion="polite">
                <T>No bot of this project can read it. Choose its bots in Knowledge.</T>
            </View>}
        </View>
    )
}
