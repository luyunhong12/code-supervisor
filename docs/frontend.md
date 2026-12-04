# JavaScript、Vue、React 检查

扫描器识别 js/mjs/cjs/jsx/vue/ts/tsx/mts/cts；报告统一归为 javascript。
默认排除 node_modules、dist、coverage、.next 和 .nuxt。
`eslint` 检查器使用目标工程自己的 `node_modules/eslint` 和 ESLint flat config，
不自动下载工具或修复源码。配置属于可执行 JavaScript，因此需要 `--run-commands`。
警告也会使检查失败；缺工具、无效报告、漏扫文件为执行错误。

## 使用示例

在 `examples/frontend-demo` 执行 `npm install --ignore-scripts`，然后在督导仓库执行：

```bash
.venv/bin/supervisor check examples/frontend-demo --run-commands
```

将示例的 `eslint.config.mjs`、开发依赖和 `supervisor.toml` 按需复制到目标工程。
纯 JS 工程只需 eslint、@eslint/js、globals，并删除 Vue、React 导入和配置块。
Vue 示例面向 Vue 3，React 示例面向 JSX 和自动 JSX runtime；React 版本按工程调整。
Node 文件需要单独配置 globals.node，浏览器代码使用 globals.browser，避免混淆运行环境。
TypeScript 初始化安装并配置 @typescript-eslint/parser；类型检查由 js-types 调用 TypeScript 或 vue-tsc。

## 规则范围

- JavaScript：ESLint recommended（未定义变量、未使用变量、不可达代码等），严格相等，禁止 eval/隐式 eval/Function 构造器，const/let。
- Vue：官方 flat/recommended，包括模板、指令、组件和 props 规则。
- React：recommended、jsx-runtime 和 Hooks recommended，包括 JSX、key、Hooks 调用和依赖规则。
- 格式、测试、构建：通过已有 `[[commands]]` 接入 Prettier、npm test、npm run build；按 full 模式配置必需项。
- 人工审查：不可信 HTML、DOM 注入、鉴权、异步竞态、监听器清理、组件职责和测试边界。静态规则不能证明业务安全正确。

`[settings.eslint]` 支持 `profile`、`timeout`、`files`（必须是扫描范围内的明确相对路径列表）。
`source`/`exclude` 是扫描范围来源，ESLint 用 `--no-ignore` 检查指定文件；缺少对应配置的文件会报问题。
`init` 仍生成 Python/C++ 通用模板，前端项目请采用本示例；doctor 仍只检查 Python/C++ 工具链。

规则来源：[ESLint](https://eslint.org/docs/latest/use/configure/configuration-files)、
[Vue](https://eslint.vuejs.org/user-guide/)、
[React](https://github.com/jsx-eslint/eslint-plugin-react)、
[Hooks](https://github.com/facebook/react/tree/main/packages/eslint-plugin-react-hooks)。

## JavaScript 原生注释与契约

完整规则见 [JavaScript、Vue 与 React 规范](javascript-standard.md)。
在工程安装 `eslint-plugin-jsdoc@65.7.1`、`comment-parser@1.4.7`，Vue 工程另安装 `vue-eslint-parser`。
本次锁定 JSDoc 插件要求 Node.js ^22.22.2 或 >=24.15.0；示例 lockfile 可复现依赖。

```toml
checks = ["eslint", "frontend-docs"]
[required]
quick = ["eslint", "frontend-docs"]
full = ["eslint", "frontend-docs"]
```

`frontend-docs` 使用固定独立规则、不修改源码，不依赖项目 ESLint 配置是否开启注释规则。
支持 `profile`、`timeout`、`files`。项目本地依赖是可执行代码，因此仍需 `--run-commands`。
原有 `parameter-docs` 现在可检查前端 JSDoc 参数；混合语言项目包含前端时也需要此执行开关。
不要重复配置 frontend-docs 和 parameter-docs 只为增加检查数量；需要配置文件参数时再同时启用。
TypeScript、TSX、Vue lang=ts/tsx 由专用 TypeScript AST 注释规则检查；解析失败不能视为通过。详见 typescript-standard.md。

## 前端质量工具链

复杂度、重复、覆盖率、类型、依赖、漏洞和变异检查已接入，见 [完整质量门禁说明](frontend-quality.md)。
默认值是可配置项目策略，不是框架统一标准；运行范围与上游限制须随报告一起核对。
