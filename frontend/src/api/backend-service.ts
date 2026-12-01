import { request } from './client'
import { moduleMeta } from '@/data/modules'
import type { ActionResult, EntryRow, OverviewResult, PageResult } from '@/data/types'

export { moduleMeta }

export async function listEntries(
  key: string,
  filters: Record<string, string> = {},
): Promise<PageResult> {
  const query = new URLSearchParams(filters)
  query.set('size', '200')
  const items: EntryRow[] = []
  for (let page = 1; ; page++) {
    query.set('page', String(page))
    const response = await request(`/api/${key}?${query}`)
    if (!response.ok) throw new Error('业务数据读取失败')
    const result: PageResult = await response.json()
    items.push(...result.items)
    if (!result.items.length || items.length >= result.total) {
      return { ...result, items, total: items.length }
    }
  }
}

export async function createEntry(
  key: string,
  values: Record<string, string>,
): Promise<ActionResult> {
  const response = await request(`/api/${key}`, {
    method: 'POST',
    body: JSON.stringify({ values }),
  })
  return await response.json()
}

export async function runAction(
  key: string,
  id: number,
  action: string,
  values: Record<string, string> = {},
): Promise<ActionResult> {
  const response = await request(`/api/${key}/${id}/actions`, {
    method: 'POST',
    body: JSON.stringify({ action, values }),
  })
  return await response.json()
}

/** 探方先后顺序 + 未解决证据。 */
export type TrenchOrder = {
  探方: string
  暂扣: boolean
  暂扣说明: string
  待补材料: string
  顺序: string[]
  先后未定: string[]
  已核验关系: { 关系编号: string; 关系: string }[]
  未解决证据: { 关系编号: string; 关系: string; 状态: string; 说明: string }[]
}

export async function loadTrenchOrder(key: string, trench: string): Promise<TrenchOrder> {
  const response = await request(`/api/${key}/order?${new URLSearchParams({ trench })}`)
  if (!response.ok) throw new Error('探方顺序读取失败')
  return (await response.json()) as TrenchOrder
}

/** 凭据台账：已签发与已失效都保留，供签收回查。 */
export type CredentialRow = EntryRow & {
  凭据编号: string
  依据关系: string[]
  依据描述?: string[]
  失效原因?: string
}

export async function listCredentials(): Promise<CredentialRow[]> {
  const response = await request('/api/feature_relation/credentials?size=200')
  if (!response.ok) throw new Error('顺序凭据读取失败')
  const result: PageResult = await response.json()
  return result.items as CredentialRow[]
}

/** 按「探方 + 起始遗迹 + 结束遗迹」领取或复用一张相对顺序凭据。 */
export async function claimCredential(values: Record<string, string>): Promise<ActionResult> {
  const response = await request('/api/feature_relation/credentials', {
    method: 'POST',
    body: JSON.stringify({ values }),
  })
  return await response.json()
}

/** 回查一份已签收地层的顺序凭据是否仍可采用。 */
export async function checkReceipt(id: number): Promise<ActionResult> {
  const response = await request(`/api/stratum_record/${id}/receipt`)
  if (!response.ok) throw new Error('签收回查失败')
  return await response.json()
}

export async function downloadEntries(
  key: string,
  filters: Record<string, string> = {},
): Promise<void> {
  const query = new URLSearchParams(filters).toString()
  const response = await request(`/api/${key}/export?${query}`)
  if (!response.ok) throw new Error('业务数据导出失败')
  const url = URL.createObjectURL(await response.blob())
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = `${key}.csv`
  document.body.appendChild(anchor)
  anchor.click()
  document.body.removeChild(anchor)
  URL.revokeObjectURL(url)
}

export async function loadOverview(): Promise<OverviewResult> {
  const response = await request('/api/overview')
  if (!response.ok) throw new Error('运营概览读取失败')
  return await response.json()
}
