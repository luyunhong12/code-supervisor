# 测试文件组织指南

本文档说明各测试文件的职责划分，帮助新贡献者和维护者快速找到相关测试。

## 测试文件组织原则

每个测试文件按以下优先级划分职责（从高到低）：

1. **核心功能区域**：某个模块或检查器（如 C++、Python、JavaScript）
2. **测试方法**：单元、集成、端到端、回归
3. **问题类型**：协议、边界、真实工具、配置

## 现有测试文件详览

### 核心架构层（底层基础）

| 文件 | 行数 | 职责 | 关键测试 |
| --- | --- | --- | --- |
| `test_core_contracts.py` | 328 | 文件隔离、进程边界、基础文档 | snapshot、argv、工具优先级 |
| `test_exceptions.py` | 170 | 异常管理和指纹 | 过期检查、隐藏错误、SARIF |
| `test_usage_boundaries.py` | 182 | 报告对比和快照 | 多重性、行移动、生成目录 |
| `test_config.py` 🔧 | - | 配置文件加载和验证 | 应该单独提取 |

### 语言特定工具

#### Python

| 文件 | 行数 | 职责 |
| --- | --- | --- |
| `test_quality_contracts.py` | 238 | Python 质量检查（crapper, dryer, mutator） |
| `test_advanced.py` | 479 | Python 工具真实运行验证 |

#### C++

| 文件 | 行数 | 职责 |
| --- | --- | --- |
| `test_cpp_regions.py` | 155 | C++ 源码保护区间 |
| `test_cpp_document_wrappers.py` | 56 | C++ 文档包装器 |
| `test_native_boundaries.py` | 286 | C++ 构建失败协议 |
| `test_native_usage.py` | 243 | C++ 工具链授权和范围 |

#### JavaScript/Vue/React

| 文件 | 行数 | 职责 |
| --- | --- | --- |
| `test_frontend_quality.py` | 490 | 前端质量检查（复杂度、重复、覆盖率、类型等） |
| `test_remediation_tools.py` | 198 | 前端工具真实验证 |
| `test_frontend.py` | 116 | 前端扫描和报告 |

### 文档和参数检查

| 文件 | 行数 | 职责 |
| --- | --- | --- |
| `test_parameter_docs.py` | 225 | 参数注释规则（Python/C++/YAML/Qt/Gazebo） |
| `test_configuration_docs.py` | 121 | 配置文件参数（XML/JSON） |
| `test_structured_docs.py` | 119 | TOML/INI 参数 |
| `test_typescript_docs.py` | 271 | TypeScript/Vue 注释规范 |
| `test_frontend_docs.py` | 270 | JavaScript/Vue/React 文档规范 |
| `test_xml_review.py` | 195 | XML 注释和配置回归 |

### 功能集成和协议

| 文件 | 行数 | 职责 |
| --- | --- | --- |
| `test_cli_contracts.py` | 282 | CLI 和命令行接口 |
| `test_dispatch_contracts.py` | 123 | 检查调度和全范围验证 |
| `test_tool_contracts.py` | 611 | 各工具的集成协议 |
| `test_remediation_contracts.py` | 1271 | **【混合文件】** 报告、门槛、配置兼容性 |
| `test_runtime_contracts.py` | 863 | **【混合文件】** 运行时契约和业务规则 |

### 架构与依赖

| 文件 | 行数 | 职责 |
| --- | --- | --- |
| `test_architecture.py` | 283 | 模块登记和层边界规则 |

### 生命周期和安装

| 文件 | 行数 | 职责 |
| --- | --- | --- |
| `test_onboarding.py` | 286 | 前端初始化和框架检测 |
| `test_install_modes.py` | 83 | 安装模式和语言选择 |
| `test_scripts_contracts.py` | 208 | 脚本执行（carriage_suite, prepare_carriage） |

### 回归和整体验证

| 文件 | 行数 | 职责 |
| --- | --- | --- |
| `test_full_regressions.py` | 607 | 整体集成和边界回归 |
| `test_deep_regressions.py` | 428 | 深度回归（JSON、XML、Markdown、YAML 解析） |
| `test_report_integrity.py` | 236 | 报告完整性和格式验证 |
| `test_required_scope_paths.py` | 230 | 必需检查和配置范围 |

### 其他

| 文件 | 行数 | 职责 |
| --- | --- | --- |
| `test_policy_compare.py` | 117 | 政策变化和版本对比 |

---

## 文件大小分布

