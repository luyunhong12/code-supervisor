# JavaScript、Vue 与 React 代码及注释规范

这是独立的 JavaScript 规范，不使用 Python 的 Args/Returns 分区，也不套用 C++ 的
Doxygen 参数方向、头文件/实现双份说明或线程术语。继承通用规范中的准确性、中文语义和
证据要求；JavaScript 特有写法以本文件为准。

## 1. 模块、命名与工具

- 新代码优先使用 ESM `import/export`；现有 CommonJS 使用 `.cjs` 或工程明确的模块约定。
- 变量和函数用 camelCase，类和组件用 PascalCase，自定义 React Hook 用 use 前缀。
- 默认 const，需要重新赋值才使用 let；禁止 var、eval、隐式 eval 和 Function 动态构造。
- ESLint 管语法、可疑行为和框架约束，Prettier 管排版，JSDoc 管接口描述；不靠注释弥补类型或运行时校验。
- JS 中 `== null` 可表达同时匹配 null/undefined 的明确意图；本示例的严格相等门禁会报出，项目可有依据地配置例外。
- 文件按业务职责拆分；UI、状态管理、请求适配、纯逻辑各自边界清晰，不按行数机械拆文件。

## 2. 文件与接口的 JSDoc

模块开头使用 `/** @file 中文用途。 */` 或 `@module`。Vue SFC 可改为文件开头的
`<!-- 中文组件用途。 -->`，不要求额外复制一份文件头。

具名函数、变量绑定的箭头函数、类、类方法、对象方法、组件与自定义 Hook 应使用
紧邻的 `/** ... */`。先写中文用途，再写必要的使用条件、可观察副作用和标签。
文件头不能代替函数说明；不要用 `@inheritdoc`、空模板或占位文字掩盖未确认契约。

```js
/** @file 封装商品名称的本地校验与标准化。 */

/**
 * 返回可用于展示的商品名称，不修改输入对象。
 * @param {object} product - 来自已完成结构校验的数据。
 * @param {string} product.name - 原始名称，不能为空或仅包含空白。
 * @returns {string} 去除首尾空白后的名称。
 * @throws {TypeError} 名称为空时抛出，调用方应提示用户修正。
 */
export function normalizeName({ name }) {
  if (!name.trim()) throw new TypeError('名称不能为空');
  return name.trim();
}
```

### 参数和数据结构

使用 `@param {类型} 名称 - 中文含义`。可选参数用 `[name]`，默认值用 `[name=值]`，
剩余参数用 `{...类型}`。对象解构写根名称以及实际消费的属性，如 `options.timeoutMs`；
重命名按调用方属性名说明。复杂可复用对象用 `@typedef` 和逐字段 `@property`，
回调契约用 `@callback` 或明确的函数类型。类型不代替业务说明：还要写适用的单位、
范围、null/undefined 差别、默认值语义、是否允许修改或保留引用。

不重复维护外部类型定义；使用外部 typedef 时，字段真实性及覆盖范围由人工核对。
普通对象配置的每一个键并非都自动变成“函数参数”；配置入口应提供 schema/校验和对应说明。

### 返回、异常、异步与迭代器

- 有有效结果使用 `@returns {类型}`；解释空数组、null、缓存值和部分成功。不为无返回值函数凑返回说明。
- async 返回 `Promise<T>`，说明 resolve 的含义、reject 的条件；不能写成同步抛错语义。
- `@throws {ErrorType}` 写调用方需要处理的失败，不能列出不存在的异常，已捕获并转换为结果的异常不应写成外抛。
- 生成器使用 `@yields` 描述每次产出；存在最终 return 时再单独描述最终结果。
- 调用其他函数造成的间接异常、Promise.reject、竞态和取消语义无法靠标签存在性证明，人工核对。
- 网络接口说明超时单位、AbortSignal、取消后是否仍可能产生服务端副作用、重试与幂等边界。

### 哪些地方不用完整 JSDoc

简单内联 map/filter 回调、比较器、直接转发的事件处理可以不写 JSDoc。
复杂业务回调应提取为具名函数或就地说明；不以任意行数强制提取。
关键流程用 `//` 解释原因、顺序与边界，不逐行翻译代码。TODO 应有原因和可追踪任务。
测试应使用可读的测试名称；表达清楚的内联测试回调无需再复制一份摘要。

## 3. Vue 专项

