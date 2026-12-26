import './scenarios.css'

import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'

import { PageLoader } from '@/components/page-loader'
import { Button } from '@/components/ui/button'
import { type ProfileScope, getScenarios, installScenario, profileScopeKey, type ScenarioInfo } from '@/hermes'
import { useI18n } from '@/i18n'
import { notify } from '@/store/notifications'

import { SKILLS_QUERY_KEY } from '../skills/skills-data'
import { CapabilitySearch } from '../ui/capability-search'

interface ScenariosTabProps {
  profile: ProfileScope
  query?: string
  onQueryChange?: (value: string) => void
}

const SCENARIOS_QUERY_KEY = ['linggen-scenarios'] as const

function copyFor(locale: string) {
  const zh = locale.startsWith('zh')

  return {
    loading: zh ? '正在加载场景方案…' : 'Loading scenario packs…',
    loadFailed: zh ? '场景方案加载失败。' : 'Could not load scenario packs.',
    retry: zh ? '重试' : 'Retry',
    empty: zh ? '没有匹配的场景方案。' : 'No matching scenario packs.',
    install: zh ? '安装场景' : 'Install scenario',
    installing: zh ? '安装中…' : 'Installing…',
    installed: zh ? '已安装' : 'Installed',
    skills: zh ? '包含技能' : 'Skills',
    marketSkills: zh ? '关联技能' : 'Market skills',
    plugins: zh ? '关联插件' : 'Plugins',
    connectors: zh ? '关联连接器' : 'Connectors',
    permissions: zh ? '权限' : 'Permissions',
    search: zh ? '搜索场景方案…' : 'Search scenario packs…',
    scope: zh ? '场景方案' : 'Scenarios',
    details: zh ? '查看使用说明与场景提示词' : 'Readme and scenario prompt',
    successTitle: (name: string) => (zh ? `已安装场景：${name}` : `Scenario installed: ${name}`),
    successBody: (skills: string[]) =>
      zh ? `已写入技能：${skills.join('、') || '无'}` : `Skills added: ${skills.join(', ') || 'none'}`,
    failed: (name: string, message: string) =>
      zh ? `安装「${name}」失败：${message}` : `Failed to install ${name}: ${message}`
  }
}

function matches(scenario: ScenarioInfo, query: string): boolean {
  const needle = query.trim().toLowerCase()
  if (!needle) {
    return true
  }
  const text = [
    scenario.id,
    scenario.name,
    scenario.industry,
    scenario.description,
    ...scenario.roles,
    ...scenario.skill_names,
    ...scenario.components.plugins,
    ...scenario.components.connectors
  ]
    .join(' ')
    .toLowerCase()

  return text.includes(needle)
}

/** LingGen Market's vertical solution surface: curated scenario packs that
 *  bundle skills with linked Market plugins/connectors and a scenario prompt. */
export function ScenariosTab({ profile, query = '', onQueryChange }: ScenariosTabProps) {
  const { locale } = useI18n()
  const copy = copyFor(locale)
  const queryClient = useQueryClient()
  const [busyId, setBusyId] = useState<null | string>(null)
  const [actionError, setActionError] = useState<null | string>(null)

  const { data, isLoading, error, refetch } = useQuery({
    queryKey: [...SCENARIOS_QUERY_KEY, profileScopeKey(profile)],
    queryFn: () => getScenarios(profile),
    staleTime: 0
  })

  async function install(scenario: ScenarioInfo) {
    setBusyId(scenario.id)
    setActionError(null)
    try {
      const result = await installScenario(scenario.id, profile)
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: SCENARIOS_QUERY_KEY }),
        queryClient.invalidateQueries({ queryKey: SKILLS_QUERY_KEY })
      ])
      notify({
        kind: 'success',
        title: copy.successTitle(scenario.name),
        message: copy.successBody(result.installed_skills)
      })
    } catch (err) {
      const message = err instanceof Error ? err.message : String(err)
      setActionError(copy.failed(scenario.name, message))
    } finally {
      setBusyId(null)
    }
  }

  if (isLoading) {
    return <PageLoader className="h-60" label={copy.loading} />
  }

  if (error) {
    return (
      <div className="scenarios-empty">
        <p>{copy.loadFailed}</p>
        <Button onClick={() => void refetch()} size="sm" variant="secondary">
          {copy.retry}
        </Button>
      </div>
    )
  }

  const scenarios = (data?.scenarios ?? []).filter(scenario => matches(scenario, query))

  if (scenarios.length === 0) {
    return <div className="scenarios-empty">{copy.empty}</div>
  }

  return (
    <div className="scenarios-page">
      <div className="scenarios-toolbar">
        <CapabilitySearch
          onChange={value => onQueryChange?.(value)}
          placeholder={copy.search}
          scope={copy.scope}
          value={query}
        />
      </div>
      {actionError && <div className="scenario-error">{actionError}</div>}
      <div className="scenarios-grid">
        {scenarios.map(scenario => (
          <article className="scenario-card" key={scenario.id}>
            <header className="scenario-card-head">
              <div className="scenario-card-title">
                <h3>{scenario.name}</h3>
                <p>{scenario.description}</p>
              </div>
              {scenario.installed && <span className="scenario-badge scenario-badge-installed">{copy.installed}</span>}
            </header>

            <div className="scenario-meta">
              {scenario.industry && <span>{scenario.industry}</span>}
              {(scenario.roles ?? []).map(role => (
                <span key={role}>{role}</span>
              ))}
              {scenario.version && <span>v{scenario.version}</span>}
              {scenario.eval_cases > 0 && <span>{`${scenario.eval_cases} evals`}</span>}
            </div>

            <div className="scenario-components">
              <div>
                <span className="scenario-components-label">{copy.skills}</span>
                <div className="scenario-chips">
                  {scenario.skill_names.map(name => (
                    <span className="scenario-chip" key={name}>
                      {name}
                    </span>
                  ))}
                </div>
              </div>
              {scenario.components.market_skills.length > 0 && (
                <div>
                  <span className="scenario-components-label">{copy.marketSkills}</span>
                  <div className="scenario-chips">
                    {scenario.components.market_skills.map(name => (
                      <span className="scenario-chip" key={name}>
                        {name}
                      </span>
                    ))}
                  </div>
                </div>
              )}
              {scenario.components.plugins.length > 0 && (
                <div>
                  <span className="scenario-components-label">{copy.plugins}</span>
                  <div className="scenario-chips">
                    {scenario.components.plugins.map(name => (
                      <span className="scenario-chip" key={name}>
                        {name}
                      </span>
                    ))}
                  </div>
                </div>
              )}
              {scenario.components.connectors.length > 0 && (
                <div>
                  <span className="scenario-components-label">{copy.connectors}</span>
                  <div className="scenario-chips">
                    {scenario.components.connectors.map(name => (
                      <span className="scenario-chip" key={name}>
                        {name}
                      </span>
                    ))}
                  </div>
                </div>
              )}
            </div>

            <div className="scenario-card-actions">
              <Button disabled={busyId !== null} onClick={() => void install(scenario)} size="sm">
                {busyId === scenario.id ? copy.installing : scenario.installed ? copy.installed : copy.install}
              </Button>
            </div>

            {(scenario.prompt || scenario.readme) && (
              <details className="scenario-details">
                <summary>{copy.details}</summary>
                {scenario.prompt && <pre>{scenario.prompt}</pre>}
                {scenario.readme && <div className="scenario-readme">{scenario.readme}</div>}
              </details>
            )}
          </article>
        ))}
      </div>
    </div>
  )
}
