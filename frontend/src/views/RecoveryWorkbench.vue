<template>
  <section class="page recovery-page" data-testid="recovery-workbench">
    <header class="page-head">
      <div>
        <h2>异常续办与回收交接工作台</h2>
        <p class="page-desc">
          网络中断后先核对真实补证回执与异常状态；同一回收申请内分清 A/B、当前取件持有人和库岗唯一签收。
        </p>
      </div>
      <div class="page-actions rw-toolbar">
        <button class="btn" type="button" :disabled="loading" @click="reloadAll">刷新工作台</button>
        <button class="btn primary" type="button" :disabled="busy === 'reconcile' || !current" @click="reconcile">
          网络恢复并核对中断回执
        </button>
      </div>
    </header>

    <p v-if="notice" class="rw-notice" :class="notice.type === 'ok' ? 'rw-notice-ok' : 'rw-notice-err'" role="status">
      {{ notice.text }}
      <button class="rw-notice-close" type="button" @click="notice = null">×</button>
    </p>
    <p v-if="loading" class="rw-loading" role="status">正在读取回收单与可查回执…</p>

    <div class="stat-row rw-counts">
      <article class="stat-card"><span class="stat-label">未受理</span><strong class="stat-value">{{ overview?.counts.not_accepted ?? 0 }}</strong></article>
      <article class="stat-card rw-card-active"><span class="stat-label">已受理但未完成</span><strong class="stat-value">{{ overview?.counts.accepted ?? 0 }}</strong></article>
      <article class="stat-card rw-card-done"><span class="stat-label">已回收</span><strong class="stat-value">{{ overview?.counts.recovered ?? 0 }}</strong></article>
      <article class="stat-card"><span class="stat-label">当前选中单阻断项</span><strong class="stat-value">{{ current?.blocking_positions?.length ?? 0 }}</strong></article>
    </div>

    <div class="rw-buckets">
      <section v-for="bucket in overview?.buckets ?? []" :key="bucket.key" class="rw-bucket" :class="`rw-bucket-${bucket.key}`">
        <h3>{{ bucket.label }} <span class="rw-count-badge">{{ bucket.items.length }}</span></h3>
        <div class="rw-bucket-list">
          <button
            v-for="item in bucket.items"
            :key="item.case_no"
            type="button"
            class="rw-case-card"
            :class="{ 'rw-case-selected': selectedKey === item.case_no }"
            @click="selectCase(item.case_no)"
          >
            <span class="rw-case-no">{{ item.case_no }}</span>
            <span class="rw-case-title">{{ item.title }}</span>
            <span class="rw-case-meta">{{ item.device_code }} · {{ item.owner || '负责人未填' }}</span>
            <span class="rw-case-foot">
              <span>{{ item.progress.scope_closed }}/{{ item.progress.scope_total }} 范围办结</span>
              <span v-if="item.current_holder">当前持有人：{{ item.current_holder.actor }}（{{ item.current_holder.group }}）</span>
              <span v-else-if="bucket.key === 'accepted'">暂无当前取件回执</span>
              <span v-else-if="bucket.key === 'recovered'">实际签收：{{ item.actual_warehouse_receiver?.actual_pickup_actor }}</span>
              <span v-else>等待受理</span>
            </span>
          </button>
          <p v-if="!bucket.items.length" class="rw-empty">暂无单据</p>
        </div>
      </section>
    </div>

    <template v-if="current">
      <section class="rw-detail">
        <header class="rw-detail-head">
          <div>
            <h3>{{ current.title }}</h3>
            <div class="rw-keyline">
              <code>{{ current.case_no }}</code>
              <span class="status-badge" :class="`rw-status-${current.bucket}`">{{ current.status }}</span>
              <span class="rw-network" :class="current.network_state === 'recovered' ? 'rw-network-ok' : 'rw-network-lost'">
                位置记录链路：{{ current.network_state === 'recovered' ? '已恢复' : '曾中断/待核对' }}
              </span>
            </div>
          </div>
          <div class="rw-device-meta">
            <div><span>追踪设备</span><strong>{{ current.device.code }}（{{ current.device.name }}）</strong></div>
            <div><span>佩戴对象 / 负责人</span><strong>{{ current.device.wearer }} / {{ current.device.owner }}</strong></div>
            <div><span>交接点 / 库房</span><strong>{{ current.device.handoff_point }} / {{ current.device.warehouse }}</strong></div>
            <RouterLink class="link" :to="`/location_record?设备编号=${encodeURIComponent(current.device.code)}`">
              转回该设备的具体位置记录 →
            </RouterLink>
          </div>
        </header>

        <div class="rw-progress-strip">
          <div class="rw-progress-item" :class="{ done: current.progress.a_closed }">
            <b>A</b><span>{{ current.progress.a_closed ? 'A 已办结' : 'A 尚未办结' }}</span>
          </div>
          <div class="rw-progress-item" :class="{ done: current.progress.b_included }">
            <b>B</b><span>{{ current.progress.b_included ? 'B 已纳入原申请' : 'B 未纳入' }}</span>
          </div>
          <div class="rw-progress-item" :class="{ done: current.progress.b_closed }">
            <b>B</b><span>{{ current.progress.b_closed ? 'B 已办结' : 'B 尚未办结' }}</span>
          </div>
          <div class="rw-progress-item" :class="{ done: current.blocking_positions.length === 0 }">
            <b>阻</b><span>{{ current.blocking_positions.length ? `${current.blocking_positions.length} 项未办完` : '无未办结阻断' }}</span>
          </div>
          <div class="rw-progress-item" :class="{ done: !!current.warehouse?.signoff }">
            <b>库</b><span>{{ current.warehouse?.signoff ? '库岗已签收' : '尚未实际入库' }}</span>
          </div>
        </div>

        <div v-if="current.blocking_positions.length" class="rw-blockers">
          <strong>回收核对阻断：</strong>
          <span v-for="(blocker, index) in current.blocking_positions" :key="index" class="rw-blocker-tag">
            {{ blocker.position_id || `位置#${blocker.location_record_id}` }}：{{ blocker.reason }}
          </span>
        </div>

        <div class="rw-grid">
          <section class="rw-panel rw-positions-panel">
            <div class="rw-panel-head">
              <h4>须核异常位置与补点处置回执</h4>
              <span class="rw-hint">同一来源重复提交只返回原结果</span>
            </div>
            <article v-for="position in current.positions" :key="position.id" class="rw-position-card" :data-position="position.id">
              <header>
                <div>
                  <h5>{{ position.label }}</h5>
                  <p>{{ position.anomaly_summary }}</p>
                </div>
                <div class="rw-tags">
                  <span class="rw-tag" :class="position.status === 'closed' ? 'rw-tag-ok' : 'rw-tag-warn'">
                    {{ position.status === 'closed' ? '已办结' : position.status === 'field_verified' ? '现场已核验' : '待补证' }}
                  </span>
                  <span v-if="current.scope.added_position_ids?.includes(position.id)" class="rw-tag rw-tag-info">迟到 B 已并入原申请</span>
                  <span v-else-if="current.scope.original_position_ids?.includes(position.id)" class="rw-tag rw-tag-neutral">原回收范围</span>
                  <span v-else class="rw-tag rw-tag-danger">范围外阻断点</span>
                  <RouterLink v-if="position.location_record_id" class="link rw-location-link"
                    :to="`/location_record?设备编号=${encodeURIComponent(current.device.code)}&location_id=${position.location_record_id}`">
                    位置记录 #{{ position.location_record_id }}
                  </RouterLink>
                </div>
              </header>

              <div v-if="position.field_verification" class="rw-verification">
                <strong>现场核验：</strong>{{ position.field_verification.result }}
                <code>{{ position.field_verification.receipt_id }}</code>
                <span>{{ position.field_verification.actor }} / {{ position.field_verification.group }} / {{ position.field_verification.terminal_id }}</span>
              </div>

              <div v-if="position.evidence_receipts.length" class="rw-receipt-list">
                <div v-for="receipt in position.evidence_receipts" :key="receipt.receipt_id" class="rw-receipt">
                  <div class="rw-receipt-title">
                    <code>{{ receipt.receipt_id }}</code>
                    <span class="rw-delivery" :class="receipt.response_delivery === 'lost' ? 'rw-delivery-lost' : 'rw-delivery-ok'">
                      {{ receipt.response_delivery === 'lost' ? '响应曾丢失（已落库）' : '回执已送达' }}
                    </span>
                    <span v-if="receipt.duplicate" class="rw-tag rw-tag-info">重复来源未再生效</span>
                  </div>
                  <p><strong>实际采用来源：</strong>{{ receipt.source?.source_name || receipt.source }}</p>
                  <p v-if="receipt.source?.evidence_ref"><strong>补点凭证：</strong>{{ receipt.source.evidence_ref }}</p>
                  <p v-if="receipt.source?.note"><strong>来源说明：</strong>{{ receipt.source.note }}</p>
                  <p class="rw-receipt-meta">{{ receipt.actor }} / {{ receipt.group || '未填组' }} / {{ receipt.terminal_id || '未填终端' }} · {{ receipt.submitted_at }}</p>
                </div>
              </div>
              <p v-else class="rw-missing-source">来源还缺失：该点保持异常，不能进入回收通过。</p>

              <div v-if="position.status !== 'closed'" class="rw-evidence-form">
                <div class="rw-form-grid">
                  <label><span>提交人</span><input v-model="evidenceForms[position.id].actor" placeholder="甲/乙" /></label>
                  <label><span>组别</span><input v-model="evidenceForms[position.id].group" placeholder="甲组/乙组" /></label>
                  <label><span>终端编号</span><input v-model="evidenceForms[position.id].terminal_id" placeholder="手持终端编号" /></label>
                  <label class="rw-span-2"><span>真实来源名称</span><input v-model="evidenceForms[position.id].sourceName" placeholder="例如：乙组现场核验来源（二号采集点）" /></label>
                  <label class="rw-span-2"><span>补点凭证/回执引用</span><input v-model="evidenceForms[position.id].evidenceRef" placeholder="照片、核验单或凭证号" /></label>
                  <label class="rw-span-2"><span>来源说明</span><input v-model="evidenceForms[position.id].note" placeholder="采集点、坐标、现场核验情况" /></label>
                  <label class="rw-span-2"><span>客户端幂等键（可选）</span><input v-model="evidenceForms[position.id].idempotencyKey" placeholder="点击提交时生成的 request id" /></label>
                </div>
                <div class="rw-form-actions">
                  <button class="btn primary" type="button" :disabled="busy === `evidence-${position.id}`"
                    @click="submitEvidence(position, false)">提交补证并保留回执</button>
                  <button class="btn" type="button" :disabled="busy === `evidence-repeat-${position.id}`"
                    @click="submitEvidence(position, true)">再交同一份来源（幂等核对）</button>
                </div>
              </div>

              <div v-if="position.status !== 'closed'" class="rw-confirm-form">
                <label><span>值班员办理说明（必填）</span>
                  <textarea v-model="handlingNotes[position.id]" rows="2" placeholder="核对真实补证结果、采用来源和异常状态后填写"></textarea>
                </label>
                <button class="btn primary" type="button" :disabled="busy === `confirm-${position.id}`"
                  @click="confirmPosition(position)">核对通过并办结该异常位置</button>
              </div>
              <div v-else class="rw-disposition">
                <p><strong>办理说明：</strong>{{ position.handling_note }}</p>
                <p><strong>处置回执：</strong><code>{{ position.disposition_receipt_id }}</code> · 核验人 {{ position.verified_by }} · {{ position.closed_at }}</p>
              </div>
            </article>
          </section>

          <aside class="rw-side-column">
            <section class="rw-panel">
              <div class="rw-panel-head"><h4>同一次取件由谁持有</h4></div>
              <div v-if="current.current_holder" class="rw-holder-card">
                <span class="rw-holder-label">当前有效取件回执</span>
                <strong>{{ current.current_holder.actor }} · {{ current.current_holder.group }}</strong>
                <code>{{ current.current_holder.receipt_id }}</code>
                <p>{{ current.current_holder.terminal_id }} · {{ current.current_holder.location }} · {{ current.current_holder.confirmed_at }}</p>
              </div>
              <p v-else class="rw-empty">当前没有有效持有人；若甲组已交回，需等待乙组在原申请确认接续。</p>

              <div class="rw-decision-form">
                <span class="rw-field-label">工作台归属裁决（两组已同意二选一）</span>
                <label class="rw-radio"><input type="radio" value="keep_a" v-model="decision" /> 继续由甲组在交接点等候</label>
                <label class="rw-radio"><input type="radio" value="reassign_to_b" v-model="decision" /> 先确认甲交回，再由乙在原申请接续</label>
                <label class="rw-check"><input type="checkbox" v-model="consentConfirmed" /> 已核对甲、乙两组同意回执</label>
                <button class="btn primary" type="button" :disabled="busy === 'decision'" @click="decideAssignment">写入工作台裁决回执</button>
                <p v-if="current.pickup?.decision_receipt" class="rw-decision-receipt">
                  已裁决：{{ current.pickup.decision_receipt.decision_label }} <code>{{ current.pickup.decision_receipt.receipt_id }}</code>
                </p>
              </div>

              <div class="rw-form-actions rw-stack-actions">
                <button class="btn" type="button" :disabled="busy === 'return-a' || decision !== 'reassign_to_b' || current.current_holder?.group !== '甲组'"
                  @click="returnGroupA">甲组终端确认交回（旧回执失效）</button>
                <div class="rw-form-grid">
                  <label><span>接续人</span><input v-model="pickupForm.actor" /></label>
                  <label><span>组别</span><input v-model="pickupForm.group" /></label>
                  <label><span>终端</span><input v-model="pickupForm.terminal_id" /></label>
                </div>
                <button class="btn primary" type="button" :disabled="busy === 'pickup-b'" @click="confirmGroupBPickup">乙组在同一回收申请确认接续取件</button>
              </div>

              <div class="rw-receipt-list">
                <div v-for="receipt in current.pickup?.receipts ?? []" :key="receipt.receipt_id" class="rw-receipt rw-pickup-receipt">
                  <div class="rw-receipt-title">
                    <code>{{ receipt.receipt_id }}</code>
                    <span class="rw-tag" :class="receipt.status === 'valid' && receipt.is_current ? 'rw-tag-ok' : 'rw-tag-muted'">
                      {{ receipt.status === 'valid' && receipt.is_current ? '当前有效' : receipt.status === 'returned' ? '已交回/失效' : receipt.status }}
                    </span>
                  </div>
                  <p>{{ receipt.actor }}（{{ receipt.group }}） · {{ receipt.terminal_id }}</p>
                  <p class="rw-receipt-meta">{{ receipt.location }} · {{ receipt.confirmed_at }}{{ receipt.returned_at ? ` · 交回 ${receipt.returned_at}` : '' }}</p>
                </div>
              </div>
            </section>

            <section class="rw-panel">
              <div class="rw-panel-head"><h4>终端收库提交与库岗签收</h4></div>
              <div class="rw-form-actions rw-wrap-actions">
                <button class="btn" type="button" :disabled="busy === 'wh-a'" @click="submitGroupWarehouse('甲组', '甲', 'PDA-JIA-ROBO-01')">甲终端提交收库</button>
                <button class="btn" type="button" :disabled="busy === 'wh-b'" @click="submitGroupWarehouse('乙组', '乙', 'PDA-YI-ROBO-02')">乙终端提交收库</button>
              </div>
              <table v-if="(current.warehouse?.submissions ?? []).length" class="data-table rw-submission-table">
                <thead><tr><th>收库提交回执</th><th>终端/取件回执</th><th>签收选择</th></tr></thead>
                <tbody>
                  <tr v-for="submission in current.warehouse.submissions" :key="submission.submission_id">
                    <td><code>{{ submission.submission_id }}</code><br />{{ submission.actor }} / {{ submission.group }}</td>
                    <td>
                      <code>{{ submission.pickup_receipt_id || submission.terminal_verification_receipt_id || '无' }}</code>
                      <br />
                      <span :class="submission.signable ? 'rw-text-ok' : 'rw-text-err'">
                        {{ submission.signable ? '关联当前有效取件回执' : '非当前取件回执，签收将拦截' }}
                      </span>
                    </td>
                    <td>
                      <label class="rw-radio"><input type="radio" v-model="signSubmissionId" :value="submission.submission_id" /> 选此单</label>
                      <span v-if="submission.signoff_receipt_id" class="rw-text-ok">已签收 {{ submission.signoff_receipt_id }}</span>
                    </td>
                  </tr>
                </tbody>
              </table>
              <div class="rw-sign-form">
                <label><span>收库人员</span><input v-model="clerk" placeholder="库岗姓名" /></label>
                <button class="btn primary" type="button" :disabled="busy === 'sign' || !!current.warehouse?.signoff" @click="signWarehouse">
                  核对当前取件人终端回执并登记一次入库
                </button>
                <button v-if="current.warehouse?.signoff" class="btn" type="button" :disabled="busy === 'sign-replay'" @click="replaySignoff">
                  响应丢失后重新进入原回收，找回本次签收
                </button>
              </div>
              <div v-if="current.warehouse?.signoff" class="rw-signoff-card">
                <h5>实际入库签收回执（唯一）</h5>
                <p><code>{{ current.warehouse.signoff.receipt_id }}</code></p>
                <p>库岗：{{ current.warehouse.signoff.clerk }}；实际签收取件人：<strong>{{ current.warehouse.signoff.actual_pickup_actor }}（{{ current.warehouse.signoff.actual_pickup_group }}）</strong></p>
                <p>核对取件回执：<code>{{ current.warehouse.signoff.pickup_receipt_id }}</code> · {{ current.warehouse.signoff.signed_at }}</p>
              </div>
            </section>

            <section class="rw-panel">
              <div class="rw-panel-head"><h4>补报异常位置</h4></div>
              <div class="rw-form-grid">
                <label><span>位置编号（可空）</span><input v-model="reportForm.positionId" placeholder="如 C；迟到 B 种子已存在时可留空" /></label>
                <label><span>上报人/组</span><input v-model="reportForm.actor" /></label>
                <label class="rw-span-2"><span>位置标题</span><input v-model="reportForm.label" placeholder="如：另一采集点迟到异常 C" /></label>
                <label class="rw-span-2"><span>采集点</span><input v-model="reportForm.collectionPoint" /></label>
                <label class="rw-span-2"><span>异常说明</span><input v-model="reportForm.summary" rows="2" /></label>
                <label><span>组别</span><input v-model="reportForm.group" /></label>
                <label><span>终端</span><input v-model="reportForm.terminalId" /></label>
              </div>
              <div class="rw-form-actions">
                <button class="btn primary" type="button" :disabled="busy === 'report-late'" @click="reportPosition(true)">乙组补报迟到异常并并入原申请</button>
                <button class="btn" type="button" :disabled="busy === 'report-extra'" @click="reportPosition(false)">登记范围外未办异常（阻断回收）</button>
              </div>
            </section>
          </aside>
        </div>

        <section v-if="current.status === '已回收'" class="rw-panel rw-completed-panel">
          <div class="rw-panel-head">
            <h4>本次已完成回收实际采用的处置回执</h4>
            <span class="rw-hint">日后新发现位置不追溯计入本次依据</span>
          </div>
          <div class="rw-basis-grid">
            <article v-for="item in current.warehouse.signoff.adopted_dispositions ?? []" :key="item.disposition_receipt_id" class="rw-basis-card">
              <h5>异常 {{ item.position_id }}</h5>
              <p><code>{{ item.disposition_receipt_id }}</code></p>
              <p>来源回执：<code>{{ item.evidence_receipt_id }}</code></p>
              <p>实际采用：{{ item.adopted_source?.source_name }}</p>
              <p>办理说明：{{ item.handling_note }}</p>
              <p class="rw-receipt-meta">{{ item.actor }} · {{ item.created_at }}</p>
            </article>
          </div>
          <div v-if="current.later_discovered_positions?.length" class="rw-later">
            <strong>日后发现但不计入本次回收：</strong>
            <span v-for="later in current.later_discovered_positions" :key="later.location_record_id" class="rw-blocker-tag">
              位置记录 #{{ later.location_record_id }}（{{ later.recorded_at }}，{{ later.status }}）
            </span>
          </div>
        </section>

        <section class="rw-panel rw-timeline-panel">
          <div class="rw-panel-head"><h4>值班员回查：A/B 处置、办理说明、取件与签收轨迹</h4></div>
          <ol class="rw-timeline">
            <li v-for="(item, index) in current.receipt_timeline ?? []" :key="index">
              <time>{{ item.at }}</time>
              <div>
                <strong>{{ item.title }}</strong>
                <span v-if="item.actor"> · {{ item.actor }}</span>
                <code v-if="item.receipt_id" class="rw-timeline-receipt">{{ item.receipt_id }}</code>
                <p v-if="typeof item.detail === 'string'">{{ item.detail }}</p>
              </div>
            </li>
          </ol>
        </section>
      </section>
    </template>
  </section>
