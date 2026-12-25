// Classic service worker fragment for Web Push. Wave 47 includes this file in the
// single worker registered at /service-worker.js. This fragment never registers
// itself, never claims clients, and never handles fetch, install, or update.
//
// A push carries only kind, thread, and user, encrypted to this browser. The
// worker asks this origin what to show. A tap opens only an authorized
// same-origin /chats/{threadId} route.

;(function () {
    'use strict'

    var kinds = {
        'run.finished': true,
        'run.failed': true,
        'approval.waiting': true,
        'secret_input.waiting': true,
        'outreach.message': true,
        'device.test': true,
    }
    var uuid = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i
    var emptyId = '00000000-0000-0000-0000-000000000000'
    var refused = { refused: true }
    var generic = 'Something changed. Open DroverHand to see it.'

    self.addEventListener('push', function (event) {
        event.waitUntil(showWakeUp(readWakeUp(event)))
    })

    self.addEventListener('notificationclick', function (event) {
        event.notification.close()
        if (event.action === 'dismiss') return
        event.waitUntil(openConversation(event.notification.data))
    })

    function readWakeUp(event) {
        try {
            return event.data ? event.data.json() : null
        } catch (error) {
            return null
        }
    }

    function readPayload(value) {
        if (!value || typeof value !== 'object') return null
        if (typeof value.kind !== 'string' || !kinds[value.kind]) return null
        if (!isId(value.thread) || !isId(value.user)) return null
        return { kind: value.kind, thread: value.thread, user: value.user }
    }

    async function showWakeUp(raw) {
        var wakeUp = readPayload(raw)
        var text = wakeUp === null ? null : await fetchText(wakeUp)

        if (text === refused || (text && text.notifies === false)) return undefined

        if (text === null) {
            return self.registration.showNotification('DroverHand', {
                lang: 'en',
                body: generic,
                data: {},
            })
        }

        var threadId = isId(text.threadId) ? text.threadId : null
        var spaceId = isId(text.spaceId) ? text.spaceId : null
        var level = await previewLevel(wakeUp.user)
        var preview = content(level, wakeUp.kind, text)
        return self.registration.showNotification(preview.title, {
            lang: 'en',
            body: preview.body,
            ...(preview.icon ? { icon: preview.icon } : {}),
            tag: threadId || undefined,
            renotify: Boolean(threadId),
            data: threadId && spaceId && wakeUp
                ? { threadId: threadId, spaceId: spaceId, kind: wakeUp.kind, user: wakeUp.user }
                : {},
        })
    }

    async function previewLevel(user) {
        try {
            var store = await self.caches.open('drover-notification-settings')
            var entry = await store.match('/notification-content/' + encodeURIComponent(user))
            if (!entry) return 'standard'
            var value = await entry.text()
            return value === 'standard' || value === 'detailed' ? value : 'private'
        } catch (error) {
            return 'private'
        }
    }

    function brief(value) {
        return typeof value === 'string' ? Array.from(clean(value)).slice(0, 140).join('') : ''
    }

    function content(level, kind, text) {
        if (level === 'private') return { title: 'DroverHand', body: generic }
        var own = isId(text.botId) && text.botId === text.spaceId
        var name = own ? (level === 'detailed' && brief(text.conversationTitle)) || 'Your chats' : brief(text.botName)
        var event = {
            'run.finished': 'Your reply is ready.',
            'run.failed': 'The run failed. Open the conversation to see why.',
            'approval.waiting': 'Review a request for approval.',
            'secret_input.waiting': 'Open the conversation to enter a required value.',
            'outreach.message': 'You have a new message.',
        }[kind]
        if (!name || !event) return { title: 'DroverHand', body: brief(text.body) || generic }
        var body = event
        if (level === 'detailed') {
            if (kind === 'run.finished') body = brief(text.replyText) || event
            if (kind === 'approval.waiting' && brief(text.approvalTool)) body = 'Review ' + brief(text.approvalTool)
            if (kind === 'run.failed' && brief(text.conversationTitle)) body = 'Could not finish ' + brief(text.conversationTitle)
        }
        // Only bundled art may be used. Never load an image URL from a push.
        var icon = !own && isId(text.botId) && typeof notificationHeads !== 'undefined'
            ? notificationHeads[parseInt(text.botId.slice(0, 6), 16) % notificationHeads.length] : undefined
        return { title: name, body: body, icon: icon }
    }

    async function fetchText(wakeUp) {
        var subscription = await readSubscription()
        if (subscription === null) return refused

        var query = new URLSearchParams({
            kind: wakeUp.kind,
            thread: wakeUp.thread,
            user: wakeUp.user,
        })

        try {
            var answer = await fetch('/api/push/wake?' + query.toString(), {
                credentials: 'same-origin',
                headers: { Accept: 'application/json', 'Push-Endpoint': subscription.endpoint },
            })

            if (answer.status === 403) {
                await endSubscription(subscription)
                return refused
            }
            if (answer.status === 409 || answer.status === 401) return refused
            return answer.ok ? await answer.json() : null
        } catch (error) {
            return null
        }
    }

    async function readSubscription() {
        try {
            return await self.registration.pushManager.getSubscription()
        } catch (error) {
            return null
        }
    }

    async function endSubscription(subscription) {
        try {
            await subscription.unsubscribe()
        } catch (error) {
            // The push service ends a subscription it can no longer deliver.
        }
    }

    function clean(text) {
        return text
            .replace(/[\u202A-\u202E\u2066-\u2069]/g, '')
            .replace(/[\s\u0000-\u001F\u007F]+/g, ' ')
            .trim()
    }

    function isId(value) {
        return typeof value === 'string' && uuid.test(value) && value !== emptyId
    }

    function chatPath(threadId) {
        if (!isId(threadId)) return null
        return '/chats/' + threadId
    }

    function sameOriginChat(threadId) {
        var path = chatPath(threadId)
        if (!path) return null
        var url = new URL(path, self.location.origin)
        if (url.origin !== self.location.origin || url.pathname !== path || url.search || url.hash) return null
        return url
    }

    async function authorized(data) {
        if (!data || typeof data !== 'object') return null
        if (!isId(data.threadId) || !isId(data.spaceId) || !isId(data.user)) return null

        try {
            var session = await fetch('/api/session', {
                credentials: 'same-origin',
                headers: { Accept: 'application/json' },
            })
            if (!session.ok) return null
            var person = await session.json()
            if (!person || person.userId !== data.user) return null

            var thread = await fetch(
                '/api/spaces/' + data.spaceId + '/threads/' + data.threadId,
                { credentials: 'same-origin', headers: { Accept: 'application/json' } },
            )
            if (!thread.ok) return null
            var opened = await thread.json()
            if (!opened || opened.id !== data.threadId) return null
            return sameOriginChat(data.threadId)
        } catch (error) {
            return null
        }
    }

    async function openConversation(data) {
        var url = await authorized(data)
        if (!url) return focusExisting()

        var windows = await self.clients.matchAll({ type: 'window', includeUncontrolled: true })
        var open = windows.find(function (client) {
            try {
                return new URL(client.url).origin === self.location.origin
            } catch (error) {
                return false
            }
        })

        if (open !== undefined) {
            try {
                var moved = (await open.navigate(url.href)) || open
                return moved.focus()
            } catch (error) {
                return self.clients.openWindow(url.href)
            }
        }

        return self.clients.openWindow(url.href)
    }

    async function focusExisting() {
        var windows = await self.clients.matchAll({ type: 'window', includeUncontrolled: true })
        var open = windows.find(function (client) {
            try {
                return new URL(client.url).origin === self.location.origin
            } catch (error) {
                return false
            }
        })
        if (open !== undefined) return open.focus()
        return undefined
    }
})()
