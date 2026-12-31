import test from 'node:test'
import assert from 'node:assert/strict'
import { observe } from '../plugins/dsh-elaina-pet/events.js'
import { pairing } from '../plugins/dsh-elaina-pet/index.js'

function fixture() {
  const hooks = {}, states = [], messages = []
  const session = { header: {} }
  const agent = { id: 'one', session, status: 'idle', followup: m => messages.push(m) }
  const ctx = {
    agents: { get: key => key === agent.id ? agent : undefined, list: () => [agent] },
    commands: { register: def => { ctx.command = def.handler } },
    on: (k, fn, opts) => {
      assert.equal(opts.global, true)
      ;(hooks[k] ??= []).push(fn)
    },
  }
  const emit = (key, ...args) => { for (const f of hooks[key] || []) f(...args) }
  const event = (type, data = {}, target = session) => emit('session/event', target, { type, data })
  const snapshot = observe(ctx, state => states.push(state))
  const tasks = pairing(ctx, () => true)
  const code = () => ctx.command({ agent, rawInput: '' }).text.match(/[0-9]{6}/)[0]
  return { agent, ctx, states, emit, event, snapshot, tasks, code, messages }
}

test('Only aggregate status leaves DSH, terminal state is not replayed', () => {
  const { agent, emit, event, states, snapshot } = fixture()
  emit('agent/status', { agent, status: 'running' })
  event('turn/start')
  event('step/start')
  event('tool/call', { name: 'test', callId: 'i', arguments: 'never reveal' })
  event('approval/asked', { id: 'a' })
  event('approval/asked', { id: 'b' })
  event('approval/decided', { id: 'a' })
  assert.equal(snapshot(), 'approval')
  event('approval/decided', { id: 'b' })
  event('tool/result', { message: { toolCallId: 'i', content: ['secret'] } })
  event('turn/end', { reason: { kind: 'completed' } })
  emit('agent/status', { agent, status: 'idle' })
  assert.deepEqual(states, ['thinking', 'working', 'approval', 'working', 'thinking', 'done'])
  assert.equal(snapshot(), 'idle')
})

test('A question outranks another running task. Ignore side sessions and preserve error', () => {
  const { agent, emit, event, states, snapshot } = fixture()
  event('turn/start', {}, { header: { origin: 'subagent' } })
  assert.equal(states.length, 0)
  event('turn/start')
  event('tool/call', { name: 'ask_user_question', callId: 'q1' })
  const other = { header: {} }
  event('turn/start', {}, other)
  event('turn/end', { reason: { kind: 'completed' } }, other)
  assert.equal(snapshot(), 'approval')
  event('tool/result', { message: { toolCallId: 'q1' } })
  emit('agent/error', { agent, error: new Error('never reveal') })
  event('turn/end', { reason: { kind: 'error' } })
  assert.deepEqual(states, ['thinking', 'approval', 'thinking', 'failed'])
})
for (const [reason, expected] of Object.entries({ aborted: 'cancelled', blocked: 'failed', 'max-tokens': 'failed', forked: 'idle' })) {
  test('turn end ' + reason, () => {
    const { event, states } = fixture()
    event('turn/start')
    event('turn/end', { reason: { kind: reason } })
    assert.equal(states.at(-1), expected)
  })
}
test('Single use code, actual user-message shape, no queued resubmits', () => {
  const { tasks, code, messages } = fixture()
  const data = { code: code(), text: '检查当前项目' }
  assert.equal(tasks.deliver(data), 'accepted')
  assert.equal(tasks.deliver(data), 'expired')
  assert.equal(messages.length, 1)
  assert.deepEqual(messages[0].content, [{ type: 'text', text: data.text }])
  assert.equal(messages[0].role, 'user')
  assert.equal(messages[0].source.kind, 'user')
  assert.ok(Object.isFrozen(messages[0]))
})
test('Changed session, a cancelled pairing and a suspected credential cannot be submitted', () => {
  const { tasks, code, agent, ctx, messages } = fixture()
  const first = code()
  ctx.command({ agent, rawInput: 'cancel' })
  assert.equal(tasks.deliver({ code: first, text: 'test' }), 'expired')
  assert.equal(tasks.deliver({ code: code(), text: 'sk-' + 'Z'.repeat(22) }), 'rejected')
  const changed = code()
  agent.session = { header: { origin: 'rewind' } }
  assert.equal(tasks.deliver({ code: changed, text: 'test' }), 'busy')
  const last = code()
  ctx.agents.get = () => ({ ...agent })
  assert.equal(tasks.deliver({ code: last, text: 'test' }), 'busy')
  assert.equal(messages.length, 0)
})