</template>

<script setup lang="ts">
import { reactive, ref } from 'vue'
import { useRoute } from 'vue-router'
import { recoveryApi, type RecoveryJson, type RecoveryOverview } from '@/api/recovery'

const route = useRoute()
const initialCase = typeof route.query.case === 'string' ? route.query.case : 'RC-20260523-CAM005'

const overview = ref<RecoveryOverview | null>(null)
const current = ref<RecoveryJson | null>(null)
const selectedKey = ref(initialCase)
const loading = ref(false)
const busy = ref('')
const notice = ref<{ type: 'ok' | 'err'; text: string } | null>(null)

const decision = ref<'keep_a' | 'reassign_to_b'>('keep_a')
const consentConfirmed = ref(true)
const clerk = ref('王库管')
const signSubmissionId = ref('')
const pickupForm = reactive({ actor: '乙', group: '乙组', terminal_id: 'PDA-YI-ROBO-02' })
const reportForm = reactive({
  positionId: '',
  label: '',
  collectionPoint: '罗布泊另一采集点',
  summary: '乙组从另一处采集点补报的迟到异常，需现场核验来源。',
  actor: '乙',
  group: '乙组',
  terminalId: 'PDA-YI-ROBO-02',
})
const evidenceForms = reactive<Record<string, {
  actor: string; group: string; terminal_id: string; sourceName: string;
  evidenceRef: string; note: string; idempotencyKey: string;
}>>({})
const handlingNotes = reactive<Record<string, string>>({})

