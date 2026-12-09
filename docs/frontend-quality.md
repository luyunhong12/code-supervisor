# JavaScript、Vue、React 质量门禁

本工具按前端生态接入 ESLint、jscpd、c8/Vitest、TypeScript/vue-tsc、dependency-cruiser、
npm audit 和 Stryker。它们各自报告真实指标，不把 Python 的 CRAP 或 C++ 工具结果套给前端。
现有注释规范见 [JavaScript 规范](javascript-standard.md)。

## 安装和运行

目标工程安装本地开发依赖；工具不会通过 npx 临时下载或自动修复代码：

```bash
npm install -D eslint jscpd c8 typescript @types/node dependency-cruiser @stryker-mutator/core
# Vue/React 组件测试按项目实际框架安装：
npm install -D vitest @vitest/coverage-v8 @stryker-mutator/vitest-runner
# Vue SFC：vue-tsc、@vitejs/plugin-vue，以及项目自身的 vue/@vue/compiler-sfc
# React JSX：项目自身的 react/react-dom、@types/react、@types/react-dom，以及所用 Vite 插件
# TypeScript 复杂度解析：@typescript-eslint/parser
```

示例工程的 package.json/package-lock.json 锁定本次实测版本，建议用其 lockfile 复现。
Node 版本需满足各依赖 engines；本次使用 Node 24.18.0。

```bash
cd examples/frontend-demo
npm ci --ignore-scripts
cd ../..
.venv/bin/supervisor check examples/frontend-demo --profile full --run-commands
.venv/bin/supervisor check examples/frontend-demo --profile deep --run-commands
```

所有新检查均需 `--run-commands`：Node 工具、插件、测试、项目配置都是可执行代码；漏洞审计
还会访问 npm registry。变异使用显式输入副本，但共享 node_modules，副本不是操作系统安全沙箱。
不读取业务 .env 文件作为默认副本输入，不自动推送代码或上传源码报告。

## 默认模式、范围和门槛

| 检查器 | 模式 | 工具与默认门槛 |
| --- | --- | --- |
| js-complexity | quick | ESLint：圈复杂度 10、嵌套 4、参数 5、语句 40、函数有效行 80、回调嵌套 3 |
| js-duplicates | full | jscpd：最少 5 行/50 tokens，整体重复率不得超过 5% |
| js-coverage | full | c8 或 Vitest：每个选定文件的行、分支、函数、语句覆盖率均至少 80% |
| js-types | full | JS allowJs/checkJs；包含 Vue 时使用 vue-tsc；强制 noEmit 和 noCheck=false |
| js-dependencies | full | dependency-cruiser：循环引用、无法解析依赖、项目显式禁止依赖 |
| js-vulnerabilities | full | npm audit：默认 moderate 及以上，包含开发依赖 |
| js-mutation | deep | Stryker：有效变异分数至少 80%，默认并发 2 |

这些数值是本项目可调整的初始策略，**不是 JavaScript/Vue/React 官方统一标准**。
复杂度描述脚本函数控制流，不测量 Vue 模板的视觉复杂度，也不证明函数职责合理。
函数行数不含空行和注释。重复片段只是重构候选，不等同于同一业务规则。

各检查支持 `profile`、`timeout` 和 `files`；files 是扫描范围内明确的相对文件列表，
不接受范围外路径或 glob。未提供 files 时使用扫描到的全部前端文件。
覆盖率通常只选择生产源码，测试文件不进入分母，但不得遗漏未被测试导入的生产文件。

## 复杂度与重复检测

```toml
[settings.js-complexity]
complexity = 10
max_depth = 4
max_params = 5
max_statements = 40
max_lines = 80
max_callbacks = 3

[settings.js-duplicates]
min_lines = 5
min_tokens = 50
maximum = 5
threshold = 100  # jscpd 报告阈值，不影响是否通过；maximum 控制通过门槛
```

复杂度使用固定独立 ESLint 规则，不接受源码 eslint-disable 绕过。
JS/JSX 使用 Espree，Vue 使用 vue-eslint-parser，TS/TSX 另需 @typescript-eslint/parser。
重复检测记录低于最小行数的文件；其他漏扫是错误，不把低于门槛的短文件当作已完成 token 检查。
jscpd 支持脚本与组件 token 格式，但模板、格式化差异和很短片段的意义仍需人工判断。

## 覆盖率

原生 Node.js 工程：

```toml
[settings.js-coverage]
runner = "c8"
argv = ["npm", "run", "test:all"]
files = ["lib/domain.mjs", "public/app.js"]
timeout = 300
lines = 80
branches = 80
functions = 80
statements = 80
```

c8 使用 all/include，把没有被 Node 测试执行的浏览器 JS 明确计为零覆盖。
浏览器 UI 行为要由真正的浏览器/组件测试覆盖，不能把“未启动浏览器”解释成无需测试。

Vue/React 工程：

```toml
[settings.js-coverage]
runner = "vitest"
config = "vitest.config.mjs"
files = ["src/Welcome.jsx", "src/WelcomePanel.vue", "src/contracts.mjs"]
```

