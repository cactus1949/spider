<template>
  <div class="business">
    <p class="kicker">资讯公告</p>
    <h1>市场运行日报</h1>
    <section class="panel">
      <form class="toolbar" @submit.prevent="query">
        <label for="notice-date">公告日期</label
        ><a-date-picker
          id="notice-date"
          v-model="date"
          :allow-clear="false"
          @change="clear"
        />
        <a-button type="primary" html-type="submit" :loading="busy"
          >查询</a-button
        >
      </form>
      <p v-if="error" role="alert" class="error">{{ error }}</p>
      <a-table
        :columns="columns"
        :data-source="listing"
        :pagination="false"
        row-key="date"
        :loading="busy"
        :locale="{ emptyText: '暂无公告' }"
      >
        <template slot="titleLink" slot-scope="text"
          ><a @click="detail = true">{{ text }}</a></template
        >
      </a-table>
      <section v-if="detail && result">
        <h2>{{ listing[0].title }}</h2>
        <p>{{ result.date }} · 公有市场</p>
        <div ref="plot" role="img" aria-label="分时电量图"></div>
        <export-file :result="result" @error="error = $event"
          >下载日报附件</export-file
        >
      </section>
    </section>
  </div>
</template>
<script>
import Table from 'ant-design-vue/lib/table'
import DatePicker from 'ant-design-vue/lib/date-picker'
import Button from 'ant-design-vue/lib/button'
import 'ant-design-vue/dist/antd.min.css'
import moment from 'moment'
import { Chart } from '@antv/g2'
import { api } from '../http'
import ExportFile from '../ExportFile.vue'
export default {
  components: {
    ATable: Table,
    ADatePicker: DatePicker,
    AButton: Button,
    ExportFile,
  },
  data: () => ({
    date: moment(),
    result: null,
    detail: false,
    busy: false,
    error: '',
    revision: 0,
    columns: [
      {
        title: '公告标题',
        dataIndex: 'title',
        scopedSlots: { customRender: 'titleLink' },
      },
      { title: '业务日期', dataIndex: 'date' },
    ],
  }),
  computed: {
    listing() {
      return this.result?.rows.length
        ? [
            {
              date: this.result.date,
              title: this.result.date + ' 市场运行日报',
            },
          ]
        : []
    },
  },
  watch: {
    detail(val) {
      if (val) this.$nextTick(this.draw)
      else this.dispose()
    },
  },
  beforeDestroy() {
    this.dispose()
  },
  methods: {
    dispose() {
      if (this.chart) {
        this.chart.destroy()
        this.chart = null
      }
    },
    draw() {
      if (!this.$refs.plot || !this.result) return
      this.dispose()
      const chart = new Chart({
        container: this.$refs.plot,
        autoFit: true,
        height: 190,
        padding: [18, 22, 32, 54],
      })
      chart.data(this.result.rows)
      chart.scale('amount', { alias: '电量（MWh）' })
      chart.axis('amount', { title: {} })
      chart.interval().position('hour*amount').color('#197875')
      chart.render()
      this.chart = chart
    },
    clear() {
      this.revision++
      this.busy = false
      this.result = null
      this.detail = false
      this.error = ''
    },
    async query() {
      this.clear()
      this.busy = true
      const rev = this.revision
      try {
        const data = await api('query', {
          scope: 'notice',
          date: this.date.format('YYYY-MM-DD'),
        })
        if (rev === this.revision) this.result = data
      } catch (e) {
        if (rev === this.revision) this.error = e.message
      } finally {
        if (rev === this.revision) this.busy = false
      }
    },
  },
}
</script>