function caseNo(): string {
  return String(current.value?.case_no || selectedKey.value)
}

function flash(type: 'ok' | 'err', text: string) {
  notice.value = { type, text }
}

function ensureForms(caseData: RecoveryJson) {
  for (const position of caseData.positions ?? []) {
    const id = String(position.id)
    if (!evidenceForms[id]) {
      const adopted = (position.evidence_receipts ?? []).find(
        (receipt: RecoveryJson) => receipt.receipt_id === position.adopted_receipt_id,
      ) ?? (position.evidence_receipts?.[0] ?? null)
      evidenceForms[id] = {
        actor: adopted?.actor || (id === 'A' ? '甲' : id === 'B' ? '乙' : '现场人员'),
        group: adopted?.group || (id === 'A' ? '甲组' : id === 'B' ? '乙组' : ''),
        terminal_id: adopted?.terminal_id || (id === 'A' ? 'PDA-JIA-ROBO-01' : id === 'B' ? 'PDA-YI-ROBO-02' : ''),
        sourceName: adopted?.source?.source_name || '',
        evidenceRef: adopted?.source?.evidence_ref || '',
        note: adopted?.source?.note || '',
        idempotencyKey: adopted?.idempotency_key || '',
      }
    }
    if (!handlingNotes[id]) handlingNotes[id] = position.handling_note || ''
  }
  if (caseData.pickup?.decision) decision.value = caseData.pickup.decision
  const submissions = caseData.warehouse?.submissions ?? []
  const signable = submissions.filter((item: RecoveryJson) => item.signable && !item.signoff_receipt_id)
  signSubmissionId.value = signable.at(-1)?.submission_id || submissions.at(-1)?.submission_id || ''
}