使用项目的 Vite Vue/React 插件和 Vitest V8 provider，由源映射关联原始组件。
每次输出目录独立；必须成功运行基线测试、生成 json-summary 并包含所有选定源码。
适配器根据逐文件 total/covered 重新计算门槛，不盲信工具打印的总百分比。
不支持直接用 c8 解析 Vue/JSX；此时必须选择 Vitest。

## 类型、依赖图与漏洞

```toml
[settings.js-types]
config = "tsconfig.json" # JS 项目也可使用 jsconfig；省略时生成严格 checkJs 默认配置

[settings.js-dependencies]
config = "tsconfig.json" # 可选，用于 TypeScript paths 等模块解析配置
forbidden = [{from = "^lib/", to = "^(public/|server\\.mjs$)"}]

[settings.js-vulnerabilities]
severity = "moderate"
```

类型检查不要求把 JS 重写为 TS；可结合 JSDoc 渐进补类型。工程配置负责 DOM/Node、
JSX 和模块解析；noEmit/checkJs 保持强制，@ts-nocheck 会作为问题报告。
类型工具必须列出所有选定文件；依赖声明默认 skipLibCheck，any/局部 @ts-ignore 仍需人工审查。
Vue 使用 vue-tsc 的模板/脚本类型检查，而不是只对提取的脚本做 tsc。

依赖图支持静态 ESM/CommonJS；动态拼接 import/require、运行时注入和未经配置的别名不能完整证明。
Vue 解析需要目标项目的 @vue/compiler-sfc（Vue 3）或 vue-template-compiler（Vue 2）。
forbidden 为路径正则，不应自动把现有全部依赖定义成合法。

漏洞检查读取整个 package-lock 并将依赖元数据发送到配置的 registry。
当前仅适配 npm lockfile；不是网络可用性测试，也不是业务安全审计；无锁文件、服务异常或报告错误均报错。
不自动运行 npm audit fix，不静默忽略开发依赖，门槛以下漏洞仍保留在原始报告中。

## 变异测试

```toml
[settings.js-mutation]
runner = "command"
files = ["lib/domain.mjs"]
inputs = ["lib", "tests", "package.json", "package-lock.json"]
argv = ["node", "--test", "tests/domain.test.mjs"]
minimum = 80
timeout = 600
jobs = 2
mutant_timeout = 10000 # 毫秒；整个检查的 timeout 是秒
```

框架工程使用 `runner = "vitest"`、`config = "vitest.config.mjs"`，并把配置和测试加入 inputs。
仅在新副本中修改目标源码，原始项目源码哈希必须保持不变。报告必须对应全部选定源码且内容一致；
空报告、基线失败、整体超时、运行错误及被忽略变异不能算通过。
Killed/Timeout 按 Stryker 规则计为检出，Survived/NoCoverage 降低分数，CompileError 单独记录。
达到分数门槛仍可能有存活变异，它们保留在 findings 中供人工审查。

### Vue script setup 的上游限制

本次使用 Stryker 10.1.1，实际验证发现 defineProps/defineEmits 编译宏的参数被插桩后可能引用
setup 局部辅助函数，违反 Vue 宏提升规则，导致基线编译失败。
此时报告执行错误，**不会删除宏或静默排除变异来算通过**。
示例验证了 Vue Options API、React JSX 和 JS 模块；script setup 的复杂度、覆盖率和类型检查也已实测，
但宏参数的变异兼容性仍受上游限制。可将可测试业务逻辑提取为独立模块，或等待上游修复，
不能为了工具强制把业务组件改写成 Options API。
参考 [Stryker 上游问题](https://github.com/stryker-mutator/stryker-js/issues/3305)。

## redbook 本次接入范围

- quick：原有 ESLint/JSDoc 加复杂度。
- full：额外执行重复、类型、静态依赖、覆盖率、漏洞、两组测试和格式检查。
- 覆盖率明确选择 lib、public、server 和 content-site/src 的生产 JS，执行两组 Node 测试。
- deep 变异初始选择 lib/domain.mjs 与 content-site/src/model.mjs，使用现有连接、安全及内容模型测试。
  这是两处核心逻辑的变异门禁，不是整个工程的变异分数；其余 UI/服务变异尚未加入该项目范围。
- 报告暴露的现有注释、类型、复杂度、覆盖率和漏洞问题仍需后续修复，不为了绿色报告降低门槛。

## 原始工具依据

[ESLint complexity](https://eslint.org/docs/latest/rules/complexity)、
[jscpd](https://github.com/kucherenko/jscpd)、
[c8](https://github.com/bcoe/c8)、
[Vitest coverage](https://vitest.dev/guide/coverage)、
[Vue 类型检查](https://vuejs.org/guide/typescript/overview)、
[dependency-cruiser](https://github.com/sverweij/dependency-cruiser)、
[npm audit](https://docs.npmjs.com/cli/commands/npm-audit)、
[Stryker 配置](https://stryker-mutator.io/docs/stryker-js/configuration/)。


## 模块分类门禁配置

`settings.js-dependencies.architecture` 指向工程内 JSON 模块登记表。
所有模块必须且只能登记一次，未列出的层间依赖和外部包默认禁止；同层导入也不隐式放行。
完整格式及范围要求见 [架构规范](architecture.md#jsvuereact-模块登记与层边界)。
redbook 已登记 40 个源码模块和 21 个职责分组，js-dependencies 在 quick/full/deep 都执行。
