import React, { useState } from 'react'
import { View } from 'react-native'
import { Disclosure } from './Feedback'
import SkillDifference from './SkillDifference'
import {
    asksForLine, binaryFile, changeWords, hiddenLine, replacementLine, type ReviewedFile, type ReviewedSkill,
} from './importReview'
import { fileSize, keysNeeded } from './skills'
import { layout, useTheme } from './theme'
import { Button, T, s } from './ui'

/** Everything in one skill from outside, before any of it is kept. */
export default function SkillReview({ skill }: { skill: ReviewedSkill }) {
    const c = useTheme()
    const { files, hiddenCharacters, license, compatibility, asksFor, needs } = skill
    return (
        <View role="group" accessibilityLabel={skill.name} style={s.group}>
            <T kind="chatName">{skill.name}</T>
            <Replacement skill={skill} />
            <T kind="name">When to use it</T>
            <T select>{skill.description}</T>
            {!!hiddenCharacters && <T color={c.warning}>{hiddenLine(hiddenCharacters)}</T>}
            {!!asksFor.length && <T select>{asksForLine(asksFor)}</T>}
            {!!needs.length && <View>
                <T color={c.warning}>{keysNeeded(needs)}</T>
                <T kind="sub">A bot cannot use this skill until it has {needs.length === 1
                    ? 'a sandbox secret with this name' : 'sandbox secrets with these names'}.</T>
            </View>}
            {!!license && <Fact name="License" value={license} />}
            {!!compatibility && <Fact name="Compatibility" value={compatibility} />}
            <T kind="name">SKILL.md</T>
            <FileText text={skill.document} />
            {!!files.length && <T kind="name">{files.length === 1 ? '1 other file' : `${files.length} other files`}</T>}
            {files.map(file => <FileRow key={file.path} file={file} />)}
        </View>
    )
}

function Replacement({ skill }: { skill: ReviewedSkill }) {
    const c = useTheme()
    const { replaces } = skill
    if (!replaces) return null
    return (
        <View style={s.group}>
            <T color={replaces.changes.length ? c.warning : undefined}>{replacementLine(skill)}</T>
            {replaces.changes.map(({ path, change }) =>
                <T key={path} select>{changeWords[change]}: <T kind="mono">{path}</T></T>)}
            {replaces.document !== skill.document && (
                <Disclosure title="What changed" label={'What changed in ' + skill.name}>
                    <SkillDifference mono before={replaces.document} after={skill.document} />
                </Disclosure>
            )}
        </View>
    )
}

function Fact({ name, value }: { name: string; value: string }) {
    return <View><T kind="sub">{name}</T><T select>{value}</T></View>
}

function FileText({ text }: { text: string }) {
    const c = useTheme()
    return <View style={[s.panel, { backgroundColor: c.panel }]}><T kind="mono" select>{text}</T></View>
}

function FileRow({ file: { path, size, text } }: { file: ReviewedFile }) {
    const c = useTheme()
    const [open, toggle] = useState(false)
    const facts = <View style={s.fill}>
        <T kind="mono" select={text === null}>{path}</T>
        <T kind="sub">{text === null ? `${fileSize(size)}. ${binaryFile}` : fileSize(size)}</T>
    </View>
    const row = [s.button, s.row, { backgroundColor: c.panel, paddingVertical: layout.gap }]
    if (text === null) return <View style={row}>{facts}</View>
    return (
        <View style={s.group}>
            <Button title={`${path}, ${fileSize(size)}`} expanded={open} press={() => toggle(!open)} style={row}>
                {facts}
                <T kind="sub" color={c.intent}>{open ? 'Hide' : 'Show'}</T>
            </Button>
            {open && <FileText text={text || 'This file is empty.'} />}
        </View>
    )
}
