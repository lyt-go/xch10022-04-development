<template>
  <section class="page" :data-module="meta.key">
    <header class="page-head">
      <div>
        <h2>{{ meta.name }}</h2>
        <p class="page-desc">{{ meta.desc }}</p>
      </div>
      <div class="page-actions">
        <button class="btn primary" data-testid="open-create" type="button" @click="openCreate">
          登记{{ meta.entity }}
        </button>
        <button class="btn" data-testid="export" type="button" @click="exportRows">
          导出{{ meta.name }}清单
        </button>
      </div>
    </header>

    <div class="stat-row">
      <article v-for="item in stats" :key="item.label" class="stat-card">
        <span class="stat-label">{{ item.label }}</span>
        <strong class="stat-value">{{ item.value }}</strong>
      </article>
    </div>

    <p class="status-legend">
      <span v-for="item in statusSummary" :key="item.status" class="legend-item">
        {{ item.status }}：{{ item.count }}
      </span>
    </p>

    <form class="filter-bar" @submit.prevent="reload">
      <label v-for="field in filterFields" :key="field" class="filter-item">
        <span>{{ field }}</span>
        <input v-model="filters[field]" :data-testid="`filter-${field}`" :placeholder="`按${field}检索`" />
      </label>
      <button class="btn" data-testid="query" type="submit">查询</button>
      <button class="btn ghost" data-testid="reset" type="button" @click="resetFilters">重置条件</button>
    </form>

    <section v-if="meta.features?.includes('order')" class="order-panel" data-testid="order-panel">
      <form class="order-bar" @submit.prevent="loadOrder">
        <label class="filter-item">
          <span>探方顺序</span>
          <input v-model="trench" data-testid="order-trench" placeholder="如 H17" />
        </label>
        <button class="btn" data-testid="order-load" type="submit">查看顺序</button>
        <label v-if="meta.key === 'stratum_record'" class="filter-item">
          <span>本次复核凭据</span>
          <input v-model="reviewCredential" data-testid="review-credential" placeholder="如 CRED-0001" />
        </label>
        <span v-if="orderMessage" class="order-note" data-testid="order-note">{{ orderMessage }}</span>
      </form>
      <div v-if="order" class="order-body" data-testid="order-body">
        <p class="order-line">
          <strong>{{ order.探方 }}</strong> 由早到晚：
          <span v-if="order.顺序.length" class="order-chain">{{ order.顺序.join(' → ') }}</span>
          <span v-else class="order-empty">暂无可判定的先后</span>
        </p>
        <p v-if="order.先后未定?.length" class="order-empty" data-testid="order-undetermined">
          先后未定（不进凭据判断）：{{ order.先后未定.join('、') }}
        </p>
        <p v-if="order.暂扣" class="order-hold" data-testid="order-hold">
          局部暂扣：{{ order.暂扣说明 }}；场地还缺 {{ order.待补材料 }}，补件后可继续办理。
        </p>
        <p v-if="order.暂扣" class="order-empty" data-testid="order-recheckable">
          已签发的相对顺序凭据与历史签收仍可回查，暂扣只冻结新增关系和新签发凭据。
        </p>
        <ul class="order-list">
          <li v-for="item in order.已核验关系" :key="item.关系编号">
            {{ item.关系编号 }} · {{ item.关系 }}
          </li>
        </ul>
        <div v-if="order.未解决证据.length" class="order-unresolved" data-testid="order-unresolved">
          <span>未解决证据：</span>
          <span v-for="item in order.未解决证据" :key="item.关系编号">
            {{ item.关系编号 }} · {{ item.关系 }} · {{ item.状态 }}<template v-if="item.说明">（{{ item.说明 }}）</template>
          </span>
        </div>
      </div>
    </section>

    <section v-if="meta.features?.includes('credentials')" class="order-panel" data-testid="credential-panel">
      <header class="order-head">
        <strong>相对顺序凭据</strong>
        <button class="btn ghost" type="button" data-testid="credential-refresh" @click="loadCredentials">刷新</button>
      </header>
      <form class="order-bar" @submit.prevent="submitClaim">
        <label class="filter-item">
          <span>所属探方</span>
          <input v-model="claim.所属探方" data-testid="claim-trench" placeholder="如 H17" />
        </label>
        <label class="filter-item">
          <span>较早遗迹</span>
          <input v-model="claim.前序遗迹" data-testid="claim-earlier" placeholder="如 B" />
        </label>
        <label class="filter-item">
          <span>较晚遗迹</span>
          <input v-model="claim.后序遗迹" data-testid="claim-later" placeholder="如 A" />
        </label>
        <button class="btn primary" type="submit" data-testid="claim-submit">领取顺序凭据</button>
      </form>
      <table class="data-table">
        <thead>
          <tr><th>凭据编号</th><th>所属探方</th><th>顺序表述</th><th>依据关系</th><th>状态</th><th>失效原因</th></tr>
        </thead>
        <tbody>
          <tr v-for="item in credentials" :key="item.凭据编号" :data-testid="`credential-${item.凭据编号}`">
            <td>{{ item.凭据编号 }}</td>
            <td>{{ item.所属探方 }}</td>
            <td>{{ item.顺序表述 }}</td>
            <td>{{ (item.依据关系 || []).join('、') }}</td>
            <td>{{ item.status }}</td>
            <td>{{ item.失效原因 || '—' }}</td>
          </tr>
          <tr v-if="!credentials.length"><td colspan="6" class="empty-state">还没有签发的相对顺序凭据</td></tr>
        </tbody>
      </table>
    </section>

    <div class="table-scroll"><table class="data-table">
      <thead>
        <tr>
          <th v-for="column in meta.fields" :key="column">{{ column }}</th>
          <th>当前状态</th>
          <th>可执行动作</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="row in rows" :key="String(row.id)" :data-testid="`row-${row.id}`" :data-status="String(row.status)">
          <td v-for="column in meta.fields" :key="column">{{ row[column] ?? '—' }}</td>
          <td>{{ row.status }}</td>
          <td class="row-actions">
            <button
              v-for="action in meta.actions"
              :key="action"
              class="link"
              type="button"
              :data-testid="`action-${row.id}-${action}`"
              @click="runAction(action, row)"
            >
              {{ action }}
            </button>
            <button
              v-if="meta.key === 'stratum_record' && row.status === '已复核'"
              class="link"
              type="button"
              :data-testid="`receipt-${row.id}`"
              @click="checkRowReceipt(row)"
            >
              回查签收凭据
            </button>
          </td>
        </tr>
        <tr v-if="!rows.length">
          <td :colspan="meta.fields.length + 2" class="empty-state">
            暂无{{ meta.name }}数据，可先登记{{ meta.entity }}
          </td>
        </tr>
      </tbody>
    </table></div>

    <div v-if="showCreate" class="modal-backdrop" data-testid="create-modal">
      <form class="modal" @submit.prevent="submitCreate">
        <h3>登记{{ meta.entity }}</h3>
        <label v-for="field in meta.fields" :key="field" class="create-field">
          <span>{{ field }}</span>
          <input v-model="createValues[field]" :data-testid="`create-${field}`" :required="meta.fields.slice(0, 3).includes(field)" />
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="showCreate = false">取消</button>
          <button class="btn primary" data-testid="submit-create" type="submit" :disabled="creating">
            {{ creating ? '提交中…' : '确认登记' }}
          </button>
        </div>
      </form>
    </div>

    <footer class="page-foot">
      <span>共 {{ total }} 条{{ meta.name }}记录</span>
      <span v-if="infoMessage" class="info-text" data-testid="info">{{ infoMessage }}</span>
      <span v-if="errorMessage" class="error-text">{{ errorMessage }}</span>
    </footer>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

