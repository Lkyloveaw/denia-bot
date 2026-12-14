<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useApi } from '../../api/useApi'
import { useConfirm } from '../../composables/useConfirm'
import { useToast } from '../../composables/useToast'
import AppButton from '../../components/ui/AppButton.vue'
import AppField from '../../components/ui/AppField.vue'
import EmptyState from '../../components/ui/EmptyState.vue'
import Listbox from '../../components/ui/Listbox.vue'
import SectionCard from '../../components/ui/SectionCard.vue'
import type { ListboxOption } from '../../components/ui/types'

type GroupRow = { group_id: string; enabled: boolean }
type Topic = { term: string; count: number }
type Speaker = { user_id: string; display_name: string; count: number }
type GroupView = { enabled: boolean; topics: Topic[]; speakers: Speaker[] }
type Action = '开' | '关' | '清除'

const api = useApi()
const toast = useToast()
const { ask } = useConfirm()

const groups = ref<GroupRow[]>([])
const extraGroups = ref<GroupRow[]>([])
const selectedGroup = ref('')
const manualGroup = ref('')
const groupLoading = ref(false)
const busy = ref(false)
const pageError = ref('')
const statusText = ref('暂无群统计')
const view = ref<GroupView | null>(null)
const loadedGroup = ref('')
let groupRequest = 0
let groupController: AbortController | null = null

const options = computed<ListboxOption[]>(() => {
  const merged = [...groups.value]
  for (const extra of extraGroups.value) {
    if (!merged.some((group) => group.group_id === extra.group_id)) merged.push(extra)
  }
  return merged.map((group) => ({
    value: group.group_id,
    label: `${group.group_id}${group.enabled ? '（开启）' : '（关闭）'}`,
  }))
})
const target = computed(() => manualGroup.value.trim() || selectedGroup.value)
const enabled = computed(() => view.value?.enabled === true)
const topics = computed(() => view.value?.topics ?? [])
const speakers = computed(() => view.value?.speakers ?? [])
const topicMax = computed(() => Math.max(...topics.value.map((topic) => topic.count), 1))
const speakerMax = computed(() => Math.max(...speakers.value.map((speaker) => speaker.count), 1))
const cloud = computed(() =>
  topics.value.map((topic) => ({
    ...topic,
    size: Math.round((14 + 16 * Math.sqrt(topic.count / topicMax.value)) * 10) / 10,
  })),
)
const emptyMessage = computed(() => {
  if (!loadedGroup.value) return '选择群聊后查看话题'
  if (!enabled.value) return '该群的话题统计已关闭'
  if (!topics.value.length) return '暂时还没有话题，等待群里产生更多聊天后再来看看'
  return ''
})

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null
}

function errorText(exc: unknown, fallback: string): string {
  return exc instanceof Error && exc.message ? exc.message : fallback
}

function validGroup(value: string): boolean {
  return /^[0-9]{1,20}$/.test(value) && /[1-9]/.test(value)
}

function parseGroups(value: unknown): GroupRow[] {
  if (!isRecord(value) || !Array.isArray(value.groups)) return []
  const rows: GroupRow[] = []
  for (const entry of value.groups) {
    if (!isRecord(entry)) continue
    const groupId = typeof entry.group_id === 'string' ? entry.group_id.trim() : ''
    if (!groupId) continue
    rows.push({ group_id: groupId, enabled: entry.enabled === true })
  }
  return rows
}

function parseGroup(raw: unknown): GroupView {
  const value = isRecord(raw) ? raw : {}
  const topics: Topic[] = []
  if (Array.isArray(value.topics)) {
    for (const entry of value.topics) {
      if (!Array.isArray(entry) || entry.length < 2) continue
      const term = typeof entry[0] === 'string' ? entry[0].trim() : ''
      const count = Math.floor(Number(entry[1]))
      if (!term || !Number.isFinite(count) || count <= 0) continue
      topics.push({ term, count })
    }
  }
  const speakers: Speaker[] = []
  if (Array.isArray(value.speakers)) {
    for (const entry of value.speakers) {
      if (!isRecord(entry)) continue
      const userId = entry.user_id === undefined ? '' : String(entry.user_id).trim()
      const count = Math.floor(Number(entry.count))
      if (!userId || !Number.isFinite(count) || count <= 0) continue
      speakers.push({
        user_id: userId,
        display_name: typeof entry.display_name === 'string' ? entry.display_name.trim() : '',
        count,
      })
    }
  }
  return { enabled: value.enabled === true, topics, speakers }
}

function syncExtraGroup(groupId: string, groupEnabled: boolean): void {
  if (groups.value.some((group) => group.group_id === groupId)) {
    groups.value = groups.value.map((group) =>
      group.group_id === groupId ? { ...group, enabled: groupEnabled } : group,
    )
    return
  }
  const existing = extraGroups.value.some((group) => group.group_id === groupId)
  const merged = existing
    ? extraGroups.value.map((group) =>
        group.group_id === groupId ? { ...group, enabled: groupEnabled } : group,
      )
    : [...extraGroups.value, { group_id: groupId, enabled: groupEnabled }]
  extraGroups.value = merged
}

