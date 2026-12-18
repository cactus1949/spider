<template>
  <el-tabs v-model="tab">
    <el-tab-pane label="门户与故障" name="portal">
      <el-form label-position="top" class="config">
        <el-form-item label="专网判定"
          ><el-radio-group v-model="form.mode"
            ><el-radio-button label="virtual">虚拟网络</el-radio-button
            ><el-radio-button label="mac"
              >Mac 实际网卡</el-radio-button
            ></el-radio-group
          ></el-form-item
        >
        <el-form-item label="允许访问的 5G 专网 SSID"
          ><el-input v-model="form.requiredSSID"
        /></el-form-item>
        <el-form-item v-if="form.mode === 'virtual'" label="模拟当前 SSID"
          ><el-input v-model="form.virtualSSID"
        /></el-form-item>
        <el-form-item v-else label="Mac Wi-Fi 网卡（如 en0）"
          ><el-input v-model="form.iface"
        /></el-form-item>
        <el-form-item label="当前模拟 UKey"
          ><el-radio-group v-model="form.key" size="small"
            ><el-radio-button v-for="k in keys" :key="k" :label="k">{{
              k || '拔出'
            }}</el-radio-button></el-radio-group
          ></el-form-item
        >
        <el-form-item label="异常场景"
          ><el-checkbox v-model="form.captcha500">验证码 500</el-checkbox
          ><el-checkbox v-model="form.query500">查询 500</el-checkbox
          ><el-checkbox v-model="form.empty">空列表</el-checkbox></el-form-item
        >
        <el-form-item label="查询延迟（毫秒）"
          ><el-input-number v-model="form.delay" :step="500" :min="0" :max="10000"
        /></el-form-item>
        <p v-if="error" class="error">{{ error }}</p>
        <el-button type="primary" @click="save">应用配置</el-button>
      </el-form>
    </el-tab-pane>

    <el-tab-pane label="虚拟 6 槽工作站" name="workbench">
      <div class="wb-head">
        <span class="wb-addr">工作站地址：<code>{{ workbenchUrl }}</code></span>
        <div class="wb-actions">
          <el-button size="mini" @click="batchSlots('sleep-all')">全部休眠</el-button>
          <el-button size="mini" type="primary" @click="batchSlots('wake-all')">全部唤醒</el-button>
          <el-button size="mini" @click="loadWorkbench">刷新</el-button>
        </div>
      </div>
      <div class="wb-grid">
        <div
          v-for="s in slots"
          :key="s.slot"
          class="wb-slot"
          :class="{ online: s.wifiOnline }"
        >
          <div class="wb-slot-top">
            <b>槽 0{{ s.slot }} · {{ s.name }}</b>
            <span class="wb-badge">{{ s.wifiOnline ? '在线' : '休眠' }}</span>
          </div>
          <div class="wb-ssid">{{ s.ssid }}</div>
          <el-button
            size="mini"
            :type="s.wifiOnline ? 'default' : 'primary'"
            @click="toggleSlot(s)"
            >{{ s.wifiOnline ? '设为休眠' : '唤醒上线' }}</el-button
          >
        </div>
      </div>
      <div v-if="events.length" class="wb-log">
        <div v-for="(line, idx) in events.slice(-6).reverse()" :key="idx">
          {{ line }}
        </div>
      </div>
    </el-tab-pane>
  </el-tabs>
</template>
<script>
import { api } from '../http'
export default {
  props: ['initial'],
  data() {
    return {
      tab: 'portal',
      form: { ...this.initial },
      keys: ['A', 'B', 'C', 'D', 'E', 'F', ''],
      error: '',
      slots: [],
      events: [],
    }
  },
  computed: {
    workbenchUrl() {
      return `${location.origin}/workbench`
    },
  },
  mounted() {
    this.loadWorkbench()
  },
  methods: {
    async save() {
      try {
        await api('config', this.form)
        this.$emit('save')
      } catch (e) {
        this.error = e.message
      }
    },
    async loadWorkbench() {
      try {
        const res = await fetch('/workbench/api/status')
        const data = await res.json()
        this.slots = data.slots || []
        this.events = data.events || []
      } catch {
        // ignore
      }
    },
    async toggleSlot(s) {
      const action = s.wifiOnline ? 'sleep' : 'online'
      await fetch(`/workbench/api/slot/${s.slot}/${action}`, { method: 'POST' })
      await this.loadWorkbench()
    },
    async batchSlots(action) {
      await fetch(`/workbench/api/${action}`, { method: 'POST' })
      await this.loadWorkbench()
    },
  },
}
</script>
<style scoped>
.wb-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  flex-wrap: wrap;
  margin-bottom: 12px;
}
.wb-addr {
  font-size: 12px;
  color: #556;
}
.wb-actions {
  display: flex;
  gap: 6px;
}
.wb-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px;
}
.wb-slot {
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  padding: 10px 12px;
  background: #f8fafc;
}
.wb-slot.online {
  border-color: #99d5cf;
  background: #f0faf8;
}
.wb-slot-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  font-size: 12.5px;
  margin-bottom: 4px;
}
.wb-badge {
  font-size: 11px;
  padding: 1px 6px;
  border-radius: 99px;
  background: #e2e8f0;
  color: #475569;
}
.wb-slot.online .wb-badge {
  background: #d1fae5;
  color: #065f46;
}
.wb-ssid {
  font-size: 12px;
  color: #64748b;
  margin-bottom: 8px;
}
.wb-log {
  margin-top: 10px;
  padding: 8px 10px;
  border-radius: 6px;
  background: #0f172a;
  color: #cbd5e1;
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 11.5px;
  line-height: 1.5;
}
</style>
