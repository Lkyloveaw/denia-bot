<script setup lang="ts">
import { ref } from 'vue'
import Combobox from '../../components/ui/Combobox.vue'
import ContextMenu from '../../components/ui/ContextMenu.vue'
import Dialog from '../../components/ui/Dialog.vue'
import Drawer from '../../components/ui/Drawer.vue'
import Dropzone from '../../components/ui/Dropzone.vue'
import Listbox from '../../components/ui/Listbox.vue'
import SectionCard from '../../components/ui/SectionCard.vue'
import { useToast } from '../../composables/useToast'

const toast = useToast()
const value = ref('a')
const open = ref(false)
const drawerOpen = ref(false)
const combo = ref('a')
const menuItems = [{ id: 'edit', label: '编辑' }, { id: 'delete', label: '删除', danger: true }]
const options = [
  { value: 'a', label: '选项 A', description: '键盘方向键可选中' },
  { value: 'b', label: '选项 B' },
  { value: 'c', label: '选项 C（禁用）', disabled: true },
]
</script>

<template>
  <div class="grid-2">
    <SectionCard title="控件 gallery" description="默认、禁用、错误与键盘状态。" icon="◈">
      <div class="form-grid">
        <div class="field">
          <span>Listbox</span>
          <Listbox v-model="value" :options="options" label="示例选项" />
          <small>当前值：{{ value }}</small>
        </div>
        <div class="field">
          <span>Combobox</span>
          <Combobox v-model="combo" :options="options" label="搜索选项" />
          <small>输入可过滤选项</small>
        </div>
        <label class="field">
          <span>输入与错误</span>
          <input value="示例文本" />
          <small class="error">这是一条错误提示</small>
        </label>
      </div>
      <div class="form-actions">
        <button type="button" class="btn primary" @click="toast.push('操作成功', 'success')">成功 Toast</button>
        <button type="button" class="btn danger" @click="toast.push('操作失败', 'error')">错误 Toast</button>
        <button type="button" class="btn" @click="open = true">打开 Dialog</button>
        <button type="button" class="btn" @click="drawerOpen = true">打开 Drawer</button>
      </div>
      <div style="margin-top: 16px">
        <ContextMenu :items="menuItems" @select="toast.push(`选择 ${$event}`)"><div class="notice">右键或 Shift+F10 打开菜单</div></ContextMenu>
      </div>
      <div style="margin-top: 16px">
        <Dropzone accept="image/*,.txt" :max-size="5 * 1024 * 1024" label="拖拽一个文件" @files="toast.push(`已选择 ${$event.length} 个文件`, 'success')" @reject="toast.push($event, 'error')" />
      </div>
    </SectionCard>
    <SectionCard title="状态与排版" description="正文最小 12px，提示 13px。" icon="◧">
      <p class="prose">这是一段正文示例。长帮助内容应折叠，避免把设置页拉成文档。</p>
      <p class="text-hint">这是 13px 提示文本。</p>
      <p class="text-small">这是 12px 小字。</p>
      <div class="form-actions">
        <span class="pill"><span class="dot" data-tone="good" />正常</span>
        <span class="pill"><span class="dot" data-tone="warn" />警告</span>
        <span class="pill"><span class="dot" data-tone="bad" />异常</span>
      </div>
    </SectionCard>
  </div>
  <Dialog :open="open" title="示例 Dialog" description="焦点会被限制在弹窗内；Esc 关闭。" @close="open = false">
    <p>这是 Dialog 正文。</p>
    <template #actions>
      <button type="button" class="btn" @click="open = false">关闭</button>
    </template>
  </Dialog>
  <Drawer :open="drawerOpen" title="示例 Drawer" @close="drawerOpen = false"><p>Drawer 使用自绘遮罩与焦点陷阱。</p></Drawer>
</template>
