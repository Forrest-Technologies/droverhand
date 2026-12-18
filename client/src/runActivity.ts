export type Totals = {
    cost?: number | null
    inputTokens: number
    outputTokens: number
    cachedTokens: number
    leavesOutUnpriced?: boolean
    uncountedCurrencies?: string
}
export type Filter = 'All' | 'Waiting for me' | 'Failed'
export function runFilter(filter: Filter) {
    if (filter === 'All') return {}
    return filter === 'Failed' ? { outcome: 'failed' } : { waiting: true }
}
export function price(data: Totals, currency: string) {
    if (data.cost == null) return 'Cost unavailable'
    const amount = data.cost.toLocaleString('en-US', {
        minimumFractionDigits: 2,
        maximumFractionDigits: 8,
    })
    const partial = data.leavesOutUnpriced || data.uncountedCurrencies
    return (
        (partial ? 'Partial cost: ' : 'Cost: ') +
        (data.cost > 0 && data.cost < 0.00000001 ? '<0.00000001' : amount) +
        ' ' +
        currency
    )
}
export function statusName(status: string) {
    const plain = status.replaceAll('_', ' ')
    return plain.slice(0, 1).toUpperCase() + plain.slice(1)
}
