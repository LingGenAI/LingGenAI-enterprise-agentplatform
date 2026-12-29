import { useCallback, useMemo, useState } from 'react'

import { Button } from '@/components/ui/button'
import { createProfile } from '@/hermes'
import { notify, notifyError } from '@/store/notifications'
import { newSessionInProfile } from '@/store/profile'

import { expertProfileName, type MarketExpert, searchMarketExperts } from './experts-data'

interface ExpertsTabProps {
  query: string
  onQueryChange?: (value: string) => void
}

const COPY = {
  summon: '召唤专家',
  summoning: '召唤中…',
  exampleLabel: '示例任务',
  skillsLabel: '擅长技能',
  empty: '没有匹配的专家。',
  emptyHint: '换一个关键词，或清空搜索查看全部专家。',
  summoned: (name: string) => `已召唤专家「${name}」，可在新对话或群聊中使用。`,
  failed: (name: string) => `召唤专家「${name}」失败`
}

const ALREADY_EXISTS = /already exists|已存在/i

/** The Market's Experts tab: summon a WorkBuddy-style expert into its own agent profile. */
export function ExpertsTab({ query }: ExpertsTabProps) {
  const [busyId, setBusyId] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)

  const experts = useMemo(() => searchMarketExperts(query), [query])

  const summon = useCallback(
    async (expert: MarketExpert) => {
      if (busyId) {
        return
      }

      const profileName = expertProfileName(expert)
      setBusyId(expert.id)
      setError(null)

      try {
        // clone_from 'default' keeps the user's model and credentials on the expert's agent.
        await createProfile({ name: profileName, clone_from: 'default', soul: expert.soul })
      } catch (err) {
        const message = err instanceof Error ? err.message : String(err)

        if (!ALREADY_EXISTS.test(message)) {
          setError(message)
          setBusyId(null)
          notifyError(err, COPY.failed(expert.name))

          return
        }
      }

      // A freshly created profile is not active yet; opening a new session in it switches there.
      newSessionInProfile(profileName)

      notify({ kind: 'success', message: COPY.summoned(expert.name) })
      setBusyId(null)
    },
    [busyId]
  )

  if (experts.length === 0) {
    return (
      <div className="grid justify-items-center gap-1 p-8 text-center">
        <p className="text-sm font-medium">{COPY.empty}</p>
        <p className="text-xs text-muted-foreground">{COPY.emptyHint}</p>
      </div>
    )
  }

  return (
    <div className="grid min-h-0 flex-1 content-start gap-4 overflow-auto p-4 md:grid-cols-2 xl:grid-cols-3">
      {experts.map(expert => (
        <article className="flex flex-col gap-3 rounded-xl border p-4" key={expert.id}>
          <header className="grid gap-1">
            <h3 className="text-base font-semibold">{expert.name}</h3>
            <p className="text-xs text-muted-foreground">{expert.tagline}</p>
          </header>

          <p className="text-sm leading-6">{expert.description}</p>

          <div className="grid gap-1.5">
            <span className="text-xs font-medium text-muted-foreground">{COPY.exampleLabel}</span>
            <ul className="grid gap-1 text-xs">
              {expert.prompts.map(prompt => (
                <li className="rounded-md bg-muted/50 px-2 py-1" key={prompt}>
                  {prompt}
                </li>
              ))}
            </ul>
          </div>

          <div className="grid gap-1.5">
            <span className="text-xs font-medium text-muted-foreground">{COPY.skillsLabel}</span>
            <div className="flex flex-wrap gap-1">
              {expert.skills.map(skill => (
                <span className="rounded-full border px-2 py-0.5 text-[11px]" key={skill}>
                  {skill}
                </span>
              ))}
            </div>
          </div>

          <div className="mt-auto flex items-center gap-2 pt-1">
            <Button disabled={busyId !== null} onClick={() => void summon(expert)} size="sm">
              {busyId === expert.id ? COPY.summoning : COPY.summon}
            </Button>
          </div>
        </article>
      ))}

      {error ? <p className="col-span-full text-xs text-destructive">{error}</p> : null}
    </div>
  )
}
