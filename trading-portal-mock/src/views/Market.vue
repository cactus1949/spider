<template>
  <div class="business">
    <p class="kicker">现货交易</p>
    <h1>{{ scope === 'private' ? '场站私有数据' : '公有市场数据' }}</h1>
    <p class="sub">
      {{
        scope === 'private'
          ? station + ' 站 · 场站交易电量'
          : '市场出清结果 · 六站共享'
      }}
    </p>
    <section class="panel">
      <form class="toolbar dateBox" @submit.prevent="query">
        <label for="market-date">业务日期</label>
        <el-date-picker
          id="market-date"
          v-model="date"
          value-format="yyyy-MM-dd"
          type="date"
          :clearable="false"
          @change="clear"
        />
        <el-button
          id="market-query"
          type="primary"
          native-type="submit"
          :loading="busy"
          >查询</el-button
        >
      </form>
      <p v-if="error" class="error" role="alert">{{ error }}</p>
      <div class="table-title">
        <h2>分时电量</h2>
        <export-file
          v-if="result && result.rows.length"
          id="market-export"
          :result="result"
          @error="error = $event"
          >导出 Excel</export-file
        >
      </div>
      <el-table
        :data="result ? result.rows : []"
        :empty-text="
          busy ? '查询中' : result ? '该日暂无数据' : '请选择业务日期并查询'
        "
      >
        <el-table-column prop="hour" label="时刻" /><el-table-column
          prop="amount"
          label="电量（MWh）"
      /></el-table>
      <p v-if="result" class="sub">
        {{ result.date }} · {{ result.owner }} · {{ result.rows.length }} 条
      </p>
    </section>
  </div>
</template>
<script>
import { api, today } from '../http'
import ExportFile from '../ExportFile.vue'
export default {
  components: { ExportFile },
  props: ['scope', 'station'],
  data: () => ({
    date: today(),
    result: null,
    error: '',
    busy: false,
    revision: 0,
  }),
  methods: {
    clear() {
      this.revision++
      this.result = null
      this.busy = false
      this.error = ''
    },
    async query() {
      this.clear()
      const rev = this.revision
      this.busy = true
      try {
        const value = await api('query', { date: this.date, scope: this.scope })
        if (rev === this.revision) this.result = value
      } catch (e) {
        if (rev === this.revision) this.error = e.message
      } finally {
        if (rev === this.revision) this.busy = false
      }
    },
  },
}
</script>
