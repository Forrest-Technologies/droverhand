// Only serve known build outputs, never arbitrary paths from a browser request.
import { readFile } from 'node:fs/promises'
import { extname, join } from 'node:path'
import { shellFiles } from './build.mjs'

const types = {
    '.json': 'application/json',
    '.html': 'text/html; charset=utf-8',
    '.js': 'text/javascript; charset=utf-8',
    '.webmanifest': 'application/manifest+json',
    '.ico': 'image/x-icon',
    '.svg': 'image/svg+xml',
    '.png': 'image/png',
    '.txt': 'text/plain; charset=utf-8',
}

export async function sampleShell(out) {
    const files = new Map()
    for (const name of [...shellFiles, 'service-worker.js', 'manifest.json']) {
        files.set('/' + name, { type: types[extname(name)], bytes: await readFile(join(out, name)) })
    }
    return (request, response, pathname) => {
        if (request.method !== 'GET') return false
        const screen = request.headers['sec-fetch-mode'] === 'navigate' &&
            /^\/(chats|talk|threads|projects|knowledge|crew|connections|settings|computers)(\/|$)/.test(pathname)
        const file = files.get(pathname === '/' || pathname === '/setup' || screen ? '/index.html' : pathname)
        if (!file) return false
        response.writeHead(200, { 'Content-Type': file.type })
        response.end(file.bytes)
        return true
    }
}