async function loadOverview() {
  overview.value = await recoveryApi.overview()
}

async function loadCase(key: string = selectedKey.value) {
  loading.value = true
  try {
    const result = await recoveryApi.getCase(key)
    current.value = result.case
    selectedKey.value = result.case.case_no
    ensureForms(result.case)
  } catch (error) {
    flash('err', error instanceof Error ? error.message : '回收单读取失败')
  } finally {
    loading.value = false
  }
}

async function reloadAll() {
  notice.value = null
  try {
    await Promise.all([loadOverview(), loadCase()])
  } catch (error) {
    flash('err', error instanceof Error ? error.message : '工作台刷新失败')
  }
}

async function selectCase(key: string) {
  selectedKey.value = key
  notice.value = null
  await loadCase(key)
}

async function runAction<T>(busyKey: string, action: () => Promise<T>, successMessage?: string) {
  busy.value = busyKey
  notice.value = null
  try {
    const result = await action() as RecoveryJson
    flash('ok', result?.message || successMessage || '操作已完成并写入可查回执')
    await Promise.all([loadOverview(), loadCase()])
    return result
  } catch (error) {
    flash('err', error instanceof Error ? error.message : '操作失败，可重试；幂等键不会生成重复结果')
    await loadOverview().catch(() => undefined)
    return null
  } finally {
    busy.value = ''
  }
}

