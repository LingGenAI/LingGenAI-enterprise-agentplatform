import { execFile } from 'node:child_process'
import { promisify } from 'node:util'

const execFileAsync = promisify(execFile)
const COMMAND_TIMEOUT_MS = 20_000

/** The narrow slice of a resolved Hermes backend a one-shot command needs. */
export interface EnterpriseCommandRuntime {
  command?: string | null
  args?: string[]
  env?: NodeJS.ProcessEnv
  shell?: boolean
}

export interface EnterpriseCommandOutcome {
  defaultApplied: boolean
  message: string
  status: string
}

/**
 * Run `hermes enterprise sync|remove --json` after the enterprise login succeeds
 * (sync) or on logout (remove), so the control plane's model gateway shows up in
 * the model picker without any manual setup.
 *
 * The subcommand already treats "no session" / "no visible model" as a
 * non-event, so a failure here only costs the enterprise provider row: it must
 * never fail the login itself. A missing runtime (bootstrap installs) is the
 * same as a failed run, and a non-zero exit still prints a JSON result worth
 * parsing.
 */
export async function runEnterpriseCommand(
  runtime: EnterpriseCommandRuntime | Promise<EnterpriseCommandRuntime>,
  hermesHome: string,
  run = execFileAsync
): Promise<EnterpriseCommandOutcome | null> {
  try {
    const resolved = await runtime

    if (!resolved.command || !resolved.args?.length) {
      return null
    }

    const result = await run(resolved.command, resolved.args, {
      encoding: 'utf8',
      env: { ...process.env, ...resolved.env, HERMES_HOME: hermesHome },
      shell: Boolean(resolved.shell),
      timeout: COMMAND_TIMEOUT_MS,
      windowsHide: true
    })

    return parseOutcome(result.stdout)
  } catch (error) {
    const stdout = (error as { stdout?: unknown })?.stdout

    return stdout ? parseOutcome(stdout) : null
  }
}

function parseOutcome(stdout: unknown): EnterpriseCommandOutcome | null {
  const text = String(stdout ?? '').trim()

  if (!text) {
    return null
  }

  try {
    const parsed = JSON.parse(text) as Record<string, unknown>
    const status = typeof parsed.status === 'string' ? parsed.status : ''

    if (!status) {
      return null
    }

    return {
      defaultApplied: parsed.default_applied === true,
      message: typeof parsed.message === 'string' ? parsed.message : '',
      status
    }
  } catch {
    return null
  }
}