async function loadGroups(): Promise<void> {
  try {
    groups.value = parseGroups(await api.get<unknown>('/api/state'))
  } catch (exc) {
    pageError.value = errorText(exc, '群列表加载失败')
  }
}

async function loadGroup(id = target.value, select = true): Promise<void> {
  const groupId = id.trim()
  groupController?.abort()
  groupController = null
  const request = ++groupRequest
  pageError.value = ''
  if (!groupId) {
    groupLoading.value = false
    view.value = null
    loadedGroup.value = ''
    statusText.value = '暂无群统计'
    return
  }
  if (!validGroup(groupId)) {
    groupLoading.value = false
    pageError.value = '群号无效'
    return
  }
  const controller = new AbortController()
  groupController = controller
  groupLoading.value = true
  try {
    const data = parseGroup(
      await api.get<unknown>(`/api/group/${encodeURIComponent(groupId)}`, controller.signal),
    )
    if (request !== groupRequest) return
    view.value = data
    loadedGroup.value = groupId
    statusText.value = data.enabled ? '统计已开启，最近约 7 天' : '统计已关闭'
    syncExtraGroup(groupId, data.enabled)
    if (select) {
      selectedGroup.value = groupId
      manualGroup.value = ''
    }
  } catch (exc) {
    if (request !== groupRequest || controller.signal.aborted) return
    pageError.value = errorText(exc, '群话题加载失败')
    view.value = null
    loadedGroup.value = groupId
  } finally {
    if (request === groupRequest) groupLoading.value = false
  }
}

function selectGroup(value: string): void {
  selectedGroup.value = value
  manualGroup.value = ''
  void loadGroup(value, false)
}

function loadManual(): void {
  void loadGroup(manualGroup.value, true)
}

async function refreshAll(): Promise<void> {
  pageError.value = ''
  await loadGroups()
  if (target.value.trim()) await loadGroup(target.value, false)
}

async function act(action: Action): Promise<void> {
  const group = target.value.trim()
  if (!group) {
    pageError.value = '请先选择或输入群号'
    return
  }
  if (!validGroup(group)) {
    pageError.value = '群号无效'
    return
  }
  if (action === '清除') {
    const ok = await ask({
      title: '清除话题统计',
      message: `清除群 ${group} 的话题与发言统计？该操作不可撤销。`,
      confirmText: '清除',
      danger: true,
    })
    if (!ok) return
  }
  busy.value = true
  pageError.value = ''
  try {
    const value = await api.post<unknown>('/api/topic', { group, action })
    const accepted =
      isRecord(value) && typeof value.group === 'string' && value.group ? value.group : group
    manualGroup.value = ''
    toast.push(
      `${action === '开' ? '已开启' : action === '关' ? '已关闭' : '已清除'}群 ${accepted} 的话题统计`,
      'success',
    )
    await loadGroups()
    await loadGroup(accepted, true)
  } catch (exc) {
    pageError.value = errorText(exc, '操作失败')
  } finally {
    busy.value = false
  }
}

onMounted(() => {
  void loadGroups()
})
</script>

<template>
  <section class="topics-page" data-test="topics-page">
    <SectionCard
      title="群话题"
      description="了解各群近期在聊什么，按群控制统计；关键词来自最近约 7 天。"
      icon="◉"
    >
      <template #actions>
        <AppButton :disabled="groupLoading || busy" data-test="topics-refresh" @click="refreshAll">
          刷新
        </AppButton>
      </template>

      <div class="group-toolbar">
        <AppField id="topics-groups" label="群聊" hint="已纳入统计的群；也可以在右侧直接输入群号。">
          <Listbox
            :model-value="selectedGroup"
            :options="options"
            label="选择群聊"
            @update:model-value="selectGroup"
          />
        </AppField>
        <form class="manual" @submit.prevent="loadManual()">
          <AppField id="topics-manual" label="群号" hint="1–20 位数字；前导零按不同群处理。">
            <input
              id="topics-manual"
              v-model="manualGroup"
              inputmode="numeric"
              maxlength="20"
              placeholder="或输入群号"
              autocomplete="off"
              data-test="topics-manual"
            />
          </AppField>
          <AppButton type="submit" :disabled="groupLoading" data-test="topics-load">
            查看
          </AppButton>
        </form>
      </div>

      <div class="group-actions">
        <AppButton :disabled="busy" data-test="topics-open" @click="act('开')">开启统计</AppButton>
        <AppButton :disabled="busy" data-test="topics-close" @click="act('关')">关闭统计</AppButton>
        <AppButton
          variant="danger"
          :disabled="busy"
          data-test="topics-clear"
          @click="act('清除')"
        >
          清除统计
        </AppButton>
      </div>

      <p v-if="pageError" class="error" role="alert" data-test="topics-error">{{ pageError }}</p>
      <p class="status-line" role="status" data-test="topics-status">
        {{ statusText }}<span v-if="groupLoading"> · 加载中…</span>
      </p>

      <div class="topic-visuals">
        <div class="topic-heading">
          <h3>近期关键词</h3>
          <small>最近约 7 天</small>
        </div>
        <div class="topic-cloud" data-test="topic-cloud">
          <EmptyState v-if="emptyMessage" :title="emptyMessage" />
          <template v-else>
            <span
              v-for="word in cloud"
              :key="word.term"
              class="topic-word"
              :style="{ fontSize: `${word.size}px` }"
              :title="`${word.term}：${word.count} 条消息`"
            >
              {{ word.term }}
            </span>
          </template>
        </div>
        <ol v-if="enabled && topics.length" class="topic-ranking" data-test="topic-ranking">
          <li v-for="(topic, index) in topics" :key="topic.term">
            <span class="topic-rank">{{ String(index + 1).padStart(2, '0') }}</span>
            <span class="topic-label">{{ topic.term }}</span>
            <span class="topic-bar" aria-hidden="true">
              <span class="topic-fill" :style="{ width: `${(100 * topic.count) / topicMax}%` }" />
            </span>
            <span class="topic-count">{{ topic.count }} 条</span>
          </li>
        </ol>
      </div>

      <div v-if="enabled" class="topic-visuals">
        <div class="topic-heading">
          <h3>发言排行</h3>
          <small>最近约 7 天 · {{ loadedGroup }}</small>
        </div>
        <p v-if="!speakers.length" class="topic-empty" data-test="speaker-empty">
          暂无发言统计。
        </p>
        <ol v-else class="topic-ranking" data-test="speaker-ranking">
          <li v-for="(speaker, index) in speakers" :key="speaker.user_id">
            <span class="topic-rank">{{ String(index + 1).padStart(2, '0') }}</span>
            <span class="topic-label">
              {{ speaker.display_name ? `${speaker.display_name} (${speaker.user_id})` : speaker.user_id }}
            </span>
            <span class="topic-bar" aria-hidden="true">
              <span
                class="topic-fill"
                :style="{ width: `${(100 * speaker.count) / speakerMax}%` }"
              />
            </span>
            <span class="topic-count">{{ speaker.count }} 条</span>
          </li>
        </ol>
      </div>
    </SectionCard>
  </section>
