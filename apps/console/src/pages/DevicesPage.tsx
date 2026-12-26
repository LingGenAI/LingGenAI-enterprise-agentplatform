import { useCallback, useEffect, useState } from "react";
import { DataTable, ErrorNote, PageHeader, StatusBadge } from "@/components/common";
import { listDevices, revokeDevice, type Device } from "@/lib/api";
import { useAuthError } from "./use-auth-error";

export default function DevicesPage() {
  const [rows, setRows] = useState<Device[] | null>(null);
  const [busy, setBusy] = useState(false);
  const { error, run } = useAuthError();
  const refresh = useCallback(async (id?: string) => {
    setBusy(true);
    await run(async () => {
      if (id) await revokeDevice(id);
      setRows((await listDevices()).devices);
    });
    setBusy(false);
  }, [run]);
  useEffect(() => { void refresh(); }, [refresh]);

  return (
    <div>
      <PageHeader title="设备管理" actions={
        <button className="btn secondary" disabled={busy} onClick={() => void refresh()}>刷新</button>
      } />
      <div className="card">
        <p className="muted">仅显示当前账号配对的设备。撤销后，该设备需要重新配对才能接收任务。</p>
        <ErrorNote message={error} />
        {busy && <p role="status">正在同步设备…</p>}
        {!busy && !error && rows?.length === 0 && <p>当前账号尚未配对设备。</p>}
        {rows && rows.length > 0 && (
          <DataTable headers={["设备名称", "平台", "状态", "配对时间", "最近访问", "操作"]}>
            {rows.map(device => (
              <tr key={device.id}>
                <td>{device.name}</td><td>{device.platform}</td>
                <td><StatusBadge status={device.status} /></td>
                <td>{new Date(device.paired_at).toLocaleString()}</td>
                <td>{device.last_seen_at ? new Date(device.last_seen_at).toLocaleString() : "尚未访问"}</td>
                <td>{device.status === "active" && (
                  <button className="btn danger small" disabled={busy} onClick={() => {
                    if (window.confirm(`撤销设备「${device.name}」的访问权限？`)) void refresh(device.id);
                  }}>撤销</button>
                )}</td>
              </tr>
            ))}
          </DataTable>
        )}
      </div>
    </div>
  );
}