async function reconcile() {
  await runAction('reconcile', () => recoveryApi.reconcile(caseNo(), { actor: '值班员' }))
}

async function submitEvidence(position: RecoveryJson, repeat: boolean) {
  const id = String(position.id)
  const form = evidenceForms[id]
  const source = {
    source_type: '手持终端现场补点',
    source_name: form.sourceName || `${id} 补证来源`,
    collection_point: position.collection_point || '',
    evidence_ref: form.evidenceRef,
    note: form.note,
  }
  const body: RecoveryJson = {
    actor: form.actor,
    group: form.group,
    terminal_id: form.terminal_id,
    source,
  }
  if (!repeat && form.idempotencyKey) body.idempotency_key = form.idempotencyKey
  await runAction(repeat ? `evidence-repeat-${id}` : `evidence-${id}`, () =>
    recoveryApi.submitEvidence(caseNo(), id, body),
  )
}

async function confirmPosition(position: RecoveryJson) {
  const id = String(position.id)
  await runAction(`confirm-${id}`, () =>
    recoveryApi.confirmPosition(caseNo(), id, {
      actor: '值班员',
      verifier_role: '值班员',
      handling_note: handlingNotes[id],
    }),
  )
}

async function decideAssignment() {
  await runAction('decision', () =>
    recoveryApi.decide(caseNo(), {
      decision: decision.value,
      consent_confirmed: consentConfirmed.value,
      actor: '回收工作台值班员',
    }),
  )
}

