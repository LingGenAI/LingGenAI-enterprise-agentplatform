import { useCallback, useEffect, useState } from "react";
import {
  createClientRelease,
  getClientVersions,
  setClientReleaseStatus,
  setClientVersionPolicy,
  type ClientRelease,
  type ClientVersionGovernance,
} from "@/lib/api";
import { DataTable, ErrorNote, Field, PageHeader } from "@/components/common";
import { useAuthError } from "./use-auth-error";

const EMPTY_RELEASE = { version: "", notes: "", download_url: "", sha256: "" };

function releaseLabel(status: string): { text: string; tone: string } {
  switch (status) {
    case "active":
      return { text: "正式版", tone: "ok" };
    case "canary":
      return { text: "灰度中", tone: "pending" };
    case "draft":
      return { text: "草稿", tone: "warn" };
    default:
      return { text: "已退役", tone: "warn" };
  }
}

/** 客户端版本：桌面客户端发布版本登记、灰度/回滚、最低支持版本门禁与版本分布看板。 */
export default function ClientVersionsPage() {
  const [data, setData] = useState<ClientVersionGovernance | null>(null);
  const [minVersion, setMinVersion] = useState("");
  const [releaseForm, setReleaseForm] = useState(EMPTY_RELEASE);
  const [canaryInputs, setCanaryInputs] = useState<Record<string, string>>({});
  const [notice, setNotice] = useState("");
  const { error, run, loading } = useAuthError();

  const reload = useCallback(
    () =>
      run(async () => {
        const result = await getClientVersions();
        setData(result);
        setMinVersion(result.policy.min_supported_version);
      }),
    [run],
  );
  useEffect(() => {
    void Promise.resolve().then(reload);
  }, [reload]);

  const releases = data?.releases ?? [];
  const summary = data?.summary;

  const changeStatus = (release: ClientRelease, status: string, percent?: number) =>
    run(async () => {
      const result = await setClientReleaseStatus(release.id, {
        status,
        canary_percent: percent,
      });
      setNotice(
        `版本 ${release.version} 已切换为「${releaseLabel(status).text}」` +
          (result.demoted.length ? `，原版本 ${result.demoted.join("、")} 自动退役` : ""),
      );
      await reload();
    });

  return (
    <div>
      <PageHeader title="客户端版本" />
      <ErrorNote message={error} />
      <p className="muted">
        治理桌面客户端版本：在控制台登记发布版本并设为正式版（同一时间仅一个正式版与一个灰度版），
        设置灰度比例按设备 ID 稳定分流；把旧版本重新设为正式版即回滚。客户端在
        <code>POST /api/devices/heartbeat</code> 上报版本并拿到目标版本；低于最低支持版本的设备，
        其任务拉取会被 403 拦截直到升级。
      </p>
      {notice && <p className="muted">{notice}</p>}

      {summary && (
        <div className="card">
          <h2>版本看板</h2>
          <p className="muted">
            在用设备 {summary.devices_total} 台 · 低于最低支持版本 {summary.devices_below_min} 台
            {summary.unknown_version ? ` · 未上报版本 ${summary.unknown_version} 台` : ""}
          </p>
          <DataTable loading={loading} headers={["客户端版本", "设备数", "状态"]}>
            {summary.by_version.map((point) => (
              <tr key={point.version}>
                <td>{point.version}</td>
                <td>{point.count}</td>
                <td>
                  {point.below_min ? (
                    <span className="badge warn">低于最低支持版本</span>
                  ) : (
                    <span className="badge ok">可用</span>
                  )}
                </td>
              </tr>
            ))}
          </DataTable>
        </div>
      )}

      <div className="card">
        <h2>最低支持版本</h2>
        <p className="muted">留空表示不启用门禁；版本号为纯数字点分（如 0.3.1），比较按段数字。</p>
        <form
          className="form-row"
          onSubmit={(event) => {
            event.preventDefault();
            void run(async () => {
              const result = await setClientVersionPolicy(minVersion.trim());
              setNotice(
                result.min_supported_version
                  ? `最低支持版本已设为 ${result.min_supported_version}`
                  : "已关闭最低版本门禁",
              );
              await reload();
            });
          }}
        >
          <Field label="最低支持版本">
            <input
              className="input"
              value={minVersion}
              onChange={(e) => setMinVersion(e.target.value)}
              placeholder="如 0.3.0；留空关闭门禁"
            />
          </Field>
          <button className="btn" type="submit" style={{ alignSelf: "end" }}>
            保存
          </button>
        </form>
      </div>

      <div className="card">
        <h2>登记客户端发布</h2>
        <form
          className="form-row"
          onSubmit={(event) => {
            event.preventDefault();
            void run(async () => {
              const result = await createClientRelease({
                version: releaseForm.version.trim(),
                notes: releaseForm.notes.trim(),
                download_url: releaseForm.download_url.trim(),
                sha256: releaseForm.sha256.trim(),
              });
              setNotice(`已登记 ${result.release.version}（草稿，需设为正式版或灰度版后才下发）`);
              setReleaseForm(EMPTY_RELEASE);
              await reload();
            });
          }}
        >
          <Field label="版本号">
            <input
              className="input"
              value={releaseForm.version}
              onChange={(e) => setReleaseForm({ ...releaseForm, version: e.target.value })}
              placeholder="如 0.3.1"
              required
            />
          </Field>
          <Field label="说明">
            <input
              className="input"
              value={releaseForm.notes}
              onChange={(e) => setReleaseForm({ ...releaseForm, notes: e.target.value })}
              placeholder="更新说明（可选）"
            />
          </Field>
          <Field label="下载地址">
            <input
              className="input"
              value={releaseForm.download_url}
              onChange={(e) => setReleaseForm({ ...releaseForm, download_url: e.target.value })}
              placeholder="https://…（可选）"
            />
          </Field>
          <Field label="SHA256">
            <input
              className="input"
              value={releaseForm.sha256}
              onChange={(e) => setReleaseForm({ ...releaseForm, sha256: e.target.value })}
              placeholder="安装包校验和（可选）"
            />
          </Field>
          <button className="btn" type="submit" style={{ alignSelf: "end" }}>
            登记
          </button>
        </form>
      </div>

      <DataTable
        loading={loading}
        empty={error ? "数据加载失败，请重试" : undefined}
        headers={["版本", "状态", "灰度比例", "说明", "下载地址", "操作"]}
      >
        {releases.map((release) => {
          const badge = releaseLabel(release.status);
          return (
            <tr key={release.id}>
              <td>{release.version}</td>
              <td>
                <span className={`badge ${badge.tone}`}>{badge.text}</span>
              </td>
              <td className="muted">
                {release.status === "canary" ? `${release.canary_percent}%` : "—"}
              </td>
              <td className="muted">{release.notes || "—"}</td>
              <td className="muted">{release.download_url || "—"}</td>
              <td>
                <div className="row-actions">
                  {release.status !== "active" && (
                    <button
                      className="btn small"
                      type="button"
                      onClick={() => void changeStatus(release, "active")}
                    >
                      设为正式版
                    </button>
                  )}
                  {release.status !== "canary" && (
                    <span className="form-row" style={{ gap: 4 }}>
                      <input
                        className="input"
                        style={{ width: 64 }}
                        value={canaryInputs[release.id] ?? "10"}
                        onChange={(e) =>
                          setCanaryInputs({ ...canaryInputs, [release.id]: e.target.value })
                        }
                        aria-label={`${release.version} 灰度比例`}
                        inputMode="numeric"
                      />
                      <button
                        className="btn small"
                        type="button"
                        onClick={() =>
                          void changeStatus(
                            release,
                            "canary",
                            Number(canaryInputs[release.id] ?? 10),
                          )
                        }
                      >
                        灰度 %
                      </button>
                    </span>
                  )}
                  {(release.status === "active" || release.status === "canary") && (
                    <button
                      className="btn small secondary"
                      type="button"
                      onClick={() => void changeStatus(release, "retired")}
                    >
                      退役
                    </button>
                  )}
                </div>
              </td>
            </tr>
          );
        })}
      </DataTable>
    </div>
  );
}
