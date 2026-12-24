type Page = { document: { activeElement: unknown; body: unknown } }

export function mayTakeFocus(search: unknown) {
    const { activeElement: held, body } = (globalThis as unknown as Page).document
    return !held || held === body || !!(search as { contains: (node: unknown) => boolean } | null)?.contains(held)
}
