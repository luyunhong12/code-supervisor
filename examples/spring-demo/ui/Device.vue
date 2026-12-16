<template><section>设备</section></template>
<script>
export default {
  methods: {
    read(id) {
      return request({ method: 'get', url: '/monitor/device/' + id });
    }
  }
};
</script>