- 组件开头说明职责、父子通信和外部资源；模板用 HTML 注释，script 用 JSDoc，style 注释只解释非显然的布局约束。
- `defineProps` 或 Options API 的 props 每个属性写紧邻 JSDoc，说明用途、默认值、必填性以及可空语义；运行时 type/default/required 以代码为唯一事实来源，说明不得与其冲突。
- `defineEmits` 或 emits 每个事件写说明，涵盖触发时机、载荷及父组件处理责任；载荷复杂时关联 typedef/回调契约。
- 默认不修改父组件 props；说明 v-model 的读写关系、update 事件和受控数据来源。
- composable 使用 use 前缀，写清参数、返回 ref/reactive 的含义、可写方和调用限制。
- watch/watchEffect 说明监听目的、异步过期结果处理及清理；onMounted 创建的监听、订阅和计时器应有对应释放路径。
- slots、provide/inject、defineExpose、defineModel 的公开契约也要文档化；目前由人工审查，不能宣称已自动覆盖。

```vue
<!-- 展示确认按钮，通过 confirm 事件请求父组件保存；组件自身不执行持久化。 -->
<script setup>
defineProps({
  /** 展示标题；未提供时使用默认确认文案。 */
  title: { type: String, default: '确认' },
});
const emit = defineEmits([
  /** 用户点击按钮时触发；没有载荷，保存行为由父组件负责。 */
  'confirm',
]);
</script>
<template><button @click="emit('confirm')">{{ title }}</button></template>
```

机器只自动关联静态对象/数组声明中的每个 prop/event；动态声明、展开和计算名称会给出
待人工审查诊断，不静默通过。TS 类型声明和外部 script 不是本版 JavaScript 规则的承诺范围。

## 4. React 专项

- 组件 JSDoc 说明职责；props 使用 `@param props` 和各字段，或可追溯的 typedef。解释回调参数、受控/非受控关系及状态所有者。
- render 保持纯粹；不在渲染中执行请求、订阅或修改外部状态。派生值不无故存进另一份 state。
- 自定义 Hook 写明参数、返回元组/对象每项、引用稳定性及调用条件；Hook 不能在条件/循环中调用。
- useEffect 说明同步哪个外部系统、为何需要这些依赖、何时清理；不要描述成只在卸载时清理。
- 事件处理、闭包和异步请求说明陈旧值、竞态以及卸载后结果的处理；不要为了消除提示盲目增删依赖。
- memo/useMemo/useCallback 只基于实际稳定性需求或测量使用；注释解释缓存边界，不写未经验证的性能承诺。
- JSX key 要稳定；不可信 HTML、URL 和 dangerouslySetInnerHTML 必须审查来源与清洗策略。

## 5. 错误、资源与安全

外部输入在边界校验，区分用户错误、网络失败和程序错误；禁止空 catch 吞错。
记录错误时保留定位信息，避免输出 token、密码或用户敏感数据。
fetch 必须根据接口约定处理非成功状态；超时、取消、重试、部分成功需要可观察行为与测试。
事件监听、计时器、WebSocket、订阅和文件句柄应有明确所有者和释放时机。
前端可见性判断不能代替服务端授权；对象 URL 和 DOM 注入也需要审查。

## 6. 自动检查和人工审查的分界

| 内容 | 检查方式 |
| --- | --- |
| 文件中文用途、已有 JSDoc 摘要与标签中文说明 | frontend-docs 补充规则 |
| 具名接口文档、参数名/顺序/解构字段、参数类型与说明 | eslint-plugin-jsdoc |
| 返回、throws、yields 的静态语法要求，标签和类型语法 | eslint-plugin-jsdoc；不证明间接控制流 |
| Vue 静态 props/emits 逐项说明 | frontend-docs 补充规则 |
| React props、组件与 Hook 的函数契约 | JSDoc 参数和函数规则；不推断任意对象内部所有字段 |
| Vue 模板与 React Hooks 调用/依赖 | 原有 eslint 检查器中的框架插件 |
| 配置文件参数 | parameter-docs 原有 JSON/YAML/XML 机制；本文件不把 JS 对象当 JSON |
| 单位、默认值、异步时序、异常真实性、资源清理、组件架构 | 人工逐项审查，记录证据 |

`frontend-docs` 不继承工程关闭规则或自动修复的设置，源码内 eslint-disable 不能绕过它。
解析失败、缺依赖和未覆盖文件为错误；发现问题不代表已经修复。`parameter-docs` 的前端
分支复用 JSDoc 参数检查，保留简单内联回调例外，不套用 Python lambda 的逐参数强制策略。

依据：[JSDoc 参数](https://jsdoc.app/tags-param)、
[JSDoc ESLint 插件](https://github.com/gajus/eslint-plugin-jsdoc)、
[Vue Props](https://vuejs.org/guide/components/props)、
[Vue Events](https://vuejs.org/guide/components/events)、
[React Effect](https://react.dev/reference/react/useEffect)。

## 前端质量工具链

复杂度、重复、覆盖率、类型、依赖、漏洞和变异检查已接入，见 [完整质量门禁说明](frontend-quality.md)。
默认值是可配置项目策略，不是框架统一标准；运行范围与上游限制须随报告一起核对。
