import type { BotInitiative } from './botInitiative.ts'
import { moneyWords, tokenWords } from './crewUsage.ts'

type Day = Pick<BotInitiative, 'spend' | 'dailyBudget' | 'limitedUntil'>

/** The limit, what was used today, and one line on whatever the amount alone does not say. */
export function spendWords({ spend, dailyBudget: { cost, tokens }, limitedUntil }: Day, at: (moment: string) => string) {
    const used = tokens !== null ? tokenWords(spend.tokens) + ' tokens' : moneyWords(spend.cost, spend.currency)
    return {
        limit:
            cost !== null
                ? 'Daily limit: ' + moneyWords(cost, 'USD')
                : tokens !== null
                  ? 'Daily limit: ' + tokenWords(tokens) + ' tokens'
                  : 'No daily limit',
        used: 'Used today: ' + used,
        note: note(limitedUntil && at(limitedUntil)),
    }

    function note(again: string | null) {
        if (again) {
            const unknown = tokens === null && spend.unpriced && (cost === null || spend.cost < cost)
            return unknown
                ? `Background work is paused until ${again} because a model used today has no known price. To continue now, switch to a token limit.`
                : `You’ve reached today’s limit. Background work starts again ${again}.`
        }
        if (tokens !== null) return ''
        if (spend.unpriced) return 'This doesn’t include models with no known price.'
        return spend.zeroCost ? 'Models on your own server or a subscription count as 0.' : ''
    }
}
