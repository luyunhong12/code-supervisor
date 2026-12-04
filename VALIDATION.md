# 当前验证状态：0.3.1

更新日期：2026-12-05（Asia/Shanghai）。本轮剩余变异、测试与依赖修复已完成，已同步正式项目，配置范围内的全部检查通过。规则集为 2026.12.2。

## 验证结果

| 检查 | 结果 |
| --- | --- |
| 完整回归测试 | 797 项通过，比前一轮增加 146 项；各深度分组均再次执行完整套件及独立覆盖率基线 |
| 工具自身完整 Python 变异 | 1165 / 1165 检出；存活、未覆盖、执行错误、无效、预算耗尽均为 0 |
| 文档、逐参数说明、Black、Ruff | 所有深度分组及正式项目 full 检查通过 |
| 前端示例深度检查 | JS/Vue/React 文档、复杂度、重复、类型、架构边界、覆盖率、依赖审计、变异检查全部通过 |
| 前端示例覆盖率 | 行、分支、函数、语句均为 100% |
| 前端示例变异 | 17 / 17 检出，分数及最低门槛均为 100% |
| Python、C++ 示例 | 两类完整 deep 检查通过，正式安装后再次通过 |
| Python 依赖 | Black 26.10.1、pytest 9.0.3；完整锁文件审计 0 已知漏洞，pip check 通过 |
| npm 依赖 | 根工具链、前端示例、C++ 辅助工具三份锁文件均为 0 已知漏洞 |
| 全新前端安装 | bootstrap frontend 成功；CI 等价清单 309 项测试通过；示例 deep 与 pip check 通过 |
| 发布验证 | wheel/sdist 构建、twine 严格检查、从 sdist 重建 wheel、源码树外干净安装与实际 Python/前端失败退出码验证均通过 |
| 同步完整性 | 同步前校验正式文件未被另行修改；同步后及正式复测后源码哈希与已验证副本一致 |

## 存活变异复核与范围

原先的 104 个存活和 16 个未覆盖项通过补充边界测试、真实工具测试及等价代码简化处理。没有添加豁免、排除核心模块或降低门槛。

本轮仍覆盖同一组 22 个核心 Python 模块与维护脚本。候选数由 1172 变为 1165：安装器安全覆盖规则带来净增 5 个候选，前端适配器移除冗余选项减少 1 个，C++ 兼容逻辑以等价 AST 形状匹配改写减少 11 个。逐文件前后范围见候选复核记录。

完整变异在隔离副本按四个互不重叠的模块集合运行，每组保留全部 797 项测试。汇总核对原版生成器的全部候选 ID、源码、规范、版本与工具链哈希。正式项目同步后再次运行 full、三类示例 deep、全部依赖审计和发布验证，并核对源码与该深度证据完全一致。中断及修复前失败轮次不计入最终结果。

Shell 脚本由语法检查和实际安装／发布流程验证；前端 .mjs 规则由前端测试及示例验证。Python 变异数量不代表这些文件也执行了同一种变异分析。CI 配置已更新并在本地执行等价流程；未将本地结果表述为远端 GitHub Actions 的运行记录。发布包已构建验证，未上传注册表。

## 证据

- [完整变异汇总](.generated/self-check/20261204T170752Z/summary.json)与[全部变异记录](.generated/self-check/20261204T170752Z/mutator.json)。原始报告保留隔离路径；[归档路径映射](.generated/remediation-20261205/archived-reports.json)可定位正式项目内副本。
- [逐文件候选范围复核](.generated/remediation-20261205/candidate-scope-review.json)。
- [正式项目完整检查](.generated/remediation-20261205/full.log)、[前端 deep](.generated/remediation-20261205/frontend-deep.log)、[Python deep](.generated/remediation-20261205/python-deep.log)、[C++ deep](.generated/remediation-20261205/cpp-deep.log)。
- [Python 审计](.generated/remediation-20261205/python-audit.json)、[npm 根审计](.generated/remediation-20261205/audit-node-root.log)、[npm 示例审计](.generated/remediation-20261205/audit-node-demo.log)、[npm 辅助工具审计](.generated/remediation-20261205/audit-node-tools.log)。
- [全新前端测试](.generated/remediation-20261205/remediation-fresh-frontend-tests.log)与[全新前端 deep](.generated/remediation-20261205/remediation-fresh-frontend-deep.log)。
- [正式发布验证日志](.generated/remediation-20261205/release.log)；发布包及 SHA256SUMS 位于 `.generated/release/0.3.1/`。
- [同步及哈希记录](.generated/remediation-20261205/sync-result.json)；原文件备份位于 `.generated/remediation-backup-20261205/`。
- [修复说明](docs/remediation-20261205.md)；[0.3.0 历史失败记录](docs/validation-0.3.0-20261205.md)。
