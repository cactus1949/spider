<template>
  <div id="portal">
    <header>
      <a href="#/home" class="brand"
        ><strong class="emblem">电</strong
        ><span>电力交易门户<small>广东市场 · 本地模拟站</small></span></a
      >
      <nav>
        <a href="#/home">门户首页</a><a href="#/public">现货交易</a
        ><a href="#/notice">市场公告</a>
      </nav>
      <button class="plain" @click="settings = true">演练配置</button>
      <button v-if="state.station" class="plain" @click="logout">
        {{ state.station }} 站 · 退出
      </button>
      <a v-else class="login-link" href="#/login">证书登录</a>
    </header>
    <main v-if="page === 'home'" class="landing">
      <div class="dateline">{{ date }} <span>市场服务门户</span></div>
      <section class="intro">
        <div>
          <p class="kicker">电力现货市场</p>
          <h1>交易工作台</h1>
          <p>查询市场出清数据、场站交易结果与运行日报。</p>
          <el-button
            type="primary"
            @click="go(state.station ? 'public' : 'login')"
            >{{ state.station ? '进入工作台' : '进入登录页' }}
            <i class="el-icon-right"
          /></el-button>
        </div>
        <div class="status-list">
          <label>当前演练环境</label>
          <div>
            <span>测试专网</span
            ><b>{{ state.network.ready ? '已连接' : '未就绪' }}</b>
          </div>
          <div>
            <span>模拟 UKey</span
            ><b>{{ state.config.key ? state.config.key + ' 站' : '已拔出' }}</b>
          </div>
          <div>
            <span>登录场站</span><b>{{ state.station || '待登录' }}</b>
          </div>
        </div>
      </section>
      <h2>业务入口</h2>
      <div class="entries">
        <a v-for="entry in entries" :key="entry.id" :href="'#/' + entry.id"
          ><i :class="entry.icon" />
          <h3>{{ entry.title }}</h3>
          <p>{{ entry.desc }}</p>
          <span>进入查询 →</span></a
        >
      </div>
    </main>
    <main v-else-if="page === 'login'" class="login-wrap">
      <login-view @success="loggedIn" />
    </main>
    <div v-else class="workspace" :class="{ collapsed }">
      <aside>
        <div class="side-title" v-if="!collapsed">交易工作台</div>
        <a
          v-for="entry in entries"
          :key="entry.id"
          :class="{ selected: page === entry.id }"
          :href="'#/' + entry.id"
          ><i :class="entry.icon" />
          <span v-if="!collapsed">{{ entry.title }}</span></a
        >
      </aside>
      <section class="desk">
        <div class="bread">
          <hamburger
            :is-active="!collapsed"
            @toggleClick="collapsed = !collapsed"
          />
          业务查询 / {{ entryTitle }}
        </div>
        <template v-if="state.station">
          <notice-view
            v-if="page === 'notice'"
            :key="'notice' + state.station"
          />
          <market-view
            v-else
            :key="page + state.station"
            :scope="page"
            :station="state.station"
          />
        </template>
        <div v-else class="panel">
          <h2>请先登录</h2>
          <p>选择模拟钥匙后，使用测试证书登录。</p>
          <a href="#/login" class="login-link">进入登录页</a>
        </div>
      </section>
    </div>
    <el-dialog
      title="演练配置"
      :visible.sync="settings"
      width="min(540px,95vw)"
      :close-on-click-modal="false"
    >
      <config-view v-if="settings" :initial="state.config" @save="saved" />
    </el-dialog>
  </div>
</template>
<script>
import Hamburger from '../vendor/vue-element-admin/Hamburger.vue'
import { api, today } from './http'
import ConfigView from './views/Config.vue'
import LoginView from './views/Login.vue'
import MarketView from './views/Market.vue'
const pages = ['home', 'login', 'public', 'private', 'notice']
const current = () => {
  const key = location.hash.slice(2).split('?')[0]
  return pages.includes(key) ? key : 'home'
}
export default {
  components: {
    Hamburger,
    ConfigView,
    LoginView,
    MarketView,
    NoticeView: () => import('./views/Notice.vue'),
  },
  data: () => ({
    date: today(),
    page: current(),
    collapsed: false,
    settings: false,
    state: { network: {}, config: {}, station: null },
    entries: [
      {
        id: 'public',
        title: '公有市场数据',
        desc: '各场站共享的市场出清结果',
        icon: 'el-icon-data-analysis',
      },
      {
        id: 'private',
        title: '场站私有数据',
        desc: '当前登录场站的交易电量',
        icon: 'el-icon-office-building',
      },
      {
        id: 'notice',
        title: '市场运行日报',
        desc: '公告列表、详情及附件',
        icon: 'el-icon-document',
      },
    ],
  }),
  computed: {
    entryTitle() {
      return this.entries.find((e) => e.id === this.page)?.title
    },
  },
  mounted() {
    this.refresh()
    this.timer = setInterval(this.refresh, 3000)
    window.addEventListener('hashchange', this.changed)
  },
  beforeDestroy() {
    clearInterval(this.timer)
    window.removeEventListener('hashchange', this.changed)
  },
  methods: {
    go(id) {
      location.hash = '/' + id
    },
    changed() {
      this.page = current()
      this.refresh()
    },
    async refresh() {
      try {
        this.state = await api('state')
      } catch (e) {
        this.$message.error(e.message)
      }
    },
    async saved() {
      await this.refresh()
      this.settings = false
    },
    async loggedIn() {
      await this.refresh()
      this.go('public')
    },
    async logout() {
      try {
        await api('logout', {})
        await this.refresh()
        this.go('home')
      } catch (e) {
        this.$message.error(e.message)
      }
    },
  },
}
</script>