import {
  checkReceipt,
  createEntry,
  downloadEntries,
  claimCredential,
  listCredentials,
  listEntries,
  loadTrenchOrder,
  moduleMeta,
  runAction as applyAction,
} from '@/api/backend-service'
import type { CredentialRow, TrenchOrder } from '@/api/backend-service'
import type { EntryRow } from '@/data/types'

const props = defineProps<{ moduleKey: string }>()
const meta = moduleMeta(props.moduleKey)
const rows = ref<EntryRow[]>([])
const total = ref(0)
const errorMessage = ref('')
const filters = ref<Record<string, string>>({})
const filterFields = meta.fields.slice(0, 3)
const showCreate = ref(false)
const creating = ref(false)
const createValues = ref<Record<string, string>>({})
const infoMessage = ref('')
const trench = ref('')
const order = ref<TrenchOrder | null>(null)
const orderMessage = ref('')
const credentials = ref<CredentialRow[]>([])
const claim = ref({ 所属探方: '', 前序遗迹: '', 后序遗迹: '' })
const reviewCredential = ref('')
const stats = computed(() => [
  { label: meta.metrics[0], value: total.value },
  { label: meta.metrics[1], value: rows.value.filter((row) => row.status === meta.statuses[1]).length },
  {
    label: meta.metrics[2],
    value: rows.value.filter((row) => row.status === (meta.statuses.includes('已确认') ? '已确认' : meta.statuses[meta.statuses.length - 1])).length,
  },
])
const statusSummary = computed(() =>
  meta.statuses.map((status) => ({
    status,
    count: rows.value.filter((row) => String(row.status) === status).length,
  })),
)

