import { readFile } from 'node:fs/promises'
import { createConnection } from 'node:net'
import { join } from 'node:path'
import { randomInt, randomUUID } from 'node:crypto'
import { observe, primary } from './events.js'

export const name = 'elaina-pet'
export const inject = ['commands', 'agents']

// An interactive /elaina command arms exactly one idle session for one submission.
export function pairing(ctx, connected) {
  let ticket
  function clear() { ticket = undefined }
  const error = text => ({ kind: 'error', text })
  ctx.commands.register({
    name: 'elaina',
    definitionId: 'dsh-elaina-pet/pair',
    description: '为这个会话领取伊蕾娜桌宠的一次性任务码，两分钟内有效',
    recordInput: false,
    handler({ agent, rawInput }) {
      if (rawInput.trim() === 'cancel') {
        clear()
        return { kind: 'success', text: '已取消桌宠配对。' }
      }
      if (rawInput.trim()) return error('输入 /elaina 领取任务码，或 /elaina cancel 取消。')
      if (!connected()) return error('请先启动伊蕾娜，在个性设置中打开 DSH 联动。')
      if (!primary(agent) || agent.status !== 'idle' || ctx.agents.get(agent.id) !== agent) {
        return error('请在空闲的主会话领取任务码。')
      }
      const code = String(randomInt(100000, 1000000))
      ticket = { agent, session: agent.session, id: agent.id, sessionId: agent.session.id,
        code, expires: Date.now() + 120000 }
      return { kind: 'success', text: '伊蕾娜一次性任务码 ' + code +
        '。请在桌宠「悄悄话 → DSH 任务」中输入。两分钟后失效，勿转发。新码会替换旧码。' }
    },
  })
  for (const event of ['agent/disposed', 'agent/status']) {
    ctx.on(event, ({ agent, status }) => {
      if (ticket?.agent === agent && (status === 'running' || event === 'agent/disposed')) clear()
    }, { global: true })
  }
  function deliver({ code, text }) {
    const target = ticket
    clear()
    if (!target || target.code !== code || Date.now() >= target.expires) return 'expired'
    const a = target.agent
    if (!primary(a) || a.session !== target.session || a.id !== target.id ||
        a.session.id !== target.sessionId || ctx.agents.get(target.id) !== a || a.status !== 'idle') return 'busy'
    if (typeof text !== 'string' || text.length > 1600 || !text.trim() ||
        /[\x00-\x1f\x7f]|sk-[a-z0-9_-]{10,}|(?:openai|deepseek)_api_key\s*=|bearer\s+\S{8,}/i.test(text)) return 'rejected'
    // Same immutable shape as createUserMessage in the DSH runtime.
    try {
      a.followup(Object.freeze({
        id: randomUUID(), role: 'user',
        content: Object.freeze([Object.freeze({ type: 'text', text })]),
        source: Object.freeze({ kind: 'user' }),
      }))
      return 'accepted'
    } catch {
      return 'unknown'
    }
  }
  return { deliver, clear }
}

async function findDesktop(start) {
  const base = process.env.LOCALAPPDATA
  if (!base || process.platform !== 'win32') return
  const apps = ['ElainaDesktopPet', 'ElainaDesktopPetSource']
  for (let i = 0; i < apps.length; i++) {
    const index = (start + i) % apps.length
    const app = apps[index]
    try {
      const raw = await readFile(join(base, app, 'dsh-link-v1.json'), 'utf8')
      if (raw.length > 300) continue
      const { pipe, token } = JSON.parse(raw)
      if (/^ElainaDSH-[a-f0-9]{32}$/.test(pipe) && /^[a-f0-9]{64}$/.test(token)) return { pipe, token, index }
    } catch { /* The desktop or the optional link is off. */ }
  }
}

export function apply(ctx) {
  let client, ready = false, stopped = false, connecting = false
  let next = 0
  const send = data => {
    if (client?.writable && client.writableLength < 16384) client.write(JSON.stringify(data) + '\n')
  }
  const state = observe(ctx, value => {
    if (ready) send({ type: 'state', value })
  })
  const tasks = pairing(ctx, () => ready)
  async function connect() {
    if (stopped || client || connecting) return
    connecting = true
    try {
      const link = await findDesktop(next)
      if (!link || stopped) return
      next = link.index + 1
      const s = client = createConnection('\\\\.\\pipe\\' + link.pipe)
      let buffer = ''
      s.unref()
      s.setEncoding('utf8')
      s.setTimeout(6000)
      s.on('timeout', () => s.destroy())
      s.on('error', () => s.destroy())
      s.on('close', () => {
        ready = false
        tasks.clear()
        client = undefined
      })
      s.on('connect', () => send({ type: 'hello', token: link.token }))
      s.on('data', chunk => {
        buffer += chunk
        if (buffer.length > 16384) return s.destroy()
        let end
        while ((end = buffer.indexOf('\n')) !== -1 && !stopped) {
          let frame
          try { frame = JSON.parse(buffer.slice(0, end)) } catch { return s.destroy() }
          buffer = buffer.slice(end + 1)
          if (!ready && frame?.type === 'ready') {
            ready = true
            s.setTimeout(20000)
            send({ type: 'state', value: state() })
          } else if (ready && frame?.type === 'ping') {
            send({ type: 'pong' })
          } else if (ready && frame?.type === 'task' && /^[a-f0-9]{32}$/.test(frame.id)) {
            const result = tasks.deliver(frame)
            send({ type: 'ack', id: frame.id, result })
          } else return s.destroy()
        }
      })
    } catch {
      client?.destroy()
    } finally {
      connecting = false
    }
  }
  ctx.effect(() => {
    void connect()
    const timer = setInterval(connect, 3000)
    timer.unref()
    return () => {
      stopped = true
      ready = false
      clearInterval(timer)
      tasks.clear()
      client?.destroy()
    }
  })
}
