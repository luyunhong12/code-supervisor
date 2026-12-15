# 安装、接入、例外与发布（0.3.1）

## 安装和环境

工具维护者执行 `bash scripts/bootstrap.sh all`；安装 Python/C++ 工具和根目录、前端示例的锁定开发依赖。
仅前端使用 `bash scripts/bootstrap.sh frontend`（也接受 javascript/vue/react）。需要 Python 3.11+、npm 和 Node ^22.22.2 或 >=24.15.0；CI 使用 24.18.0。
安装脚本禁用 npm 生命周期脚本；依赖需构建脚本的业务项目应由维护者明确处理。

业务项目先运行：

```sh
supervisor init /path/to/project --language vue
supervisor setup /path/to/project --language vue
supervisor setup /path/to/project --language vue --install
supervisor doctor --language vue --project /path/to/project
supervisor check /path/to/project --profile full --run-commands
```

init 默认从 package.json 检测 vue/react/javascript；不存在 package.json 时保留 Python/C++ 通用模板。
生成 supervisor.toml，补充缺失的 ESLint 平面配置和 tsconfig，保留已有配置。
既有 supervisor.toml 不覆盖；已有 ESLint 旧配置需自行迁移到 ESLint 9。
setup 默认仅打印计划，只有 --install 安装固定开发依赖并更新 npm 清单及锁文件。
不替用户升级 Vue/React 业务运行时，不自动修复 npm audit 漏洞。
doctor 为离线安装诊断，显示实际版本与已验证版本；不代替执行完整检查。
`doctor --language all` 兼容原 Python/C++ 环境检查；前端使用显式 frontend/vue/react/javascript 和 --project。

初始化不会猜测业务的测试范围：full/deep 明确要求 tests、js-coverage、js-mutation。
必须按 `docs/frontend-quality.md` 配置生产文件、输入快照和真实测试入口；未配置返回 2，不能当通过。
模块分类由项目明确登记，参见 `docs/architecture.md`，不从现有依赖自动生成全允许规范。

## 比较和增量门禁

`supervisor compare before/report.json after/report.json` 保留原始问题，输出 added/resolved/unverified。
规范哈希、工具版本/依赖锁、规则集、配置、扫描范围或架构策略变化时，消失问题记待核验，不能归为已修复。
旧报告缺少 policy_hashes 也归待核验。
请把 ESLint、TypeScript、Vitest 等实际使用的规则配置及其引用文件列入 supervisor.policy；未声明的外部配置变化不属于比较证据。
`--fail-on-new` 返回：0 无新增且可验证，1 有新增，2 范围不可比、无效快照或未完成检查。
0 只代表增量门禁通过，并不表示历史存量问题不存在。常规 check 仍独立执行。
版本 0.3.0 新增 rule_set_version/toolchain 字段，TOML version 仍为 1；当前 0.4.0 的规则集版本为 2026.12.10。

## 例外管理

在 supervisor.toml 顶层指定 `exceptions = "supervisor-exceptions.json"`。
该文件自动纳入 policy 哈希与运行时快照校验。示例：

```json
{
  "version": 1,
  "exceptions": [{
    "id": "DOC-001",
    "check": "frontend-docs",
    "fingerprint": "复制本次 report.json 对应诊断的 fingerprint",
    "owner": "负责维护的团队或个人",
    "reason": "具体原因、风险及修复计划",
    "expires": "2026-12-31"
  }]
}
```

标识覆盖检查器、文件、行号、规则和消息，禁止通配匹配；行号变化也需要重新审核。
重复、过期、未匹配、未执行检查均失败，修复后应删除旧例外。到期日按 UTC 日期判断，当天仍有效。
仅文档和静态 lint 诊断允许豁免；执行错误、解析失败、覆盖率、复杂度、重复率、依赖架构、安全及变异门槛不得豁免。
原始 status/findings 不删除；额外 gate_status 记录已接受门禁结果，SARIF 带 external suppression。
审计报告保留负责人、原因、到期日。文件审批和负责人真实性由代码评审流程管理，工具不伪装组织审批系统。

## CI 和发布验证

quality.yml 保留 Python/C++ 全套测试；frontend.yml 安装锁定 Node 依赖并真实运行前端测试和示例 deep。
SUPERVISOR_REQUIRE_FRONTEND=1 时，缺前端依赖直接失败，不能静默跳过。
安全漏洞和变异存活仍阻断对应门禁；不以 continue-on-error 掩盖。
所有报告和工具日志上传为证据。CI 的前端示例审计可能因依赖新公告失败，须按报告升级并重新验证。

```sh
.venv/bin/python -m pip install '.[release]'
bash scripts/verify-release.sh
```

发布验证生成 wheel/sdist，通过 twine 元数据校验，从 sdist 重建 wheel，再用干净 venv 在源码树外安装验证。
核对 .mjs 规则资源、CLI 版本、真实诊断失败退出码，输出 SHA256SUMS；只构建验证，不发布到注册表。
