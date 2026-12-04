<!-- 展示欢迎标题，并在用户确认时通知父组件；不持有外部资源。 -->
<script>
import { defineComponent } from 'vue';
/** 欢迎面板；采用 Vue Options API，便于验证 Stryker 的组件变异支持。 */
export default defineComponent({
  props: {
    /** 用户称呼，由父组件提供；默认显示匿名访客。 */
    name: { type: String, default: '访客' },
  },
  emits: [
    /** 用户点击确认按钮时触发，不携带载荷。 */
    'confirm',
  ],
  methods: {
    /** 通知父组件用户已确认。 */
    confirm() {
      this.$emit('confirm');
    },
  },
});
</script>

<template>
  <button @click="confirm">
    Hello {{ name }}
  </button>
</template>
