// Only state names leave this module. Never serialize an agent, session or event payload.
export function primary(agent) {
  const origin = agent?.session?.header?.origin
  return agent && (!origin || origin === 'rewind')
}

export function observe(ctx, onState) {
  const active = new Map()
  const failed = new WeakSet()
  let last = 'idle'
  function aggregate() {
    let state = 'idle'
    for (const run of active.values()) {
      if (run.questions.size || run.approvals.size) return 'approval'
      if (run.tools.size) state = 'working'
      else if (state === 'idle') state = 'thinking'
    }
    return state
  }
  function publish(end) {
    const state = active.size ? aggregate() : (end || 'idle')
    if (state !== last) {
      last = state
      onState(state)
    }
  }
  function ensure(session) {
    if (!active.has(session)) {
      active.set(session, { tools: new Set(), questions: new Set(), approvals: new Set() })
    }
    return active.get(session)
  }
  const on = (name, handler) => ctx.on(name, handler, { global: true })
  for (const a of ctx.agents.list()) {
    if (primary(a) && a.status === 'running') ensure(a.session)
  }
  last = aggregate()

  on('agent/status', ({ agent, status }) => {
    if (!primary(agent)) return
    if (status === 'running') {
      failed.delete(agent.session)
      ensure(agent.session)
      publish()
    } else if (active.delete(agent.session)) publish()
  })
  on('agent/disposed', ({ agent }) => {
    if (active.delete(agent.session)) publish()
  })
  on('agent/error', ({ agent }) => {
    if (!primary(agent)) return
    failed.add(agent.session)
    active.delete(agent.session)
    publish('failed')
  })
  on('session/event', (session, event) => {
    if (!session || (session.header?.origin && session.header.origin !== 'rewind')) return
    const data = event.data
    switch (event.type) {
      case 'turn/start':
        failed.delete(session)
        active.delete(session)
        ensure(session)
        break
      case 'step/start':
        if (failed.has(session)) return
        ensure(session)
        break
      case 'approval/asked':
        ensure(session).approvals.add(data.id)
        break
      case 'approval/decided':
        if (!active.has(session)) return
        active.get(session).approvals.delete(data.id)
        break
      case 'tool/call': {
        const run = ensure(session)
        run.tools.add(data.callId)
        if (data.name === 'ask_user_question') run.questions.add(data.callId)
        break
      }
      case 'tool/result': {
        const run = active.get(session)
        if (!run) return
        run.tools.delete(data.message?.toolCallId)
        run.questions.delete(data.message?.toolCallId)
        break
      }
      case 'turn/end': {
        if (!active.delete(session)) return
        const kind = data.reason?.kind
        if (kind === 'completed') publish('done')
        else if (kind === 'aborted') publish('cancelled')
        else if (kind === 'interrupted' || kind === 'forked') publish()
        else publish('failed')
        return
      }
      default: return
    }
    publish()
  })
  return aggregate
}
