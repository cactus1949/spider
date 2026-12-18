<template>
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
</template>
<script>
import { api } from '../http'
export default {
  props: ['initial'],
  data() {
    return {
      form: { ...this.initial },
      keys: ['A', 'B', 'C', 'D', 'E', 'F', ''],
      error: '',
    }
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
  },
}
</script>
