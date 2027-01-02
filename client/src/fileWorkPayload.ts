export function fileWorkPayload(
    requestId: string,
    body: string,
    project?: { id: string; title: string },
) {
    const trimmed = body.trim()
    if (!project) return { requestId, body: trimmed }
    return { requestId, body: trimmed, projectId: project.id, title: project.title.trim() }
}
