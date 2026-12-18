<template>
  <section class="panel login">
    <p class="kicker">本地演练</p>
    <h1>证书登录</h1>
    <p>
      输入对应场站证书 PIN（<code>111111</code>~<code>666666</code>）自动区分场站，或使用
      <b>DEMO</b>。
    </p>
    <div class="pin-pills">
      <button
        v-for="st in stations"
        :key="st.code"
        type="button"
        class="pin-pill"
        :class="{ active: pin === st.pin }"
        @click="pin = st.pin"
      >
        <b>{{ st.code }} · {{ st.name }}</b>
        <span>{{ st.pin }}</span>
      </button>
    </div>
    <el-form label-position="top" @submit.native.prevent="submit">
      <el-form-item label="证书 PIN"
        ><el-input
          id="mock-pin"
          v-model="pin"
          type="password"
          placeholder="场站 PIN（如 111111）或 DEMO"
          autocomplete="off"
      /></el-form-item>
      <el-form-item label="图形验证码（不区分大小写）"
        ><div class="captcha">
          <el-input
            id="mock-code"
            ref="answer"
            v-model="code"
            maxlength="4"
            placeholder="输入图中 4 位字符"
            autocomplete="off"
            :spellcheck="false"
          /><button
            type="button"
            title="刷新验证码"
            :disabled="loading || busy"
            @click="load()"
          >
            <img
              v-if="image"
              :src="image"
              width="130"
              height="48"
              alt="图形验证码"
            />
            <span>{{ loading ? '正在加载…' : '换一张' }}</span>
          </button>
        </div></el-form-item
      >
      <p v-if="error" role="alert" class="error">{{ error }}</p>
      <el-button
        id="mock-login"
        type="primary"
        native-type="submit"
        :loading="busy"
        :disabled="loading || !image"
        >登录工作台</el-button
      >
    </el-form>
  </section>
</template>
<script>
import { api } from '../http'
export default {
  data: () => ({
    pin: '',
    code: '',
    image: '',
    challengeId: '',
    error: '',
    busy: false,
    loading: false,
    stations: [
      { code: 'A', name: '阳江明阳风电', pin: '111111' },
      { code: 'B', name: '阳西光伏', pin: '222222' },
      { code: 'C', name: '韶关浈江', pin: '333333' },
      { code: 'D', name: '蕴阳海风场', pin: '444444' },
      { code: 'E', name: '惠州平海', pin: '555555' },
      { code: 'F', name: '湛江徐闻', pin: '666666' },
    ],
  }),
  mounted() {
    const params = new URLSearchParams(location.hash.split('?')[1] || '')
    this.load({ fixture: params.get('fixture') === 'workflow' })
  },
  methods: {
    async load({ fixture = false, message = '' } = {}) {
      if (this.loading) return
      this.loading = true
      const params = new URLSearchParams()
      if (fixture) params.set('fixture', 'workflow')
      if (this.challengeId) params.set('previous', this.challengeId)
      this.image = ''
      this.code = ''
      this.error = message
      try {
        const challenge = await api('captcha?' + params)
        this.challengeId = challenge.id
        this.image = challenge.image
      } catch (e) {
        this.error = e.message
      } finally {
        this.loading = false
      }
    },
    async submit() {
      if (this.busy || this.loading || !this.image) return
      if (!this.pin.trim() || !/^[a-z0-9]{4}$/i.test(this.code.trim())) {
        this.error = !this.pin.trim()
          ? '请输入场站证书 PIN（111111~666666）或 DEMO'
          : '请输入图中 4 位字母或数字'
        return
      }
      this.error = ''
      this.busy = true
      try {
        await api('login', {
          pin: this.pin.trim(),
          code: this.code.trim(),
          challengeId: this.challengeId,
        })
        this.$emit('success')
      } catch (e) {
        if (e.code === 'captcha') {
          await this.load({ message: e.message })
          this.$refs.answer?.focus()
        } else {
          this.error = e.message
        }
      } finally {
        this.busy = false
      }
    },
  },
}
</script>
<style scoped>
.pin-pills {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 6px;
  margin: 0 0 14px;
}
.pin-pill {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
  padding: 6px 9px;
  border: 1px solid #dce5e4;
  border-radius: 6px;
  background: #f7faf9;
  color: #213736;
  font-size: 12px;
  cursor: pointer;
  transition: border-color 0.14s, background 0.14s;
}
.pin-pill:hover,
.pin-pill.active {
  border-color: #197875;
  background: #e9f5f4;
}
.pin-pill b {
  font-weight: 600;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.pin-pill span {
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  color: #197875;
  font-weight: 600;
}
</style>
