import type { BotInitiative } from './botInitiative.ts'
import { moneyWords, tokenWords } from './crewUsage.ts'

type Day = Pick<BotInitiative, 'spend' | 'dailyBudget' | 'limitedUntil' | 'budgetStopReason'>

/** The limit, what was used today, and one line on whatever the amount alone does not say. */
export function spendWords(
    { spend, dailyBudget: { cost, tokens }, limitedUntil, budgetStopReason }: Day,
    at: (moment: string) => string,
) {
    const subtotals = Object.entries(spend.costByCurrency ?? {}).sort(([left], [right]) => left.localeCompare(right))
    const mixed = subtotals.length > 1 || budgetStopReason === 'currency_mismatch'
    const used =
        tokens !== null
            ? tokenWords(spend.tokens) + ' tokens'
            : subtotals.length
              ? subtotals.map(([currency, subtotal]) => moneyWords(subtotal, currency)).join(', ')
              : moneyWords(spend.cost, spend.currency)
    const usedLabel = tokens === null && mixed && subtotals.length < 2 ? 'Recorded subtotal: ' : 'Used today: '
    return {
        limit: limitWords(),
        used: usedLabel + used,
        note: note(limitedUntil && at(limitedUntil)),
    }

    function limitWords() {
        if (cost === null) return tokens === null ? 'No daily limit' : 'Daily limit: ' + tokenWords(tokens) + ' tokens'
        if (!mixed) return 'Daily limit: ' + moneyWords(cost, subtotals[0]?.[0] ?? spend.currency)
        const amount = cost.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
        return 'Daily cost limit: ' + amount
    }

    function note(again: string | null) {
        if (again) {
            if (budgetStopReason === 'currency_mismatch') {
                return `Background work is paused until ${again} because today’s charges use multiple currencies and can’t be compared with the cost limit.`
            }
            const tokensReached = tokens !== null && spend.tokens >= tokens
            const unknown =
                spend.unpriced &&
                !tokensReached &&
                (budgetStopReason === 'limit' || (tokens === null && (cost === null || mixed || spend.cost < cost)))
            if (unknown) {
                const pause = `Background work is paused until ${again} because a model used today has no known price.`
                return tokens === null ? pause + ' To continue now, switch to a token limit.' : pause
            }
            return `You’ve reached today’s limit. Background work starts again ${again}.`
        }
        if (tokens !== null) return ''
        if (spend.unpriced) return 'This doesn’t include models with no known price.'
        return spend.zeroCost ? 'Models on your own server or a subscription count as 0.' : ''
    }
}
