import { describe, expect, it } from 'vitest'

import { runEnterpriseCommand } from './enterprise-model-sync'

interface Invocation {
  args: string[]
  command: string
  env: NodeJS.ProcessEnv
  timeout: number | undefined
}

const fakeRunner = (result: { stdout?: string } | { stdout?: string; error: Error }) => {
  const calls: Invocation[] = []

  const run = (async (command: string, args: string[], options: Record<string, unknown>) => {
    calls.push({
      args,
      command,
      env: (options.env ?? {}) as NodeJS.ProcessEnv,
      timeout: options.timeout as number | undefined
    })

    if ('error' in result) {
      const error = Object.assign(result.error, { stdout: result.stdout })

      throw error
    }

    return { stderr: '', stdout: result.stdout ?? '' }
  }) as never

  return { calls, run }
}

const runtime = {
  args: ['enterprise', 'sync', '--json'],
  command: '/opt/linggen/venv/bin/python',
  env: { LINGGEN_CONTROL_PLANE_URL: 'http://127.0.0.1:18080/api' },
  shell: false
}

describe('runEnterpriseCommand', () => {
  it('runs the backend command with the desktop HERMES_HOME and parses the JSON outcome', async () => {
    const { calls, run } = fakeRunner({
      stdout: JSON.stringify({ default_applied: true, message: '已接入企业模型 1 个', status: 'synced' }) + '\n'
    })

    const outcome = await runEnterpriseCommand(runtime, '/tmp/linggen-home', run)

    expect(outcome).toEqual({ defaultApplied: true, message: '已接入企业模型 1 个', status: 'synced' })
    expect(calls).toHaveLength(1)
    expect(calls[0].args).toEqual(['enterprise', 'sync', '--json'])
    expect(calls[0].env.HERMES_HOME).toBe('/tmp/linggen-home')
    expect(calls[0].env.LINGGEN_CONTROL_PLANE_URL).toBe('http://127.0.0.1:18080/api')
    expect(calls[0].timeout).toBeGreaterThan(0)
  })

  it('returns null for a bootstrap runtime, unparsable output, or a silent failure', async () => {
    const { calls, run } = fakeRunner({ stdout: '' })

    expect(await runEnterpriseCommand({ args: runtime.args, command: null }, '/tmp/home', run)).toBeNull()
    expect(calls).toHaveLength(0)
    expect(await runEnterpriseCommand(runtime, '/tmp/home', fakeRunner({ stdout: 'not json' }).run)).toBeNull()
    expect(await runEnterpriseCommand(runtime, '/tmp/home', fakeRunner({ error: new Error('boom') }).run)).toBeNull()
  })

  it('still reads the JSON result printed before a non-zero exit', async () => {
    const { run } = fakeRunner({
      error: new Error('exit 1'),
      stdout: JSON.stringify({ message: '未找到企业登录会话', status: 'no-session' })
    })

    expect(await runEnterpriseCommand(runtime, '/tmp/home', run)).toEqual({
      defaultApplied: false,
      message: '未找到企业登录会话',
      status: 'no-session'
    })
  })
})