async function returnGroupA() {
  const receipt = current.value?.pickup?.receipts?.find(
    (item: RecoveryJson) => item.group === '甲组' && item.status === 'valid',
  ) || current.value?.current_holder
  await runAction('return-a', () =>
    recoveryApi.returnPickup(caseNo(), {
      pickup_receipt_id: receipt?.receipt_id,
      actor: '甲',
      group: '甲组',
      terminal_id: 'PDA-JIA-ROBO-01',
      note: '甲组已到取件交接点，确认将设备交回并使原取件回执失效。',
    }),
  )
}

async function confirmGroupBPickup() {
  await runAction('pickup-b', () =>
    recoveryApi.confirmPickup(caseNo(), { ...pickupForm, note: '乙组在同一原回收申请下接续本次取件。' }),
  )
}

async function submitGroupWarehouse(group: string, actor: string, terminalId: string) {
  await runAction(group === '甲组' ? 'wh-a' : 'wh-b', () =>
    recoveryApi.submitWarehouse(caseNo(), { actor, group, terminal_id: terminalId }),
  )
}

async function signWarehouse() {
  await runAction('sign', () =>
    recoveryApi.signWarehouse(caseNo(), {
      clerk: clerk.value,
      submission_id: signSubmissionId.value || undefined,
      idempotency_key: `ui-sign-${caseNo()}`,
    }),
  )
}

async function replaySignoff() {
  await runAction('sign-replay', () =>
    recoveryApi.signWarehouse(caseNo(), { clerk: clerk.value }),
  )
}

async function reportPosition(late: boolean) {
  const body: RecoveryJson = {
    position_id: reportForm.positionId || undefined,
    label: reportForm.label || (late ? '乙组补报迟到异常' : '范围外新发现异常'),
    collection_point: reportForm.collectionPoint,
    anomaly_summary: reportForm.summary,
    actor: reportForm.actor,
    reported_by: reportForm.actor,
    group: reportForm.group,
    terminal_id: reportForm.terminalId,
    field_verified: true,
    authorized_pickup: late,
  }
  await runAction(late ? 'report-late' : 'report-extra', () =>
    recoveryApi.addPosition(caseNo(), body, late),
  )
}

void reloadAll()
</script>

