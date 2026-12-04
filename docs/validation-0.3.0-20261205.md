# 当前验证状态：0.3.0

更新日期：2026-12-05（Asia/Shanghai）。本轮功能已接入，质量门禁尚未全部通过。

## 已完成的功能

报告比较核对规范哈希、规则集、工具链和检查范围，规则变化导致的诊断消失归为待核验。
新增前端安装计划与显式安装、JS/Vue/React 自动识别初始化、环境诊断、独立前端 CI，
以及有负责人/原因/到期日的精确诊断例外、发布包构建与干净安装验证。
版本为 0.3.0，规则集为 2026.12.1；用法与边界见 [工具生命周期](docs/tool-lifecycle.md)。

## 验证结果

| 检查 | 结果 |
| --- | --- |
| 完整回归测试 | 651 项通过；各分组再次执行完整测试与独立覆盖率基线 |
| Python 文档、参数说明、Black、Ruff | 所有分组均通过 |
| JS、Vue、React 初始化 | 三类工程真实 quick 检查均通过 |
| 前端环境诊断 | 26 项全部可用 |
| 全新前端专用环境 | bootstrap frontend 安装成功，CI 清单 166 项测试通过 |
| 例外命令行流程 | 接受后保留原始失败，过期恢复阻断；例外文件自动纳入规范哈希 |
| wheel/sdist 发布验证 | twine 严格模式无警告通过，从 sdist 重建 wheel，干净 venv 在源码树外执行 Python 和前端规则通过 |
| 前端示例覆盖率 | 行、分支、函数、语句均为 100% |
| 前端示例变异 | 14 杀死、3 存活，82.35%，达到该示例声明的 80% 门槛 |
| 前端示例安全审计 | 11 条中等风险依赖诊断，门禁失败 |
| 工具自身完整深度变异 | 1172 个候选全部核对：1052 杀死、104 存活、16 未覆盖；门禁失败（退出码 1） |
| 深度执行完整性 | 没有执行错误、无效变异或预算耗尽；所有扫描源码、规范和工具链哈希核对一致 |

存活变异不是 104 个已证实的程序缺陷，需要区分测试遗漏与等价变异；未覆盖项表示自动化基线未执行相应位置。
本轮没有用例外、降低门槛或排除核心模块把这些结果改成通过。
CI 文件已配置并在本地执行对应安装/测试流程，未声称远端 GitHub Actions 已运行。
发布仅构建和验证，没有上传到注册表。

## 全量深度执行方式

22 个核心 Python 模块与维护脚本按不重叠的模块集合分四组运行；每组均执行完整 651 项测试。
前端质量组调整了测试执行顺序，并核对前后 651 个测试 node ID 完全一致。
汇总逐项比较原版 mutator 生成的全部候选 ID，确保没有遗漏或重复；再核对各组及当前源码哈希。
此前中止的串行轮次和首次前端质量组轮次不计入完整结果。
Shell 安装/发布脚本通过调度测试、语法校验和实际执行验证；.mjs 规则通过前端测试及真实示例验证，
它们不属于这 1172 个 Python 变异候选。通过范围不等于所有项目流程或业务正确性的认证。

## 尚需处理的变异项

优先补充 CLI/配置例外入口、前端工具报告边界和默认配置相关用例，再复核等价变异。

| 文件 | 存活 | 未覆盖 |
| --- | ---: | ---: |
| `src/code_supervisor/adapters.py` | 9 | 0 |
| `src/code_supervisor/architecture.py` | 17 | 0 |
| `src/code_supervisor/cli.py` | 4 | 0 |
| `src/code_supervisor/config.py` | 0 | 4 |
| `src/code_supervisor/cpp.py` | 8 | 0 |
| `src/code_supervisor/exceptions.py` | 5 | 0 |
| `src/code_supervisor/frontend.py` | 11 | 0 |
| `src/code_supervisor/frontend_quality.py` | 40 | 10 |
| `src/code_supervisor/onboarding.py` | 8 | 0 |
| `src/code_supervisor/parameter_docs.py` | 1 | 1 |
| `src/code_supervisor/reporting.py` | 1 | 1 |

安全审计涉及 Stryker、Vue test-utils、c8 及其 glob/minimatch/qs 等依赖链。
应逐项核对上游修复与兼容性后更新锁文件，并重新验证；本轮未通过强制降级或忽略审计来消除诊断。

## 证据

- [深度汇总 JSON](.generated/self-check/20261204T154537Z/summary.json)；[全部变异记录](.generated/self-check/20261204T154537Z/mutator.json)。
- 各组原始 report.json/report.txt、测试日志、覆盖率及逐变异日志由汇总报告中的 reports 字段定位。
- [全新前端 CI 测试日志](.generated/validation-20261204/frontend-ci/tests.log)；同目录 install.log 保留安装和 doctor 证据。
- [前端示例报告](.generated/validation-20261204/frontend-demo/report.txt)；其中保留临时验证工程原路径。
- 三类初始化与例外流程证据位于 `.generated/validation-20261204/init/` 和 `exceptions/`。
- [发布验证日志](.generated/release/verification.log)；同目录保存 wheel/sdist、重建 wheel 和 SHA256SUMS。
- 修改前文件备份位于 `.generated/upgrade-backup-20261204/`。

旧版 752 个变异全通过的记录已归档到 [2026-11-19 历史验证](docs/validation-20261119.md)，不得当作本版结果。