</template>

<style scoped>
.group-toolbar {
  display: grid;
  grid-template-columns: minmax(0, 1.2fr) minmax(0, 1fr);
  gap: var(--gap-grid);
  align-items: start;
}
.manual {
  display: flex;
  gap: 10px;
  align-items: end;
}
.manual :deep(.field) {
  flex: 1;
}
.group-actions {
  display: flex;
  gap: 10px;
  flex-wrap: wrap;
  margin-top: 14px;
}
.group-actions :deep(.btn) {
  flex: 0 1 auto;
}
.error {
  margin: 10px 0 0;
  color: var(--danger);
  font-size: var(--fs-13);
}
.topic-visuals {
  margin-top: 22px;
  border-top: 1px solid var(--line);
  padding-top: 22px;
}
.topic-heading {
  display: flex;
  justify-content: space-between;
  align-items: baseline;
  gap: 12px;
}
.topic-heading h3 {
  margin: 0;
}
.topic-heading small {
  color: var(--muted);
  font-size: var(--fs-12);
}
.topic-cloud {
  min-height: 150px;
  display: flex;
  align-content: center;
  justify-content: center;
  align-items: baseline;
  flex-wrap: wrap;
  gap: 10px 19px;
  padding: 25px 18px;
  margin: 14px 0 24px;
  background-color: var(--surface-2);
  border: 1px solid var(--line-soft);
  border-radius: var(--r-12);
}
.topic-word {
  color: var(--text-topic);
  line-height: 1.4;
  overflow-wrap: anywhere;
}
.topic-word:nth-child(4n + 2) {
  color: var(--text-8);
}
.topic-word:nth-child(4n + 3) {
  color: var(--text-5);
}
.topic-word:nth-child(4n) {
  color: var(--text-topic-2);
}
.topic-ranking {
  list-style: none;
  margin: 12px 0 0;
  padding: 0;
}
.topic-ranking li {
  display: grid;
  grid-template-columns: 28px minmax(70px, 130px) minmax(30px, 1fr) auto;
  align-items: center;
  gap: 10px;
  padding: 8px 0;
  font-size: var(--fs-13);
}
.topic-rank {
  color: var(--text-12);
  font-variant-numeric: tabular-nums;
}
.topic-label {
  overflow-wrap: anywhere;
}
.topic-bar {
  height: 7px;
  background: var(--track);
  border-radius: var(--r-8);
  overflow: hidden;
}
.topic-fill {
  display: block;
  height: 100%;
  background: var(--topic-fill);
  border-radius: var(--r-8);
}
.topic-count {
  color: var(--text-8);
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}
.topic-empty {
  color: var(--muted);
  font-size: var(--fs-13);
  text-align: center;
  margin: 0 !important;
}
@media (max-width: 800px) {
  .group-toolbar {
    grid-template-columns: 1fr;
  }
}
@media (max-width: 520px) {
  .topic-ranking li {
    grid-template-columns: 20px minmax(55px, 90px) minmax(30px, 1fr) auto;
    gap: 6px;
  }
  .topic-cloud {
    gap: 9px 14px;
    padding: 18px 12px;
  }
}
</style>
