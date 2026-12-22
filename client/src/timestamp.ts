export function timeAgo(elapsed: number) {
    const minutes = Math.floor(elapsed / 60_000)
    if (minutes < 1) return 'just now'
    if (minutes < 60) return `${minutes} ${minutes === 1 ? 'minute' : 'minutes'} ago`
    const hours = Math.floor(minutes / 60)
    if (hours < 24) return `${hours} ${hours === 1 ? 'hour' : 'hours'} ago`
    const days = Math.floor(hours / 24)
    return `${days} ${days === 1 ? 'day' : 'days'} ago`
}

export function timestamp(iso: string, now: number) {
    const when = new Date(iso)
    if (!Number.isFinite(when.getTime())) return ''
    const today = new Date(now)
    const clock = when.toLocaleTimeString('en-US', { hour: 'numeric', minute: '2-digit', hour12: true })
    const date = when.toDateString() === today.toDateString() ? '' : when.toLocaleDateString('en-US', {
        month: 'short', day: 'numeric',
        year: when.getFullYear() === today.getFullYear() ? undefined : 'numeric',
    }) + ' at '
    const elapsed = now - when.getTime()
    return date + clock + (elapsed < 0 ? '' : ' (' + timeAgo(elapsed) + ')')
}
