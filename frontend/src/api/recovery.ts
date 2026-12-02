/** 异常位置续办与回收交接工作台 API 封装。 */
import { request } from './client'

export type RecoveryJson = Record<string, any>

export type RecoveryOverview = {
  counts: Record<string, number>
  bucket_labels: Record<string, string>
  buckets: { key: string; label: string; items: RecoveryJson[] }[]
  cases: RecoveryJson[]
}

async function parseError(response: Response): Promise<Error> {
  let detail: unknown = null
  try {
    detail = await response.json()
  } catch {
    detail = null
  }
  const maybeDetail = detail as { detail?: { message?: string; code?: string } | string } | null
  const message =
    (typeof maybeDetail?.detail === 'object' && maybeDetail.detail?.message) ||
    (typeof maybeDetail?.detail === 'string' && maybeDetail.detail) ||
    `接口返回 ${response.status}，操作未确认`
  return new Error(message)
}

async function readJson<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await request(path, init)
  if (!response.ok) throw await parseError(response)
  return (await response.json()) as T
}

function post(path: string, body: RecoveryJson = {}): Promise<RecoveryJson> {
  return readJson<RecoveryJson>(`/api/recovery-workbench${path}`, {
    method: 'POST',
    body: JSON.stringify(body),
  })
}

export const recoveryApi = {
  overview: () => readJson<RecoveryOverview>('/api/recovery-workbench/overview'),
  getCase: (caseKey: string) =>
    readJson<{ ok: boolean; case: RecoveryJson }>(
      `/api/recovery-workbench/cases/${encodeURIComponent(caseKey)}`,
    ),
  deviceScope: (deviceCode: string) =>
    readJson<RecoveryJson>(
      `/api/recovery-workbench/devices/${encodeURIComponent(deviceCode)}/scope`,
    ),
  accept: (caseKey: string, body: RecoveryJson = {}) =>
    post(`/cases/${encodeURIComponent(caseKey)}/accept`, body),
  reconcile: (caseKey: string, body: RecoveryJson = {}) =>
    post(`/cases/${encodeURIComponent(caseKey)}/reconcile`, body),
  addPosition: (caseKey: string, body: RecoveryJson, late = false) =>
    post(
      `/cases/${encodeURIComponent(caseKey)}/${late ? 'late-anomalies' : 'positions'}`,
      body,
    ),
  submitEvidence: (caseKey: string, positionId: string, body: RecoveryJson) =>
    post(
      `/cases/${encodeURIComponent(caseKey)}/positions/${encodeURIComponent(positionId)}/evidence`,
      body,
    ),
  confirmPosition: (caseKey: string, positionId: string, body: RecoveryJson) =>
    post(
      `/cases/${encodeURIComponent(caseKey)}/positions/${encodeURIComponent(positionId)}/confirm`,
      body,
    ),
  recordConsent: (caseKey: string, body: RecoveryJson) =>
    post(`/cases/${encodeURIComponent(caseKey)}/pickup/consents`, body),
  decide: (caseKey: string, body: RecoveryJson) =>
    post(`/cases/${encodeURIComponent(caseKey)}/pickup/decide`, body),
  confirmPickup: (caseKey: string, body: RecoveryJson) =>
    post(`/cases/${encodeURIComponent(caseKey)}/pickup/confirm`, body),
  returnPickup: (caseKey: string, body: RecoveryJson) =>
    post(`/cases/${encodeURIComponent(caseKey)}/pickup/return`, body),
  submitWarehouse: (caseKey: string, body: RecoveryJson) =>
    post(`/cases/${encodeURIComponent(caseKey)}/warehouse/submissions`, body),
  signWarehouse: (caseKey: string, body: RecoveryJson) =>
    post(`/cases/${encodeURIComponent(caseKey)}/warehouse/sign`, body),
}