function resetFilters() {
  filters.value = {}
  void reload()
}

async function exportRows() {
  errorMessage.value = ''
  try {
    await downloadEntries(meta.key, filters.value)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '导出失败'
  }
}

function openCreate() {
  createValues.value = Object.fromEntries(meta.fields.map((field) => [field, '']))
  errorMessage.value = ''
  showCreate.value = true
}

async function submitCreate() {
  creating.value = true
  errorMessage.value = ''
  try {
    const result = await createEntry(meta.key, createValues.value)
    if (!result.ok) throw new Error(result.message)
    showCreate.value = false
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '登记失败'
  } finally {
    creating.value = false
  }
}

async function runAction(action: string, row: EntryRow) {
  errorMessage.value = ''
  try {
    const values = action === '提交复核' ? reviewValues(row) : {}
    const result = await applyAction(meta.key, Number(row.id), action, values)
    if (!result.ok) throw new Error(result.message)
    infoMessage.value = result.message
    await reload()
    if (meta.features?.includes('credentials')) await loadCredentials()
    if (meta.features?.includes('order') && order.value) await loadOrder()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '操作失败'
  }
}

/** 地层提交复核必须带顺序凭据：优先用面板填写，其次用行上已签收的编号。 */
function reviewValues(row: EntryRow): Record<string, string> {
  const values: Record<string, string> = {}
  // 优先用面板里填写的凭据，其次用该行上次签收留下的编号。
  const code = reviewCredential.value.trim() || String(row['顺序凭据'] || '')
  if (code) values['顺序凭据'] = code
  values['记录人'] = String(row['记录人'] || '')
  return values
}

async function loadOrder() {
  if (!trench.value.trim()) return
  orderMessage.value = ''
  try {
    order.value = await loadTrenchOrder(meta.key, trench.value.trim())
    if (order.value.暂扣) {
      orderMessage.value = `局部暂扣中，场地还缺 ${order.value.待补材料 || '待补材料'}`
    }
  } catch (error) {
    order.value = null
    orderMessage.value = error instanceof Error ? error.message : '探方顺序读取失败'
  }
}

async function loadCredentials() {
  if (!meta.features?.includes('credentials')) return
  try {
    credentials.value = await listCredentials()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '顺序凭据读取失败'
  }
}

async function submitClaim() {
  errorMessage.value = ''
  try {
    const result = await claimCredential({ ...claim.value, 经办人: '层位员' })
    if (!result.ok) throw new Error(result.message)
    infoMessage.value = result.message
    await loadCredentials()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '领取顺序凭据失败'
  }
}

async function checkRowReceipt(row: EntryRow) {
  errorMessage.value = ''
  try {
    const result = await checkReceipt(Number(row.id))
    infoMessage.value = result.message
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '签收回查失败'
  }
}

let requestNumber = 0
async function reload() {
  const current = ++requestNumber
  errorMessage.value = ''
  try {
    const payload = await listEntries(meta.key, filters.value)
    if (current !== requestNumber) return
    rows.value = payload.items
    total.value = payload.total
  } catch (error) {
    if (current === requestNumber) errorMessage.value = error instanceof Error ? error.message : '业务列表读取失败'
  }
}

onMounted(async () => {
  await reload()
  if (meta.features?.includes('order')) trench.value = defaultTrench()
  if (meta.features?.includes('credentials')) await loadCredentials()
})

function defaultTrench(): string {
  const first = rows.value.find((row) => row['所属探方'])
  return first ? String(first['所属探方']) : ''
}
</script>
