<template>
  <button
    type="button"
    class="exportBtnColor"
    :disabled="busy"
    @click="download"
  >
    <slot />
  </button>
</template>
<script>
export default {
  props: { result: { type: Object, required: true } },
  data: () => ({ busy: false }),
  methods: {
    async download() {
      this.busy = true
      try {
        const { ticket, scope, owner, date } = this.result
        const r = await fetch('/api/export/' + ticket)
        if (!r.ok) throw Error((await r.json()).message)
        const url = URL.createObjectURL(await r.blob())
        const a = document.createElement('a')
        a.href = url
        a.download =
          [scope, owner === '公有' ? 'common' : owner, date].join('-') + '.xlsx'
        document.body.appendChild(a)
        a.click()
        a.remove()
        setTimeout(() => URL.revokeObjectURL(url), 2000)
      } catch (e) {
        this.$emit('error', e.message)
      } finally {
        this.busy = false
      }
    },
  },
}
</script>
<style scoped>
button {
  border: 0;
  font: inherit;
}
button:disabled {
  opacity: 0.65;
}
</style>