<style scoped>
.recovery-page { --rw-border: #cfdbd5; }
.rw-toolbar { display: flex; gap: 8px; flex-wrap: wrap; }
.rw-notice { padding: 10px 12px; border-radius: 8px; margin: 10px 0; display: flex; justify-content: space-between; gap: 12px; }
.rw-notice-ok { background: #dcfce7; color: #166534; border: 1px solid #86efac; }
.rw-notice-err { background: #fee2e2; color: #991b1b; border: 1px solid #fca5a5; }
.rw-notice-close { border: 0; background: transparent; font-size: 18px; cursor: pointer; color: inherit; }
.rw-loading { color: #50665e; }
.rw-counts { margin-top: 12px; }
.rw-card-active { border-top-color: #b45309; }
.rw-card-done { border-top-color: #15803d; }
.rw-buckets { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 14px; margin: 16px 0; }
.rw-bucket { background: #fff; border: 1px solid var(--rw-border); border-radius: 12px; padding: 12px; min-height: 220px; }
.rw-bucket h3 { margin: 0 0 10px; font-size: 15px; display: flex; align-items: center; gap: 8px; }
.rw-count-badge { background: #e6ede7; color: #173c32; border-radius: 999px; padding: 1px 9px; font-size: 12px; }
.rw-bucket-list { display: flex; flex-direction: column; gap: 8px; }
.rw-case-card { text-align: left; width: 100%; border: 1px solid var(--rw-border); background: #fbfdfb; border-radius: 10px; padding: 10px; cursor: pointer; display: flex; flex-direction: column; gap: 5px; color: inherit; }
.rw-case-card:hover { border-color: #175849; box-shadow: 0 4px 14px rgb(23 60 50 / 10%); }
.rw-case-selected { border-color: #175849; box-shadow: inset 0 0 0 2px #175849; background: #f0f7f2; }
.rw-case-no { font-family: monospace; font-size: 12px; color: #175849; font-weight: 700; }
.rw-case-title { font-size: 13px; font-weight: 600; line-height: 1.4; }
.rw-case-meta, .rw-case-foot { font-size: 12px; color: #50665e; }
.rw-case-foot { display: flex; flex-direction: column; gap: 2px; border-top: 1px dashed #d8e2dc; padding-top: 6px; }
.rw-detail { display: flex; flex-direction: column; gap: 14px; }
.rw-detail-head { background: #fff; border: 1px solid var(--rw-border); border-radius: 12px; padding: 16px; display: flex; justify-content: space-between; gap: 18px; flex-wrap: wrap; }
.rw-detail-head h3 { margin: 0 0 8px; font-size: 20px; }
.rw-keyline { display: flex; gap: 8px; align-items: center; flex-wrap: wrap; }
.rw-keyline code, .rw-receipt code, .rw-signoff-card code, .rw-basis-card code, .rw-timeline-receipt { font-family: "IBM Plex Mono", monospace; font-size: 12px; background: #f1f5f9; padding: 2px 5px; border-radius: 4px; }
.rw-network { font-size: 12px; padding: 3px 8px; border-radius: 999px; }
.rw-network-ok { background: #dcfce7; color: #166534; }
.rw-network-lost { background: #ffedd5; color: #9a3412; }
.rw-device-meta { display: grid; gap: 6px; font-size: 13px; min-width: 280px; }
.rw-device-meta div { display: grid; grid-template-columns: 96px 1fr; gap: 8px; }
.rw-device-meta span { color: #50665e; }
.rw-progress-strip { display: grid; grid-template-columns: repeat(5, minmax(0, 1fr)); gap: 8px; }
.rw-progress-item { background: #fff; border: 1px solid var(--rw-border); border-radius: 10px; padding: 10px; display: flex; align-items: center; gap: 8px; font-size: 12px; color: #64748b; }
.rw-progress-item b { width: 28px; height: 28px; border-radius: 50%; display: grid; place-items: center; background: #e2e8f0; color: #334155; flex: none; }
.rw-progress-item.done { border-color: #86efac; background: #f0fdf4; color: #166534; }
.rw-progress-item.done b { background: #22c55e; color: #fff; }
.rw-blockers { background: #fff1f2; border: 1px solid #fecdd3; color: #9f1239; border-radius: 10px; padding: 10px 12px; font-size: 13px; display: flex; gap: 8px; flex-wrap: wrap; align-items: center; }
.rw-blocker-tag { background: #ffe4e6; border: 1px solid #fda4af; border-radius: 6px; padding: 2px 8px; font-size: 12px; }
.rw-grid { display: grid; grid-template-columns: minmax(0, 1.55fr) minmax(320px, 0.9fr); gap: 14px; align-items: start; }
.rw-side-column { display: flex; flex-direction: column; gap: 14px; min-width: 0; }
.rw-panel { background: #fff; border: 1px solid var(--rw-border); border-radius: 12px; padding: 14px; }
.rw-panel-head { display: flex; justify-content: space-between; gap: 10px; align-items: center; margin-bottom: 12px; flex-wrap: wrap; }
.rw-panel-head h4 { margin: 0; font-size: 16px; }
.rw-hint { font-size: 12px; color: #50665e; }
.rw-position-card { border: 1px solid var(--rw-border); border-radius: 10px; padding: 12px; margin-bottom: 12px; background: #fcfdfc; }
.rw-position-card header { display: flex; justify-content: space-between; gap: 12px; }
.rw-position-card h5 { margin: 0 0 4px; font-size: 15px; }
.rw-position-card p { margin: 4px 0; font-size: 13px; line-height: 1.55; }
.rw-tags { display: flex; gap: 6px; flex-wrap: wrap; justify-content: flex-end; align-items: center; }
.rw-tag { display: inline-block; padding: 2px 8px; border-radius: 999px; font-size: 12px; background: #e2e8f0; color: #334155; white-space: nowrap; }
.rw-tag-ok { background: #dcfce7; color: #166534; }
.rw-tag-warn { background: #fef3c7; color: #92400e; }
.rw-tag-info { background: #dbeafe; color: #1d4ed8; }
.rw-tag-danger { background: #fee2e2; color: #991b1b; }
.rw-tag-muted { background: #e5e7eb; color: #6b7280; }
.rw-location-link { font-size: 12px; white-space: nowrap; }
.rw-verification { margin: 8px 0; padding: 8px 10px; background: #f0f7f2; border-radius: 8px; font-size: 12px; display: grid; gap: 4px; }
.rw-receipt-list { display: flex; flex-direction: column; gap: 8px; margin: 8px 0; }
.rw-receipt { border: 1px solid #e2e8f0; border-radius: 8px; padding: 9px 10px; background: #fff; }
.rw-receipt-title { display: flex; gap: 8px; align-items: center; flex-wrap: wrap; margin-bottom: 4px; }
.rw-receipt p { font-size: 12px; margin: 3px 0; line-height: 1.5; }
.rw-receipt-meta { color: #64748b; font-size: 12px; }
.rw-delivery { font-size: 11px; padding: 1px 7px; border-radius: 999px; }
.rw-delivery-ok { background: #dcfce7; color: #166534; }
.rw-delivery-lost { background: #ffedd5; color: #9a3412; }
.rw-missing-source { color: #991b1b; background: #fef2f2; padding: 8px; border-radius: 8px; font-size: 13px; }
.rw-form-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 8px; margin: 8px 0; }
.rw-form-grid label, .rw-sign-form label, .rw-confirm-form label { display: flex; flex-direction: column; gap: 4px; font-size: 12px; color: #50665e; }
.rw-form-grid input, .rw-sign-form input, .rw-confirm-form textarea { border: 1px solid #9eafa4; border-radius: 6px; padding: 8px; font: inherit; width: 100%; }
.rw-span-2 { grid-column: 1 / -1; }
.rw-form-actions { display: flex; gap: 8px; flex-wrap: wrap; margin-top: 8px; }
.rw-stack-actions { flex-direction: column; align-items: stretch; }
.rw-wrap-actions { margin-bottom: 10px; }
.rw-confirm-form { margin-top: 10px; padding-top: 10px; border-top: 1px dashed #d8e2dc; display: grid; gap: 8px; justify-items: start; }
.rw-disposition { margin-top: 10px; padding: 10px; background: #f0fdf4; border: 1px solid #bbf7d0; border-radius: 8px; }
.rw-disposition p { margin: 4px 0; font-size: 13px; }
.rw-holder-card { background: linear-gradient(135deg, #f0f7f2, #e6ede7); border: 1px solid #b7cfc0; border-radius: 10px; padding: 12px; display: grid; gap: 5px; }
.rw-holder-label { font-size: 12px; color: #50665e; }
.rw-holder-card strong { font-size: 17px; color: #173c32; }
.rw-holder-card p { margin: 0; font-size: 12px; color: #50665e; }
.rw-decision-form { margin: 12px 0; padding: 10px; border: 1px dashed #9eafa4; border-radius: 10px; display: grid; gap: 8px; }
.rw-field-label { font-size: 12px; color: #50665e; font-weight: 700; }
.rw-radio, .rw-check { display: flex; gap: 7px; align-items: center; font-size: 13px; color: #192e27; }
.rw-decision-receipt { font-size: 12px; color: #166534; margin: 0; }
.rw-pickup-receipt { background: #fbfdfc; }
.rw-submission-table { margin: 8px 0; font-size: 12px; }
.rw-submission-table .data-table th, .rw-submission-table .data-table td { padding: 7px 8px; }
.rw-text-ok { color: #15803d; font-weight: 600; }
.rw-text-err { color: #b42318; font-weight: 600; }
.rw-sign-form { display: grid; gap: 8px; margin-top: 10px; }
.rw-signoff-card { margin-top: 10px; padding: 12px; background: #f0fdf4; border: 1px solid #86efac; border-radius: 10px; }
.rw-signoff-card h5 { margin: 0 0 8px; }
.rw-signoff-card p { font-size: 13px; margin: 5px 0; }
.rw-completed-panel { background: #fbfefc; }
.rw-basis-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(260px, 1fr)); gap: 10px; }
.rw-basis-card { border: 1px solid #cfdbd5; border-radius: 10px; padding: 12px; background: #fff; }
.rw-basis-card h5 { margin: 0 0 8px; color: #175849; }
.rw-basis-card p { font-size: 12px; margin: 5px 0; line-height: 1.5; }
.rw-later { margin-top: 12px; padding: 10px; background: #fff7ed; border: 1px solid #fed7aa; border-radius: 8px; display: flex; gap: 8px; flex-wrap: wrap; align-items: center; font-size: 13px; }
.rw-timeline { list-style: none; margin: 0; padding: 0; max-height: 420px; overflow-y: auto; }
.rw-timeline li { display: grid; grid-template-columns: 150px 1fr; gap: 12px; padding: 9px 0; border-bottom: 1px solid #eef2ef; }
.rw-timeline time { font-family: monospace; font-size: 12px; color: #64748b; padding-top: 2px; }
.rw-timeline p { margin: 4px 0 0; font-size: 13px; color: #334155; line-height: 1.5; }
.rw-timeline-receipt { margin-left: 8px; }
.rw-empty { color: #64748b; font-size: 13px; }
@media (max-width: 1100px) {
  .rw-buckets { grid-template-columns: 1fr; }
  .rw-grid { grid-template-columns: 1fr; }
  .rw-progress-strip { grid-template-columns: repeat(2, 1fr); }
}
@media (max-width: 720px) {
  .rw-detail-head { display: block; }
  .rw-device-meta { min-width: 0; }
  .rw-position-card header { display: block; }
  .rw-tags { justify-content: flex-start; margin-top: 8px; }
  .rw-form-grid { grid-template-columns: 1fr; }
  .rw-timeline li { grid-template-columns: 1fr; gap: 2px; }
}
</style>