```text
文件数按大小分类（行数）：

< 100 行  (清晰职责)        : test_install_modes.py(83), test_policy_compare.py(117)
100-200   (中等独立)        : test_cpp_document_wrappers.py(56), test_exceptions.py(170), ...
200-300   (中等混合)        : test_usage_boundaries.py(182), test_parameter_docs.py(225), ...
300-500   (较大混合)        : test_core_contracts.py(328), test_supervisor.py(302), ...
500-700   (大混合)          : test_full_regressions.py(607), test_tool_contracts.py(611)
700+      (超大混合) ⚠️     : test_runtime_contracts.py(863), test_remediation_contracts.py(1271)
```

**颜色编码**：

- ✅ 绿：清晰职责，逻辑单一
- 🟡 黄：中等规模，可以接受
- 🔴 红：超大混合，应考虑拆分

---

## 【混合文件】需要拆分的文件

### test_remediation_contracts.py (1271 行) 🔴

**当前混合内容**：

- 前端检查协议（lint, eslint, duplicate, coverage, audit, mutation）
- 异常管理集成（exception_config, missing_exception, real_exception）
- 架构规则集成（architecture_schema, architecture_diagnostic）
- CLI 框架检测（cli_framework_detection）
- 安装和配置（install_security, install_refuses）
- 文档参数（frontend_parameter_error_evidence）
- 类型检查集成（types_report, types_diagnostic）

**拆分建议**：

```text
test_frontend_contracts.py        ← lint, eslint, duplicate, coverage, audit, mutation
test_exception_integration.py     ← exception_config, missing_exception, real_exception, ...
test_architecture_integration.py  ← architecture_* 集成测试
test_cli_integration.py           ← cli_framework_detection, install_*, unicode_install
```

### test_runtime_contracts.py (863 行) 🔴

**当前混合内容**：

- 动态导入和 CommonJS（real_dynamic_import）
- 运行时失败边界（runtime_real_failure_boundaries）
- 业务规则验证（business_real_cases, business_condition）
- 政策哈希和版本（runtime_configuration_authorization）
- 名称和路径验证（names_reject, canonical_path）

**拆分建议**：

```text
test_business_contracts.py        ← 业务规则验证
test_runtime_validation.py        ← 动态导入、失败边界、政策
```

### test_tool_contracts.py (611 行) 🔴

**当前混合内容**：

- PyRight 类型检查（pyright_protocol）
- Bandit 安全（bandit_errors）
- npm 漏洞（vulnerability_protocol）
- 依赖图（dependency_edges）
- 密钥检测（secrets_*）
- 验收工具（acceptance_contract）
- Doxygen 文档（doxygen_protocol）
- CTest 测试（ctest_protocol）
- 编译器检测（sanitizer_commands）
- C++ 覆盖率（cpp_coverage_boundaries）
- C++ 重复（cpp_duplicate_protocol）

**拆分建议**：

```text
test_type_checking.py             ← pyright_protocol, types_*
test_security_tools.py            ← bandit, vulnerability, secrets
test_documentation_tools.py       ← doxygen_protocol
test_testing_tools.py             ← ctest_protocol, acceptance_contract
```

---

## 拆分优先级

| 优先级 | 文件 | 目标大小 | 预计工作 |
| --- | --- | --- | --- |
| 🔴 高 | test_remediation_contracts | 拆成 2-3 个 150-300 行的文件 | 6-8h |
| 🟡 中 | test_runtime_contracts | 拆成 2 个 200-300 行的文件 | 4-5h |
| 🟡 中 | test_tool_contracts | 拆成 3-4 个 150-250 行的文件 | 5-7h |
| 🟢 低 | test_full_regressions | 保持现状（整体回归） | 0h |

---

## 添加新测试的建议

1. **确定测试属于哪个模块**（Python/C++/JS/etc 或通用功能）
2. **找到对应的文件**（查看本表格）
3. **检查该文件是否超过 400 行**
   - 如果超过，考虑创建新的专项文件
   - 或与类似的测试合并
4. **遵循文件的命名约定**
   - 单元测试：`test_<module>_<function>`
   - 集成测试：`test_<feature>_integration` 或 `test_<feature>_contracts`
   - 回归测试：`test_<issue>_regression` 或放在 `test_deep_regressions.py`

---

## 文件维护 checklist

每季度审查一次：

- [ ] 是否有超过 500 行的文件新增（应考虑拆分）
- [ ] 是否有测试函数无法在 10 秒内运行（应优化或隔离）
- [ ] 是否有被标记为 `@pytest.mark.slow` 的测试（应加入 CI 分离步骤）
- [ ] 是否有重复的测试逻辑（应提取到 fixture）
