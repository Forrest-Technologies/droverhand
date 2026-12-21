import assert from 'node:assert/strict'
import test from 'node:test'
import { detachProject, downloadFile, removeConfirmed } from '../src/project.ts'

const project = 'survey'
const file = { id: 'map', name: 'Sample map.pdf' }

test('project actions send the selected IDs, cancellation signal and confirmation only for deletes', async () => {
    const { signal } = new AbortController()
    const calls = []
    const request = async (action, args) => {
        calls.push([action, args])
        const result = { projectId: project }
        if (args.file) result.fileId = file.id
        if (action === 'downloadProjectFile') return { ...result, receipt: 'Saved Sample map.pdf.' }
        return { ...result, removed: true }
    }
    assert.equal(await downloadFile(request, project, file, signal), 'Saved Sample map.pdf.')
    await removeConfirmed(request, project, file, signal)
    await removeConfirmed(request, project, undefined, signal)
    assert.deepEqual(calls, [
        ['downloadProjectFile', { project, file: file.id, name: file.name, signal }],
        ['removeProjectFile', { project, file: file.id, confirmed: true, signal }],
        ['removeProject', { project, confirmed: true, signal }],
    ])
})

test('mismatched receipts and incomplete removals never indicate success or repeat the request', async () => {
    const { signal } = new AbortController()
    for (const response of [
        null,
        { projectId: 'another', fileId: file.id, removed: true, receipt: 'Saved.' },
        { projectId: project, fileId: 'another', removed: true, receipt: 'Saved.' },
        { projectId: project, fileId: file.id, removed: false },
    ]) {
        let calls = 0
        const request = async () => {
            calls++
            return response
        }
        await assert.rejects(downloadFile(request, project, file, signal), /verify the download/)
        await assert.rejects(removeConfirmed(request, project, file, signal), /verify the removal/)
        await assert.rejects(removeConfirmed(request, project, undefined, signal), /verify the removal/)
        assert.equal(calls, 3)
    }
})

test('removing a project detaches only its cached chats, preserving order, activity and other projects', () => {
    const side = { id: 'side', title: 'Sample notes', activeRunId: 'run', attention: { hasNew: true } }
    const filed = Object.freeze({ ...side, projectId: project })
    const other = { id: 'other', projectId: 'other-survey' }
    const main = { id: 'main', isMain: true }
    const result = detachProject([main, filed, other], project)
    assert.deepEqual(result, [main, side, other])
    assert.equal(result[0], main)
    assert.equal(result[2], other)
})
