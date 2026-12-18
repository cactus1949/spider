<template>
  <section class="panel login">
    <p class="kicker">本地演练</p>
    <h1>证书登录</h1>
    <p>仅使用测试 PIN <b>DEMO</b>。模拟钥匙可在演练配置中切换。</p>
    <el-form label-position="top" @submit.native.prevent="submit">
      <el-form-item label="测试 PIN"
        ><el-input
          id="mock-pin"
          v-model="pin"
          type="password"
          placeholder="测试 PIN"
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
          ? '请输入测试 PIN（DEMO）'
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
